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

from types import SimpleNamespace
from typing import Literal, Optional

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
HOLD_SYMBOLS = 8
OVERSAMPLE = 16
MIN_SAMPLES_PER_BIT = 4.0
# The first analog samples of a capture have not settled (seen on the board:
# a 1.2 V blip that hid a flat bus), so they are dropped from every channel.
SETTLE_SAMPLES = 8
MOCK_LISTEN_FRAME = bytes.fromhex("010300000002C40B")


class Rs485ModuleRequest(BaseModel):
    action: Literal["listen", "send"] = "listen"
    di_pin: Optional[int] = Field(default=18, ge=0, le=MAX_PIN)
    de_pin: Optional[int] = Field(default=17, ge=0, le=MAX_PIN)
    re_pin: Optional[int] = Field(default=16, ge=0, le=MAX_PIN)
    ro_pin: Optional[int] = Field(default=15, ge=0, le=MAX_RO_PIN)
    a_adc: Literal[1, 2, 3, 4] = 1
    b_adc: Literal[1, 2, 3, 4] = 2
    # Bus volts per ADC volt: (R_top + R_bottom) / R_bottom.
    divider: float = Field(default=2.0, ge=1.0, le=20.0)
    data_hex: str = ""
    baud: int = Field(default=9600, ge=2400, le=115200)
    parity: Literal["none", "even", "odd"] = "none"
    stop_bits: Literal[1, 2] = 1
    threshold_v: float = Field(default=0.2, ge=0.0, le=5.0)
    polarity: Literal["auto", "A>B is 1", "B>A is 1"] = "auto"
    window_ms: float = Field(default=100.0, ge=5.0, le=1000.0)
    modbus: bool = False
    # Off while the app repeats runs, so they do not fill the session list.
    save: bool = True

    @field_validator("data_hex")
    @classmethod
    def _hex(cls, value: str) -> str:
        compact = "".join(value.split())
        try:
            data = bytes.fromhex(compact)
        except ValueError:
            raise ValueError("Data must be whole hex bytes, such as 01 03 00 0A")
        if len(data) > MAX_SEND_BYTES:
            raise ValueError(f"At most {MAX_SEND_BYTES} bytes can be sent")
        return compact

    @model_validator(mode="after")
    def _routes(self):
        pins = [p for p in (self.di_pin, self.de_pin, self.re_pin, self.ro_pin)
                if p is not None]
        if len(pins) != len(set(pins)):
            raise ValueError("DI, DE, RE and RO must use different pins")
        if self.a_adc == self.b_adc:
            raise ValueError("A and B must use different analog inputs")
        if self.ro_pin is not None and {self.a_adc, self.b_adc} != {1, 2}:
            raise ValueError(
                "RO is captured with A and B only on AIN3 and AIN1; use those "
                "two inputs or set RO to not connected")
        if self.action == "send":
            if self.di_pin is None:
                raise ValueError("Sending needs a DI pin")
            if not self.data_hex:
                raise ValueError("Enter at least one byte to send")
        return self


def frame_symbols(data: bytes, parity: str, stop_bits: int,
                  second: int) -> list:
    """Repeating UART symbols for output 0, with output 1 held at *second*.

    The length is a multiple of four so the FIFO packer adds no padding that
    would move output 1.
    """
    high = (second << 1) | 1
    low = second << 1
    symbols = [high] * IDLE_BITS
    for byte in data:
        bits = [(byte >> n) & 1 for n in range(8)]
        if parity != "none":
            even = sum(bits) & 1
            bits.append(even if parity == "even" else even ^ 1)
        symbols.append(low)
        symbols.extend(high if bit else low for bit in bits)
        symbols.extend([high] * stop_bits)
    symbols.extend([high] * IDLE_BITS)
    symbols.extend([high] * (-len(symbols) % 4))
    return symbols


def plan_drive(request: Rs485ModuleRequest) -> Optional[dict]:
    """Generator routing for one run, or None when nothing needs driving."""
    if request.action == "send":
        data = bytes.fromhex(request.data_hex)
        if request.re_pin is not None:
            out1, level, de_route = request.re_pin, 0, request.de_pin
        else:
            out1, level, de_route = request.de_pin, 1, None
        return {"symbols": frame_symbols(data, request.parity,
                                         request.stop_bits, level),
                "symbol_rate": request.baud, "out0_pin": request.di_pin,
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
        window_s = 2.2 * len(drive["symbols"]) / request.baud
    else:
        window_s = request.window_ms / 1000
    samples = max(256, min(MAX_CAPTURE_SAMPLES, int(round(window_s * rate))))
    settings = CaptureSettings(
        mode=mode, sample_rate=asked, num_samples=samples,
        analog_pair=[request.a_adc, request.b_adc])
    return settings, rate


def _simulate(request: Rs485ModuleRequest, rate: float, samples: int):
    """A bus waveform for the mock device: our own frame, or a canned query."""
    data = (bytes.fromhex(request.data_hex) if request.action == "send"
            else MOCK_LISTEN_FRAME)
    pattern = np.array([s & 1 for s in frame_symbols(
        data, request.parity, request.stop_bits, 1)], dtype=np.uint8)
    index = (np.arange(samples) * (request.baud / rate)).astype(np.int64)
    bits = pattern[index % len(pattern)]
    noise = np.random.default_rng(485)
    a = np.where(bits, 3.5, 1.5) + noise.normal(0, 0.03, samples)
    b = np.where(bits, 1.5, 3.5) + noise.normal(0, 0.03, samples)
    digital = None
    if request.ro_pin is not None:
        # RO is high-impedance while sending with RE tied to DE.
        deaf = request.action == "send" and request.re_pin is None
        ro = np.ones(samples, dtype=np.uint16) if deaf else bits.astype(np.uint16)
        digital = ro << request.ro_pin
    return a.astype(np.float32), b.astype(np.float32), digital


def _capture(device, request: Rs485ModuleRequest):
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
        result = device.capture(settings)
    except HardwareError:
        raise
    except Exception as exc:
        raise HardwareError(f"RS-485 capture failed: {exc}") from exc
    finally:
        if drive is not None:
            device.rs485_module_release()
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


def _decode(decoder_id: str, wf: WaveformData, channels: dict, settings: dict,
            upstream=None):
    decoder = decoder_registry.get(decoder_id)
    merged = {**decoder.defaults(), **settings}
    ctx = DecodeContext(wf, channels, upstream_events=upstream)
    return decoder.decode(ctx, merged), merged


def _bytes(events: list) -> bytes:
    return bytes(e["fields"]["byte"] & 0xFF for e in events
                 if e["severity"] != "error")


def _save_session(device, request, settings, rate, wf, decodes, store) -> str:
    session = Session(
        name=f"RS-485 {request.action} at {request.baud} baud",
        device=device.get_metadata(), settings=settings, sample_rate=rate,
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


def run_rs485(device, request: Rs485ModuleRequest, store) -> dict:
    mock, settings, rate, a, b, digital, warnings = _capture(device, request)
    if len(a) < 0.9 * settings.num_samples:
        warnings.append(
            f"Only {len(a) / rate * 1000:.0f} ms of the "
            f"{settings.num_samples / rate * 1000:.0f} ms window was captured: "
            "these inputs capture about 21 ms at most. Use AIN3 and AIN1, or "
            "a faster baud rate")
    a, b = a[SETTLE_SAMPLES:], b[SETTLE_SAMPLES:]
    if digital is not None:
        digital = digital[SETTLE_SAMPLES:]
    key_a, key_b = f"a{request.a_adc}", f"a{request.b_adc}"
    wf = WaveformData(sample_rate=rate, digital=digital,
                      analog={key_a: a, key_b: b})
    serial = {"baud": request.baud, "parity": request.parity,
              "stop_bits": float(request.stop_bits)}

    bus_channels = {"a": key_a, "b": key_b}
    bus, bus_settings = _decode(
        "rs485", wf, bus_channels,
        {**serial, "threshold_v": request.threshold_v,
         "polarity": request.polarity})
    decodes = [("rs485", "RS-485 bus", bus_channels, bus_settings, bus)]
    polarity = (bus.events[0]["fields"]["polarity"] if bus.events
                else request.polarity)

    ro_events = None
    if digital is not None:
        ro_channels = {"rx": f"d{request.ro_pin}"}
        ro, ro_settings = _decode("uart", wf, ro_channels, serial)
        ro_events = ro.events
        decodes.append(("uart", "RS-485 RO", ro_channels, ro_settings, ro))

    frames = None
    if request.modbus:
        upstream = [{**e, "type": "uart_byte"} for e in bus.events]
        modbus, _ = _decode("modbus_rtu", wf, {}, {}, upstream=upstream)
        frames = modbus.events

    # A divided bus pin at the ADC reference is clipping.
    ceiling = (ADC_VREF - 0.02) * request.divider
    if max(float(a.max()), float(b.max())) >= ceiling:
        warnings.append("A or B reaches the ADC's 3.3 V limit: use a larger divider")
    if float(np.abs(a - b).max()) <= request.threshold_v:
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
    if request.action == "send":
        sent = bytes.fromhex(request.data_hex)
        passed = not together and sent in _bytes(bus.events)

    session_id = (_save_session(device, request, settings, rate, wf, decodes,
                                store) if request.save else None)

    def rows(events):
        return [{"start_s": e["start_time"], "end_s": e["end_time"],
                 "byte": e["fields"]["byte"],
                 "error": e["severity"] == "error"} for e in events]

    return {
        "mock": mock,
        "session_id": session_id,
        "action": request.action,
        "sample_rate": rate,
        "baud": request.baud,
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
        "sent_hex": request.data_hex if request.action == "send" else None,
        "passed": passed,
        "warnings": warnings,
    }
