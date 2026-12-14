import threading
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
from app.mcp import server as mcp_server
from app.mil.gp8600 import (Gp8600Pattern, Gp8600PatternRequest, Gp8600Request,
                            HardwareBusy, run_gp8600, run_when_free)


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


class LoopDevice(FakeDevice):
    """Also loops a pattern; the read-back is *trace_volts* (or follows it)."""

    def __init__(self, *args, trace_volts=None, running=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.trace_volts, self.running = trace_volts, running
        self.started = None
        self.stops = 0

    def generator_status(self):
        return SimpleNamespace(running=self.running)

    def start_i2c_pattern(self, sda_pin, scl_pin, frames, step_symbols, hz):
        self.started = (sda_pin, scl_pin, frames, step_symbols, hz)
        return hz * 0.999

    def stop_i2c_pattern(self):
        self.stops += 1

    def analog_trace(self, adc_channel, duration_s):
        self.asked = (adc_channel, duration_s)
        if self.trace_volts is not None:
            return self.trace_volts, 1000.0
        return np.repeat([0.0, 1.0], 900), 900.0


class Manager:
    def __init__(self, device, free=True):
        self.device, self.free, self.stop = device, free, None

    def require_device(self):
        return self.device

    def reserve_accelerometer(self, owner, stop=None):
        if not self.free:
            return False
        self.free, self.stop = False, stop
        return True

    def release_accelerometer(self):
        self.free = True


def pattern_request(**over):
    over.setdefault("preset", None if "values" in over else "sine")
    return Gp8600PatternRequest(**over)


def test_presets_fill_six_values_between_low_and_high():
    assert pattern_request(mode="10v").values == [0, 2.5, 7.5, 10, 7.5, 2.5]
    assert pattern_request(preset="square", low=1, high=3).values == [1, 1, 1, 3, 3, 3]
    assert pattern_request(values=[0, 1, 2, 3, 4, 5]).values == [0, 1, 2, 3, 4, 5]
    assert gp8600.MAX_PATTERN_HZ == 396
    assert gp8600.PATTERN_POINTS * gp8600.STEP_SYMBOLS <= 1024


@pytest.mark.parametrize("over", [
    {"values": [1] * 5},
    {"values": [1] * 7},
    {"values": [0, 0, 0, 0, 0, 6.5]},
    {"values": [-1, 0, 0, 0, 0, 0]},
    {"values": [float("nan")] * 6},
    {"values": [1] * 6, "preset": "sine"},
    {"preset": None},
    {"preset": "noise"},
    {"high": 7},
    {"frequency_hz": 397},
    {"frequency_hz": 0.05},
    {"mode": "20ma"},
    {"shunt_fitted": True},
    {"sda_pin": 16},
])
def test_unsafe_patterns_are_rejected(over):
    with pytest.raises(ValidationError):
        pattern_request(**over)


def test_pattern_loops_six_writes_and_stop_zeroes_the_output():
    device = LoopDevice()
    manager = Manager(device)
    pattern = Gp8600Pattern(manager)
    assert pattern.status()["running"] is False
    assert pattern.stop()["running"] is False       # safe when idle
    with pytest.raises(HardwareBusy, match="No pattern"):
        pattern.trace()

    status = pattern.start(pattern_request(
        values=[0, 1, 2, 3, 4, 6], frequency_hz=50))
    sda, scl, frames, step_symbols, hz = device.started
    assert (sda, scl, step_symbols, hz) == (15, 16, gp8600.STEP_SYMBOLS, 50)
    assert frames[0] == ZERO and frames[-1] == bytes([0xB0, 0x02, 0xFF, 0xFF])
    assert len(frames) == 6
    assert status["running"] and status["values"] == [0, 1, 2, 3, 4, 6]
    assert status["actual_frequency_hz"] == pytest.approx(49.95)
    assert manager.free is False and manager.stop == pattern.stop

    trace = pattern.trace()
    assert device.asked == (1, pytest.approx(2 / 49.95))
    assert len(trace["values"]) == 600 and trace["sample_rate"] == 300
    assert trace["duration_s"] == 2 and trace["note"] == ""

    # starting again replaces the running pattern
    pattern.start(pattern_request(preset="pulse"))
    assert device.stops == 1
    assert pattern.stop()["running"] is False
    assert device.stops == 2 and device.frames[-1] == ZERO and manager.free


def test_a_flat_read_back_is_flagged():
    device = LoopDevice(trace_volts=np.zeros(500))
    pattern = Gp8600Pattern(Manager(device))
    pattern.start(pattern_request(frequency_hz=50))
    assert "stays at zero" in pattern.trace()["note"]
    # too short a window to have seen a high step: say nothing
    device.trace_volts = np.zeros(10)
    pattern.start(pattern_request(frequency_hz=1))
    trace = pattern.trace()
    assert trace["note"] == "" and device.asked[1] == pytest.approx(2, rel=0.01)
    pattern.start(pattern_request(frequency_hz=0.1))
    pattern.trace()
    assert device.asked[1] == gp8600.TRACE_MAX_S
    pattern.stop()


def test_mock_pattern_simulates_the_loop():
    mock = SimpleNamespace(get_metadata=lambda: SimpleNamespace(mock=True))
    pattern = Gp8600Pattern(Manager(mock))
    status = pattern.start(pattern_request(mode="10v", frequency_hz=2))
    assert status["mock"] and status["actual_frequency_hz"] == 2
    trace = pattern.trace()
    assert trace["mock"] and trace["max"] == 10 and trace["duration_s"] == 1
    assert pattern.stop()["running"] is False


def test_a_pattern_that_cannot_start_leaves_the_hardware_free():
    busy = Manager(LoopDevice(), free=False)
    with pytest.raises(HardwareBusy, match="hardware is busy"):
        Gp8600Pattern(busy).start(pattern_request())

    for device, message in (
            (LoopDevice(running=True), "signal generator"),
            (FakeDevice(), "cannot loop"),
            (LoopDevice(nack_at={0}), "No ACK")):
        manager = Manager(device)
        pattern = Gp8600Pattern(manager)
        with pytest.raises(HardwareError, match=message):
            pattern.start(pattern_request())
        assert manager.free and not pattern.running

    device = LoopDevice()
    device.start_i2c_pattern = Mock(side_effect=HardwareError("did not start"))
    manager = Manager(device)
    with pytest.raises(HardwareError, match="did not start Output set to zero"):
        Gp8600Pattern(manager).start(pattern_request())
    assert manager.free and device.frames[-1] == ZERO


def test_a_failed_read_back_stops_the_pattern():
    device = LoopDevice()
    manager = Manager(device)
    pattern = Gp8600Pattern(manager)
    pattern.start(pattern_request())
    device.analog_trace = Mock(side_effect=HardwareError("capture timed out."))
    with pytest.raises(HardwareError, match="The pattern was stopped"):
        pattern.trace()
    assert not pattern.running and manager.free and device.frames[-1] == ZERO


def test_stop_says_when_the_output_could_not_be_zeroed():
    device = LoopDevice()
    manager = Manager(device)
    pattern = Gp8600Pattern(manager)
    pattern.start(pattern_request())
    device.external_i2c_write = Mock(side_effect=OSError("unplugged"))
    with pytest.raises(HardwareError, match="could NOT be set to zero"):
        pattern.stop()
    assert manager.free and not pattern.running


def test_run_when_free_guards_and_off_stops_the_pattern():
    manager = SimpleNamespace(
        capture_state="capturing", _accelerometer_reserved=False,
        hardware_owner="The monitor", _cap_lock=threading.Lock(),
        require_device=lambda: FakeDevice())
    with pytest.raises(HardwareBusy, match="current capture"):
        run_when_free(manager, request("probe"))
    manager.capture_state, manager._accelerometer_reserved = "idle", True
    with pytest.raises(HardwareBusy, match="The monitor is using"):
        run_when_free(manager, request("probe"))
    manager._accelerometer_reserved = False
    with patch.object(gp8600.gp8600_pattern, "stop") as stop:
        assert run_when_free(manager, request("off"))["passed"]
        stop.assert_called_once_with()


def test_pattern_routes_and_a_real_disconnect():
    mil = mil_api
    manager = mil.capture_manager
    device = LoopDevice()
    body = pattern_request()
    with patch.object(mil, "require_control"), \
            patch.object(manager, "require_device", return_value=device), \
            patch.object(mil.accelerometer, "status",
                         return_value={"running": False}):
        assert mil.mil_gp8600_status()["running"] is False
        with pytest.raises(HTTPException) as raised:
            mil.mil_gp8600_pattern_trace("owner")
        assert raised.value.status_code == 409
        try:
            assert mil.mil_gp8600_pattern_start(body, "owner")["running"]
            assert manager.hardware_owner == gp8600.OWNER
            assert mil.mil_gp8600_pattern_trace("owner")["max"] > 0
            # anything else that wants the board is told who has it
            with pytest.raises(HTTPException) as raised:
                mil.mil_gp8600_run(request("set"), "owner")
            assert raised.value.status_code == 409
            assert gp8600.OWNER in raised.value.detail
            with pytest.raises(HardwareError, match="signal generator"):
                manager.check_generator_free()
        finally:
            assert mil.mil_gp8600_pattern_stop("owner")["running"] is False
        assert manager.hardware_owner is None
        with patch.object(mil.accelerometer, "status",
                          return_value={"running": True}):
            with pytest.raises(HTTPException) as raised:
                mil.mil_gp8600_pattern_start(body, "owner")
            assert raised.value.status_code == 409


def test_mcp_covers_the_app():
    device = LoopDevice()
    manager = mcp_server.capture_manager
    with patch.object(mcp_server, "_claim_control") as claim, \
            patch.object(manager, "require_device", return_value=device):
        assert mcp_server.gp8600_run("probe")["passed"]
        assert mcp_server.gp8600_status()["presets"]["sine"]
        try:
            assert mcp_server.gp8600_pattern_start(
                preset="triangle", frequency_hz=10)["running"]
            assert mcp_server.gp8600_status()["running"]
            assert mcp_server.gp8600_pattern_read()["values"]
        finally:
            assert mcp_server.gp8600_pattern_stop()["running"] is False
        assert mcp_server.gp8600_run("set", value=1.0)["output_on"]
        assert claim.call_count == 5
    with patch.object(mcp_server, "_claim_control"):
        with pytest.raises(Exception, match="shunt"):
            mcp_server.gp8600_run("set", mode="20ma")


def test_adapter_loops_the_pattern_and_reads_it_back():
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="not connected"):
        adapter.start_i2c_pattern(15, 16, [ZERO], 168, 10)
    with pytest.raises(HardwareError, match="not connected"):
        adapter.analog_trace(1, 0.1)
    adapter.stop_i2c_pattern()      # nothing to stop
    with pytest.raises(HardwareError, match="ADC channel"):
        adapter.analog_trace(5, 0.1)

    driver = Mock()
    driver.sys_clk = 99_000_000
    driver.image_generation = 8
    driver.pkt.get_status.return_value = {"gen_busy": True}
    driver._live_gen = {"div": 9820}
    adapter._dev = driver
    rate = adapter.start_i2c_pattern(15, 16, [ZERO] * 6, 168, 10)
    assert rate == pytest.approx(99e6 / 9821.25 / 1008)
    packed, symbol_rate = driver.set_live_gen.call_args.args
    assert len(packed) == 252 and symbol_rate == 10 * 1008
    assert driver.set_live_gen.call_args.kwargs == {
        "tx_pin": 15, "scl_pin": 16, "proto": 1}
    driver.external_i2c_prepare.assert_called_once_with(15, 16)

    for pins in ((15, 15), (23, 1), (1, -1)):
        with pytest.raises(HardwareError, match="different external"):
            adapter.start_i2c_pattern(*pins, [ZERO], 168, 10)
    with pytest.raises(HardwareError, match="does not fit"):
        adapter.start_i2c_pattern(15, 16, [ZERO], 100, 10)
    driver.pkt.get_status.return_value = {"gen_busy": False}
    with pytest.raises(HardwareError, match="did not start"):
        adapter.start_i2c_pattern(15, 16, [ZERO], 168, 10)
    driver.set_live_gen.side_effect = ValueError("too slow")
    with pytest.raises(HardwareError, match="too slow"):
        adapter.start_i2c_pattern(15, 16, [ZERO], 168, 10)
    assert driver.clear_live_gen.call_count == 2
    adapter.stop_i2c_pattern()
    assert driver.clear_live_gen.call_count == 3

    adapter.capture = Mock(return_value=SimpleNamespace(
        analog={"a1": np.ones(8)}, sample_rate=1938.0))
    samples, rate = adapter.analog_trace(1, 1.0)
    settings = adapter.capture.call_args.args[0]
    assert (settings.mode, rate) == ("mixed", 1938.0) and len(samples) == 8
    assert settings.sample_rate == pytest.approx(992_080 / 2 / 256)
    with pytest.raises(HardwareError, match="no analog samples"):
        adapter.analog_trace(3, 0.01)
    assert adapter.capture.call_args.args[0].mode == "analog_all"
