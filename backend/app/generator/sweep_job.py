"""Timing-margin sweep: a background job that fills a pass/fail grid.

One or two axes; every cell is sent, captured and judged ``repeats`` times and
never retried, so a marginal cell shows as k of N. The receiver's baud error
needs no capture of its own: the cells that differ only in it are judged on the
same captures. A cell keeps at most one session."""
from __future__ import annotations

import logging
import threading
from itertools import product
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from ..capture.sample_format import WaveformData
from ..capture.session import CaptureSettings
from ..hardware.base import HardwareError
from ..hardware.device_models import GeneratorConfig
from ..state import capture_manager
from ..websocket.manager import manager
from . import swd
from .controller import (_LOOPBACK_DECODE, Judged, judge_loopback,
                         loopback_session, save_decoded, save_session,
                         validate_generator_payload)

log = logging.getLogger("msa.sweep")

OWNER = "The generator sweep"
MAX_CELLS = 256
MAX_RUNS = 2_000
MAX_RATE = 200_000_000
MAX_SAMPLES = 4_194_304
MIN_SAMPLES = 4_000
# An automatic capture rate: this many samples per bit or clock, at least 2 MHz.
# A UART gets more: the start edge is only known to one sample, so at 10 per bit
# the measured receiver tolerance would be out by about a percent.
AUTO_PER_BIT = 10
AUTO_PER_UART_BIT = 50
AUTO_MIN_RATE = 2_000_000
DATA_PROTOCOLS = ("uart", "rs485", "i2c", "spi")
FIELDS = ("baud", "rx_error_pct", "capture_rate", "data_len", "data_hex")


class SweepBusy(RuntimeError):
    """A sweep cannot start because something is using the hardware."""


class SweepAxis(BaseModel):
    field: Literal["baud", "rx_error_pct", "capture_rate", "data_len", "data_hex"]
    values: List[Any] = Field(min_length=1, max_length=MAX_CELLS)


class SweepJobRequest(BaseModel):
    base: GeneratorConfig
    axes: List[SweepAxis] = Field(min_length=1, max_length=2)
    repeats: int = Field(default=5, ge=1, le=20)
    keep: Literal["failures", "all", "none"] = "failures"
    # None: chosen per cell, 50 samples per UART bit (10 per clock otherwise)
    # and at least 2 MHz.
    capture_rate: Optional[float] = Field(default=None, gt=0, le=MAX_RATE)
    expected_hex: Optional[str] = None


def _number(value: Any, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not low <= value <= high:
        raise ValueError(f"{name} values must be numbers from {low:g} to {high:g}, "
                         f"not {value!r}")
    return float(value)


def _integer(value: Any, name: str, high: int) -> int:
    number = _number(value, name, 1, high)
    if number != int(number):
        raise ValueError(f"{name} values must be whole numbers, not {value!r}")
    return int(number)


def _axis_value(field: str, value: Any) -> Any:
    if field == "baud":
        return _integer(value, "baud", 100_000_000)
    if field == "data_len":
        return _integer(value, "payload length", 256)
    if field == "rx_error_pct":
        return _number(value, "receiver error", -50, 50)
    if field == "capture_rate":
        return _number(value, "capture rate", 1, MAX_RATE)
    if not isinstance(value, str) or not value:
        raise ValueError(f"payload values must be hex text, not {value!r}")
    return bytes.fromhex(value).hex()


def check_request(req: SweepJobRequest, mock: bool) -> List[List[Any]]:
    """Each axis's checked values; ValueError for a sweep that means nothing."""
    protocol = req.base.protocol
    if protocol not in _LOOPBACK_DECODE:
        raise ValueError(
            f"A sweep needs a decoder to judge it, and '{protocol}' has none "
            "(UART, RS-485, I2C, SPI and SWD can be swept)")
    fields = [axis.field for axis in req.axes]
    if len(set(fields)) != len(fields):
        raise ValueError("The two axes must have different fields")
    if "rx_error_pct" in fields and protocol not in ("uart", "rs485"):
        raise ValueError(
            "Receiver baud error applies to UART and RS-485 only: the other "
            "decoders follow the clock line")
    payload_axes = [f for f in fields if f in ("data_len", "data_hex")]
    if len(payload_axes) > 1:
        raise ValueError("Sweep the payload length or the pattern, not both")
    if payload_axes and protocol not in DATA_PROTOCOLS:
        raise ValueError(f"'{protocol}' has no payload to sweep")
    if payload_axes and protocol == "i2c" and not mock:
        raise ValueError(
            "On hardware an I2C loopback reads the on-board sensor, so the "
            "payload has no effect on it")
    if payload_axes and req.expected_hex:
        raise ValueError("Expected hex cannot be used with a payload axis")
    if protocol == "i2c" and not mock and not req.expected_hex:
        raise ValueError(
            "On hardware an I2C loopback reads the on-board sensor: give "
            "expected_hex (WHO_AM_I, register 0x0F, reads 33)")
    if req.expected_hex:
        bytes.fromhex(req.expected_hex)
    values = [[_axis_value(a.field, v) for v in a.values] for a in req.axes]
    for field, checked in zip(fields, values):
        if len(set(checked)) != len(checked):
            raise ValueError(f"The {field} axis repeats a value")
    cells = 1
    for checked in values:
        cells *= len(checked)
    if cells > MAX_CELLS:
        raise ValueError(f"The sweep has {cells} cells; the limit is {MAX_CELLS}")
    if cells * req.repeats > MAX_RUNS:
        raise ValueError(f"The sweep has {cells * req.repeats} runs; "
                         f"the limit is {MAX_RUNS}")
    return values


def cell_config(base: GeneratorConfig, values: Dict[str, Any]) -> GeneratorConfig:
    update: Dict[str, Any] = {"continuous": False, "repeat": 1}
    if "baud" in values:
        update["baud"] = values["baud"]
    if "data_hex" in values:
        update["data_hex"] = values["data_hex"]
    if "data_len" in values:
        data = bytes.fromhex(base.data_hex) or b"\x55"
        length = values["data_len"]
        update["data_hex"] = (data * (length // len(data) + 1))[:length].hex()
    return base.model_copy(update=update, deep=True)


def capture_samples(cfg: GeneratorConfig, rate: float) -> int:
    """Samples that hold what ``cfg`` sends; ValueError when too many."""
    if cfg.protocol == "swd":
        samples = swd.required_capture_samples(cfg.extra, cfg.baud, rate)
    else:
        n = len(bytes.fromhex(cfg.data_hex)) or 1
        if cfg.protocol == "spi":
            bits = n * 8 + 4
        elif cfg.protocol == "i2c":
            bits = (n + cfg.i2c_read_len + 4) * 9 + 4
        else:
            bits = n * 12                    # frame and idle gap
        samples = int(bits * rate / max(1, cfg.baud) * 1.25) + 2_000
    if samples > MAX_SAMPLES:
        raise ValueError(f"The capture needs {samples} samples, more than "
                         f"{MAX_SAMPLES}: raise the rate or shorten the payload")
    return max(MIN_SAMPLES, samples)


def _short(data: bytes) -> str:
    return data.hex().upper() if len(data) <= 24 else data[:24].hex().upper() + "..."


def judge_cell(judged: Judged, expected: bytes, protocol: str) -> tuple[bool, str]:
    """(passed, why not). Unlike send and capture, a UART framing or parity
    error inside the matched bytes fails: a receiver would report it."""
    passed, decoded = judged.passed, judged.decoded
    if protocol == "swd":
        return passed, "" if passed else judged.detail
    notes = "".join(f" ({w})" for w in judged.decoder_warnings)
    if passed and protocol in ("uart", "rs485"):
        start = decoded.find(expected)
        frames = [e for e in judged.events if e["type"] == "uart_byte"]
        for index, event in enumerate(frames[start:start + len(expected)]):
            fields = event["fields"]
            if fields["framing_error"] or fields["parity_error"]:
                kind = "framing" if fields["framing_error"] else "parity"
                return False, f"{kind} error at byte {index}{notes}"
    if passed:
        return True, ""
    if "NACK" in judged.detail:
        return False, judged.detail.removeprefix("FAIL - ") + notes
    at = judged.mismatches[0]
    got = _short(decoded) if decoded else "nothing"
    return False, f"sent {_short(expected)}, got {got} at byte {at}{notes}"


class _Run:
    """One run of one cell, kept until it is known whether to save it."""

    def __init__(self, cfg, settings, wf, warnings, judged, passed, detail):
        self.cfg, self.settings, self.wf = cfg, settings, wf
        self.warnings, self.judged = warnings, judged
        self.passed, self.detail = passed, detail


class SweepJob:
    def __init__(self, mgr) -> None:
        self._manager = mgr
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._count = 0
        self._job: Dict[str, Any] = {"id": 0, "state": "idle", "reason": "",
                                     "cells": [], "seq": 0}

    # ── control ──────────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        return self._job["state"] in ("running", "stopping")

    def status(self) -> dict:
        with self._lock:
            return {**self._job, "cells": [dict(c) for c in self._job["cells"]]}

    def start(self, req: SweepJobRequest, client_id: str) -> dict:
        with self._lock:
            if self.running:
                raise SweepBusy("A sweep is already running")
            device = self._manager.require_device()
            mock = bool(device.get_metadata().mock)
            values = check_request(req, mock)
            # a bad base is an error for the whole sweep, not one per cell
            validate_generator_payload(cell_config(req.base, {}))
            device.validate_generator_config(req.base)
            if not self._manager.reserve_accelerometer(OWNER, stop=self._halt,
                                                       capture=True):
                raise SweepBusy("The hardware is busy: stop the capture, monitor, "
                                "bridge or live stream first")
            try:
                if device.generator_status().running:
                    raise SweepBusy("Stop the signal generator first")
                cells = self._plan(device, req, values)
            except BaseException:
                self._manager.release_accelerometer()
                raise
            self._count += 1
            runs = sum(req.repeats for c in cells if c["status"] == "not_run")
            captures = req.repeats * len({c["group"] for c in cells
                                          if c["status"] == "not_run"})
            self._stop = threading.Event()
            self._job = {
                "id": self._count, "state": "running", "reason": "", "seq": 0,
                "protocol": req.base.protocol, "base": req.base.model_dump(),
                "axes": [{"field": a.field, "values": v}
                         for a, v in zip(req.axes, values)],
                "repeats": req.repeats, "keep": req.keep,
                "expected_hex": req.expected_hex, "cells": cells,
                "runs_done": 0, "runs_total": runs,
                "captures_done": 0, "captures_total": captures,
            }
            self._thread = threading.Thread(
                target=self._work, args=(device, req, client_id),
                daemon=True, name="generator-sweep")
            self._thread.start()
        return self.status()

    def stop(self) -> dict:
        self._halt()
        return self.status()

    def wait(self, timeout: float = 10.0) -> None:
        """Wait for the worker to end."""
        if self._thread is not None:
            self._thread.join(timeout)

    def _halt(self) -> None:
        """Stop, also as the hardware's owner callback (Stop, disconnect)."""
        with self._lock:
            if self._job["state"] != "running":
                return
            self._job["state"] = "stopping"
            self._job["reason"] = ("the device was disconnected"
                                   if self._manager.disconnecting else "stopped")
            self._stop.set()

    # ── planning ─────────────────────────────────────────────────────

    def _plan(self, device, req: SweepJobRequest,
              values: List[List[Any]]) -> List[dict]:
        """Every cell, row by row, with its rates and whether it can be run."""
        fields = [axis.field for axis in req.axes]
        nx = len(values[0])
        rows = values[1] if len(values) > 1 else [None]
        cells = []
        for (y, row), (x, column) in product(enumerate(rows), enumerate(values[0])):
            chosen = dict(zip(fields, (column, row)))
            cfg = cell_config(req.base, chosen)
            uart = cfg.protocol in ("uart", "rs485")
            per_bit = AUTO_PER_UART_BIT if uart else AUTO_PER_BIT
            rate = chosen.get("capture_rate") or req.capture_rate or float(
                min(MAX_RATE // 2, max(AUTO_MIN_RATE, per_bit * cfg.baud)))
            error = chosen.get("rx_error_pct", 0.0)
            cell = {
                "x": x, "y": y, "index": y * nx + x,
                # cells with the same group are judged on the same captures
                "group": " ".join(f"{k}={v}" for k, v in chosen.items()
                                  if k != "rx_error_pct"),
                "requested": {"baud": cfg.baud, "capture_rate": rate,
                              "rx_error_pct": error,
                              "data_len": len(bytes.fromhex(cfg.data_hex))},
                "actual": {"baud": None, "capture_rate": None,
                           "rx_baud": cfg.baud * (1 + error / 100)
                           if uart else None},
                "samples": 0, "runs": 0, "passes": 0, "errors": 0,
                "status": "not_run", "detail": "", "session_id": None,
            }
            try:
                validate_generator_payload(cfg)
                device.validate_generator_config(cfg)
                cell["actual"]["baud"] = device.generator_actual_rate(cfg)
                settings = CaptureSettings(sample_rate=rate,
                                           num_samples=capture_samples(cfg, rate))
                problems = [f["message"] for f in device.validate_settings(settings)
                            if f["level"] == "error"]
                if problems:
                    raise ValueError("; ".join(problems))
                cell["actual"]["capture_rate"] = device.capture_actual_rate(rate)
                cell["samples"] = settings.num_samples
            except (ValueError, HardwareError) as exc:
                cell["status"], cell["detail"] = "not_possible", str(exc)
            cells.append(cell)
        return cells

    # ── worker ───────────────────────────────────────────────────────

    def _lost(self, device, client_id: str) -> bool:
        """True once the sweep must end; says why in the job."""
        if self._stop.is_set():
            return True
        reason = ""
        if self._manager.device is not device or not device.is_connected():
            reason = "the device was disconnected"
        elif self._manager.control.holder != client_id:
            reason = "control of the hardware was lost"
        if reason:
            with self._lock:
                self._job["state"], self._job["reason"] = "stopping", reason
            self._stop.set()
        return bool(reason)

    def _work(self, device, req: SweepJobRequest, client_id: str) -> None:
        job = self._job
        ended, reason = "done", ""
        try:
            meta = device.get_metadata()
            groups: Dict[str, List[dict]] = {}
            for cell in job["cells"]:
                if cell["status"] == "not_run":
                    groups.setdefault(cell["group"], []).append(cell)
            for cells in groups.values():
                if self._lost(device, client_id):
                    break
                self._run_group(device, meta, req, client_id, cells)
            if self._stop.is_set():
                ended, reason = "stopped", job["reason"]
        except Exception as exc:  # noqa: BLE001 - the job must end and say why
            log.exception("generator sweep failed")
            ended, reason = "error", str(exc)
        finally:
            try:
                device.generator_stop()
            except Exception:  # noqa: BLE001 - a gone device has nothing to stop
                log.warning("generator stop after the sweep failed", exc_info=True)
            with self._lock:
                job["state"], job["reason"] = ended, reason
            self._manager.release_accelerometer()
            self._publish(job["cells"])

    def _run_group(self, device, meta, req: SweepJobRequest, client_id: str,
                   cells: List[dict]) -> None:
        first = cells[0]
        cfg = cell_config(req.base, self._chosen(first))
        expected = (bytes.fromhex(req.expected_hex) if req.expected_hex
                    else validate_generator_payload(cfg))
        settings = CaptureSettings(sample_rate=first["requested"]["capture_rate"],
                                   num_samples=first["samples"])
        keep: Dict[int, _Run] = {}        # per cell: the run to save
        try:
            for _ in range(req.repeats):
                if self._lost(device, client_id):
                    break
                try:
                    result = device.capture_with_generator(settings, cfg,
                                                           stop_evt=self._stop)
                    wf = WaveformData(
                        sample_rate=first["actual"]["capture_rate"],
                        digital=result.digital, analog=result.analog)
                except Exception as exc:  # noqa: BLE001 - a bad cell, carry on
                    if self._stop.is_set():
                        break
                    self._record_error(cells, str(exc))
                    continue
                # a stopped capture may be cut short: it is not a measurement
                if self._stop.is_set():
                    break
                for cell in cells:
                    self._judge(cell, cfg, settings, wf, list(result.warnings),
                                expected, keep)
                with self._lock:
                    self._job["captures_done"] += 1
                self._publish(cells)
        finally:
            self._save(meta, cells, keep, expected, req.keep)

    def _chosen(self, cell: dict) -> Dict[str, Any]:
        """The axis values of a cell."""
        return {axis["field"]: axis["values"][index] for axis, index
                in zip(self._job["axes"], (cell["x"], cell["y"]))}

    def _record_error(self, cells: List[dict], message: str) -> None:
        with self._lock:
            for cell in cells:
                cell["runs"] += 1
                cell["errors"] += 1
                cell["detail"] = cell["detail"] or message
                self._grade(cell)
                self._job["runs_done"] += 1
            self._job["captures_done"] += 1
        self._publish(cells)

    def _judge(self, cell: dict, cfg, settings, wf, warnings, expected,
               keep: Dict[int, _Run]) -> None:
        judged = judge_loopback(self._manager.device_kind, cfg, wf, expected,
                                cell["actual"]["rx_baud"])
        passed, detail = judge_cell(judged, expected, cfg.protocol)
        run = _Run(cfg, settings, wf, warnings, judged, passed, detail)
        kept = keep.get(cell["index"])
        # the first failing run, else the last passing one
        if kept is None or kept.passed:
            keep[cell["index"]] = run
        with self._lock:
            cell["runs"] += 1
            cell["passes"] += passed
            cell["detail"] = cell["detail"] or detail
            self._grade(cell)
            self._job["runs_done"] += 1

    @staticmethod
    def _grade(cell: dict) -> None:
        if cell["passes"] == cell["runs"]:
            cell["status"] = "ok"
        elif cell["passes"]:
            cell["status"] = "marginal"
        else:
            cell["status"] = "error" if cell["errors"] == cell["runs"] else "fail"

    def _save(self, meta, cells: List[dict], keep: Dict[int, _Run],
              expected: bytes, which: str) -> None:
        saved = []
        for cell in cells:
            run = keep.get(cell["index"])
            if run is None or which == "none" \
                    or (which == "failures" and run.passed):
                continue
            session = loopback_session(
                self._session_name(cell), ["generator", "sweep"], meta, run.cfg,
                run.settings, run.wf, expected, run.warnings)
            save_session(self._manager, session, run.wf)
            save_decoded(self._manager, session, run.judged.decoder,
                         run.judged.events)
            with self._lock:
                cell["session_id"] = session.id
            saved.append(cell)
        if saved:
            self._publish(saved)

    def _session_name(self, cell: dict) -> str:
        parts = []
        for field, value in self._chosen(cell).items():
            if field == "baud":
                parts.append(f"baud {value}")
            elif field == "rx_error_pct":
                parts.append(f"receiver error {value:+g} %")
            elif field == "capture_rate":
                parts.append(f"capture {value:g} Hz")
            elif field == "data_len":
                parts.append(f"{value} bytes")
            else:
                parts.append(f"data {value[:16]}")
        return f"Sweep {self._job['protocol'].upper()}: {', '.join(parts)}"

    def _publish(self, cells: List[dict]) -> None:
        with self._lock:
            self._job["seq"] += 1
            message = {**self._job, "cells": [dict(c) for c in cells]}
        manager.publish_threadsafe("status", "sweep_progress", message)


generator_sweep = SweepJob(capture_manager)
