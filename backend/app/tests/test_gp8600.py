import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api import devices as devices_api
from app.api import diagnostics as diagnostics_api
from app.api import mil as mil_api
from app.generator.controller import loopback_self_test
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
    """Also loops a pattern."""

    def __init__(self, *args, running=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.running = running
        self.started = None
        self.stops = 0

    def generator_status(self):
        return SimpleNamespace(running=self.running)

    def start_i2c_pattern(self, sda_pin, scl_pin, frames, step_symbols, hz):
        self.started = (sda_pin, scl_pin, frames, step_symbols, hz)
        return hz * 0.999

    def stop_i2c_pattern(self):
        self.stops += 1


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

    status = pattern.start(pattern_request(
        values=[0, 1, 2, 3, 4, 6], frequency_hz=50))
    sda, scl, frames, step_symbols, hz = device.started
    assert (sda, scl, step_symbols, hz) == (15, 16, gp8600.STEP_SYMBOLS, 50)
    assert frames[0] == ZERO and frames[-1] == bytes([0xB0, 0x02, 0xFF, 0xFF])
    assert len(frames) == 6
    assert status["running"] and status["values"] == [0, 1, 2, 3, 4, 6]
    assert status["actual_frequency_hz"] == pytest.approx(49.95)
    assert manager.free is False and manager.stop == pattern.stop

    # starting again replaces the running pattern
    pattern.start(pattern_request(preset="pulse"))
    assert device.stops == 1
    assert pattern.stop()["running"] is False
    assert device.stops == 2 and device.frames[-1] == ZERO and manager.free


def test_mock_pattern_simulates_the_loop():
    mock = SimpleNamespace(get_metadata=lambda: SimpleNamespace(mock=True))
    pattern = Gp8600Pattern(Manager(mock))
    status = pattern.start(pattern_request(mode="10v", frequency_hz=2))
    assert status["mock"] and status["actual_frequency_hz"] == 2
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


def test_stop_says_when_the_output_could_not_be_zeroed():
    device = LoopDevice()
    manager = Manager(device)
    pattern = Gp8600Pattern(manager)
    pattern.start(pattern_request())
    device.external_i2c_write = Mock(side_effect=OSError("unplugged"))
    with pytest.raises(HardwareError, match="could NOT be set to zero"):
        pattern.stop()
    assert manager.free and not pattern.running


def test_a_pattern_cut_off_still_zeroes_the_output():
    device = LoopDevice()
    manager = Manager(device)
    pattern = Gp8600Pattern(manager)
    pattern.start(pattern_request())
    device.stop_i2c_pattern = Mock(side_effect=HardwareError("was cut off."))
    with pytest.raises(HardwareError, match="was cut off"):
        pattern.stop()
    assert device.frames[-1] == ZERO and manager.free and not pattern.running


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
        try:
            assert mil.mil_gp8600_pattern_start(body, "owner")["running"]
            assert manager.hardware_owner == gp8600.OWNER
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
        finally:
            assert mcp_server.gp8600_pattern_stop()["running"] is False
        assert mcp_server.gp8600_run("set", value=1.0)["output_on"]
        assert claim.call_count == 4
    with patch.object(mcp_server, "_claim_control"):
        with pytest.raises(Exception, match="shunt"):
            mcp_server.gp8600_run("set", mode="20ma")


def test_adapter_loops_the_pattern():
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="not connected"):
        adapter.start_i2c_pattern(15, 16, [ZERO], 168, 10)
    adapter.stop_i2c_pattern()      # nothing to stop

    driver = Mock()
    driver.sys_clk = 99_000_000
    driver.pkt.get_status.return_value = {"gen_busy": True}
    driver._live_gen = {"div": 9820}
    driver.graceful_stop = True
    driver.finish_live_gen.return_value = True
    adapter._dev = driver
    rate = adapter.start_i2c_pattern(15, 16, [ZERO] * 6, 168, 10)
    assert rate == pytest.approx(99e6 / 9821.25 / 1008)
    packed, symbol_rate = driver.set_live_gen.call_args.args
    assert len(packed) == 252 and symbol_rate == 10 * 1008
    assert driver.set_live_gen.call_args.kwargs == {
        "tx_pin": 15, "scl_pin": 16, "proto": 1, "hold": True}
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
    driver.finish_live_gen.assert_called_once_with(400_000)
    driver.finish_live_gen.return_value = False
    with pytest.raises(HardwareError, match="cut off"):
        adapter.stop_i2c_pattern()
    driver.graceful_stop = False
    with pytest.raises(HardwareError, match="generation 11"):
        adapter.start_i2c_pattern(15, 16, [ZERO], 168, 10)


def test_nothing_else_may_interrupt_a_running_pattern():
    manager = mil_api.capture_manager
    with patch.object(devices_api, "require_control"), \
            patch.object(diagnostics_api, "require_control"), \
            patch.object(manager, "require_device", return_value=LoopDevice()):
        gp8600.gp8600_pattern.start(pattern_request())
        try:
            for call in (devices_api.device_self_test,
                         diagnostics_api.run_self_test):
                with pytest.raises(HTTPException) as raised:
                    call("owner")
                assert raised.value.status_code == 409
            with patch.object(manager, "device_kind", "hardware"), \
                    pytest.raises(HTTPException) as raised:
                diagnostics_api.live_accel_session("owner")
            assert raised.value.status_code == 409
            with pytest.raises(HardwareError, match="signal generator"):
                loopback_self_test(manager, None, 1_000_000, 8)
        finally:
            gp8600.gp8600_pattern.stop()


class TraceDevice(LoopDevice):
    volts = 0.5

    def analog_trace(self, adc_channel, duration_s):
        self.traced = (adc_channel, duration_s)
        return np.full(2016, self.volts), 10_000.0


def scope_request(**over):
    return gp8600.Gp8600ScopeRequest(**{"mode": "10v", **over})


def test_live_view_samples_with_and_without_a_loop():
    device = TraceDevice()
    manager = Manager(device)
    pattern = Gp8600Pattern(manager)
    result = pattern.scope(scope_request(adc_channel=2, window_s=0.2))
    assert device.traced == (2, 0.2) and manager.free
    assert result["running"] is False and result["loop_frequency_hz"] is None
    assert result["duration_s"] == pytest.approx(0.2)
    assert len(result["values"]) == 500 and result["warning"] is None
    assert result["values"][0] == pytest.approx(
        0.5 / gp8600.expected_ain("10v", 1.0), abs=0.001)

    pattern.start(pattern_request(mode="10v", frequency_hz=50))
    device.volts = 3.3
    result = pattern.scope(scope_request())
    assert result["running"] and result["loop_frequency_hz"] == 50
    assert "check the divider" in result["warning"]
    assert device.stops == 0 and not manager.free    # the loop was left alone
    pattern.stop()


def test_live_view_waits_its_turn_and_needs_an_input():
    with pytest.raises(HardwareBusy, match="busy"):
        Gp8600Pattern(Manager(TraceDevice(), free=False)).scope(scope_request())
    device = TraceDevice()
    device.generator_status = lambda: SimpleNamespace(running=True)
    manager = Manager(device)
    with pytest.raises(HardwareBusy, match="signal generator"):
        Gp8600Pattern(manager).scope(scope_request())
    assert manager.free
    with pytest.raises(HardwareError, match="no analogue input"):
        Gp8600Pattern(Manager(LoopDevice())).scope(scope_request())


@pytest.mark.parametrize("samples,rate", [([], 10_000.0), ([0.5] * 40, 0.0),
                                          ([0.5] * 40, -1.0)])
def test_live_view_with_no_samples_or_no_rate_is_a_hardware_error(samples, rate):
    device = TraceDevice()
    device.analog_trace = lambda channel, window: (np.array(samples), rate)
    manager = Manager(device)
    with pytest.raises(HardwareError, match="no samples"):
        Gp8600Pattern(manager).scope(scope_request())
    assert manager.free
    with patch.object(gp8600.gp8600_pattern, "scope",
                      side_effect=HardwareError("no samples")):
        with pytest.raises(HTTPException) as raised:
            mil_api.mil_gp8600_scope(scope_request())
    assert raised.value.status_code == 502


def test_live_view_of_the_mock_draws_the_loop():
    device = LoopDevice()
    device.get_metadata = lambda: SimpleNamespace(mock=True)
    pattern = Gp8600Pattern(Manager(device))
    assert pattern.scope(scope_request())["values"] == [0.0] * 200
    pattern.start(pattern_request(mode="10v", values=[0, 2, 4, 6, 8, 10]))
    result = pattern.scope(scope_request(window_s=1.0))
    assert (min(result["values"]), max(result["values"])) == (0.0, 10.0)
    pattern.stop()


def test_live_view_and_safe_stop_routes_need_no_control_lock():
    with patch.object(gp8600.gp8600_pattern, "scope",
                      return_value={"values": [1]}) as scope:
        assert mil_api.mil_gp8600_scope(scope_request()) == {"values": [1]}
        scope.assert_called_once()
    assert mil_api.mil_safe_stop()["running"] is False


def test_live_view_over_mcp():
    with patch.object(gp8600.gp8600_pattern, "scope",
                      return_value={"values": [1]}) as scope:
        assert mcp_server.gp8600_waveform(mode="10v", adc_channel=3) == {"values": [1]}
    assert scope.call_args.args[0].adc_channel == 3


def test_adapter_analog_trace():
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="ADC channel"):
        adapter.analog_trace(5, 0.1)
    with pytest.raises(HardwareError, match="not connected"):
        adapter.analog_trace(1, 0.1)
    adapter._dev = Mock()
    adapter._dev.image_generation = 11
    adapter.capture = Mock(return_value=SimpleNamespace(
        sample_rate=1000.0, analog={"a1": np.ones(8), "a3": np.ones(8)}))
    with patch("app.hardware.existing_host_adapter.scan_frame_rate_hz",
               return_value=300_000.0), \
            patch("app.hardware.existing_host_adapter.packed_lane_rate_hz",
                  return_value=250_000.0):
        volts, rate = adapter.analog_trace(1, 0.5)
        settings = adapter.capture.call_args.args[0]
        assert settings.mode == "mixed" and rate == 1000.0 and len(volts) == 8
        assert settings.num_samples == pytest.approx(1000, rel=0.02)
        adapter._dev.image_generation = 6      # no frame decimation
        adapter.analog_trace(3, 2.0)
        settings = adapter.capture.call_args.args[0]
        assert settings.mode == "analog_all" and settings.num_samples == 5000
        with pytest.raises(HardwareError, match="no analog samples"):
            adapter.analog_trace(2, 0.5)


@pytest.mark.parametrize("orphan", [True, False])
def test_connecting_finishes_an_abandoned_loop_before_resetting(orphan):
    adapter = ExistingHostAdapter()
    adapter._dev = Mock()
    adapter._dev.finish_orphan_loop.return_value = orphan
    adapter._reset_after_connect()
    names = [c[0] for c in adapter._dev.method_calls]
    assert names.index("finish_orphan_loop") < names.index("reset")


def test_live_view_watches_a_sweep_between_its_writes():
    device = TraceDevice()
    pattern = Gp8600Pattern(Manager(device))
    seen = []

    def watch(*_):
        if pattern._run is not None and not seen:
            # from another thread, as the server would: it must not wait for
            # the sweep to end, nor run while a write is on the bus
            thread = threading.Thread(target=lambda: seen.append(
                pattern.scope(scope_request(adc_channel=1))))
            thread.start()
            thread.join(2)

    with patch.object(gp8600.time, "sleep", watch):
        pattern._viewed = gp8600.time.monotonic()
        pattern.run(device, Gp8600Request(action="sweep", mode="10v",
                                          read_back=False))
    assert seen and seen[0]["running"] is False and pattern._run is None


def test_a_sweep_holds_its_steps_only_while_watched():
    pattern = Gp8600Pattern(Manager(TraceDevice()))
    with patch.object(gp8600.time, "sleep") as sleep:
        pattern.hold_step()
        sleep.assert_not_called()
        pattern.scope(scope_request())
        pattern.hold_step()
        sleep.assert_called_once_with(gp8600.WATCHED_STEP_S)


def test_an_input_is_confirmed_by_a_passing_read_back():
    pattern = Gp8600Pattern(Manager(TraceDevice()))
    request = Gp8600Request(action="set", mode="10v", value=5, adc_channel=2)

    def note(passed, *steps):
        pattern._note_wiring(request, {"passed": passed, "steps": [
            {"value": v, "passed": p} for v, p in steps]})

    note(True, (5, None))           # nothing read back
    note(True, (0, True))           # zero proves nothing
    assert pattern.confirmed == set()
    assert pattern.scope(scope_request(adc_channel=2))["input_confirmed"] is False
    note(True, (0, True), (5, True))
    assert pattern.scope(scope_request(adc_channel=2))["input_confirmed"] is True
    note(False, (5, False))
    assert pattern.confirmed == set()


def test_live_view_waits_for_a_busy_pattern_lock():
    pattern = Gp8600Pattern(Manager(TraceDevice()))
    seen = []
    with pattern._lock:
        thread = threading.Thread(
            target=lambda: seen.append(pattern.scope(scope_request())))
        thread.start()
        thread.join(0.1)
        assert not seen
    thread.join(2)
    assert seen


@pytest.mark.parametrize("channel", [3, 4])
@pytest.mark.parametrize("window,rate,samples", [
    (0.005, 992_080 / 5, 992),      # the shortest window the scope asks for
    (0.01, 992_080 / 10, 992),
    (1.0, 992_080 / 256, 3875),     # decimation stops at one frame in 256
    (2.0, 992_080 / 256, 7750),     # the longest window
])
def test_adapter_analog_trace_of_inputs_3_and_4_decimates_one_channel(
        channel, window, rate, samples):
    adapter = ExistingHostAdapter()
    adapter._dev = Mock()
    adapter._dev.image_generation = 11
    adapter.capture = Mock(return_value=SimpleNamespace(
        sample_rate=rate, analog={f"a{channel}": np.ones(8)}))
    assert adapter.analog_trace(channel, window)[1] == pytest.approx(rate)
    settings = adapter.capture.call_args.args[0]
    assert (settings.mode, settings.analog_channel) == ("analog_fast", channel)
    assert settings.sample_rate == pytest.approx(rate)
    assert settings.num_samples == samples
    assert len(gp8600._thinned([0.0] * (samples - gp8600.SETTLE_SAMPLES))) \
        <= gp8600.SCOPE_POINTS
