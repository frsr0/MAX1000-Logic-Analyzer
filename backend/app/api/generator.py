"""Signal generator endpoints."""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..generator.controller import (loopback_self_test,
                                    validate_generator_payload)
from ..generator.bitbang import PRESETS, preview as bitbang_preview
from ..generator.model import GeneratorSendRequest
from ..hardware.base import HardwareError
from ..hardware.device_models import GeneratorConfig
from ..generator.sweep import run_capture_sweep, run_preview_sweep
from ..generator.sweep_job import SweepBusy, SweepJobRequest, generator_sweep
from ..state import capture_manager
from .deps import client_id_header, require_control, require_free_generator

router = APIRouter(tags=["generator"])

_last_config: dict = {}


class GeneratorSweepRequest(BaseModel):
    base: GeneratorConfig
    axes: Dict[str, List[Any]] = Field(default_factory=dict)
    limit: int = 256


class GeneratorCaptureSweepRequest(GeneratorSweepRequest):
    capture_rate: float = Field(default=2_000_000, gt=0, le=200_000_000)
    capture_samples: int = Field(default=10_000, gt=0, le=4_194_304)
    expected_hex: str | None = None
    stop_on_failure: bool = False


@router.post("/api/generator/sweep-preview")
def generator_sweep_preview(req: GeneratorSweepRequest):
    try:
        return run_preview_sweep(req.base, req.axes, max(1, min(256, int(req.limit))))
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc))


@router.post("/api/generator/sweep-capture")
def generator_sweep_capture(req: GeneratorCaptureSweepRequest,
                             client_id: str = Depends(client_id_header)):
    """Run bounded variants through the existing loopback capture workflow and
    answer when all have run. A failing variant is retried once, silently, and
    every attempt is saved; for timing margins use POST /api/generator/sweep."""
    require_control(client_id)
    require_free_generator()
    try:
        capture_manager.require_device()
        return run_capture_sweep(
            req.base, req.axes, max(1, min(64, int(req.limit))),
            req.capture_rate, req.capture_samples, req.expected_hex,
            lambda cfg, rate, samples, expected: loopback_self_test(
                capture_manager, cfg, rate, samples, expected),
            req.stop_on_failure,
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc))
    except HardwareError as exc:
        raise HTTPException(502, str(exc))


@router.post("/api/generator/sweep")
def generator_sweep_start(req: SweepJobRequest,
                          client_id: str = Depends(client_id_header)):
    """Start a timing-margin sweep and return at once with its status.

    One or two ``axes``, each {"field", "values"}: "baud" (sender baud or
    clock), "rx_error_pct" (UART/RS-485 receiver baud error, sender unchanged),
    "capture_rate", "data_len" (payload bytes) or "data_hex" (payload). Every
    cell is run ``repeats`` times (1..20), never retried, and reports passes of
    runs. At most 256 cells and 2000 runs. ``keep`` ("failures", "all",
    "none") says which cells save a session: at most one each. UART, RS-485,
    I2C, SPI and SWD only. A sweep repeats what it sends, writes included.
    Read progress with GET /api/generator/sweep; end it with
    POST /api/generator/sweep/stop. Needs control, and the generator and
    capture free.
    """
    require_control(client_id)
    require_free_generator()
    try:
        return generator_sweep.start(req, client_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except SweepBusy as exc:
        raise HTTPException(409, str(exc))
    except HardwareError as exc:
        raise HTTPException(502, str(exc))


@router.get("/api/generator/sweep")
def generator_sweep_status():
    """The running or last timing-margin sweep: state (idle, running, stopping,
    done, stopped, error), why it ended, progress, and one entry per cell
    (x and y index into the axes' values) with requested and actual rates,
    runs, passes, status (ok, marginal, fail, error, not_possible, not_run),
    the first failure and the saved session's id."""
    return generator_sweep.status()


@router.post("/api/generator/sweep/stop")
def generator_sweep_stop(client_id: str = Depends(client_id_header)):
    """Stop the timing-margin sweep within the present capture. What was
    measured stays readable."""
    require_control(client_id)
    return generator_sweep.stop()


@router.get("/api/generator/capabilities")
def generator_capabilities():
    try:
        dev = capture_manager.require_device()
    except HardwareError as e:
        raise HTTPException(409, str(e))
    caps = dev.get_capabilities()
    return {"protocols": caps.generator_protocols,
            "routes": [route.model_dump() for route in caps.generator_routes],
            "status": dev.generator_status().model_dump()}


@router.post("/api/generator/configure")
def generator_configure(cfg: GeneratorConfig,
                        client_id: str = Depends(client_id_header)):
    require_control(client_id)
    require_free_generator()
    try:
        dev = capture_manager.require_device()
        dev.validate_generator_config(cfg)
        dev.generator_configure(cfg)
    except HardwareError as e:
        raise HTTPException(502, str(e))
    _last_config["cfg"] = cfg
    return {"configured": True, "config": cfg.model_dump()}


@router.post("/api/generator/start")
def generator_start(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    require_free_generator()
    try:
        capture_manager.require_device().generator_start()
    except HardwareError as e:
        raise HTTPException(502, str(e))
    return {"started": True}


@router.post("/api/generator/stop")
def generator_stop(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    require_free_generator()
    try:
        capture_manager.require_device().generator_stop()
    except HardwareError as e:
        raise HTTPException(502, str(e))
    return {"stopped": True}


@router.get("/api/generator/status")
def generator_status():
    try:
        dev = capture_manager.require_device()
    except HardwareError as e:
        raise HTTPException(409, str(e))
    return dev.generator_status().model_dump()


@router.post("/api/generator/preview")
def generator_preview(cfg: GeneratorConfig):
    """Preview a raw Bit Banger script without touching the device."""
    if cfg.protocol != "bitbang":
        raise HTTPException(400, "Preview is currently available for bitbang only")
    try:
        sys_clk = None
        try:
            dev = capture_manager.require_device()
            sys_clk = float(dev.get_metadata().sys_clk_hz)
        except (HardwareError, AttributeError, TypeError):
            pass
        return bitbang_preview(cfg.extra, max(1, int(cfg.baud)), sys_clk=sys_clk)
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


@router.get("/api/generator/bitbang/presets")
def bitbang_presets():
    return {"presets": list(PRESETS)}


@router.post("/api/generator/send")
def generator_send(req: GeneratorSendRequest,
                   client_id: str = Depends(client_id_header)):
    """Send a pattern; with capture=true runs the loopback workflow
    (configure -> capture -> auto-decode -> compare -> pass/fail)."""
    require_control(client_id)
    require_free_generator()
    cfg = req.config or _last_config.get("cfg")
    if cfg is None:
        raise HTTPException(400, "Generator not configured")
    try:
        dev = capture_manager.require_device()
        dev.validate_generator_config(cfg)
        validate_generator_payload(cfg)
        if not req.capture:
            dev.generator_configure(cfg)
            dev.generator_start(live=req.live)
            return {"sent": True, "captured": False, "live": req.live}
        result = loopback_self_test(
            capture_manager,
            cfg,
            req.capture_rate,
            req.capture_samples,
            req.expected_hex,
        )
        return {"sent": True, "captured": True, **result.model_dump()}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except HardwareError as e:
        raise HTTPException(502, str(e))


@router.post("/api/generator/self-test")
def generator_self_test(client_id: str = Depends(client_id_header)):
    """Built-in UART generator self-test.

    This exercises the real loopback decode path and requires the captured
    bytes to match the sent pattern.
    """
    require_control(client_id)
    require_free_generator()
    try:
        is_mock = capture_manager.require_device().get_metadata().mock
    except HardwareError as e:
        raise HTTPException(409, str(e))
    if is_mock:
        cfg = GeneratorConfig(protocol="uart", data_hex="48656c6c6f21",
                              baud=115200, tx_pin=0)
    else:
        cfg = GeneratorConfig(protocol="uart", data_hex="55" * 8,
                              baud=115200, tx_pin=3)
    try:
        result = loopback_self_test(capture_manager, cfg,
                                    capture_rate=2_000_000,
                                    capture_samples=4_000)
    except HardwareError as e:
        raise HTTPException(502, str(e))
    return result.model_dump()
