"""Who may drive the RS-485 pins, when the driver comes on and lets go, and
what a run or the bridge does when something goes wrong."""
import threading
import time
from collections import deque
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.capture.capture_manager import CaptureManager
from app.capture.session_store import SessionStore
from app.hardware.base import HardwareError
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.mil import rs485
from app.mil.rs485 import Rs485ModuleRequest, plan_drive, run_rs485
from app.mil.rs485_bridge import Rs485Bridge, Rs485BridgeConfig
from app.mil.rs485_monitor import Rs485Monitor, Rs485MonitorConfig

from .test_rs485_module import FakeHardware, Manager, _mock

HEADERS = {"X-Client-Id": "rs485-safety", "Authorization": "Bearer test-token"}


def _wait(condition):
    deadline = time.monotonic() + 5
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert condition()


@pytest.fixture()
def api():
    from app.main import app
    from app.state import capture_manager

    client = TestClient(app, base_url="http://localhost:8000", headers=HEADERS)
    client.post("/api/control/acquire", json={"name": "safety", "force": True})
    client.post("/api/connect", json={"device_id": "mock"})
    yield client
    capture_manager.release_accelerometer()
    client.post("/api/control/release")
    capture_manager.disconnect()


# -- The driver -------------------------------------------------------------
class OrderedDriver:
    sys_clk, gen_div_mask = 100_000_000, 0xFFFFFF

    def __init__(self):
        self.calls = []

    def clear_live_gen(self):
        self.calls.append("stop")

    def _aux_pins(self, de_pin=None):
        self.calls.append(f"route {de_pin}")

    def send_raw_symbols(self, *args, **kwargs):
        self.calls.append("send")

    def set_live_gen(self, *args, **kwargs):
        self.calls.append("repeat")


@pytest.mark.parametrize("kwargs,calls", [
    ({"de_pin": 17, "repeat": False}, ["stop", "route 17", "send"]),
    ({"de_pin": 17}, ["stop", "route 17", "repeat"]),
    ({"repeat": False}, ["stop", "route None", "send"]),
    # Replacing one hold with another keeps DE and RE driven.
    ({}, ["route None", "repeat"]),
])
def test_the_pattern_playing_is_stopped_before_de_is_routed(kwargs, calls):
    adapter = ExistingHostAdapter()
    adapter._dev = OrderedDriver()
    adapter._second_output_flags = lambda *_: 0
    adapter.rs485_module_drive([3, 3, 3, 3], 9600, 18, 16, **kwargs)
    assert adapter._dev.calls == calls


def test_an_exchange_lets_go_of_the_bus_as_the_message_ends():
    def idle_after(**fields):
        symbols = plan_drive(Rs485ModuleRequest(data_hex="00", **fields))["symbols"]
        last = max(i for i, s in enumerate(symbols) if not s & 1)
        return len(symbols) - last - 1

    # Parity-free 00: after the last data bit comes the stop bit, then idle.
    assert idle_after(action="send") >= 21
    assert idle_after(action="exchange") <= 5
    assert idle_after(action="exchange", trail_bits=8) >= 9


# -- Requests ---------------------------------------------------------------
def test_listening_ignores_what_is_left_in_the_send_box():
    request = Rs485ModuleRequest(action="listen", data_bits=7, data_hex="C4 zz")
    assert request.data_hex == ""


@pytest.mark.parametrize("action", ["send", "exchange"])
def test_a_message_longer_than_the_longest_capture_is_refused(action):
    with pytest.raises(ValidationError, match="longer than the longest capture"):
        Rs485ModuleRequest(action=action, trigger=True, baud=50,
                           data_hex="0102030405")
    Rs485ModuleRequest(action="send", trigger=False, baud=50, data_hex="01")


# -- A run that fails or is stopped -----------------------------------------
def test_a_failed_release_does_not_replace_the_real_error(tmp_path):
    class Unplugged(FakeHardware):
        def capture(self, settings, stop_evt=None):
            raise HardwareError("board unplugged")

        def rs485_module_release(self):
            raise RuntimeError("write failed")

    with pytest.raises(HardwareError, match="board unplugged"):
        run_rs485(Unplugged(), Rs485ModuleRequest(), SessionStore(tmp_path))


@pytest.mark.parametrize("fields", [{}, {"trigger": True}])
def test_a_stopped_run_ends(tmp_path, fields):
    cancel = threading.Event()
    cancel.set()
    request = Rs485ModuleRequest(**fields)
    with pytest.raises(HardwareError, match="was stopped"):
        run_rs485(_mock(), request, SessionStore(tmp_path), cancel)


def _mock_device():
    from app.hardware.mock_device import MockDevice
    device = MockDevice()
    device.connect()
    return device


def test_stop_and_disconnect_end_a_run_without_waiting_for_it(api, monkeypatch):
    from app.api import mil
    from app.state import capture_manager

    def waiting(device, request, store, cancel):
        assert capture_manager.hardware_owner == "An RS-485 capture"
        assert capture_manager.stop_capture() is True
        assert cancel.is_set()
        raise HardwareError("The RS-485 run was stopped")

    monkeypatch.setattr(mil, "run_rs485", waiting)
    reply = api.post("/api/mil/rs485/run", json={})
    assert reply.status_code == 502 and "stopped" in reply.json()["detail"]
    assert capture_manager.hardware_owner is None


def test_a_run_says_who_has_the_hardware(api, monkeypatch):
    from app.state import capture_manager

    monkeypatch.setattr(capture_manager, "reserve_accelerometer",
                        lambda *args, **kwargs: False)
    reply = api.post("/api/mil/rs485/run", json={})
    assert reply.status_code == 409
    assert "Another user is using the hardware" in reply.json()["detail"]


# -- Who has the generator --------------------------------------------------
def test_disconnect_stops_whoever_holds_the_hardware(tmp_path, monkeypatch):
    from app.capture import capture_manager as module

    monkeypatch.setattr(module, "OWNER_STOP_S", 0.2)
    manager, stopped = CaptureManager(SessionStore(tmp_path)), []
    assert manager.reserve_accelerometer("The RS-485 monitor",
                                         stop=lambda: stopped.append(True))
    assert manager.stop_capture() is False and not stopped   # not a capture
    # The holder lets go a moment later: disconnect waits for it.
    manager.release_accelerometer()

    def stop():
        stopped.append(True)
        threading.Timer(0.05, manager.release_accelerometer).start()

    manager.reserve_accelerometer("An RS-485 capture", stop=stop)
    manager.disconnect()
    assert stopped == [True] and manager.hardware_owner is None

    # A holder that never lets go does not keep disconnect for ever.
    manager.reserve_accelerometer("An RS-485 capture", stop=lambda: None)
    manager.disconnect()

    def broken():
        raise RuntimeError("stuck")

    manager.release_accelerometer()
    manager.reserve_accelerometer("The RS-485 bridge", stop=broken)
    manager.disconnect()                                     # logged, not raised


@pytest.mark.parametrize("path", ["configure", "start", "stop", "send",
                                  "self-test"])
def test_the_generator_is_left_alone_while_rs485_holds_it(api, path):
    from app.state import capture_manager

    assert capture_manager.reserve_accelerometer("The RS-485 monitor",
                                                 stop=lambda: None)
    body = {"configure": {"protocol": "uart"}, "send": {}}.get(path)
    reply = api.post(f"/api/generator/{path}", json=body)
    assert reply.status_code == 409
    assert "The RS-485 monitor is using the signal generator" in reply.text


def test_the_generator_is_left_alone_over_mcp(api):
    from app.mcp import server
    from app.state import capture_manager

    assert capture_manager.reserve_accelerometer("The RS-485 bridge",
                                                 stop=lambda: None)
    with pytest.raises(Exception, match="RS-485 bridge is using"):
        server.send_generator({"protocol": "uart"}, force_control=True)
    with pytest.raises(Exception, match="RS-485 bridge is using"):
        server.generator_self_test(force_control=True)


def test_the_accelerometer_alone_does_not_block_the_generator(tmp_path):
    manager = CaptureManager(SessionStore(tmp_path))
    assert manager.hardware_owner is None
    assert manager.reserve_accelerometer()
    assert manager.hardware_owner == "Accelerometer stream"
    manager.check_generator_free()


@pytest.mark.parametrize("holder,config", [
    (Rs485Bridge, Rs485BridgeConfig(port="mcp")),
    (Rs485Monitor, Rs485MonitorConfig()),
])
def test_bridge_and_monitor_leave_a_running_generator_alone(holder, config):
    """A device whose generator is already playing something."""
    device = _mock_device()
    device.generator_status = lambda: SimpleNamespace(running=True)
    manager = Manager(device)
    with pytest.raises(HardwareError, match="Stop the signal generator"):
        holder().start(config, manager)
    assert manager.reserved is False


@pytest.mark.parametrize("owner,reason", [
    ("The RS-485 monitor", "the RS-485 monitor is using"),
    ("Accelerometer stream", "the accelerometer is using"),
])
def test_the_thermocouple_logger_names_who_has_the_hardware(owner, reason,
                                                             tmp_path):
    from app.mil.max6675 import Max6675Logger

    manager = CaptureManager(SessionStore(tmp_path))
    manager.reserve_accelerometer(owner)
    logger = Max6675Logger(manager, accelerometer_running=lambda: False)
    assert logger._busy_reason(False, None).startswith(reason)


# -- The bridge's echo ------------------------------------------------------
def test_a_damaged_echo_uses_up_its_place_so_a_reply_survives():
    later = time.monotonic() + 5
    echoes = deque([(5, later), (6, later)])
    # Our two words come back, the first damaged, then a reply that repeats them.
    heard = [(0, 0, False), (1, 6, True), (2, 5, True), (3, 6, True)]
    assert Rs485Bridge._without_echo(heard, echoes) == [5, 6]
    assert Rs485Bridge._without_echo([(4, 9, False)], deque()) == []


def test_monitor_frames_keep_the_width_they_were_heard_at():
    monitor = Rs485Monitor()
    monitor._config = Rs485MonitorConfig(data_bits=4)
    monitor._record([5], 0, 0.0)
    assert monitor.log()["frames"][0]["data_bits"] == 4


def test_status_says_when_there_is_a_run_to_stop(tmp_path, monkeypatch):
    from app.capture import capture_manager as module

    sent = []
    monkeypatch.setattr(module.manager, "publish_threadsafe",
                        lambda topic, kind, data=None: sent.append(kind))
    manager = CaptureManager(SessionStore(tmp_path))
    manager.reserve_accelerometer("The RS-485 monitor", stop=lambda: None)
    assert manager.status()["run_active"] is False
    manager.release_accelerometer()
    assert sent == []                      # only runs are announced
    manager.reserve_accelerometer("An RS-485 capture", stop=lambda: None,
                                  capture=True)
    assert manager.status()["run_active"] is True
    manager.release_accelerometer()
    assert sent == ["run_changed", "run_changed"]
