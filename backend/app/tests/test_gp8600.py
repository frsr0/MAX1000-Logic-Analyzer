from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api import mil as mil_api
from app.hardware.base import HardwareError
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.mil import gp8600
from app.mil.gp8600 import Gp8600Request, run_gp8600


class FakeDevice:
    """Records frames; the analogue input follows the last output code."""

    def __init__(self, mode="6v", gain=1.0, nack_at=None):
        self.mode, self.gain, self.nack_at = mode, gain, nack_at
        self.frames = []
        self.code = 0

    def get_metadata(self):
        return SimpleNamespace(mock=False)

    def external_i2c_write(self, sda_pin, scl_pin, frame):
        assert (sda_pin, scl_pin) == (15, 16)
        self.frames.append(frame)
        if self.nack_at is not None and len(self.frames) - 1 in self.nack_at:
            return (False,) * len(frame)
        if len(frame) == 4:
            self.code = int.from_bytes(frame[2:], "little")
        return (True,) * len(frame)

    def measure_analog(self, adc_channel):
        assert adc_channel == 1
        value = self.code / 0xFFFF * gp8600.MODES[self.mode][1]
        return np.full(64, gp8600.expected_ain(self.mode, value) * self.gain)


ZERO = bytes([0xB0, 0x02, 0, 0])


def request(action, **over):
    return Gp8600Request(action=action, **over)


def test_probe_sends_only_the_address_and_off_writes_zero():
    device = FakeDevice()
    result = run_gp8600(device, request("probe"))
    assert device.frames == [b"\xb0"] and result["output_on"] is None
    result = run_gp8600(device, request("off"))
    assert device.frames[-1] == ZERO and result["output_on"] is False


def test_set_zeroes_around_the_range_change_and_leaves_the_output_on():
    device = FakeDevice()
    result = run_gp8600(device, request("set", value=3.0))
    assert device.frames == [ZERO, b"\xb0\x01\x10", ZERO, b"\xb0\x02\x00\x80"]
    assert result["passed"] and result["output_on"] is True
    assert result["steps"][0]["measured_value"] == pytest.approx(3.0, abs=0.01)

    device = FakeDevice()
    result = run_gp8600(device, request("set", value=1.0, read_back=False))
    step = result["steps"][0]
    assert step["measured_ain_v"] is None and step["passed"] is None
    assert step["expected_ain_v"] == pytest.approx(0.2544, abs=1e-4)


@pytest.mark.parametrize("mode,range_byte,top_v", [
    ("5v", 0x00, 1.2719), ("10v", 0x08, 2.5439), ("12v", 0x18, 3.0526),
    ("20ma", 0x04, 0.7508),
])
def test_sweep_checks_five_steps_and_ends_at_zero(mode, range_byte, top_v):
    device = FakeDevice(mode)
    result = run_gp8600(device, request(
        "sweep", mode=mode, shunt_fitted=mode == "20ma"))
    assert device.frames[1] == bytes([0xB0, 0x01, range_byte])
    assert device.frames[-1] == ZERO and result["output_on"] is False
    assert result["passed"] and len(result["steps"]) == 5
    assert result["steps"][-1]["expected_ain_v"] == pytest.approx(top_v, abs=1e-4)


@pytest.mark.parametrize("action", ["set", "sweep"])
def test_a_wrong_reading_stops_and_zeroes(action):
    device = FakeDevice(gain=0.5)
    result = run_gp8600(device, request(action, value=3.0))
    assert not result["passed"] and result["output_on"] is False
    assert device.frames[-1] == ZERO
    assert [s["passed"] for s in result["steps"]][-1] is False
    assert len(result["steps"]) == (2 if action == "sweep" else 1)


def test_a_reading_over_the_limit_zeroes_and_raises():
    device = FakeDevice("12v", gain=8.0)
    with pytest.raises(HardwareError, match="check the divider. Output set to zero"):
        run_gp8600(device, request("sweep", mode="12v"))
    assert device.frames[-1] == ZERO


def test_failures_say_whether_the_output_could_be_zeroed():
    # frames: zero, range, zero, output (NACK), zero
    device = FakeDevice(nack_at={3})
    with pytest.raises(HardwareError, match="No ACK.*Output set to zero"):
        run_gp8600(device, request("set", value=1.0))
    device = FakeDevice(nack_at={3, 4})
    with pytest.raises(HardwareError, match="could NOT be set to zero"):
        run_gp8600(device, request("set", value=1.0))

    device = FakeDevice()
    device.measure_analog = Mock(side_effect=KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        run_gp8600(device, request("sweep"))
    assert device.frames[-1] == ZERO


def test_transport_errors_and_unsupported_devices():
    device = FakeDevice()
    device.external_i2c_write = Mock(side_effect=OSError("FTDI read failed"))
    with pytest.raises(HardwareError, match="I2C write failed: FTDI read failed"):
        run_gp8600(device, request("probe"))
    device.external_i2c_write = Mock(side_effect=HardwareError("offline"))
    with pytest.raises(HardwareError, match="^offline$"):
        run_gp8600(device, request("probe"))
    bare = SimpleNamespace(get_metadata=lambda: SimpleNamespace(mock=False))
    with pytest.raises(HardwareError, match="does not support"):
        run_gp8600(bare, request("probe"))


def test_mock_device_simulates_the_readback():
    mock = SimpleNamespace(get_metadata=lambda: SimpleNamespace(mock=True))
    result = run_gp8600(mock, request("sweep", mode="10v"))
    assert result["mock"] and result["passed"]
    assert result["steps"][-1]["measured_value"] == pytest.approx(10, abs=0.01)


@pytest.mark.parametrize("over", [
    {"action": "probe", "sda_pin": 16},
    {"action": "set", "mode": "20ma"},
    {"action": "sweep", "mode": "12v", "shunt_fitted": True},
    {"action": "set", "mode": "5v", "value": 5.5},
    {"action": "set", "value": float("nan")},
    {"action": "probe", "address": 0x60},
])
def test_unsafe_requests_are_rejected(over):
    with pytest.raises(ValidationError):
        Gp8600Request(**over)


def test_route_guards_and_maps_errors():
    idle = (
        patch.object(mil_api, "require_control"),
        patch.object(mil_api.capture_manager, "capture_state", "idle"),
        patch.object(mil_api.capture_manager, "_accelerometer_reserved", False),
    )
    with idle[0], idle[1], idle[2]:
        with patch.object(mil_api.accelerometer, "status",
                          return_value={"running": True}):
            with pytest.raises(HTTPException) as raised:
                mil_api.mil_gp8600_run(request("probe"), "owner")
            assert raised.value.status_code == 409
        with patch.object(mil_api.accelerometer, "status",
                          return_value={"running": False}):
            with patch.object(mil_api.capture_manager, "require_device",
                              return_value=FakeDevice()):
                assert mil_api.mil_gp8600_run(request("probe"), "owner")["passed"]
            with patch.object(mil_api.capture_manager, "require_device",
                              side_effect=HardwareError("offline")):
                with pytest.raises(HTTPException) as raised:
                    mil_api.mil_gp8600_run(request("probe"), "owner")
                assert raised.value.status_code == 502


def test_adapter_write_and_measure():
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="not connected"):
        adapter.external_i2c_write(3, 4, b"\xb0")
    adapter._dev = Mock()
    adapter._dev.external_i2c_write.return_value = [True]
    assert adapter.external_i2c_write(3, 4, b"\xb0") == (True,)
    adapter._dev.external_i2c_prepare.assert_called_once_with(3, 4)
    with pytest.raises(HardwareError, match="different external"):
        adapter.external_i2c_write(3, 3, b"\xb0")
    adapter._dev.external_i2c_write.side_effect = RuntimeError("no start")
    with pytest.raises(HardwareError, match="no start"):
        adapter.external_i2c_write(3, 4, b"\xb0")

    with pytest.raises(HardwareError, match="ADC channel"):
        adapter.measure_analog(5)
    adapter.capture = Mock(return_value=SimpleNamespace(
        analog={"a2": np.ones(4), "a3": np.empty(0)}))
    assert len(adapter.measure_analog(2)) == 4
    for missing in (1, 3):
        with pytest.raises(HardwareError, match="no analog samples"):
            adapter.measure_analog(missing)
