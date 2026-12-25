"""Saving the MCP4725's power-up value: one command per action, never retried."""
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api import mil as mil_api
from app.capture.capture_manager import CaptureManager
from app.hardware.base import HardwareError
from app.hardware.mock_device import MockDevice
from app.mil import mcp4725_eeprom as eeprom
from app.mil.gp8600 import HardwareBusy
from app.mil.mcp4725 import Mcp4725Route

ROUTE = Mcp4725Route()


class Device(MockDevice):
    """The mock DAC, counting what goes on the wire and able to fail."""

    def __init__(self):
        super().__init__()
        self.writes, self.reads = [], 0
        self.busy_reads = 0         # reads after a write that say busy
        self.write_error = None
        self.acks = None
        self.lose_after_write = False
        self.ignore_write = False

    def external_i2c_line_check(self, sda_pin, scl_pin, speed=None):
        return True, True

    def external_i2c_write(self, sda_pin, scl_pin, frame, speed=None):
        self.writes.append(bytes(frame))
        if self.write_error:
            raise self.write_error
        if self.ignore_write:
            return (True,) * len(frame)
        acks = super().external_i2c_write(sda_pin, scl_pin, frame)
        return self.acks or acks

    def external_i2c_read(self, sda_pin, scl_pin, write_frame, read_len,
                          address, speed=None):
        self.reads += 1
        if self.lose_after_write and self.writes:
            return None, (False,)
        data, acks = super().external_i2c_read(
            sda_pin, scl_pin, write_frame, read_len, address)
        if self.writes and self.busy_reads:
            self.busy_reads -= 1
            data = bytes([data[0] & 0x7F]) + data[1:]
        return data, acks


class Manager(CaptureManager):
    def __init__(self, device):
        super().__init__(Mock())
        self.device = device

    def require_device(self):
        return self.device


class Clock:
    def __init__(self):
        self.now, self.waits = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


def request(**kwargs):
    return eeprom.Mcp4725EepromRequest(
        **{"code": 0xABC, "confirm": True, **kwargs})


def write(device, req=None, clock=None):
    clock = clock or Clock()
    return eeprom.write_eeprom(Manager(device), req or request(),
                               clock=clock, sleep=clock.sleep)


def test_one_write_command_then_both_values_are_read_back():
    device = Device()
    device.busy_reads = 3
    clock = Clock()
    result = write(device, request(power_down="100k"), clock)
    assert device.writes == [bytes([0xC0, 0x64, 0xAB, 0xC0])]
    assert clock.waits == [eeprom.READY_POLL_S] * 3
    stored = {"code": 0xABC, "power_down": "100k", "voltage_v": 0.0}
    assert result["eeprom"] == result["dac"] == stored
    assert result["previous"] == {"code": 0x800, "power_down": "normal",
                                  "voltage_v": 1.65}
    assert result["ready"] and result["mock"] and result["address"] == 0x60


def test_the_stored_value_is_shown_without_writing():
    device = Device()
    result = eeprom.read_eeprom(Manager(device), ROUTE)
    assert result["eeprom"]["code"] == 0x800
    assert result["eeprom"]["voltage_v"] == 1.65 and not device.writes


@pytest.mark.parametrize("confirm", [False, None])
def test_nothing_is_sent_without_confirm(confirm):
    device = Device()
    kwargs = {} if confirm is None else {"confirm": confirm}
    req = eeprom.Mcp4725EepromRequest(code=1, **kwargs)
    with pytest.raises(eeprom.NotConfirmed):
        write(device, req)
    assert not device.writes and not device.reads


@pytest.mark.parametrize("bad", [
    {"code": 4096}, {"code": -1}, {"power_down": "off"}, {"confirm": "yes"}])
def test_bad_requests(bad):
    with pytest.raises(ValidationError):
        request(**bad)


def test_busy_forever_times_out_after_one_write():
    device = Device()
    device.busy_reads = 10_000
    clock = Clock()
    with pytest.raises(HardwareError, match="still busy.*unknown"):
        write(device, clock=clock)
    assert len(device.writes) == 1
    assert clock.now == pytest.approx(eeprom.READY_TIMEOUT_S, abs=0.01)


def test_a_dac_still_writing_gets_nothing():
    device = Device()
    device.external_i2c_read = lambda *a, **k: (bytes(5), (True,))
    with pytest.raises(HardwareError, match="Nothing was sent"):
        write(device)
    assert not device.writes


def test_no_answer_sends_nothing():
    device = Device()
    with pytest.raises(HardwareError, match="No answer"):
        write(device, request(sda_pin=15, scl_pin=16))
    assert not device.writes


@pytest.mark.parametrize("field,value,message", [
    ("acks", (True, True, False, False), "did not acknowledge.*unknown"),
    ("write_error", OSError("USB gone"), "reply was lost.*USB gone"),
    ("lose_after_write", True, "Lost contact.*unknown"),
    ("ignore_write", True, "EEPROM reads code 2048"),
])
def test_a_failed_write_is_reported_and_never_repeated(field, value, message):
    device = Device()
    setattr(device, field, value)
    with pytest.raises(HardwareError, match=message):
        write(device)
    assert len(device.writes) == 1


def test_a_waveform_or_another_owner_refuses_the_write_without_waiting():
    device = Device()
    manager = Manager(device)
    with manager._cap_lock:     # held for a whole waveform run
        with pytest.raises(HardwareBusy):
            eeprom.write_eeprom(manager, request())
    manager.reserve_accelerometer("The DAC pattern")
    with pytest.raises(HardwareBusy, match="DAC pattern"):
        eeprom.write_eeprom(manager, request())
    assert not device.writes and not device.reads


def test_routes_need_control_confirm_and_an_idle_sensor():
    device = Device()
    manager = mil_api.capture_manager
    idle = patch.object(mil_api.accelerometer, "status",
                        return_value={"running": False})
    with idle, patch.object(manager, "require_device", return_value=device), \
            patch.object(mil_api, "require_control") as control:
        assert mil_api.mil_mcp4725_eeprom_read(ROUTE, "me")["eeprom"]
        assert mil_api.mil_mcp4725_eeprom_write(request(), "me")["eeprom"]
        assert control.call_count == 2
        with pytest.raises(HTTPException) as raised:
            mil_api.mil_mcp4725_eeprom_write(request(confirm=False), "me")
        assert raised.value.status_code == 403
        assert len(device.writes) == 1
    with patch.object(mil_api.accelerometer, "status",
                      return_value={"running": True}), \
            patch.object(mil_api, "require_control"):
        with pytest.raises(HTTPException) as raised:
            mil_api.mil_mcp4725_eeprom_write(request(), "me")
        assert raised.value.status_code == 409


def test_the_mock_dac_follows_the_other_write_commands():
    device = MockDevice()
    device.external_i2c_write(5, 4, bytes([0xC0, 0x40, 0x12, 0x30]))
    assert device._dac == [0x123, 0] and device._dac_eeprom == [0x800, 0]
    device.external_i2c_write(5, 4, bytes([0xC0, 0x0F, 0xFF]))
    assert device._dac == [0xFFF, 0]
    assert device.external_i2c_write(5, 4, bytes([0xC0])) == (True,)
