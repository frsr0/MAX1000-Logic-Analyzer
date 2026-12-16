"""Bridge a serial (COM) port to the RS-485 bus through a MAX485 module.

Bytes an application writes to the port's other end are sent on DI with DE
high; bytes on RO are written back to it. RO is streamed live (one packed
digital channel) and decoded here, so nothing is lost between sends. With a
virtual pair (com0com) the bridge holds one end and the application the other.
The port "mcp" needs no driver: it is a buffer the MCP tools send into and read
from (MemoryPort).

Transmit and receive take turns in one thread, so each direction can wait
about 50 ms (one stream chunk).
"""
from __future__ import annotations

import collections
import logging
import re
import sys
import threading
import time
from typing import Literal, Optional

import numpy as np
from pydantic import BaseModel, Field, field_validator, model_validator

from ..capture.session import CaptureSettings
from ..hardware.base import HardwareError
from .rs485 import (GEN_FIFO_SYMBOLS, MAX_PIN, MAX_RO_PIN, Rs485ModuleRequest,
                    plan_drive)
from .rs485_trace import ro_trace
from .uart_format import (UartFormat, format_words, frame_symbols,
                          parity_bit)

log = logging.getLogger("msa.mil.rs485_bridge")

# RO sample rate: 17 samples a bit at 115200 baud.
SAMPLE_RATE = 2_000_000
# Words per send at most; longer formats fit fewer (send_chunk).
SEND_CHUNK = 80
SEND_IDLE_BITS = 2
# How long after a send its bytes can still come back as an echo.
ECHO_WINDOW_S = 1.0
_PORT_RE = re.compile(r"^(mcp|COM[1-9][0-9]{0,2}|/dev/[\w./-]+)$",
                      re.IGNORECASE)
# Received bytes a MemoryPort keeps until they are read.
MEMORY_LIMIT = 65536


def send_chunk(fmt: UartFormat) -> int:
    """Words that go out as one frame: what the generator FIFO holds."""
    count = SEND_CHUNK
    while count and len(frame_symbols(
            [0] * count, fmt, 0, SEND_IDLE_BITS)) > GEN_FIFO_SYMBOLS:
        count -= 1
    return count


def drive_send(device, config, hold, data, stop: threading.Event) -> None:
    """Put the words of *data* on the bus, then listen again."""
    # RE stays low, so the bus is heard while sending; with RE tied to DE the
    # second output drives DE instead.
    if config.re_pin is not None:
        out1, level, de_route = config.re_pin, 0, config.de_pin
    else:
        out1, level, de_route = config.de_pin, 1, None
    words = [word & config.mask for word in data]
    symbols = frame_symbols(words, config, level, SEND_IDLE_BITS)
    device.rs485_module_drive(
        symbols=symbols, symbol_rate=config.symbol_rate,
        out0_pin=config.di_pin,
        out1_pin=out1, de_pin=de_route, repeat=False)
    stop.wait(len(symbols) / config.symbol_rate + 0.001)
    if hold is not None:
        device.rs485_module_drive(**hold)
    else:
        device.rs485_module_release()


def drop_echo(decoded: list, echoes: collections.deque) -> list:
    """*decoded* (start, word, ok) without our own words coming back.

    *echoes* holds (word, expiry) of what was sent, and is used up.
    """
    now = time.monotonic()
    while echoes and echoes[0][1] < now:
        echoes.popleft()
    out = []
    for item in decoded:
        _, word, ok = item
        if not ok:
            # Our own byte arriving damaged still uses up its place, or a
            # reply that repeats the request would be taken for the echo.
            if echoes:
                echoes.popleft()
            out.append(item)
        elif echoes and echoes[0][0] == word:
            echoes.popleft()
        else:
            out.append(item)
    return out


def mark_trace(decoded: list, kept: list, length: float) -> None:
    """Put the decoded words on the waveform; those not *kept* were our own."""
    heard = {id(item) for item in kept}
    for item in decoded:
        start, word, ok = item
        ro_trace.mark(start, word, ok, length, sent=id(item) not in heard)


class Rs485BridgeConfig(UartFormat):
    port: str
    di_pin: int = Field(default=18, ge=0, le=MAX_PIN)
    de_pin: Optional[int] = Field(default=17, ge=0, le=MAX_PIN)
    re_pin: Optional[int] = Field(default=16, ge=0, le=MAX_PIN)
    ro_pin: int = Field(default=15, ge=0, le=MAX_RO_PIN)
    # Pass the bridge's own bytes, heard back on RO, to the application.
    echo: bool = False

    @field_validator("port")
    @classmethod
    def _port(cls, value: str) -> str:
        value = value.strip()
        if not _PORT_RE.match(value) or ".." in value.split("/"):
            raise ValueError("The port must be a COM port such as COM10")
        return value

    @model_validator(mode="after")
    def _pins(self):
        pins = [p for p in (self.di_pin, self.de_pin, self.re_pin, self.ro_pin)
                if p is not None]
        if len(pins) != len(set(pins)):
            raise ValueError("DI, DE, RE and RO must use different pins")
        if self.data_bits > 8 and self.port.lower() != "mcp":
            raise ValueError("A COM port carries 8 data bits at most: for more "
                             "use the monitor, the scope or the MCP tools")
        if not send_chunk(self):
            raise ValueError("One word with these gaps does not fit the "
                             "generator: use shorter lead, trail or stop bits")
        return self


class UartStream:
    """Decodes UART bytes from RO samples that arrive in chunks."""

    def __init__(self, samples_per_bit: float, fmt: UartFormat):
        self.spb = samples_per_bit
        self.fmt = fmt
        self.frame_bits = fmt.frame_bits
        self._held = np.ones(1, dtype=np.int8)
        self._origin = -1               # sample index of _held[0]
        self.busy = False               # a character is still arriving

    def feed(self, bits: np.ndarray):
        """(words, framing or parity errors) completed by these samples."""
        decoded = self.feed_timed(bits)
        words = [value for _, value, ok in decoded if ok]
        return (words if self.fmt.data_bits > 8 else bytes(words),
                sum(not ok for _, _, ok in decoded))

    def feed_timed(self, bits: np.ndarray) -> list:
        """(start sample, word, ok) of each character these samples complete."""
        fmt = self.fmt
        bits = bits.astype(np.int8)
        data = np.concatenate([self._held, 1 - bits if fmt.invert else bits])
        last = self.frame_bits - 1
        need = int((last + 2 * fmt.stop_sample) * self.spb) + 1
        offsets = (self.spb * np.append(np.arange(last) + 0.5,
                                        last + fmt.stop_sample)).astype(np.int64)
        out, done = [], 0
        self.busy = False
        keep = len(data) - 1
        for edge in np.flatnonzero((data[:-1] == 1) & (data[1:] == 0)) + 1:
            if edge < done:
                continue
            if edge + need > len(data):
                keep = int(edge) - 1
                self.busy = True
                break
            frame = data[edge + offsets]
            if frame[:fmt.start_bits].any():
                continue                       # a glitch, not a start bit
            if fmt.invert and not frame.any():
                # A break. An inverted line gets one each time the bus is
                # released and RO returns to its resting high level.
                continue
            sampled = frame[fmt.start_bits:
                            fmt.start_bits + fmt.data_bits].tolist()
            if fmt.bit_order == "msb":
                sampled.reverse()
            value = sum(bit << n for n, bit in enumerate(sampled))
            bad = not frame[-1]
            if fmt.parity != "none":
                bad = bad or frame[-2] != parity_bit(sum(sampled), fmt.parity)
            out.append((self._origin + int(edge), value, not bad))
            done = int(edge + (last + fmt.stop_sample) * self.spb)
        self._held = data[max(0, keep):]
        self._origin += max(0, keep)
        return out


class MemoryPort:
    """The bridge's end of a port that lives in this process."""

    def __init__(self, wide: bool = False):
        # Words over 8 bits are kept in lists, which read back as lists.
        self._wide = wide
        self._cond = threading.Condition()
        self._tx = [] if wide else bytearray()   # to send on the bus
        self._rx = [] if wide else bytearray()   # heard, not read yet
        self.lost = 0                # unread bytes pushed out by newer ones

    # The bridge's side, as pyserial has it.
    @property
    def in_waiting(self) -> int:
        with self._cond:
            return len(self._tx)

    def read(self, count: int) -> bytes:
        with self._cond:
            data = self._out(self._tx[:count])
            del self._tx[:count]
            return data

    def write(self, data: bytes) -> None:
        with self._cond:
            self._rx.extend(data)
            over = len(self._rx) - MEMORY_LIMIT
            if over > 0:
                del self._rx[:over]
                self.lost += over
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def _out(self, words):
        return words if self._wide else bytes(words)

    # The caller's side.
    def send(self, data: bytes) -> None:
        with self._cond:
            # Dropping queued bytes would send broken frames, so refuse.
            if len(self._tx) + len(data) > MEMORY_LIMIT:
                raise ValueError("The bus is not taking bytes; earlier ones "
                                 "are still waiting to be sent")
            self._tx.extend(data)

    def clear(self) -> None:
        with self._cond:
            self._rx.clear()

    def take(self, timeout_s: float, quiet_s: float, limit: int) -> bytes:
        """Wait for a message: the first byte, then a gap of *quiet_s*."""
        end = time.monotonic() + timeout_s
        with self._cond:
            while not self._rx:
                left = end - time.monotonic()
                if left <= 0:
                    return self._out([])
                self._cond.wait(left)
            while len(self._rx) < limit and time.monotonic() < end:
                have = len(self._rx)
                self._cond.wait(quiet_s)
                if len(self._rx) == have:
                    break
            data = self._out(self._rx[:limit])
            del self._rx[:limit]
            return data


def _open_port(config: Rs485BridgeConfig):
    if config.port.lower() == "mcp":
        return MemoryPort(wide=config.data_bits > 8)
    import serial

    options = {"exclusive": True} if _is_posix() else {}
    return serial.Serial(config.port, baudrate=config.baud, timeout=0,
                         write_timeout=0.5, **options)


def _is_posix() -> bool:
    # pyserial accepts exclusive= on POSIX only.
    return sys.platform != "win32"


class Rs485Bridge:
    def __init__(self, opener=_open_port):
        self._opener = opener
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._config: Optional[Rs485BridgeConfig] = None
        self._port = None
        self._reset()

    def _reset(self) -> None:
        self.tx_bytes = self.rx_bytes = self.rx_errors = self.dropped = 0
        self.gaps = 0
        self.last_tx = self.last_rx = b""
        self.error: Optional[str] = None
        self.mock = False

    @property
    def data_bits(self) -> int:
        return self._config.data_bits if self._config else 8

    @property
    def config(self) -> Optional[Rs485BridgeConfig]:
        return self._config

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def status(self) -> dict:
        return {
            "running": self.running,
            "port": self._config.port if self._config else None,
            "baud": self._config.baud if self._config else None,
            "mock": self.mock,
            "tx_bytes": self.tx_bytes,
            "rx_bytes": self.rx_bytes,
            "rx_errors": self.rx_errors,
            "dropped": self.dropped,
            "gaps": self.gaps,
            "data_bits": self.data_bits,
            "last_tx_hex": format_words(self.last_tx, self.data_bits),
            "last_rx_hex": format_words(self.last_rx, self.data_bits),
            "error": self.error,
        }

    def start(self, config: Rs485BridgeConfig, manager) -> dict:
        """Open the port and take the hardware until stop()."""
        with self._lock:
            if self.running:
                raise HardwareError("The RS-485 bridge is already running")
            device = manager.require_device()
            if not manager.reserve_accelerometer("The RS-485 bridge",
                                                 stop=self.stop):
                raise HardwareError("The hardware is busy: stop the capture or "
                                    "live stream first")
            status = getattr(device, "generator_status", None)
            if callable(status) and getattr(status(), "running", False):
                manager.release_accelerometer()
                raise HardwareError("Stop the signal generator first")
            try:
                port = self._opener(config)
            except Exception as exc:
                manager.release_accelerometer()
                raise HardwareError(
                    f"Cannot open {config.port}: {exc}") from exc
            self._reset()
            ro_trace.start("bridge", config, SAMPLE_RATE)
            self._config = config
            self._port = port
            self.mock = bool(device.get_metadata().mock)
            self._stop = threading.Event()
            self._thread = threading.Thread(
                target=self._run, args=(config, device, port, manager),
                name="rs485-bridge", daemon=True)
            self._thread.start()
        return self.status()

    def memory_port(self) -> MemoryPort:
        """The running bridge's MemoryPort; raises if there is none."""
        port = self._port
        if not self.running or not isinstance(port, MemoryPort):
            raise HardwareError(
                self.error or "The RS-485 bus is not open over MCP: call "
                "rs485_open first")
        return port

    def stop(self) -> dict:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5)
        return self.status()

    def _run(self, config, device, port, manager) -> None:
        stream = None
        try:
            if self.mock:
                self._run_mock(config, port)
                return
            request = Rs485ModuleRequest(
                di_pin=config.di_pin, de_pin=config.de_pin,
                re_pin=config.re_pin, ro_pin=config.ro_pin)
            chunk_words = send_chunk(config)
            hold = plan_drive(request)
            echoes: collections.deque = collections.deque()
            self._idle(device, hold)
            stream = device.stream_capture(CaptureSettings(
                mode="digital_narrow", sample_rate=SAMPLE_RATE,
                num_samples=4096, enabled_digital=[config.ro_pin]),
                stop_evt=self._stop)
            decoder = None
            for chunk in stream:
                if self._stop.is_set():
                    break
                if decoder is None:
                    decoder = UartStream(chunk.sample_rate / config.baud,
                                         config)
                self.gaps += chunk.gaps
                level = (chunk.digital >> config.ro_pin) & 1
                ro_trace.feed(level, chunk.sample_rate)
                decoded = decoder.feed_timed(level)
                self.rx_errors += sum(not ok for _, _, ok in decoded)
                words = self._without_echo(
                    decoded, echoes,
                    config.char_bits * chunk.sample_rate / config.baud)
                if words:
                    ro_trace.say("RX", words, join=True)
                self._deliver(port, words if config.data_bits > 8
                              else bytes(words))
                waiting = port.in_waiting
                if waiting:
                    sent = port.read(min(waiting, chunk_words))
                    if sent:
                        self._send(config, device, hold, sent)
                        if not config.echo and config.re_pin is not None:
                            expires = time.monotonic() + ECHO_WINDOW_S
                            echoes.extend((byte & config.mask, expires)
                                          for byte in sent)
        except Exception as exc:
            log.exception("RS-485 bridge stopped")
            self.error = str(exc)
        finally:
            for close in (getattr(stream, "close", None),
                          None if self.mock
                          else getattr(device, "rs485_module_release", None),
                          port.close):
                try:
                    if close is not None:
                        close()
                except Exception:
                    log.exception("RS-485 bridge cleanup failed")
            manager.release_accelerometer()

    def _run_mock(self, config, port) -> None:
        """No bus: bytes written to the port come back, if echo is on."""
        while not self._stop.is_set():
            waiting = port.in_waiting
            sent = port.read(min(waiting, send_chunk(config))) if waiting else b""
            if sent:
                self.tx_bytes += len(sent)
                self.last_tx = sent
                words = [word & config.mask for word in sent]
                ro_trace.simulate(words, config, sent=True)
                ro_trace.say("TX", words)
                if config.echo:
                    ro_trace.say("RX", words)
                    self._deliver(port, sent)
            self._stop.wait(0.02)

    @staticmethod
    def _idle(device, hold) -> None:
        """Between sends: DE and RE held low, listening."""
        if hold is not None:
            device.rs485_module_drive(**hold)

    def _send(self, config, device, hold, data: bytes) -> None:
        drive_send(device, config, hold, data, self._stop)
        ro_trace.say("TX", [word & config.mask for word in data])
        self.tx_bytes += len(data)
        self.last_tx = data

    @staticmethod
    def _without_echo(decoded: list, echoes: collections.deque,
                      length: float = 0.0) -> list:
        """The good words of *decoded* that are not our own coming back."""
        kept = drop_echo(decoded, echoes)
        mark_trace(decoded, kept, length)
        return [word for _, word, ok in kept if ok]

    def _deliver(self, port, data: bytes) -> None:
        if not data:
            return
        try:
            port.write(data)
        except Exception:
            # Nothing is reading the other end: drop rather than stall the bus.
            self.dropped += len(data)
            return
        self.rx_bytes += len(data)
        self.last_rx = data[-32:]


rs485_bridge = Rs485Bridge()
