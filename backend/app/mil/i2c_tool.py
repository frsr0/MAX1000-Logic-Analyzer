"""I2C bus tool: scan, register read and write, bus clear on external pins.

Each request reserves the hardware, so no capture, generator or other app can
use it meanwhile, and takes the generator off the pins again before it ends.
The device lock is only held per transaction. Every message is sent in one
burst: a NACK does not stop the bytes after it, and clock stretching is not
followed (SCL is only sampled by the line check).
"""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from ..hardware.base import HardwareError
from .gp8600 import HardwareBusy
from .mcp4725 import pin_label

log = logging.getLogger(__name__)

OWNER = "The I2C bus tool"
FIRST_NORMAL, LAST_NORMAL = 0x08, 0x77      # the rest are reserved by I2C
# Data bytes one burst of the 1024-symbol generator holds, by register size.
MAX_READ = {0: 27, 1: 25, 2: 24}
MAX_WRITE = {0: 27, 1: 26, 2: 25}
_METHODS = ("external_i2c_write", "external_i2c_read",
            "external_i2c_line_check", "external_i2c_bus_clear",
            "external_i2c_release")


class I2cBusFault(HardwareError):
    """The bus itself cannot be used, whatever the address."""


def _reserved(address: int) -> bool:
    return not FIRST_NORMAL <= address <= LAST_NORMAL


class I2cRoute(BaseModel):
    sda_pin: int = Field(default=15, ge=0, le=22)
    scl_pin: int = Field(default=16, ge=0, le=22)
    speed_hz: int = Field(default=100_000, ge=10_000, le=400_000)

    @model_validator(mode="after")
    def different_pins(self):
        if self.sda_pin == self.scl_pin:
            raise ValueError("SDA and SCL must use different pins")
        return self


class I2cScanRequest(I2cRoute):
    first_address: int = Field(default=FIRST_NORMAL, ge=0, le=0x7F)
    last_address: int = Field(default=LAST_NORMAL, ge=0, le=0x7F)
    allow_reserved: bool = False

    @model_validator(mode="after")
    def safe_range(self):
        if self.first_address > self.last_address:
            raise ValueError("The first address must not be above the last one")
        if not self.allow_reserved and (_reserved(self.first_address)
                                        or _reserved(self.last_address)):
            raise ValueError("Addresses outside 0x08 to 0x77 are reserved; "
                             "set allow_reserved to probe them")
        return self


class _Transfer(I2cRoute):
    address: int = Field(ge=0, le=0x7F)
    register_address: Optional[int] = Field(default=None, ge=0, le=0xFFFF)
    register_bytes: Literal[1, 2] = 1
    allow_reserved: bool = False

    @model_validator(mode="after")
    def safe_target(self):
        if _reserved(self.address) and not self.allow_reserved:
            raise ValueError(f"Address 0x{self.address:02x} is reserved; "
                             "set allow_reserved to use it")
        if (self.register_address is not None
                and self.register_address >> (8 * self.register_bytes)):
            raise ValueError("The register does not fit in one byte; "
                             "use a 2-byte register")
        return self

    def register_frame(self) -> bytes:
        """The register, most significant byte first; empty without one."""
        if self.register_address is None:
            return b""
        return self.register_address.to_bytes(self.register_bytes, "big")


class I2cReadRequest(_Transfer):
    length: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def fits_one_burst(self):
        limit = MAX_READ[len(self.register_frame())]
        if self.length > limit:
            raise ValueError(f"At most {limit} bytes can be read at once here")
        return self


class I2cWriteRequest(_Transfer):
    data_hex: str

    @field_validator("data_hex")
    @classmethod
    def whole_bytes(cls, text: str) -> str:
        try:
            data = bytes.fromhex(text)
        except ValueError:
            raise ValueError("Data must be hex bytes, for example 0A FF") from None
        if not data:
            raise ValueError("Give at least one data byte")
        return data.hex()

    @model_validator(mode="after")
    def fits_one_burst(self):
        limit = MAX_WRITE[len(self.register_frame())]
        if len(self.data_hex) // 2 > limit:
            raise ValueError(f"At most {limit} bytes can be written at once here")
        return self


class _Bus:
    """The pins of one request (speed: the route's, else 100 kHz)."""

    def __init__(self, device, route: I2cRoute, cancel: threading.Event):
        self.device, self.route, self.cancel = device, route, cancel

    def call(self, name: str, *args):
        if self.cancel.is_set():
            raise HardwareBusy("Stopped: the board is being disconnected")
        route = self.route
        try:
            return getattr(self.device, name)(
                route.sda_pin, route.scl_pin, *args,
                speed=getattr(route, "speed_hz", 100_000))
        except HardwareError:
            raise
        except Exception as exc:
            raise HardwareError(f"I2C transfer failed: {exc}") from exc

    def check_lines(self) -> None:
        sda, scl = self.call("external_i2c_line_check")
        stuck = [f"{name} on {pin_label(pin)}" for name, pin, high in (
            ("SDA", self.route.sda_pin, sda), ("SCL", self.route.scl_pin, scl))
            if not high]
        if stuck:
            raise I2cBusFault(
                f"I2C bus unusable: {' and '.join(stuck)} did not go high. "
                "Something holds the line low or it has no pull-up. Check the "
                "wiring, or try Bus clear.")

    def transfer(self, name: str, *args):
        """One transaction; a failure is blamed on the lines if they are bad."""
        try:
            return self.call(name, *args)
        except HardwareError as failure:
            try:
                self.check_lines()
            except I2cBusFault:
                raise
            except HardwareError:
                pass            # the first error says more
            raise failure

    def result(self, **fields) -> dict:
        route = self.route
        return {"mock": bool(self.device.get_metadata().mock),
                "sda": pin_label(route.sda_pin),
                "scl": pin_label(route.scl_pin),
                "speed_hz": getattr(route, "speed_hz", 100_000), **fields}


@contextmanager
def _bus(manager, route, owner: str = OWNER, wait: bool = True):
    """Reserve the hardware for *route* and free its pins afterwards."""
    if manager.capture_state in ("armed", "capturing"):
        raise HardwareBusy("Stop the current capture before using I2C")
    cancel = threading.Event()
    if not manager.reserve_accelerometer(owner, stop=cancel.set, wait=wait):
        holder = manager.hardware_owner or "Something else"
        raise HardwareBusy(f"{holder} is using the hardware: stop it first")
    try:
        device = manager.require_device()
        status = getattr(device, "generator_status", None)
        if callable(status) and getattr(status(), "running", False):
            raise HardwareBusy("Stop the signal generator first")
        if not all(callable(getattr(device, name, None)) for name in _METHODS):
            raise HardwareError("The connected device has no external I2C")
        try:
            yield _Bus(device, route, cancel)
        except BaseException:
            try:
                device.external_i2c_release()
            except Exception:       # the first error matters more
                log.warning("I2C pins were not released", exc_info=True)
            raise
        device.external_i2c_release()
    finally:
        manager.release_accelerometer()


def scan(manager, request: I2cScanRequest) -> dict:
    """Which addresses acknowledge address+W. No data byte is sent."""
    addresses = range(request.first_address, request.last_address + 1)
    with _bus(manager, request) as bus:
        bus.check_lines()
        found = [address for address in addresses
                 if bus.transfer("external_i2c_write",
                                 bytes([address << 1]))[0]]
        bus.check_lines()   # SCL is not seen by the probes themselves
        if (len(found) == len(addresses)
                and len(addresses) > LAST_NORMAL - FIRST_NORMAL):
            raise I2cBusFault(
                "I2C bus unusable: every address answered, so SDA is being "
                "held low. These are not real devices.")
        return bus.result(found=found, probed=len(addresses),
                          first_address=request.first_address,
                          last_address=request.last_address)


def _acks(labels: list, values: bytes, acked: tuple) -> list:
    return [{"label": label, "value": value, "acked": bool(ack)}
            for label, value, ack in zip(labels, values, acked)]


def _nack(address: int, acks: list) -> Optional[str]:
    """Which byte was not acknowledged, in words; None when all were."""
    missed = next((i for i, ack in enumerate(acks) if not ack["acked"]), None)
    if missed is None:
        return None
    if missed == 0:
        return f"NACK: no device answered at address 0x{address:02x}."
    ack = acks[missed]
    return (f"NACK: the device did not acknowledge the {ack['label']} "
            f"(0x{ack['value']:02x}).")


def _labels(register: bytes) -> list:
    if len(register) == 1:
        return ["register byte"]
    return ["register high byte", "register low byte"][:len(register)]


def read(manager, request: I2cReadRequest) -> dict:
    register = request.register_frame()
    write_byte, read_byte = request.address << 1, (request.address << 1) | 1
    with _bus(manager, request) as bus:
        bus.check_lines()
        data, acked = bus.transfer(
            "external_i2c_read", register, request.length, request.address)
        if register:
            labels = ["address+W", *_labels(register), "address+R"]
            sent = bytes([write_byte]) + register + bytes([read_byte])
        else:
            labels, sent = ["address+R"], bytes([read_byte])
        acks = _acks(labels, sent, acked)
        error = _nack(request.address, acks)
        return bus.result(
            address=request.address,
            register_address=request.register_address,
            length=request.length, ok=error is None, error=error, acks=acks,
            data_hex=None if error else data.hex())


def write(manager, request: I2cWriteRequest) -> dict:
    register = request.register_frame()
    data = bytes.fromhex(request.data_hex)
    frame = bytes([request.address << 1]) + register + data
    labels = ["address+W", *_labels(register),
              *(f"data byte {i + 1}" for i in range(len(data)))]
    with _bus(manager, request) as bus:
        bus.check_lines()
        acks = _acks(labels, frame,
                     bus.transfer("external_i2c_write", frame))
        error = _nack(request.address, acks)
        return bus.result(
            address=request.address,
            register_address=request.register_address,
            ok=error is None, error=error, acks=acks, data_hex=data.hex())


def bus_clear(manager, route: I2cRoute) -> dict:
    """Nine clocks and a STOP, then say whether both lines are free."""
    with _bus(manager, route) as bus:
        bus.call("external_i2c_bus_clear")
        sda, scl = bus.call("external_i2c_line_check")
        return bus.result(sda_high=bool(sda), scl_high=bool(scl),
                          ok=bool(sda and scl))
