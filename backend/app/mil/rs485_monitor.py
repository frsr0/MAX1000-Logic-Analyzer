"""RS-485 bus monitor: a timestamped log of frames from RO.

DE and RE are held low and RO is streamed live (as the COM bridge does), so
nothing is missed between frames. A frame ends at a quiet gap on the bus,
3.5 characters by default, and is checked as Modbus RTU when asked. With DI
and DE wired a message can also be sent while it runs; it is logged as sent,
and its echo on RO is left out.
"""
from __future__ import annotations

import collections
import logging
import queue
import threading
import time
from typing import Optional

from pydantic import BaseModel, Field, model_validator

from ..capture.session import CaptureSettings
from ..decoders.modbus import FUNC_NAMES, modbus_crc16
from ..hardware.base import HardwareError
from .rs485 import MAX_PIN, MAX_RO_PIN, Rs485ModuleRequest, plan_drive
from .rs485_bridge import (ECHO_WINDOW_S, SAMPLE_RATE, UartStream, drive_send,
                           drop_echo, mark_trace, send_chunk)
from .rs485_trace import ro_trace
from .uart_format import UartFormat, format_words, parse_words, words_text

log = logging.getLogger("msa.mil.rs485_monitor")

LOG_LIMIT = 5000            # frames kept
FRAME_LIMIT = 512           # bytes in one frame before it is cut
# Modbus RTU fixes the frame gap at 1.75 ms above 19200 baud.
FAST_GAP_S = 0.00175
OUTBOX_LIMIT = 16           # messages waiting to go out


class Rs485MonitorConfig(UartFormat):
    # None leaves the monitor listen-only.
    di_pin: Optional[int] = Field(default=None, ge=0, le=MAX_PIN)
    de_pin: Optional[int] = Field(default=17, ge=0, le=MAX_PIN)
    re_pin: Optional[int] = Field(default=16, ge=0, le=MAX_PIN)
    ro_pin: int = Field(default=15, ge=0, le=MAX_RO_PIN)
    gap_chars: float = Field(default=3.5, ge=1.0, le=1000.0)
    modbus: bool = True

    @model_validator(mode="after")
    def _pins(self):
        pins = [p for p in (self.di_pin, self.de_pin, self.re_pin, self.ro_pin)
                if p is not None]
        if len(pins) != len(set(pins)):
            raise ValueError("DI, DE, RE and RO must use different pins")
        return self

    @property
    def can_send(self) -> bool:
        return self.di_pin is not None and self.de_pin is not None

    @property
    def gap_s(self) -> float:
        gap = self.gap_chars * self.char_bits / self.baud
        return max(gap, FAST_GAP_S) if self.baud > 19200 else gap


def modbus_summary(data: bytes) -> dict:
    """What a Modbus RTU frame says, or that these bytes are not one."""
    if len(data) < 4:
        return {"label": f"short ({len(data)} bytes)", "crc_ok": False}
    crc_ok = modbus_crc16(data[:-2]) == (data[-2] | data[-1] << 8)
    function = data[1]
    name = FUNC_NAMES.get(function & 0x7F, f"func {function & 0x7F}")
    exception = bool(function & 0x80)
    label = f"addr {data[0]}  {name}" + (" EXC" if exception else "")
    return {"label": label + ("" if crc_ok else "  CRC!"), "crc_ok": crc_ok,
            "address": data[0], "function": function, "exception": exception}


class Rs485Monitor:
    def __init__(self):
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._config: Optional[Rs485MonitorConfig] = None
        self._frames: collections.deque = collections.deque(maxlen=LOG_LIMIT)
        self._seq = 0
        self._pending: list = []        # (start, end, byte, ok) in samples
        self._outbox: queue.Queue = queue.Queue(maxsize=OUTBOX_LIMIT)
        self._echoes: collections.deque = collections.deque()
        self._started = 0.0
        self.gaps = 0
        self.error: Optional[str] = None
        self.mock = False

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def status(self) -> dict:
        return {"running": self.running,
                "baud": self._config.baud if self._config else None,
                "can_send": bool(self._config and self._config.can_send),
                "mock": self.mock, "frames_total": self._seq,
                "gaps": self.gaps, "error": self.error}

    def log(self, since: int = 0, limit: int = 500) -> dict:
        """Frames with seq above *since*, oldest first, and the status."""
        with self._lock:
            newer = [f for f in self._frames if f["seq"] > since]
        frames = newer[:max(1, min(limit, LOG_LIMIT))]
        return {**self.status(), "frames": frames,
                "next_since": frames[-1]["seq"] if frames else since}

    def clear(self) -> dict:
        with self._lock:
            self._frames.clear()
        return self.status()

    def start(self, config: Rs485MonitorConfig, manager) -> dict:
        """Take the hardware and log frames until stop()."""
        with self._lock:
            if self.running:
                raise HardwareError("The RS-485 monitor is already running")
            device = manager.require_device()
            if not manager.reserve_accelerometer("The RS-485 monitor",
                                                 stop=self.stop):
                raise HardwareError("The hardware is busy: stop the capture, "
                                    "bridge or live stream first")
            status = getattr(device, "generator_status", None)
            if callable(status) and getattr(status(), "running", False):
                manager.release_accelerometer()
                raise HardwareError("Stop the signal generator first")
            self._config = config
            ro_trace.start("monitor", config, SAMPLE_RATE)
            self._pending = []
            self._outbox = queue.Queue(maxsize=OUTBOX_LIMIT)
            self._echoes = collections.deque()
            self.gaps, self.error = 0, None
            self.mock = bool(device.get_metadata().mock)
            self._started = time.time()
            self._stop = threading.Event()
            self._thread = threading.Thread(
                target=self._run, args=(config, device, manager),
                name="rs485-monitor", daemon=True)
            self._thread.start()
        return self.status()

    def stop(self) -> dict:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5)
        return self.status()

    def send(self, data_hex: str) -> dict:
        """Queue a message to go out between two chunks of the stream."""
        with self._lock:
            if not self.running:
                raise HardwareError("The RS-485 monitor is not running")
            config = self._config
        if not config.can_send:
            raise HardwareError("The monitor was started without DI and DE, "
                                "so it can only listen")
        words = parse_words(data_hex, config.data_bits)
        if not words:
            raise ValueError("Enter something to send")
        # One burst: a longer message would leave a gap and read as two frames.
        if len(words) > send_chunk(config):
            raise ValueError(f"Send at most {send_chunk(config)} words at a "
                             "time in this serial format")
        try:
            self._outbox.put_nowait(words)
        except queue.Full:
            raise ValueError(
                "Still sending the previous messages; try again") from None
        return self.status()

    def _send_queued(self, config, device, hold,
                     rate: float = SAMPLE_RATE) -> None:
        while not self._outbox.empty() and not self._stop.is_set():
            words = self._outbox.get()
            # What was heard before this goes into the log first.
            self._close(rate)
            self._record(words, 0, time.time() - self._started, sent=True)
            if device is None:               # the mock has no bus
                ro_trace.simulate(words, config, sent=True)
                continue
            drive_send(device, config, hold, words, self._stop)
            if config.re_pin is not None:
                expires = time.monotonic() + ECHO_WINDOW_S
                self._echoes.extend((word, expires) for word in words)

    def _run(self, config, device, manager) -> None:
        stream = None
        rate = float(SAMPLE_RATE)
        try:
            if self.mock:
                self._run_mock(config)
                return
            hold = plan_drive(Rs485ModuleRequest(
                di_pin=None, de_pin=config.de_pin, re_pin=config.re_pin,
                ro_pin=config.ro_pin))
            if hold is not None:
                device.rs485_module_drive(**hold)
            stream = device.stream_capture(CaptureSettings(
                mode="digital_narrow", sample_rate=SAMPLE_RATE,
                num_samples=4096, enabled_digital=[config.ro_pin]),
                stop_evt=self._stop)
            decoder = None
            position = 0
            for chunk in stream:
                if self._stop.is_set():
                    break
                rate = chunk.sample_rate
                if decoder is None:
                    decoder = UartStream(rate / config.baud, config)
                self.gaps += chunk.gaps
                position += len(chunk.digital)
                level = (chunk.digital >> config.ro_pin) & 1
                ro_trace.feed(level, rate)
                decoded = decoder.feed_timed(level)
                kept = drop_echo(decoded, self._echoes)
                mark_trace(decoded, kept, config.char_bits * rate / config.baud)
                self._add(kept, rate)
                if not decoder.busy:
                    self._close_if_quiet(position, rate)
                self._send_queued(config, device, hold, rate)
        except Exception as exc:
            log.exception("RS-485 monitor stopped")
            self.error = str(exc)
        finally:
            self._close(rate)
            for close in (getattr(stream, "close", None),
                          None if self.mock
                          else getattr(device, "rs485_module_release", None)):
                try:
                    if close is not None:
                        close()
                except Exception:
                    log.exception("RS-485 monitor cleanup failed")
            manager.release_accelerometer()

    def _add(self, decoded: list, rate: float) -> None:
        """Group decoded (start sample, byte, ok) into frames."""
        config = self._config
        gap = config.gap_s * rate
        length = config.char_bits * rate / config.baud
        for start, value, ok in decoded:
            if self._pending and (start - self._pending[-1][1] > gap
                                  or len(self._pending) >= FRAME_LIMIT):
                self._close(rate)
            self._pending.append((start, start + length, value, ok))

    def _close_if_quiet(self, position: int, rate: float) -> None:
        if self._pending and position - self._pending[-1][1] > self._config.gap_s * rate:
            self._close(rate)

    def _close(self, rate: float) -> None:
        if not self._pending:
            return
        data = [item[2] for item in self._pending]
        errors = sum(not item[3] for item in self._pending)
        start = self._pending[0][0] / rate
        self._pending = []
        self._record(data, errors, start)

    def _record(self, data: list, errors: int, start_s: float,
                sent: bool = False) -> None:
        ro_trace.say("TX" if sent else "RX", data)
        bits = self._config.data_bits
        summary = (modbus_summary(bytes(data))
                   if self._config.modbus and bits == 8 else None)
        with self._lock:
            self._seq += 1
            self._frames.append({
                "seq": self._seq,
                "sent": sent,
                "time": self._started + start_s,
                "t_s": round(start_s, 6),
                "length": len(data),
                "data_bits": bits,
                "data_hex": format_words(data, bits),
                "text": words_text(data),
                "errors": errors,
                "modbus": summary,
            })

    def _run_mock(self, config) -> None:
        """No bus: a Modbus request and its reply every half second."""
        frames = (bytes.fromhex("010300000002C40B"),
                  bytes.fromhex("01030400010002") + modbus_crc16(
                      bytes.fromhex("01030400010002")).to_bytes(2, "little"))
        count = 0
        while not self._stop.wait(0.25):
            self._send_queued(config, None, None)
            words = [byte & self._config.mask for byte in frames[count % 2]]
            if self._config.data_bits > 8 and count % 2 == 0:
                words[0] |= 0x100          # a ninth-bit address
            ro_trace.simulate(words, self._config)
            self._record(words, 0, time.time() - self._started)
            count += 1


rs485_monitor = Rs485Monitor()
