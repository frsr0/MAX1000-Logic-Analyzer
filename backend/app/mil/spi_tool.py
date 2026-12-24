"""SPI bus tool: send bytes to a device on external pins and show the reply.

The request reserves the hardware, so no capture, generator or other app can
use it meanwhile, and takes the generator off the pins again before it ends.
One transfer is one burst: CS is low for all of it, and every pin is released
afterwards, so idle levels come from pull-up resistors.

Pins default to D8-D11 (J2): the GP8600 and I2C apps use 15 and 16, and D0-D14
have the FPGA's weak pull-up, which the PMOD pins lack.
"""
from __future__ import annotations

import logging
import threading
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from ..hardware.base import HardwareError
from .gp8600 import HardwareBusy
from .mcp4725 import pin_label

log = logging.getLogger(__name__)

OWNER = "The SPI bus tool"
MIN_CLOCK_HZ = 10_000
# The reply is sampled by one unsynchronised flip-flop just before the sampling
# edge, so the device has half a clock period (about 0.24 us at 2 MHz) to drive
# MISO; 2 MHz is also the fastest rate proven on jumper wires here (MAX6675).
MAX_CLOCK_HZ = 2_000_000
# Bytes one burst of the 1024-symbol generator holds, sent and read together.
MAX_BYTES = 63
FIRST_PMOD_PIN = 15
_METHODS = ("external_spi_transfer", "external_spi_release")


class SpiTransferRequest(BaseModel):
    sclk_pin: int = Field(default=8, ge=0, le=22)
    mosi_pin: Optional[int] = Field(default=9, ge=0, le=22)
    miso_pin: Optional[int] = Field(default=10, ge=0, le=22)
    cs_pin: Optional[int] = Field(default=11, ge=0, le=22)
    mode: Literal[0, 1, 2, 3] = 0
    clock_hz: int = Field(default=1_000_000, ge=MIN_CLOCK_HZ, le=MAX_CLOCK_HZ)
    data_hex: str = ""
    read_length: int = Field(default=0, ge=0)
    fill: Literal[0, 255] = 255
    bit_order: Literal["msb", "lsb"] = "msb"
    allow_extra_edge: bool = False

    @field_validator("data_hex")
    @classmethod
    def whole_bytes(cls, text: str) -> str:
        try:
            return bytes.fromhex(text).hex()
        except ValueError:
            raise ValueError("Data must be hex bytes, for example 9F 00") from None

    @model_validator(mode="after")
    def usable(self):
        pins = [pin for pin in (self.sclk_pin, self.mosi_pin, self.miso_pin,
                                self.cs_pin) if pin is not None]
        if len(set(pins)) != len(pins):
            raise ValueError("SCLK, MOSI, MISO and CS must use different pins")
        sent = len(self.data_hex) // 2
        if self.mosi_pin is None and sent:
            raise ValueError("There is no MOSI pin to send bytes on")
        if not sent + self.read_length:
            raise ValueError("Give bytes to send or a number of bytes to read")
        if sent + self.read_length > MAX_BYTES:
            raise ValueError(f"At most {MAX_BYTES} bytes can be clocked at once "
                             "(sent and read together)")
        if self.shifts_the_device() and not self.allow_extra_edge:
            raise ValueError(
                "The device samples one extra SCLK edge in this mode with "
                "these pins, so what it receives is one bit off (in mode 0 "
                "without a CS pin, from the second transfer on): a write can "
                "hit the wrong register. Use another mode if the device "
                "supports it, a CS pin with mode 0, or for a read-only device "
                "no MOSI pin with a CS pin. Set allow_extra_edge to transfer "
                "anyway.")
        return self

    def shifts_the_device(self) -> bool:
        """Whether the device samples an edge that is not one of its bits.

        SCLK falls before the first bit in modes 0 and 1, which a mode 1
        device samples. Without a CS pin it also rises when the pins are
        released, which a mode 0 device samples ahead of the next transfer.
        CS without MOSI is on the data output and frames the clocks exactly.
        """
        if self.cs_pin is None:
            return self.mode < 2
        return self.mode == 1 and self.mosi_pin is not None


def _warnings(request: SpiTransferRequest) -> list:
    """What the wiring and the chosen mode cannot do, in words."""
    notes = []
    low_idle = request.mode < 2
    if request.cs_pin is None:
        notes.append(
            "No CS pin: the device's CS must be tied by you."
            + {0: " In mode 0 releasing the pins adds a clock edge after the "
                  "data, so with CS tied low only the first transfer is in "
                  "step: later ones are shifted and a write can go wrong. Use "
                  "a CS pin.",
               1: " In mode 1 the device sees one bit too many from the first "
                  "transfer on. Use a CS pin and another mode."}.get(
                   request.mode,
                   " SCLK needs a pull-up so that releasing it makes no edge."))
    else:
        pmod = [name for name, pin in (("CS", request.cs_pin),
                                       ("SCLK", request.sclk_pin))
                if pin >= FIRST_PMOD_PIN]
        if pmod:
            notes.append(f"{' and '.join(pmod)} on a PMOD pin: add a pull-up "
                         "resistor to 3.3 V, the pin has none and floats "
                         "between transfers.")
        if low_idle and request.mosi_pin is not None:
            notes.append(
                "Modes 0 and 1 with MOSI and CS: SCLK is high when CS falls, "
                "so there is one falling edge before the first bit. Devices "
                "that take modes 0 and 3 alike ignore it; a mode 1 device sees "
                "one bit too many, and a strict mode 0 one may answer one bit "
                "off.")
            notes.append(
                "CS and SCLK are released together at the end: give CS a "
                "stronger pull-up (1 to 4.7 kohm) than SCLK, so CS rises first.")
    return notes


def _hint(received: Optional[bytes]) -> Optional[str]:
    if received is None:
        return "No MISO pin: nothing is read back."
    for value in (0x00, 0xFF):
        if received == bytes([value]) * len(received):
            return (f"Every byte read is {value:02X}: nothing may be driving "
                    "MISO. Check the wiring, CS and the mode.")
    return None


def transfer(manager, request: SpiTransferRequest) -> dict:
    """One burst: the sent bytes, then ``read_length`` fill bytes."""
    if manager.capture_state in ("armed", "capturing"):
        raise HardwareBusy("Stop the current capture before using SPI")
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
            raise HardwareError("The connected device has no external SPI")
        try:
            result = _run(device, request, cancel)
        except BaseException:
            try:
                device.external_spi_release()
            except Exception:       # the first error matters more
                log.warning("SPI pins were not released", exc_info=True)
            raise
        device.external_spi_release()
        return result
    finally:
        manager.release_accelerometer()


def _run(device, request: SpiTransferRequest,
         cancel: threading.Event) -> dict:
    sent = bytes.fromhex(request.data_hex)
    if cancel.is_set():
        raise HardwareBusy("Stopped: the board is being disconnected")
    try:
        received = device.external_spi_transfer(
            request.sclk_pin, sent, request.read_length,
            mosi_pin=request.mosi_pin, miso_pin=request.miso_pin,
            cs_pin=request.cs_pin, mode=request.mode,
            sclk_hz=request.clock_hz, fill=request.fill,
            lsb_first=request.bit_order == "lsb")
    except HardwareError:
        raise
    except Exception as exc:
        raise HardwareError(f"SPI transfer failed: {exc}") from exc
    label = lambda pin: None if pin is None else pin_label(pin)
    heard = received is not None
    return {
        "mock": bool(device.get_metadata().mock),
        "sclk": pin_label(request.sclk_pin),
        "mosi": label(request.mosi_pin),
        "miso": label(request.miso_pin),
        "cs": label(request.cs_pin),
        "mode": request.mode,
        "clock_hz": request.clock_hz,
        "bit_order": request.bit_order,
        "sent_hex": sent.hex(),
        "fill_hex": bytes([request.fill]).hex(),
        "read_length": request.read_length,
        "received_hex": received[:len(sent)].hex() if heard else None,
        "read_hex": received[len(sent):].hex() if heard else None,
        "hint": _hint(received),
        "warnings": _warnings(request),
    }
