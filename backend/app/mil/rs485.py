"""MAX485 RS-485 module: drive its data pins and scope the A/B bus with the ADC.

The module has four logic pins (DI, DE, RE, RO) and the two bus terminals A
and B. One run optionally drives the module through the repeating generator,
captures A and B (through resistor dividers) on two ADC inputs, and decodes
the bytes on the bus. With the two inputs on AIN3 and AIN1 the capture is
mixed mode, so the module's RO pin is sampled on the same time base.

Generator routing (no extra HDL): the Bit_Engine has two level-controllable
outputs plus the DE route, which is high while the engine is busy.

* send:   output 0 = DI, output 1 = RE held low, DE route = DE.
          Without an RE pin (RE wired to DE), output 1 = DE held high.
* listen: outputs 0 and 1 hold DE and RE low.

The pins are released (floating) between runs, so DE needs a pull-down.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from types import SimpleNamespace
from typing import Literal, NamedTuple, Optional

import numpy as np
from pydantic import BaseModel, Field, field_validator, model_validator

from ..capture.sample_format import ADC_VREF, WaveformData
from ..capture.session import (CaptureSettings, DecoderInstance, Session,
                               default_analog_channels,
                               default_digital_channels, new_id)
from ..decoders import registry as decoder_registry
from ..decoders.base import DecodeContext
from ..hardware.adc_rates import (PACKED_PAIR_MIN_GENERATION, decimation_for,
                                  pair_rate_hz, scan_frame_rate_hz)
from ..hardware.base import HardwareError
from ..hardware.max1000_board import DIGITAL_PIN_MAP, analog_channel_info
from .uart_format import (UartFormat, format_words, frame_symbols,
                          parse_words)

log = logging.getLogger(__name__)

# Highest-numbered external pool pin, and the highest one a capture samples:
# on the FAST_SPEED images digital channel n reads pool pin n for 0..15
# (OLS_SDRAM_Top capture_data_fast_speed_r), so 15 is PIO_01 (PMOD/1).
MAX_PIN = 22
MAX_RO_PIN = 15
MAX_SEND_BYTES = 64
MAX_CAPTURE_SAMPLES = 100_000
IDLE_BITS = 20
# Fast symbols while only holding pins: the engine drives both outputs high for
# one symbol before the first one, which would briefly assert DE.
HOLD_SYMBOL_RATE = 1_000_000
# The generator FIFO: 256 bytes of four symbols each.
GEN_FIFO_SYMBOLS = 1024
HOLD_SYMBOLS = 8
OVERSAMPLE = 16
# Mixed Live could go on to the full scan rate, but there a thread reads ahead
# and holds the device most of the time, and a send must let go of the bus on time.
LIVE_MIXED_MAX_FRAMES_S = 1_250_000 / 3
MIN_SAMPLES_PER_BIT = 4.0
# The first analog samples of a capture have not settled (seen on the board:
# a 1.2 V blip that hid a flat bus), so they are dropped from every channel.
SETTLE_SAMPLES = 8
MOCK_LISTEN_FRAME = bytes.fromhex("010300000002C40B")
# Triggered capture: signal kept from before the trigger, the stream time
# skipped before arming, and the idle shown when nothing ever triggers.
PRE_TRIGGER_S = 0.002
ARM_AFTER_S = 0.02
IDLE_SHOWN_S = 0.02


class Rs485ModuleRequest(UartFormat):
    # "exchange" sends once and keeps capturing for the reply.
    action: Literal["listen", "send", "exchange"] = "listen"
    # How long the bus may stay quiet before an exchange gives up on a reply,
    # and, once one has started, calls it finished.
    reply_ms: float = Field(default=200.0, ge=1.0, le=1500.0)
    di_pin: Optional[int] = Field(default=18, ge=0, le=MAX_PIN)
    de_pin: Optional[int] = Field(default=17, ge=0, le=MAX_PIN)
    re_pin: Optional[int] = Field(default=16, ge=0, le=MAX_PIN)
    ro_pin: Optional[int] = Field(default=15, ge=0, le=MAX_RO_PIN)
    a_adc: Literal[1, 2, 3, 4] = 1
    b_adc: Literal[1, 2, 3, 4] = 2
    # Bus volts per ADC volt: (R_top + R_bottom) / R_bottom.
    divider: float = Field(default=2.0, ge=1.0, le=20.0)
    data_hex: str = ""
    threshold_v: float = Field(default=0.2, ge=0.0, le=5.0)
    polarity: Literal["auto", "A>B is 1", "B>A is 1"] = "auto"
    window_ms: float = Field(default=100.0, ge=5.0, le=1000.0)
    # Instead of a fixed window: stream live, start when |A - B| at the bus
    # exceeds trigger_v and stop once it has stayed under it for quiet_ms.
    trigger: bool = False
    trigger_v: float = Field(default=0.5, ge=0.05, le=20.0)
    quiet_ms: float = Field(default=5.0, ge=0.1, le=1000.0)
    max_ms: float = Field(default=500.0, ge=10.0, le=2000.0)
    wait_s: float = Field(default=10.0, ge=1.0, le=60.0)
    modbus: bool = False
    # Off while the app repeats runs, so they do not fill the session list.
    save: bool = True

    @model_validator(mode="after")
    def _routes(self):
        pins = [p for p in (self.di_pin, self.de_pin, self.re_pin, self.ro_pin)
                if p is not None]
        if len(pins) != len(set(pins)):
            raise ValueError("DI, DE, RE and RO must use different pins")
        if self.a_adc == self.b_adc:
            raise ValueError("A and B must use different analog inputs")
        # Listening sends nothing, so what is left in the send box is not
        # checked: it may not fit this format.
        if not self.sends and self.action == "listen":
            self.data_hex = ""
        words = parse_words(self.data_hex, self.data_bits)
        if len(words) > MAX_SEND_BYTES:
            raise ValueError(f"At most {MAX_SEND_BYTES} words can be sent")
        self.data_hex = format_words(words, self.data_bits).replace(
            " ", " " if self.data_bits > 8 else "")
        if self.action == "exchange":
            self.trigger = True          # a reply has no known length
        if self.sends:
            if self.di_pin is None:
                raise ValueError("Sending needs a DI pin")
            if not words:
                raise ValueError("Enter at least one byte to send")
            if len(frame_symbols(words, self, 0, IDLE_BITS)) > GEN_FIFO_SYMBOLS:
                raise ValueError("Too many words for the generator with this "
                                 "format: send fewer, or use 1 or 2 stop bits")
            takes_ms = (len(plan_drive(self)["symbols"])
                        / self.symbol_rate * 1000)
            if self.trigger and takes_ms + PRE_TRIGGER_S * 1000 > self.max_ms:
                raise ValueError(
                    f"The message takes {takes_ms:.0f} ms to send, longer than "
                    f"the longest capture ({self.max_ms:g} ms): raise that "
                    "(2000 at most), send fewer words or use a faster baud rate")
        return self

    @property
    def sends(self) -> bool:
        return self.action != "listen"

    @property
    def words(self) -> list:
        return parse_words(self.data_hex, self.data_bits)

    @property
    def listen_words(self) -> list:
        """What the mock bus carries when nothing is being sent."""
        if self.data_bits > 8:        # a ninth-bit address, then data
            return [0x101, *MOCK_LISTEN_FRAME[1:]]
        return [byte & self.mask for byte in MOCK_LISTEN_FRAME]


def plan_drive(request: Rs485ModuleRequest) -> Optional[dict]:
    """Generator routing for one run, or None when nothing needs driving."""
    if request.sends:
        words = request.words
        if request.re_pin is not None:
            out1, level, de_route = request.re_pin, 0, request.de_pin
        else:
            out1, level, de_route = request.de_pin, 1, None
        framed = request
        if request.action == "exchange" and request.trail_bits is None:
            # The driver is on while the pattern plays: let go as the message
            # ends, so a prompt reply does not collide with it.
            framed = request.model_copy(update={"trail_bits": 1})
        return {"symbols": frame_symbols(words, framed, level, IDLE_BITS),
                "symbol_rate": request.symbol_rate, "out0_pin": request.di_pin,
                "out1_pin": out1, "de_pin": de_route}
    controls = [p for p in (request.de_pin, request.re_pin) if p is not None]
    if not controls:
        return None
    out1 = controls[1] if len(controls) > 1 else None
    # Output 1 idles high on the parked pin when there is only one control.
    symbol = 0 if out1 is not None else 0b10
    return {"symbols": [symbol] * HOLD_SYMBOLS, "symbol_rate": HOLD_SYMBOL_RATE,
            "out0_pin": controls[0], "out1_pin": out1, "de_pin": None}


def _plan_capture(device, request: Rs485ModuleRequest, drive: Optional[dict]):
    """Capture settings and the sample rate they will give."""
    # The mock device has no image; it simulates the current one's ADC rate.
    caps = (SimpleNamespace(image_generation=PACKED_PAIR_MIN_GENERATION)
            if device.get_metadata().mock else device.get_capabilities())
    wanted = float(request.baud * OVERSAMPLE)
    if {request.a_adc, request.b_adc} == {1, 2}:
        full = scan_frame_rate_hz(caps)
        rate = full / decimation_for(caps, full, wanted)
        mode, asked = "mixed", min(wanted, full)
    else:
        rate = asked = pair_rate_hz(caps)
        mode = "analog_pair"
    if rate / request.baud < MIN_SAMPLES_PER_BIT:
        raise HardwareError(
            f"The ADC samples at {rate:,.0f} S/s on this image, too slow to "
            f"decode {request.baud} baud; use "
            f"{int(rate / MIN_SAMPLES_PER_BIT):,} baud or less")
    if request.action == "send":
        # Two full repeats, so one complete message is always in the window.
        window_s = 2.2 * len(drive["symbols"]) / drive["symbol_rate"]
    else:
        window_s = request.window_ms / 1000
    samples = max(256, min(MAX_CAPTURE_SAMPLES, int(round(window_s * rate))))
    settings = CaptureSettings(
        mode=mode, sample_rate=asked, num_samples=samples,
        analog_pair=[request.a_adc, request.b_adc],
        analog_pair_digital=mode == "analog_pair" and request.ro_pin is not None)
    return settings, rate


def _simulate(request: Rs485ModuleRequest, rate: float, samples: int,
              words: Optional[list] = None):
    """A bus waveform for the mock device: our own frame, or a canned query."""
    if words is None:
        words = request.words if request.sends else request.listen_words
    pattern = np.array([s & 1 for s in frame_symbols(
        words, request, 1, IDLE_BITS)], dtype=np.uint8)
    index = (np.arange(samples) * (request.symbol_rate / rate)).astype(np.int64)
    bits = pattern[index % len(pattern)]
    noise = np.random.default_rng(485)
    a = np.where(bits, 3.5, 1.5) + noise.normal(0, 0.03, samples)
    b = np.where(bits, 1.5, 3.5) + noise.normal(0, 0.03, samples)
    digital = None
    if request.ro_pin is not None:
        # RO is high-impedance while sending with RE tied to DE.
        deaf = request.sends and request.re_pin is None
        ro = np.ones(samples, dtype=np.uint16) if deaf else bits.astype(np.uint16)
        digital = ro << request.ro_pin
    return a.astype(np.float32), b.astype(np.float32), digital


def _release(device) -> None:
    """Float the pins. A failure here (an unplugged board) must not replace
    the error that is already on its way."""
    try:
        device.rs485_module_release()
    except Exception:
        log.exception("RS-485 pin release failed")


def _check_cancel(cancel) -> None:
    if cancel.is_set():
        raise HardwareError("The RS-485 run was stopped")


def _capture(device, request: Rs485ModuleRequest, cancel):
    _check_cancel(cancel)
    mock = bool(device.get_metadata().mock)
    drive = plan_drive(request)
    settings, rate = _plan_capture(device, request, drive)
    if mock:
        a, b, digital = _simulate(request, rate, settings.num_samples)
        return mock, settings, rate, a, b, digital, []
    if not callable(getattr(device, "rs485_module_drive", None)):
        raise HardwareError("The connected device does not support this app")
    try:
        if drive is not None:
            device.rs485_module_drive(**drive)
        result = device.capture(settings, stop_evt=cancel)
        _check_cancel(cancel)
    except HardwareError:
        raise
    except Exception as exc:
        raise HardwareError(f"RS-485 capture failed: {exc}") from exc
    finally:
        if drive is not None:
            _release(device)
    key_a, key_b = f"a{request.a_adc}", f"a{request.b_adc}"
    if key_a not in result.analog or key_b not in result.analog:
        raise HardwareError("The capture did not return both analog inputs")
    scale = np.float32(request.divider)
    n = min(len(result.analog[key_a]), len(result.analog[key_b]))
    a = result.analog[key_a][:n] * scale
    b = result.analog[key_b][:n] * scale
    digital = None
    if request.ro_pin is not None and result.digital is not None:
        digital = result.digital[:n]
        n = len(digital)
        a, b = a[:n], b[:n]
    return mock, settings, result.sample_rate, a, b, digital, list(result.warnings)


class TriggerWindow:
    """Cuts one signal out of a live stream of A, B (bus volts) and RO chunks.

    It starts PRE_TRIGGER_S before |A - B| first exceeds the level (two samples
    in a row, so one noisy sample cannot start it) and ends once |A - B| has
    stayed at or under the level for the quiet time, or at the longest capture.
    """

    def __init__(self, rate: float, level: float, quiet_s: float,
                 max_s: float):
        self.level = level
        self.quiet = max(1, int(round(quiet_s * rate)))
        self.longest = int(round(max_s * rate))
        self.pre = int(round(PRE_TRIGGER_S * rate))
        self.keep = max(self.pre, int(round(IDLE_SHOWN_S * rate)))
        self.skip = int(round(ARM_AFTER_S * rate))
        self.seen = 0               # samples fed
        self.triggered = False
        self.done = False
        self.limited = False        # stopped at the longest capture
        self.at_once = False        # already over the level when armed
        self._parts: list = []      # [a, b, digital] chunks held
        self._length = 0
        self._last_over = 0

    def feed(self, a, b, digital) -> bool:
        over = np.abs(a - b) > self.level
        first = self.seen
        self.seen += len(a)
        if not self.triggered:
            start = max(0, self.skip - first)
            hits = np.flatnonzero(over[start:-1] & over[start + 1:]) + start
            if not hits.size:
                self._hold(a, b, digital)
                while (len(self._parts) > 1
                       and self._length - len(self._parts[0][0]) >= self.keep):
                    self._length -= len(self._parts.pop(0)[0])
                return False
            self.triggered = True
            self.at_once = first + int(hits[0]) <= self.skip + 1
            self._hold(a, b, digital)
            trigger = self._length - len(a) + int(hits[0])
            cut = max(0, trigger - self.pre)
            a, b, digital = self.arrays()
            self._parts, self._length = [], 0
            self._hold(a[cut:], b[cut:],
                       None if digital is None else digital[cut:])
            self._last_over = trigger - cut
            new = np.flatnonzero(np.abs(a[cut:] - b[cut:]) > self.level)
        else:
            self._hold(a, b, digital)
            new = np.flatnonzero(over) + self._length - len(a)
        marks = np.concatenate([[self._last_over],
                                new[new > self._last_over]]).astype(np.int64)
        gaps = np.flatnonzero(np.diff(marks) > self.quiet)
        self._last_over = int(marks[gaps[0]] if gaps.size else marks[-1])
        end = self._last_over + self.quiet
        if gaps.size or self._length >= end:
            self.done = True
        if self._length >= self.longest and end >= self.longest:
            self.done, self.limited = True, True
        if self.done:
            self._length = min(self._length, end, self.longest)
        return self.done

    def _hold(self, a, b, digital) -> None:
        self._parts.append([a, b, digital])
        self._length += len(a)

    def arrays(self):
        a, b, digital = (
            None if column[0] is None else np.concatenate(column)
            for column in zip(*self._parts))
        cut = slice(0, self._length)
        return a[cut], b[cut], None if digital is None else digital[cut]


def _live_plan(device, request: Rs485ModuleRequest):
    """Live settings and rate. Mixed mode (with RO) when it can, else the pair."""
    caps = (SimpleNamespace(image_generation=PACKED_PAIR_MIN_GENERATION)
            if device.get_metadata().mock else device.get_capabilities())
    rate = None
    mode = "analog_pair_continuous"
    if {request.a_adc, request.b_adc} == {1, 2}:
        full = scan_frame_rate_hz(caps)
        keep = max(decimation_for(caps, full, float(request.baud * OVERSAMPLE)),
                   math.ceil(full / LIVE_MIXED_MAX_FRAMES_S))
        if full / keep / request.baud >= MIN_SAMPLES_PER_BIT:
            mode, rate = "mixed_continuous", full / keep
    if rate is None:
        rate = pair_rate_hz(caps)
    if rate / request.baud < MIN_SAMPLES_PER_BIT:
        raise HardwareError(
            f"Live capture samples at {rate:,.0f} S/s, too slow to decode "
            f"{request.baud} baud; use "
            f"{int(rate / MIN_SAMPLES_PER_BIT):,} baud or less")
    settings = CaptureSettings(
        mode=mode, sample_rate=rate, num_samples=4096,
        analog_pair=[request.a_adc, request.b_adc])
    return settings, rate


def _live_chunks(device, request, settings, rate, drive, warnings, cancel):
    """(a, b, digital) bus-volt chunks from the live stream.

    A send is put on the bus once, after the capture has armed.
    """
    # Hold DE and RE low while waiting: a floating DE can drive the bus.
    hold = plan_drive(request.model_copy(update={"action": "listen"}))
    key_a, key_b = f"a{request.a_adc}", f"a{request.b_adc}"
    scale = np.float32(request.divider)
    sent = not request.sends
    seen = 0
    stop = threading.Event()
    stream = None
    driven = False
    try:
        if hold is not None:
            device.rs485_module_drive(**hold)
            driven = True
        stream = device.stream_capture(settings, stop_evt=stop)
        for chunk in stream:
            a, b = chunk.analog[key_a], chunk.analog[key_b]
            n = min(len(a), len(b))
            digital = None
            if request.ro_pin is not None and chunk.digital is not None:
                n = min(n, len(chunk.digital))
                digital = chunk.digital[:n]
            if chunk.gaps:
                warnings.append("The live stream lost samples during the capture")
            seen += n
            yield a[:n] * scale, b[:n] * scale, digital
            if not sent and seen > 2 * ARM_AFTER_S * rate:
                sent = True
                # Played once: a looping frame starts again before it can be
                # stopped. The idle tail keeps DE high until the hold takes
                # over. An exchange has no tail: the driver must let go as
                # the message ends, so the reply can be heard (DE's pull-down
                # holds it low until the hold does).
                frame = drive["symbols"]
                padded = (frame if request.action == "exchange" else
                          frame + frame[-1:] * (GEN_FIFO_SYMBOLS - len(frame)))
                device.rs485_module_drive(
                    **{**drive, "symbols": padded, "repeat": False})
                driven = True
                cancel.wait(len(frame) / drive["symbol_rate"])
                if hold is not None:
                    device.rs485_module_drive(**hold)
                else:
                    device.rs485_module_release()
                    driven = False
    except HardwareError:
        raise
    except Exception as exc:
        raise HardwareError(f"RS-485 live capture failed: {exc}") from exc
    finally:
        stop.set()
        if stream is not None:
            getattr(stream, "close", lambda: None)()
        if driven:
            _release(device)


def _mock_chunks(request, rate, mock_reply: Optional[bytes] = None):
    """Quiet bus, one frame, quiet bus. An exchange is answered with
    *mock_reply* (empty for silence), else with the canned frame."""
    words = request.words if request.sends else request.listen_words
    frame = len(frame_symbols(words, request, 1, IDLE_BITS))
    a, b, digital = _simulate(request, rate,
                              int(frame * rate / request.symbol_rate))
    answer = (request.listen_words if mock_reply is None
              else list(mock_reply))
    if request.action == "exchange" and answer:
        # A device that answers 5 ms later.
        reply = request.model_copy(update={"action": "listen"})
        length = len(frame_symbols(answer, reply, 1, IDLE_BITS))
        ra, rb, rd = _simulate(reply, rate,
                               int(length * rate / reply.symbol_rate), answer)
        gap = np.full(int(0.005 * rate), 2.5, dtype=np.float32)
        a = np.concatenate([a, gap, ra])
        b = np.concatenate([b, gap, rb])
        if digital is not None:
            idle = np.full(len(gap), 1 << request.ro_pin, dtype=np.uint16)
            digital = np.concatenate([digital, idle, rd])
    quiet = np.full(int((0.05 + request.quiet_ms / 1000) * rate), 2.5,
                    dtype=np.float32)
    a = np.concatenate([quiet, a, quiet])
    b = np.concatenate([quiet, b, quiet])
    if digital is not None:
        idle = np.full(len(quiet), 1 << request.ro_pin, dtype=np.uint16)
        digital = np.concatenate([idle, digital, idle])
    for i in range(0, len(a), 4096):
        yield (a[i:i + 4096], b[i:i + 4096],
               None if digital is None else digital[i:i + 4096])


def _capture_triggered(device, request: Rs485ModuleRequest, cancel,
                       mock_reply: Optional[bytes] = None):
    mock = bool(device.get_metadata().mock)
    settings, rate = _live_plan(device, request)
    warnings: list = []
    if mock:
        chunks = _mock_chunks(request, rate, mock_reply)
        if settings.mode != "mixed_continuous":
            # As on the board: the pair stream carries no digital pins.
            chunks = ((a, b, None) for a, b, _ in chunks)
    else:
        if not all(callable(getattr(device, name, None))
                   for name in ("rs485_module_drive", "stream_capture")):
            raise HardwareError("The connected device does not support this app")
        drive = plan_drive(request) if request.sends else None
        chunks = _live_chunks(device, request, settings, rate, drive, warnings,
                              cancel)
    quiet_ms = (max(request.quiet_ms, request.reply_ms)
                if request.action == "exchange" else request.quiet_ms)
    # An exchange's final wait does not count against the capture limit.
    limit_ms = request.max_ms + (request.reply_ms
                                 if request.action == "exchange" else 0)
    window = TriggerWindow(rate, request.trigger_v, quiet_ms / 1000,
                           limit_ms / 1000)
    started = time.monotonic()
    try:
        for a, b, digital in chunks:
            _check_cancel(cancel)
            if window.feed(a, b, digital):
                break
            waited = max(window.seen / rate, time.monotonic() - started)
            if not window.triggered and waited >= request.wait_s:
                break
    finally:
        chunks.close()
    if not window.seen:
        raise HardwareError("The live stream returned no samples")
    a, b, digital = window.arrays()
    if not window.triggered:
        warnings.append(
            f"A and B never differed by more than {request.trigger_v:g} V in "
            f"{request.wait_s:g} s; this is the idle bus")
    elif window.at_once:
        warnings.append("The bus was already over the trigger level when the "
                        "capture started, so its beginning may be missing")
    if window.limited:
        warnings.append(f"Stopped at the {request.max_ms:g} ms limit with the "
                        "bus still active")
    settings = settings.model_copy(update={"num_samples": len(a)})
    return (mock, settings, rate, a, b, digital,
            list(dict.fromkeys(warnings)), window.triggered)


def _decode(decoder_id: str, wf: WaveformData, channels: dict, settings: dict,
            upstream=None):
    decoder = decoder_registry.get(decoder_id)
    merged = {**decoder.defaults(), **settings}
    ctx = DecodeContext(wf, channels, upstream_events=upstream)
    return decoder.decode(ctx, merged), merged


def _good_words(events: list) -> list:
    return [e["fields"]["byte"] for e in events if e["severity"] != "error"]


def _find(heard: list, sent: list) -> Optional[int]:
    """Where *sent* first appears in *heard*."""
    return next((i for i in range(len(heard) - len(sent) + 1)
                 if heard[i:i + len(sent)] == sent), None)


def _reply(events: list, sent: list) -> dict:
    """What was heard after our own message, and how long after it."""
    good = [e for e in events if e["severity"] != "error"]
    at = _find(_good_words(events), sent)
    if at is None:
        # Our message did not read back, so nothing can be called a reply.
        return {"reply": [], "reply_after_ms": None}
    own = good[at + len(sent) - 1]
    after = [e for e in events if e["start_time"] >= own["end_time"]]
    # Time the first good byte: turning the bus round can leave a glitch.
    first = next((e for e in after if e["severity"] != "error"), None)
    return {
        "reply": [{"byte": e["fields"]["byte"], "start_s": e["start_time"],
                   "end_s": e["end_time"], "error": e["severity"] == "error"}
                  for e in after],
        "reply_after_ms": (round((first["start_time"] - own["end_time"])
                                 * 1000, 3) if first else None),
    }


def _save_session(metadata, request, settings, rate, wf, decodes,
                  store) -> str:
    session = Session(
        name=f"RS-485 {request.action} at {request.baud} baud",
        device=metadata, settings=settings, sample_rate=rate,
        num_samples=wf.num_samples, tags=["rs485", "hardware-lab"])
    adc = [int(key[1:]) for key in wf.analog]
    analog = default_analog_channels(len(adc), adc_channels=adc)
    for channel, number in zip(analog, adc):
        line = "A" if number == request.a_adc else "B"
        board = analog_channel_info(number)["board_label"]
        channel.name = f"RS-485 {line} ({board})"
        channel.volts_per_div = 1.0
    digital = default_digital_channels(16) if wf.digital is not None else []
    if digital:
        ro = digital[request.ro_pin]
        pin = DIGITAL_PIN_MAP[request.ro_pin]
        ro.name = "RS-485 RO"
        ro.board_label, ro.fpga_pin, ro.header, ro.pin_index = (
            pin["board_label"], pin["fpga_pin"], pin["header"],
            pin["pin_index"])
    session.channels = digital + analog
    store.save(session)
    store.save_waveform(session.id, wf)
    for decoder_id, name, channels, decoder_settings, result in decodes:
        inst = DecoderInstance(id=new_id("dec"), decoder_id=decoder_id,
                               name=name, channels=channels,
                               settings=decoder_settings, status="done",
                               event_count=len(result.events))
        for event in result.events:
            event["decoder_id"] = inst.id
        session.decoders.append(inst)
        store.save_decoder_events(session.id, inst.id, result.events)
    store.save(session)
    return session.id


class Capture(NamedTuple):
    """The samples of one run, kept to be decoded again or saved later."""
    id: str
    request: Rs485ModuleRequest
    metadata: object
    mock: bool
    settings: CaptureSettings
    rate: float
    a: np.ndarray
    b: np.ndarray
    digital: Optional[np.ndarray]
    warnings: tuple
    triggered: Optional[bool]


# What a later decode may change; pins, inputs and the message are the run's own.
DECODE_FIELDS = (*UartFormat.model_fields, "threshold_v", "polarity", "modbus")
# Only the latest run is kept.
_held: Optional[Capture] = None


def run_rs485(device, request: Rs485ModuleRequest, store,
              cancel: Optional[threading.Event] = None,
              mock_reply: Optional[bytes] = None) -> dict:
    cancel = cancel or threading.Event()
    triggered = None
    if request.trigger:
        (mock, settings, rate, a, b, digital, warnings,
         triggered) = _capture_triggered(device, request, cancel, mock_reply)
    else:
        mock, settings, rate, a, b, digital, warnings = _capture(
            device, request, cancel)
        # A send window holds 2.2 repeats; 1.2 still contain one whole message.
        enough = 0.55 if request.action == "send" else 0.9
        if len(a) < enough * settings.num_samples:
            # RO puts the digital pins in the capture, which keeps it short;
            # one warning, so the adapter's goes
            reason = ("with RO wired these inputs capture about 21 ms at most. "
                      if settings.analog_pair_digital else "")
            warnings = [w for w in warnings if not w.startswith("Short capture:")]
            warnings.append(
                f"Only {len(a) / rate * 1000:.0f} ms of the "
                f"{settings.num_samples / rate * 1000:.0f} ms window was "
                f"captured: {reason}Wait for a signal instead, or use a faster "
                "baud rate")
        a, b = a[SETTLE_SAMPLES:], b[SETTLE_SAMPLES:]
        if digital is not None:
            digital = digital[SETTLE_SAMPLES:]
    global _held
    _held = Capture(new_id("cap"), request, device.get_metadata(), mock,
                    settings, rate, a, b, digital, tuple(warnings), triggered)
    return _analyse(_held, request, store)


def decode_rs485(capture_id: str, wanted: Rs485ModuleRequest, store) -> dict:
    """The held capture decoded with *wanted*'s format; wanted.save keeps it."""
    held = _held
    if held is None or held.id != capture_id:
        raise HardwareError("That capture is no longer held: capture again")
    if held.rate / wanted.baud < MIN_SAMPLES_PER_BIT:
        raise HardwareError(
            f"This capture was sampled at {held.rate:,.0f} S/s, too slow to "
            f"decode {wanted.baud} baud: capture again")
    merged = {**held.request.model_dump(),
              **{name: getattr(wanted, name) for name in DECODE_FIELDS},
              "save": wanted.save}
    extra = []
    try:
        request = Rs485ModuleRequest(**merged)
    except ValueError:
        request = Rs485ModuleRequest(
            **{**merged, "action": "listen", "data_hex": ""})
        extra = ["The bytes sent do not fit this serial format, so they are "
                 "not checked"]
    return _analyse(held._replace(warnings=held.warnings + tuple(extra)),
                    request, store)


def _analyse(capture: Capture, request: Rs485ModuleRequest, store) -> dict:
    (capture_id, _, metadata, mock, settings, rate, a, b, digital, warnings,
     triggered) = capture
    warnings = list(warnings)
    key_a, key_b = f"a{request.a_adc}", f"a{request.b_adc}"
    wf = WaveformData(sample_rate=rate, digital=digital,
                      analog={key_a: a, key_b: b})
    serial = request.uart_settings()

    bus_channels = {"a": key_a, "b": key_b}
    bus, bus_settings = _decode(
        "rs485", wf, bus_channels,
        {**serial, "threshold_v": request.threshold_v,
         "polarity": request.polarity})
    decodes = [("rs485", "RS-485 bus", bus_channels, bus_settings, bus)]
    # Nothing triggered: what is shown is the idle bus, whose noise would
    # otherwise "decode".
    if triggered is False:
        bus.events.clear()
    polarity = (bus.events[0]["fields"]["polarity"] if bus.events
                else request.polarity)

    ro_events = None
    if digital is not None:
        ro_channels = {"rx": f"d{request.ro_pin}"}
        ro, ro_settings = _decode("uart", wf, ro_channels, serial)
        if triggered is False:
            ro.events.clear()
        ro_events = ro.events
        decodes.append(("uart", "RS-485 RO", ro_channels, ro_settings, ro))

    frames = None
    if request.modbus and request.data_bits != 8:
        warnings.append("Modbus RTU needs 8 data bits, so no frames are decoded")
    elif request.modbus:
        upstream = [{**e, "type": "uart_byte"} for e in bus.events]
        modbus, _ = _decode("modbus_rtu", wf, {}, {}, upstream=upstream)
        frames = modbus.events

    # A divided bus pin at the ADC reference is clipping.
    ceiling = (ADC_VREF - 0.02) * request.divider
    if max(float(a.max()), float(b.max())) >= ceiling:
        warnings.append("A or B reaches the ADC's 3.3 V limit: use a larger divider")
    if (triggered is not False
            and float(np.abs(a - b).max()) <= request.threshold_v):
        if ro_events:
            warnings.append("RO carries data but A and B do not differ: check "
                            "the wires from A and B to the analog inputs")
        else:
            warnings.append("A and B never differ by more than the threshold: "
                            "the bus is idle or not wired")

    # A differential pair moves in opposite directions. Inputs that move
    # together still "decode", from the skew between their edges.
    together = (float(a.std()) > request.threshold_v
                and float(b.std()) > request.threshold_v
                and float(np.corrcoef(a, b)[0, 1]) > 0.5)
    if together:
        warnings.append(
            "A and B move in the same direction, so the bytes below cannot be "
            "trusted: one input is not wired to the other bus line (an "
            "unconnected input mirrors its neighbour)")

    passed = None
    if request.sends:
        passed = (not together
                  and _find(_good_words(bus.events), request.words) is not None)
        if triggered and not passed:
            warnings.append(
                "Switching a send on during a live capture can garble it, since "
                "the pins float for a moment: add a pull-down on DE, or capture "
                "a fixed window")

    session_id = (_save_session(metadata, request, settings, rate, wf, decodes,
                                store) if request.save else None)

    def rows(events):
        return [{"start_s": e["start_time"], "end_s": e["end_time"],
                 "byte": e["fields"]["byte"],
                 "error": e["severity"] == "error"} for e in events]

    return {
        "mock": mock,
        "capture_id": capture_id,
        "session_id": session_id,
        "action": request.action,
        "sample_rate": rate,
        "baud": request.baud,
        "data_bits": request.data_bits,
        "polarity": polarity,
        "a_v": np.round(a.astype(np.float64), 3).tolist(),
        "b_v": np.round(b.astype(np.float64), 3).tolist(),
        "ro": (None if digital is None
               else ((digital >> request.ro_pin) & 1).astype(int).tolist()),
        "bytes": rows(bus.events),
        "ro_bytes": None if ro_events is None else rows(ro_events),
        "frames": (None if frames is None else
                   [{"start_s": e["start_time"], "label": e["label"],
                     "error": e["severity"] != "normal"} for e in frames]),
        "sent_hex": request.data_hex if request.sends else None,
        **(_reply(bus.events, request.words) if request.action == "exchange"
           else {"reply": None, "reply_after_ms": None}),
        "passed": passed,
        "triggered": triggered,
        "warnings": warnings,
    }
