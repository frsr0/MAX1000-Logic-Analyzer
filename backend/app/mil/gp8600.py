"""DFRobot GP8600 DAC (DFR1229): set 0-5/10 V or 0-20 mA and read it back.

The module reaches 12 V, so it is read through a 6.8k/2.32k divider. In 20 mA
mode a 150 ohm shunt also sits across its output. Registers follow DFRobot's
DFRobot_GP8XXX library: 0x01 selects the range, 0x02 takes a 16-bit code, low
byte first, and 65535 is full scale.
"""
from __future__ import annotations

import threading
import time
from statistics import median
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from ..hardware.base import HardwareError
from ..state import capture_manager
from .mcp4725 import analog_label, pin_label

REG_RANGE = 0x01
REG_OUTPUT = 0x02

# mode -> (range register byte, full scale in the mode's unit, unit)
MODES = {
    "5v": (0x00, 5.0, "V"),
    "6v": (0x10, 6.0, "V"),
    "10v": (0x08, 10.0, "V"),
    "12v": (0x18, 12.0, "V"),
    "20ma": (0x04, 20.0, "mA"),
}

DIVIDER_TOP = 6800.0
DIVIDER_BOTTOM = 2320.0   # two 3k in parallel, then 820 ohm in series
SHUNT = 150.0
DIVIDER_GAIN = DIVIDER_BOTTOM / (DIVIDER_TOP + DIVIDER_BOTTOM)
CURRENT_LOAD = 1 / (1 / SHUNT + 1 / (DIVIDER_TOP + DIVIDER_BOTTOM))

# A correct divider gives at most 3.05 V (12 V mode). Above this, something is
# wired wrong and the output is driven back to zero.
AIN_LIMIT_V = 3.15
SWEEP_FRACTIONS = (0.0, 0.25, 0.5, 0.75, 1.0)

# A looping pattern lives in the FPGA's 1024-symbol buffer. One output write is
# 152 symbols, so six fit.
PATTERN_POINTS = 6
STEP_SYMBOLS = 168
MAX_SYMBOL_RATE = 400_000       # 100 kHz SCL, the clock tested on the module
MIN_PATTERN_HZ = 0.1
MAX_PATTERN_HZ = MAX_SYMBOL_RATE // (PATTERN_POINTS * STEP_SYMBOLS)
# Presets as fractions of the way from the low value to the high one.
PRESETS = {
    "sine": (0.0, 0.25, 0.75, 1.0, 0.75, 0.25),
    "triangle": (0.0, 1 / 3, 2 / 3, 1.0, 2 / 3, 1 / 3),
    "sawtooth": (0.0, 0.2, 0.4, 0.6, 0.8, 1.0),
    "square": (0.0, 0.0, 0.0, 1.0, 1.0, 1.0),
    "pulse": (1.0, 0.0, 0.0, 0.0, 0.0, 0.0),
}
OWNER = "The GP8600 pattern"
VIEW_OWNER = "The GP8600 live view"
SCOPE_POINTS = 600      # most points one live-view reply carries
SETTLE_SAMPLES = 16     # not settled after the ADC mode switch
WATCHED_S = 1.0         # a live-view request this recent means someone looks
WATCHED_STEP_S = 0.6    # then a sweep holds each step long enough to see


class HardwareBusy(HardwareError):
    """Something else has the hardware; the request is fine to retry later."""
# Allowed reading error.
TOLERANCE_V = 0.03
TOLERANCE_GAIN = 0.03


def _check_shunt(mode: str, shunt_fitted: bool) -> None:
    unit = MODES[mode][2]
    if unit == "mA" and not shunt_fitted:
        raise ValueError("20 mA mode needs the 150 ohm shunt across OUT and GND")
    if unit == "V" and shunt_fitted:
        raise ValueError("Remove the 150 ohm shunt before a voltage mode")


class Gp8600Route(BaseModel):
    address: int = Field(default=0x58, ge=0x58, le=0x5F)
    sda_pin: int = Field(default=15, ge=0, le=22)
    scl_pin: int = Field(default=16, ge=0, le=22)
    adc_channel: Literal[1, 2, 3, 4] = 1
    mode: Literal["5v", "6v", "10v", "12v", "20ma"] = "6v"
    # What the user says is on the bench; the board cannot detect the shunt.
    shunt_fitted: bool = False

    @model_validator(mode="after")
    def different_pins(self):
        if self.sda_pin == self.scl_pin:
            raise ValueError("SDA and SCL must use different pins")
        return self


class Gp8600Request(Gp8600Route):
    action: Literal["probe", "set", "sweep", "off"]
    value: float = Field(default=0.0, ge=0, le=20, allow_inf_nan=False)
    read_back: bool = True

    @model_validator(mode="after")
    def safe_to_run(self):
        if self.action not in ("set", "sweep"):
            return self
        _, full_scale, unit = MODES[self.mode]
        _check_shunt(self.mode, self.shunt_fitted)
        if self.action == "set" and self.value > full_scale:
            raise ValueError(f"Value must be 0 to {full_scale:g} {unit}")
        return self


def code_for(mode: str, value: float) -> int:
    return round(value / MODES[mode][1] * 0xFFFF)


def expected_ain(mode: str, value: float) -> float:
    """Voltage at the analogue input for *value* volts or milliamps."""
    if MODES[mode][2] == "mA":
        return value / 1000 * CURRENT_LOAD * DIVIDER_GAIN
    return value * DIVIDER_GAIN


class _Bench:
    """One request against the module: frames out, divider voltage back.

    Every use of the board is under *io*, which the live view shares: a
    capture that reset the board during a write would cut it off.
    """

    def __init__(self, device, request: Gp8600Request, io=None,
                 hold=lambda: None):
        self.io = io or threading.Lock()
        self.hold = hold        # called after each step of a sweep
        self.device = device
        self.request = request
        self.mock = bool(device.get_metadata().mock)
        if not self.mock and not all(
                callable(getattr(device, name, None))
                for name in ("external_i2c_write", "measure_analog")):
            raise HardwareError("The connected device does not support this DAC")
        self._code = 0

    def write(self, *payload: int) -> None:
        frame = bytes([self.request.address << 1, *payload])
        if self.mock:
            return
        try:
            with self.io:
                acks = self.device.external_i2c_write(
                    self.request.sda_pin, self.request.scl_pin, frame)
        except HardwareError:
            raise
        except Exception as exc:
            raise HardwareError(f"GP8600 I2C write failed: {exc}") from exc
        if len(acks) != len(frame) or not all(acks):
            raise HardwareError(
                f"No ACK from the GP8600 at 0x{self.request.address:02x}: check "
                "power, ground, SDA/SCL order, pull-ups and the address switches")

    def output(self, code: int) -> None:
        self.write(REG_OUTPUT, code & 0xFF, code >> 8)
        self._code = code

    def select_range(self) -> None:
        # Zero first, so the old code is never re-scaled into the new range.
        self.output(0)
        self.write(REG_RANGE, MODES[self.request.mode][0])
        self.output(0)

    def read_ain(self) -> float:
        mode = self.request.mode
        if self.mock:
            volts = expected_ain(mode, self._code / 0xFFFF * MODES[mode][1])
            return round(volts * 4095 / 3.3) * 3.3 / 4095
        with self.io:
            samples = self.device.measure_analog(self.request.adc_channel)
        # The first frames after the ADC mode switch are not settled.
        usable = samples[16:] if len(samples) > 16 else samples
        return float(median(float(value) for value in usable))

    def zero_after_fault(self) -> str:
        """Try to switch the output off; say truthfully whether that worked."""
        try:
            self.output(0)
        except HardwareError:
            return "The output could NOT be set to zero: unplug the module."
        return "Output set to zero."

    def step(self, value: float, read: bool) -> dict:
        mode = self.request.mode
        code = code_for(mode, value)
        self.output(code)
        want = expected_ain(mode, value)
        result = {
            "value": round(value, 3), "code": code,
            "expected_ain_v": round(want, 4), "measured_ain_v": None,
            "measured_value": None, "passed": None,
        }
        if not read:
            return result
        measured = self.read_ain()
        if measured > AIN_LIMIT_V:
            raise HardwareError(
                f"The analogue input read {measured:.3f} V, above "
                f"{AIN_LIMIT_V} V: check the divider.")
        result.update(
            measured_ain_v=round(measured, 4),
            measured_value=round(measured / expected_ain(mode, 1.0), 3),
            passed=abs(measured - want) <= TOLERANCE_V + TOLERANCE_GAIN * want)
        return result


def _drive(bench: _Bench) -> list[dict]:
    """Set or sweep. A sweep, a wrong reading or an error ends at zero."""
    request = bench.request
    bench.select_range()
    sweeping = request.action == "sweep"
    full_scale = MODES[request.mode][1]
    values = ([full_scale * f for f in SWEEP_FRACTIONS] if sweeping
              else [request.value])
    read = sweeping or request.read_back
    steps = []
    try:
        for value in values:
            steps.append(bench.step(value, read))
            if sweeping:
                bench.hold()
            if steps[-1]["passed"] is False:
                break   # never step higher after a wrong reading
    except HardwareError as exc:
        raise HardwareError(f"{exc} {bench.zero_after_fault()}") from exc
    except BaseException:
        bench.zero_after_fault()
        raise
    if sweeping or steps[-1]["passed"] is False:
        bench.output(0)
    return steps


def run_gp8600(device, request: Gp8600Request, **bench_options) -> dict:
    bench = _Bench(device, request, **bench_options)
    steps: list[dict] = []
    if request.action == "probe":
        bench.write()   # the address byte alone changes nothing
        output_on = None
    elif request.action == "off":
        bench.output(0)
        output_on = False
    else:
        steps = _drive(bench)
        output_on = (request.action == "set" and steps[-1]["passed"] is not False
                     and steps[-1]["code"] > 0)
    return {
        "mock": bench.mock,
        "action": request.action,
        "passed": all(step["passed"] is not False for step in steps),
        "output_on": output_on,
        "address": request.address,
        "mode": request.mode,
        "unit": MODES[request.mode][2],
        "sda": pin_label(request.sda_pin),
        "scl": pin_label(request.scl_pin),
        "analog_input": analog_label(request.adc_channel),
        "steps": steps,
    }


class Gp8600PatternRequest(Gp8600Route):
    """Six values to loop: given directly, or a preset between low and high."""

    values: Optional[list[float]] = Field(
        default=None, min_length=PATTERN_POINTS, max_length=PATTERN_POINTS)
    preset: Optional[Literal["sine", "triangle", "sawtooth", "square", "pulse"]] = None
    low: float = Field(default=0.0, ge=0, le=20, allow_inf_nan=False)
    high: Optional[float] = Field(default=None, ge=0, le=20, allow_inf_nan=False)
    frequency_hz: float = Field(default=1.0, ge=MIN_PATTERN_HZ, le=MAX_PATTERN_HZ,
                                allow_inf_nan=False)

    @model_validator(mode="after")
    def six_safe_values(self):
        _check_shunt(self.mode, self.shunt_fitted)
        _, full_scale, unit = MODES[self.mode]
        if (self.values is None) == (self.preset is None):
            raise ValueError("Give either six values or a preset")
        if self.preset is not None:
            high = full_scale if self.high is None else self.high
            self.values = [round(self.low + f * (high - self.low), 4)
                           for f in PRESETS[self.preset]]
        if not all(0 <= value <= full_scale for value in self.values):
            raise ValueError(f"Values must be 0 to {full_scale:g} {unit}")
        return self


class Gp8600ScopeRequest(Gp8600Route):
    """One stretch of the output, as seen through the divider input."""

    window_s: float = Field(default=0.2, ge=0.005, le=2.0, allow_inf_nan=False)


def _thinned(values: list, points: int = SCOPE_POINTS) -> list:
    """*values* averaged in equal blocks down to at most *points*."""
    block = -(-len(values) // points)
    return [sum(values[i:i + block]) / len(values[i:i + block])
            for i in range(0, len(values), block)]


class Gp8600Pattern:
    """The one looping pattern. While it runs it owns the hardware.

    Cutting an I2C write off part way can leave the module driving nothing,
    while still acknowledging, until it is power cycled. So the loop is only
    ever stopped at the end of a pass (FPGA image generation 11). The live view
    samples the divider input without stopping or restarting it.
    """

    def __init__(self, manager):
        self._manager = manager
        self._lock = threading.RLock()
        self._bench: Optional[_Bench] = None
        self._request: Optional[Gp8600PatternRequest] = None
        self._actual_hz = 0.0
        # one board access at a time between a run and the live view
        self._io = threading.Lock()
        self._run = None            # (device, mock) while a set/sweep runs
        self._viewed = -WATCHED_S   # when the live view last asked
        # inputs a read-back has shown to follow the output
        self.confirmed: set[int] = set()

    def hold_step(self) -> None:
        if time.monotonic() - self._viewed < WATCHED_S:
            time.sleep(WATCHED_STEP_S)

    def run(self, device, request: Gp8600Request) -> dict:
        """run_gp8600, with the live view able to watch it."""
        with self._io:
            self._run = (device, bool(device.get_metadata().mock))
        try:
            result = run_gp8600(device, request, io=self._io,
                                hold=self.hold_step)
        finally:
            with self._io:          # waits out a sample in progress
                self._run = None
        self._note_wiring(request, result)
        return result

    def _note_wiring(self, request: Gp8600Request, result: dict) -> None:
        read = [s for s in result["steps"] if s["passed"] is not None]
        if not read:
            return
        if not result["passed"]:
            self.confirmed.discard(request.adc_channel)
        elif any(s["value"] >= 0.1 * MODES[request.mode][1] for s in read):
            # zero alone proves nothing: an open input can read it too
            self.confirmed.add(request.adc_channel)

    @property
    def running(self) -> bool:
        return self._bench is not None

    def status(self) -> dict:
        with self._lock:
            state = {
                "running": self.running, "points": PATTERN_POINTS,
                "presets": {name: list(f) for name, f in PRESETS.items()},
                "min_frequency_hz": MIN_PATTERN_HZ,
                "max_frequency_hz": MAX_PATTERN_HZ,
            }
            if self.running:
                request = self._request
                state.update(
                    mock=self._bench.mock, mode=request.mode,
                    unit=MODES[request.mode][2], values=list(request.values),
                    frequency_hz=request.frequency_hz,
                    actual_frequency_hz=round(self._actual_hz, 4),
                    sda=pin_label(request.sda_pin), scl=pin_label(request.scl_pin))
            return state

    def start(self, request: Gp8600PatternRequest) -> dict:
        """Start *request*, replacing a pattern that is already running."""
        with self._lock:
            self.stop()
            device = self._manager.require_device()
            if not self._manager.reserve_accelerometer(OWNER, stop=self.stop):
                raise HardwareBusy("The hardware is busy: stop the capture, "
                                   "monitor, bridge or live stream first")
            try:
                status = getattr(device, "generator_status", None)
                if callable(status) and getattr(status(), "running", False):
                    raise HardwareBusy("Stop the signal generator first")
                bench = _Bench(device, Gp8600Request(
                    action="probe", **request.model_dump(
                        include=set(Gp8600Route.model_fields))))
                if not bench.mock and not callable(
                        getattr(device, "start_i2c_pattern", None)):
                    raise HardwareError("The connected device cannot loop a pattern")
                bench.select_range()   # also proves the module answers
                actual = request.frequency_hz
                if not bench.mock:
                    frames = []
                    for value in request.values:
                        code = code_for(request.mode, value)
                        frames.append(bytes([request.address << 1, REG_OUTPUT,
                                             code & 0xFF, code >> 8]))
                    try:
                        actual = device.start_i2c_pattern(
                            request.sda_pin, request.scl_pin, frames,
                            STEP_SYMBOLS, request.frequency_hz)
                    except HardwareError as exc:
                        raise HardwareError(
                            f"{exc} {bench.zero_after_fault()}") from exc
            except BaseException:
                self._manager.release_accelerometer()
                raise
            self._bench, self._request, self._actual_hz = bench, request, actual
            return self.status()

    def scope(self, request: Gp8600ScopeRequest) -> dict:
        """What the output did during the last ``window_s`` seconds."""
        self._viewed = time.monotonic()
        while True:
            with self._io:
                if self._run is not None:   # a set or sweep: look between writes
                    return self._sample(*self._run, request)
            if self._lock.acquire(timeout=0.02):
                break
        try:
            if self._bench is not None:
                return self._sample(self._bench.device, self._bench.mock, request)
            device = self._manager.require_device()
            if not self._manager.reserve_accelerometer(VIEW_OWNER):
                raise HardwareBusy("The hardware is busy: stop the capture, "
                                   "monitor, bridge or live stream first")
            try:
                status = getattr(device, "generator_status", None)
                if callable(status) and getattr(status(), "running", False):
                    raise HardwareBusy("Stop the signal generator first")
                return self._sample(
                    device, bool(device.get_metadata().mock), request)
            finally:
                self._manager.release_accelerometer()
        finally:
            self._lock.release()

    def _sample(self, device, mock: bool, request: Gp8600ScopeRequest) -> dict:
        per_unit = expected_ain(request.mode, 1.0)
        looping = self._request if self.running else None
        if mock:
            # no hardware: draw what the loop would put out
            period = 1 / looping.frequency_hz if looping else 1.0
            steps = looping.values if looping else [0.0]
            volts = [expected_ain(looping.mode if looping else request.mode,
                                  steps[int(request.window_s * i / 200 / period
                                            * len(steps)) % len(steps)])
                     for i in range(200)]
            duration = request.window_s
        else:
            trace = getattr(device, "analog_trace", None)
            if not callable(trace):
                raise HardwareError("The connected device has no analogue input")
            samples, rate = trace(request.adc_channel, request.window_s)
            usable = samples[SETTLE_SAMPLES:] if len(samples) > SETTLE_SAMPLES \
                else samples
            volts = [float(value) for value in usable]
            if not volts or not rate > 0:
                raise HardwareError("The analogue input returned no samples; "
                                    "check the connection and try again")
            duration = len(volts) / rate
        high = max(volts)
        return {
            "mock": mock, "unit": MODES[request.mode][2],
            "input_confirmed": request.adc_channel in self.confirmed,
            "running": looping is not None,
            "loop_frequency_hz": looping.frequency_hz if looping else None,
            "duration_s": round(duration, 6),
            "values": [round(v / per_unit, 3) for v in _thinned(volts)],
            "ain_min_v": round(min(volts), 4), "ain_max_v": round(high, 4),
            "warning": (f"The analogue input read {high:.3f} V, above "
                        f"{AIN_LIMIT_V} V: check the divider."
                        if high > AIN_LIMIT_V else None),
        }

    def stop(self) -> dict:
        """Stop looping and set the output to zero. Safe to call when idle."""
        with self._lock:
            bench = self._bench
            if bench is None:
                return self.status()
            self._bench = None
            cut = None
            try:
                if not bench.mock:
                    try:
                        bench.device.stop_i2c_pattern()
                    except HardwareError as exc:
                        cut = exc       # still try to zero the output
                try:
                    bench.output(0)
                except HardwareError as exc:
                    raise HardwareError(
                        f"{exc} The output could NOT be set to zero: unplug "
                        "the module.") from exc
                if cut is not None:
                    raise cut
            finally:
                self._manager.release_accelerometer()
            return self.status()


gp8600_pattern = Gp8600Pattern(capture_manager)


def run_when_free(manager, request: Gp8600Request) -> dict:
    """run_gp8600, once nothing else is using the board."""
    if request.action == "off":
        gp8600_pattern.stop()   # "off" also ends a looping pattern
    # the pattern's lock: wait out a live-view sample rather than refuse
    with gp8600_pattern._lock, manager._cap_lock:
        if manager.capture_state in ("armed", "capturing"):
            raise HardwareBusy("Stop the current capture before using the DAC")
        if manager._accelerometer_reserved:
            raise HardwareBusy(f"{manager.hardware_owner} is using the hardware: "
                               "stop it before using the DAC")
        return gp8600_pattern.run(manager.require_device(), request)
