"""The MCP4725's EEPROM: the value its output shows at every power-up.

Microchip DS22039D: command 011 (section 6.1.3) loads the DAC register and
writes the EEPROM; RDY/BSY reads 0 until it has finished (typically 25 ms,
at most 50 ms); the EEPROM endures 1 million writes at 25 C.

One request sends at most one EEPROM command and never repeats it, whatever
happens. Nothing else in the app sends this command.
"""
from __future__ import annotations

import time
from typing import Literal

from pydantic import Field, StrictBool

from ..hardware.base import HardwareError
from .i2c_tool import _bus
from .mcp4725 import Mcp4725Route

OWNER = "The DAC EEPROM"
POWER_DOWN = ("normal", "1k", "100k", "500k")     # PD1:PD0, resistor to ground
READY_TIMEOUT_S = 0.5       # ten times the datasheet maximum
READY_POLL_S = 0.005
ENDURANCE_WRITES = 1_000_000
VDD = 3.3
_UNKNOWN = ("The stored value is unknown: read it before relying on it. "
            "The write was not repeated.")


class NotConfirmed(ValueError):
    pass


class Mcp4725EepromRequest(Mcp4725Route):
    code: int = Field(ge=0, le=4095)
    power_down: Literal["normal", "1k", "100k", "500k"] = "normal"
    confirm: StrictBool = False


def _value(code: int, power_down: int) -> dict:
    """What a code and power-down setting put on VOUT (3.3 V supply)."""
    return {"code": code, "power_down": POWER_DOWN[power_down],
            "voltage_v": round(VDD * code / 4096, 4) if not power_down else 0.0}


def _read(bus, address: int) -> dict:
    """The five bytes of a read: status, DAC register and EEPROM."""
    data, acks = bus.call("external_i2c_read", b"", 5, address)
    if data is None or not all(acks):
        raise HardwareError(f"No answer from the DAC at 0x{address:02x}")
    return {
        "ready": bool(data[0] & 0x80),
        "dac": _value((data[1] << 4) | (data[2] >> 4), (data[0] >> 1) & 3),
        "eeprom": _value(((data[3] & 0x0F) << 8) | data[4],
                         (data[3] >> 5) & 3),
    }


def read_eeprom(manager, route: Mcp4725Route) -> dict:
    with _bus(manager, route, OWNER, wait=False) as bus:
        bus.check_lines()
        return bus.result(address=route.address, **_read(bus, route.address))


def write_eeprom(manager, request: Mcp4725EepromRequest,
                 clock=time.monotonic, sleep=time.sleep) -> dict:
    if not request.confirm:
        raise NotConfirmed(
            "Writing the EEPROM changes what the output shows at every "
            "power-up: send confirm=true")
    address, code = request.address, request.code
    power_down = POWER_DOWN.index(request.power_down)
    frame = bytes([address << 1, 0x60 | (power_down << 1), code >> 4,
                   (code & 0x0F) << 4])
    # wait=False: a running waveform or DAC test is a refusal, not a queue.
    with _bus(manager, request, OWNER, wait=False) as bus:
        bus.check_lines()
        before = _read(bus, address)
        if not before["ready"]:
            raise HardwareError("The DAC is still writing its EEPROM. "
                                "Nothing was sent.")
        try:
            acks = bus.call("external_i2c_write", frame)
        except HardwareError as exc:
            raise HardwareError(f"The EEPROM write was sent but its reply was "
                                f"lost ({exc}). {_UNKNOWN}") from exc
        if not all(acks):
            raise HardwareError(
                f"The DAC did not acknowledge the EEPROM write. {_UNKNOWN}")
        deadline = clock() + READY_TIMEOUT_S
        while True:
            try:
                after = _read(bus, address)
            except HardwareError as exc:
                raise HardwareError(f"Lost contact after the EEPROM write "
                                    f"({exc}). {_UNKNOWN}") from exc
            if after["ready"]:
                break
            if clock() >= deadline:
                raise HardwareError(
                    f"The DAC was still busy {READY_TIMEOUT_S:g} s after the "
                    f"EEPROM write. {_UNKNOWN}")
            sleep(READY_POLL_S)
        wanted = (code, request.power_down)
        for name, label in (("eeprom", "EEPROM"), ("dac", "DAC register")):
            held = (after[name]["code"], after[name]["power_down"])
            if held != wanted:
                raise HardwareError(
                    f"The {label} reads code {held[0]} ({held[1]}) after "
                    f"writing code {code} ({request.power_down}). The write "
                    "was not repeated.")
        return bus.result(address=address, previous=before["eeprom"], **after)
