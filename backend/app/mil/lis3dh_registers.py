"""LIS3DH register and FIFO browser (ST datasheet DocID17530, sections 7 and 8).

Each request reserves the hardware, so tracking, captures and the other apps
cannot use the sensor bus meanwhile. Tracking holds the same reservation, so
nothing here runs, and no register changes, while it is tracking: its scaling
assumes the range, resolution, rate and axes it set. The next tracking start
writes all of them again.

A value is only reported when the sensor acknowledged the read.
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Optional

from pydantic import BaseModel, Field, StrictBool, StrictInt

from ..hardware.base import HardwareError
from .accelerometer import (LIS3DH_PROBE_ATTEMPTS, LIS3DH_PROBE_RETRY_S,
                            AccelerometerConfig, AccelerometerService,
                            app_register_values)
from .gp8600 import HardwareBusy

log = logging.getLogger(__name__)

OWNER = "The accelerometer register browser"
BOOT_WAIT_S = 0.01      # the datasheet's boot procedure takes about 5 ms
CTRL_REG0, CTRL_REG1, CTRL_REG4, CTRL_REG5 = 0x1E, 0x20, 0x23, 0x24
FIFO_CTRL, FIFO_SRC = 0x2E, 0x2F
FIFO_MODES = ("bypass", "FIFO", "stream", "stream-to-FIFO")
_METHODS = ("accelerometer_probe", "accelerometer_read_register",
            "accelerometer_write_register", "accelerometer_configure",
            "accelerometer_fifo_configure", "accelerometer_read_fifo")
_OUT_WITH_FIFO = "With the FIFO on, reading takes a sample out of the FIFO."


class WriteRefused(ValueError):
    """The request names a register or a value that is never written."""


@dataclass(frozen=True)
class Field_:
    label: str
    msb: int
    lsb: int
    values: object = None       # dict, a text with {v}, or None for on/off

    def decode(self, register: int) -> dict:
        value = (register >> self.lsb) & ((1 << (self.msb - self.lsb + 1)) - 1)
        if isinstance(self.values, dict):
            meaning = self.values.get(value, "not defined")
        elif self.values:
            meaning = self.values.format(v=value)
        else:
            meaning = "on" if value else "off"
        bits = str(self.msb) if self.msb == self.lsb else f"{self.msb}:{self.lsb}"
        return {"label": self.label, "bits": bits, "value": value,
                "meaning": meaning}


@dataclass(frozen=True)
class Register:
    address: int
    name: str
    description: str
    fields: tuple = ()
    writable: bool = False
    fixed_mask: int = 0         # reserved bits ...
    fixed_value: int = 0        # ... and what they must hold
    side_effect: str = ""       # what a read changes, "" when nothing
    needs_fifo: bool = False    # the side effect only happens with the FIFO on

    def view(self, value: Optional[int], skipped: Optional[str] = None) -> dict:
        fields = ([] if value is None
                  else [f.decode(value) for f in self.fields])
        set_fields = "; ".join(f"{f['label']}: {f['meaning']}"
                               for f in fields
                               if f["value"]
                               and not f["label"].startswith("Reserved"))
        return {
            "address": self.address, "name": self.name,
            "access": "rw" if self.writable else "r",
            "description": self.description,
            "side_effect": self.side_effect or None,
            "value": value,
            "hex": None if value is None else f"0x{value:02X}",
            "binary": None if value is None else f"{value:08b}",
            "summary": set_fields or self.description,
            "fields": fields, "skipped": skipped,
        }


_AXES = (Field_("Z axis", 2, 2), Field_("Y axis", 1, 1), Field_("X axis", 0, 0))
_MG = "{v} steps (1 step = 16, 32, 62 or 186 mg at ±2, 4, 8 or 16 g)"
_PER_ODR = "{v} / data rate"
_INT_CFG = (
    Field_("Combine events", 7, 7, {0: "OR", 1: "AND"}),
    Field_("6-direction detection", 6, 6),
    Field_("Z high event", 5, 5), Field_("Z low event", 4, 4),
    Field_("Y high event", 3, 3), Field_("Y low event", 2, 2),
    Field_("X high event", 1, 1), Field_("X low event", 0, 0))
_INT_SRC = (
    Field_("Interrupt active", 6, 6, {0: "no", 1: "yes"}),
    Field_("Z high", 5, 5), Field_("Z low", 4, 4),
    Field_("Y high", 3, 3), Field_("Y low", 2, 2),
    Field_("X high", 1, 1), Field_("X low", 0, 0))


def _interrupt(number: int, base: int) -> tuple:
    source = f"INT{number}_SRC"
    return (
        Register(base, f"INT{number}_CFG", f"Interrupt {number} events",
                 _INT_CFG, writable=True),
        Register(base + 1, source, f"What raised interrupt {number}", _INT_SRC,
                 side_effect="Reading clears the latched interrupt."),
        Register(base + 2, f"INT{number}_THS", f"Interrupt {number} threshold",
                 (Field_("Threshold", 6, 0, _MG),), writable=True,
                 fixed_mask=0x80),
        Register(base + 3, f"INT{number}_DURATION",
                 f"Interrupt {number} minimum duration",
                 (Field_("Duration", 6, 0, _PER_ODR),), writable=True,
                 fixed_mask=0x80))


def _outputs() -> tuple:
    return tuple(
        Register(0x28 + 2 * axis + part, f"OUT_{name}_{end}",
                 f"{name} acceleration, {word} byte (two's complement, "
                 "left-justified)", side_effect=_OUT_WITH_FIFO, needs_fifo=True)
        for axis, name in enumerate("XYZ")
        for part, (end, word) in enumerate((("L", "low"), ("H", "high"))))


REGISTERS = (
    Register(0x07, "STATUS_REG_AUX", "Auxiliary ADC data ready and overrun"),
    *(Register(0x08 + 2 * n + part, f"OUT_ADC{n + 1}_{end}",
               f"Auxiliary ADC {n + 1}, {word} byte")
      for n in range(3)
      for part, (end, word) in enumerate((("L", "low"), ("H", "high")))),
    Register(0x0F, "WHO_AM_I", "Device identity, 0x33"),
    Register(CTRL_REG0, "CTRL_REG0",
             "SDO/SA0 pull-up (connected unless bit 7 is set)", (
        Field_("SDO/SA0 pull-up", 7, 7, {0: "connected", 1: "disconnected"}),
        Field_("Reserved, must be 0010000", 6, 0, "{v:07b}")),
        writable=True, fixed_mask=0x7F, fixed_value=0x10),
    Register(0x1F, "TEMP_CFG_REG", "Temperature sensor and auxiliary ADC", (
        Field_("Auxiliary ADC", 7, 7), Field_("Temperature sensor", 6, 6)),
        writable=True, fixed_mask=0x3F),
    Register(CTRL_REG1, "CTRL_REG1", "Data rate, low-power mode and axes", (
        Field_("Data rate", 7, 4, {
            0: "power down", 1: "1 Hz", 2: "10 Hz", 3: "25 Hz", 4: "50 Hz",
            5: "100 Hz", 6: "200 Hz", 7: "400 Hz",
            8: "1.6 kHz (low power only)",
            9: "1.344 kHz, or 5.376 kHz in low power"}),
        Field_("Low-power mode", 3, 3), *_AXES), writable=True),
    Register(0x21, "CTRL_REG2", "High-pass filter", (
        Field_("High-pass mode", 7, 6, {
            0: "normal, reset by reading REFERENCE",
            1: "difference from REFERENCE", 2: "normal",
            3: "reset on interrupt"}),
        Field_("Cut-off selection", 5, 4, "HPCF {v}"),
        Field_("Filter the output data (removes gravity)", 3, 3),
        Field_("Filter for click", 2, 2), Field_("Filter for INT2", 1, 1),
        Field_("Filter for INT1", 0, 0)), writable=True),
    Register(0x22, "CTRL_REG3", "Signals routed to the INT1 pin", (
        Field_("Click on INT1", 7, 7), Field_("IA1 on INT1", 6, 6),
        Field_("IA2 on INT1", 5, 5), Field_("XYZ data ready on INT1", 4, 4),
        Field_("ADC data ready on INT1", 3, 3),
        Field_("FIFO watermark on INT1", 2, 2),
        Field_("FIFO overrun on INT1", 1, 1)),
        writable=True, fixed_mask=0x01),
    Register(CTRL_REG4, "CTRL_REG4", "Range, resolution and byte order", (
        Field_("Block data update", 7, 7),
        Field_("Byte order", 6, 6, {0: "little-endian", 1: "big-endian"}),
        Field_("Full scale", 5, 4, {0: "±2 g", 1: "±4 g", 2: "±8 g",
                                    3: "±16 g"}),
        Field_("High resolution", 3, 3),
        Field_("Self-test", 2, 1, {0: "off", 1: "self-test 0",
                                   2: "self-test 1"}),
        Field_("SPI mode", 0, 0, {0: "4-wire", 1: "3-wire"})), writable=True),
    Register(CTRL_REG5, "CTRL_REG5", "Reboot, FIFO and interrupt latching", (
        Field_("Reboot memory content", 7, 7), Field_("FIFO", 6, 6),
        Field_("Latch INT1", 3, 3), Field_("4D on INT1", 2, 2),
        Field_("Latch INT2", 1, 1), Field_("4D on INT2", 0, 0)),
        writable=True, fixed_mask=0x30),
    Register(0x25, "CTRL_REG6", "Signals routed to the INT2 pin", (
        Field_("Click on INT2", 7, 7), Field_("IA1 on INT2", 6, 6),
        Field_("IA2 on INT2", 5, 5), Field_("Boot on INT2", 4, 4),
        Field_("Activity on INT2", 3, 3),
        Field_("Interrupt polarity", 1, 1, {0: "active high",
                                            1: "active low"})),
        writable=True, fixed_mask=0x05),
    Register(0x26, "REFERENCE", "Reference value for interrupts and filter",
             (Field_("Reference", 7, 0, "{v}"),), writable=True,
             side_effect="Reading resets the high-pass filter."),
    Register(0x27, "STATUS_REG", "XYZ data ready and overrun", (
        Field_("XYZ overrun", 7, 7), Field_("Z overrun", 6, 6),
        Field_("Y overrun", 5, 5), Field_("X overrun", 4, 4),
        Field_("XYZ new data", 3, 3), Field_("Z new data", 2, 2),
        Field_("Y new data", 1, 1), Field_("X new data", 0, 0))),
    *_outputs(),
    Register(FIFO_CTRL, "FIFO_CTRL_REG", "FIFO mode and watermark", (
        Field_("FIFO mode", 7, 6, dict(enumerate(FIFO_MODES))),
        Field_("Trigger pin", 5, 5, {0: "INT1", 1: "INT2"}),
        Field_("Watermark", 4, 0, "{v}")), writable=True),
    Register(FIFO_SRC, "FIFO_SRC_REG", "FIFO fill level", (
        Field_("Above watermark", 7, 7), Field_("Full (overrun)", 6, 6),
        Field_("Empty", 5, 5), Field_("Unread samples", 4, 0, "{v}"))),
    *_interrupt(1, 0x30),
    *_interrupt(2, 0x34),
    Register(0x38, "CLICK_CFG", "Click detection by axis", (
        Field_("Z double click", 5, 5), Field_("Z single click", 4, 4),
        Field_("Y double click", 3, 3), Field_("Y single click", 2, 2),
        Field_("X double click", 1, 1), Field_("X single click", 0, 0)),
        writable=True, fixed_mask=0xC0),
    Register(0x39, "CLICK_SRC", "What raised the click interrupt", (
        Field_("Interrupt active", 6, 6, {0: "no", 1: "yes"}),
        Field_("Double click", 5, 5), Field_("Single click", 4, 4),
        Field_("Sign", 3, 3, {0: "positive", 1: "negative"}),
        Field_("Z", 2, 2), Field_("Y", 1, 1), Field_("X", 0, 0)),
        side_effect="Reading clears the latched click interrupt."),
    Register(0x3A, "CLICK_THS", "Click threshold", (
        Field_("Latch until CLICK_SRC is read", 7, 7),
        Field_("Threshold", 6, 0, "{v}")), writable=True),
    Register(0x3B, "TIME_LIMIT", "Click time limit",
             (Field_("Limit", 6, 0, _PER_ODR),), writable=True,
             fixed_mask=0x80),
    Register(0x3C, "TIME_LATENCY", "Click latency",
             (Field_("Latency", 7, 0, _PER_ODR),), writable=True),
    Register(0x3D, "TIME_WINDOW", "Double-click window",
             (Field_("Window", 7, 0, _PER_ODR),), writable=True),
    Register(0x3E, "ACT_THS", "Activity threshold (0 = sleep-to-wake off)",
             (Field_("Threshold", 6, 0, _MG),), writable=True,
             fixed_mask=0x80),
    Register(0x3F, "ACT_DUR", "Activity duration",
             (Field_("Duration", 7, 0, "(8 × {v} + 1) / data rate"),),
             writable=True),
)
BY_ADDRESS = {register.address: register for register in REGISTERS}


class RegisterWriteRequest(BaseModel):
    value: StrictInt = Field(ge=0, le=0xFF)
    # Writes are off unless the request itself says otherwise.
    allow_writes: StrictBool = False


class RestoreRequest(BaseModel):
    allow_writes: StrictBool = False


def register_at(address: str) -> Register:
    """The documented register at *address* ("0x20" or "32")."""
    try:
        number = int(address, 0)
    except ValueError:
        raise WriteRefused(f"'{address}' is not a register address") from None
    if number not in BY_ADDRESS:
        raise WriteRefused(
            f"0x{number:02X} is reserved or not a LIS3DH register. ST's "
            "datasheet says writing there can damage the sensor.")
    return BY_ADDRESS[number]


def check_write(register: Register, value: int) -> None:
    if not register.writable:
        raise WriteRefused(f"{register.name} is read-only")
    wrong = (value ^ register.fixed_value) & register.fixed_mask
    if wrong:
        raise WriteRefused(
            f"0x{value:02X} changes reserved bits of {register.name}: bits "
            f"0x{register.fixed_mask:02X} must read 0x{register.fixed_value:02X}")
    if register.address == CTRL_REG1 and value >> 4 > 9:
        raise WriteRefused("CTRL_REG1 data-rate codes above 9 are not defined")
    if register.address == CTRL_REG4 and value & 0x06 == 0x06:
        raise WriteRefused("CTRL_REG4 self-test 11 is not defined")


class _Sensor:
    """The sensor for the length of one request."""

    def __init__(self, device, cancel: threading.Event):
        self.device, self.cancel = device, cancel
        self.address = 0

    def call(self, name: str, *args, **kwargs):
        if self.cancel.is_set():
            raise HardwareBusy("Stopped: the board is being disconnected")
        try:
            return getattr(self.device, name)(*args, **kwargs)
        except HardwareError:
            raise
        except Exception as exc:
            raise HardwareError(f"LIS3DH transfer failed: {exc}") from exc

    def probe(self) -> None:
        # One missed answer is not a missing sensor: a tracking start retries too.
        for _ in range(LIS3DH_PROBE_ATTEMPTS):
            address = self.call("accelerometer_probe")
            if address is not None:
                self.address = address
                return
            self.cancel.wait(LIS3DH_PROBE_RETRY_S)
        raise HardwareError("The LIS3DH did not answer at 0x19 or 0x18")

    def read(self, register: int) -> int:
        return self.call("accelerometer_read_register", self.address, register)

    def write(self, register: int, value: int) -> None:
        self.call("accelerometer_write_register", self.address, register, value)

    def fifo_on(self) -> bool:
        return bool(self.read(CTRL_REG5) & 0x40
                    and self.read(FIFO_CTRL) >> 6)

    def result(self, **fields) -> dict:
        return {"mock": bool(self.device.get_metadata().mock),
                "i2c_address": self.address, **fields}


@contextmanager
def _sensor(manager):
    if manager.capture_state in ("armed", "capturing"):
        raise HardwareBusy("Stop the current capture first")
    cancel = threading.Event()
    if not manager.reserve_accelerometer(OWNER, stop=cancel.set):
        owner = manager.hardware_owner or "Something else"
        raise HardwareBusy(f"{owner} is using the hardware: stop it first")
    try:
        device = manager.require_device()
        status = getattr(device, "generator_status", None)
        if callable(status) and getattr(status(), "running", False):
            raise HardwareBusy("Stop the signal generator first")
        if not all(callable(getattr(device, name, None)) for name in _METHODS):
            raise HardwareError("The connected device has no accelerometer access")
        sensor = _Sensor(device, cancel)
        try:
            sensor.probe()
            yield sensor
        finally:
            cleanup = getattr(device, "accelerometer_capture_cleanup", None)
            if callable(cleanup):
                try:
                    cleanup()
                except Exception:       # the first error matters more
                    log.warning("Sensor route was not released", exc_info=True)
    finally:
        manager.release_accelerometer()


def snapshot(manager, include_side_effects: bool = False) -> dict:
    """Every documented register. A failed read fails the whole snapshot."""
    with _sensor(manager) as sensor:
        fifo_on = sensor.fifo_on()
        views = []
        for register in REGISTERS:
            if (register.side_effect and not include_side_effects
                    and (fifo_on or not register.needs_fifo)):
                views.append(register.view(None, register.side_effect))
            else:
                views.append(register.view(sensor.read(register.address)))
        return sensor.result(fifo_on=fifo_on, registers=views)


def read_one(manager, register: Register) -> dict:
    with _sensor(manager) as sensor:
        return sensor.result(register=register.view(sensor.read(register.address)))


def write_one(manager, register: Register, value: int, sleep=time.sleep) -> dict:
    """Write, then read back what the sensor holds."""
    check_write(register, value)
    with _sensor(manager) as sensor:
        sensor.write(register.address, value)
        boot = register.address == CTRL_REG5 and bool(value & 0x80)
        if boot:
            sleep(BOOT_WAIT_S)
        if register.address == CTRL_REG0:
            sensor.probe()      # the pull-up sets the sensor's I2C address
        held = sensor.read(register.address)
        ignored = 0x80 if boot else 0       # BOOT clears itself
        if (held ^ value) & ~ignored:
            raise HardwareError(
                f"{register.name} reads back 0x{held:02X} after writing "
                f"0x{value:02X}")
        return sensor.result(written=value, register=register.view(held))


def restore(manager, config: AccelerometerConfig) -> dict:
    """Write everything the app configures, as a tracking start does."""
    with _sensor(manager) as sensor:
        sensor.call("accelerometer_configure", sensor.address, config=config)
        fifo = sensor.call("accelerometer_fifo_configure", sensor.address,
                           enabled=True, mode="stream", threshold=31)
        expected = dict(app_register_values(config))
        if fifo is not None:        # older host drivers have no FIFO support
            expected[CTRL_REG5] = 0x40
            expected[FIFO_CTRL] = 0x9F
        sensor.probe()
        wrong = []
        for address, value in expected.items():
            held = sensor.read(address)
            if held != value:
                wrong.append(f"{BY_ADDRESS[address].name} reads 0x{held:02X}, "
                             f"not 0x{value:02X}")
        if wrong:
            raise HardwareError("Restore did not take: " + "; ".join(wrong))
        return sensor.result(restored=len(expected))


def read_fifo(manager) -> dict:
    """Drain the FIFO once and convert with the sensor's present settings."""
    with _sensor(manager) as sensor:
        ctrl1, ctrl4 = sensor.read(CTRL_REG1), sensor.read(CTRL_REG4)
        ctrl2 = sensor.read(0x21)
        ctrl5, control = sensor.read(CTRL_REG5), sensor.read(FIFO_CTRL)
        source = sensor.read(FIFO_SRC)
        fifo_on = bool(ctrl5 & 0x40 and control >> 6)
        mode = ("low_power" if ctrl1 & 0x08 else
                "high_resolution" if ctrl4 & 0x08 else "normal")
        config = AccelerometerConfig(
            operating_mode=mode, full_scale_g=2 << ((ctrl4 >> 4) & 0x03),
            endian="big" if ctrl4 & 0x40 else "little")
        level = 32 if source & 0x40 else 0 if source & 0x20 else source & 0x1F
        samples = []
        if fifo_on and level:
            payload = sensor.call("accelerometer_read_fifo", sensor.address,
                                  max_samples=level)
            if payload is None:
                raise HardwareError("The LIS3DH FIFO could not be read")
            for offset in range(0, len(payload), 6):
                x, y, z = AccelerometerService._decode_xyz(
                    payload[offset:offset + 6], config)
                samples.append({"x_g": x, "y_g": y, "z_g": z})
        warnings = []
        if ctrl2 & 0x08:
            warnings.append("The high-pass filter is on: gravity is removed.")
        if ctrl4 & 0x06:
            warnings.append("Self-test is on: the values are offset.")
        return sensor.result(
            fifo_on=fifo_on, mode=FIFO_MODES[control >> 6], level=level,
            overrun=bool(source & 0x40), watermark=bool(source & 0x80),
            full_scale_g=config.full_scale_g, operating_mode=mode,
            samples=samples, warnings=warnings)
