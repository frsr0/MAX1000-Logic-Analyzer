"""DFRobot GP8600 DAC (DFR1229): set 0-5/10 V or 0-20 mA and read it back.

The module reaches 12 V, so it is read through a 6.8k/2.32k divider. In 20 mA
mode a 150 ohm shunt also sits across its output. Registers follow DFRobot's
DFRobot_GP8XXX library: 0x01 selects the range, 0x02 takes a 16-bit code, low
byte first, and 65535 is full scale.
"""
from __future__ import annotations

from statistics import median
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from ..hardware.base import HardwareError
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
# Allowed reading error.
TOLERANCE_V = 0.03
TOLERANCE_GAIN = 0.03


class Gp8600Request(BaseModel):
    action: Literal["probe", "set", "sweep", "off"]
    address: int = Field(default=0x58, ge=0x58, le=0x5F)
    sda_pin: int = Field(default=15, ge=0, le=22)
    scl_pin: int = Field(default=16, ge=0, le=22)
    adc_channel: Literal[1, 2, 3, 4] = 1
    mode: Literal["5v", "6v", "10v", "12v", "20ma"] = "6v"
    value: float = Field(default=0.0, ge=0, le=20, allow_inf_nan=False)
    # What the user says is on the bench; the board cannot detect the shunt.
    shunt_fitted: bool = False
    read_back: bool = True

    @model_validator(mode="after")
    def safe_to_run(self):
        if self.sda_pin == self.scl_pin:
            raise ValueError("SDA and SCL must use different pins")
        if self.action not in ("set", "sweep"):
            return self
        _, full_scale, unit = MODES[self.mode]
        if unit == "mA" and not self.shunt_fitted:
            raise ValueError("20 mA mode needs the 150 ohm shunt across OUT and GND")
        if unit == "V" and self.shunt_fitted:
            raise ValueError("Remove the 150 ohm shunt before a voltage mode")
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
    """One request against the module: frames out, divider voltage back."""

    def __init__(self, device, request: Gp8600Request):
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


def run_gp8600(device, request: Gp8600Request) -> dict:
    bench = _Bench(device, request)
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
