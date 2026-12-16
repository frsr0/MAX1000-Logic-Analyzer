"""The refusals and failure paths of the RS-485 app, bridge and monitor."""
import threading
import time
from collections import deque
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from app.capture.session import CaptureSettings
from app.capture.session_store import SessionStore
from app.hardware.base import CaptureResult, HardwareError
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.hardware.strategies import analog_pair
from app.mil import rs485, rs485_bridge, rs485_monitor
from app.mil.rs485 import Rs485ModuleRequest, run_rs485
from app.mil.uart_format import UartFormat
from app.mil.rs485_bridge import (MemoryPort, Rs485Bridge, Rs485BridgeConfig,
                                  UartStream)
from app.mil.rs485_monitor import (Rs485Monitor, Rs485MonitorConfig,
                                   modbus_summary)

from .test_rs485_module import (FakeHardware, FakePort, Manager, _mock,
                                _uart_bits)

HEADERS = {"X-Client-Id": "rs485-edges", "Authorization": "Bearer test-token"}


def _wait(condition):
    deadline = time.monotonic() + 5
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert condition()


# -- HTTP endpoints ---------------------------------------------------------
@pytest.fixture()
def api():
    from app.main import app
    from app.state import capture_manager

    # No ``with``: the app's lifespan can only start once per process.
    client = TestClient(app, base_url="http://localhost:8000", headers=HEADERS)
    client.post("/api/control/acquire", json={"name": "edges", "force": True})
    client.post("/api/connect", json={"device_id": "mock"})
    yield client
    client.post("/api/control/release")
    capture_manager.disconnect()


def test_run_is_refused_while_something_else_holds_the_bus(api, monkeypatch):
    from app.api import mil
    from app.state import capture_manager

    def refused(text):
        reply = api.post("/api/mil/rs485/run", json={})
        assert reply.status_code == 409 and text in reply.json()["detail"]

    with monkeypatch.context() as m:
        m.setattr(Rs485Bridge, "running", property(lambda self: True))
        refused("bridge")
    with monkeypatch.context() as m:
        m.setattr(Rs485Monitor, "running", property(lambda self: True))
        refused("monitor")
    with monkeypatch.context() as m:
        m.setattr(mil.accelerometer, "status", lambda: {"running": True})
        refused("accelerometer")
    with monkeypatch.context() as m:
        m.setattr(capture_manager, "_accelerometer_reserved", True)
        refused("Accelerometer stream is using")
    with monkeypatch.context() as m:
        m.setattr(capture_manager, "capture_state", "armed")
        refused("current capture")
    with monkeypatch.context() as m:
        device = capture_manager.require_device()
        m.setattr(device, "generator_status",
                  lambda: SimpleNamespace(running=True), raising=False)
        refused("signal generator")


def test_run_publishes_the_session_and_reports_hardware_errors(api, monkeypatch):
    from app.api import mil

    reply = api.post("/api/mil/rs485/run", json={"window_ms": 30})
    assert reply.status_code == 200 and reply.json()["session_id"]

    monkeypatch.setattr(mil, "run_rs485", lambda *a: {"session_id": None})
    assert api.post("/api/mil/rs485/run", json={}).json() == {"session_id": None}
    gone = {"session_id": "ses_gone"}         # removed before it was published
    monkeypatch.setattr(mil, "run_rs485", lambda *a: gone)
    assert api.post("/api/mil/rs485/run", json={}).json() == gone

    def broken(*_):
        raise HardwareError("usb fell off")

    monkeypatch.setattr(mil, "run_rs485", broken)
    reply = api.post("/api/mil/rs485/run", json={})
    assert reply.status_code == 502 and "usb fell off" in reply.json()["detail"]


def _fmt(parity="none", stop_bits=1):
    return UartFormat(parity=parity, stop_bits=stop_bits)


@pytest.mark.parametrize("kind,body", [("bridge", {"port": "mcp"}),
                                       ("monitor", {})])
def test_bridge_and_monitor_endpoints(api, kind, body):
    base = f"/api/mil/rs485/{kind}"
    assert api.get(base).json()["running"] is False
    assert api.post(base + "/start", json=body).json()["running"] is True
    again = api.post(base + "/start", json=body)
    assert again.status_code == 409 and "already running" in again.json()["detail"]
    assert api.post(base + "/stop").json()["running"] is False
    if kind == "monitor":
        assert api.post(base + "/clear").json()["running"] is False


# -- Adapter and capture strategy -------------------------------------------
def test_adapter_drives_once_or_repeatedly_and_releases():
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="not connected"):
        adapter.rs485_module_drive([1], 9600, 18)
    adapter.rs485_module_release()                  # nothing to release

    adapter._dev = dev = MagicMock()
    adapter.rs485_module_drive([1, 3], 9600, 18, 16, 17)
    assert dev.set_live_gen.called
    adapter.rs485_module_drive([1, 3], 9600, 18, repeat=False)
    assert dev.send_raw_symbols.call_args.args == ([1, 3],)
    dev.send_raw_symbols.side_effect = ValueError("bad pin")
    with pytest.raises(HardwareError, match="bad pin"):
        adapter.rs485_module_drive([1], 9600, 18, repeat=False)
    adapter.rs485_module_release()
    assert dev.clear_live_gen.called


def test_pair_capture_with_digital(monkeypatch):
    with pytest.raises(HardwareError, match="no digital data"):
        analog_pair.digital_on_analog_time(b"", 200e6, 500e3, 4)

    base = analog_pair.AnalogAllCaptureStrategy
    monkeypatch.setattr(base, "_pre_capture", lambda *a: None)
    monkeypatch.setattr(base, "_window_s", lambda *a: 1.0)
    monkeypatch.setattr(analog_pair, "packed_pair", lambda dev: True)
    strategy = analog_pair.AnalogPairCaptureStrategy()
    settings = CaptureSettings(mode="analog_pair", sample_rate=500_000,
                               num_samples=3, analog_pair=[1, 3],
                               analog_pair_digital=True)
    dev = SimpleNamespace(raw_flags=0, sample_clk=200e6)
    strategy._pre_capture(dev, settings)
    assert not dev.raw_flags & analog_pair.REG_FLAGS_PACKED_ANALOG_ONLY_MASK
    assert strategy._window_s(dev, settings) > 1.0

    monkeypatch.setattr(strategy, "_sample_rate", lambda dev: 500_000.0,
                        raising=False)
    monkeypatch.setattr(analog_pair, "digital_on_analog_time",
                        lambda data, clk, rate, n: np.zeros(n, np.uint16))
    analog, digital = strategy._with_digital(
        dev, settings, b"", {"a1": np.zeros(5), "a3": np.zeros(4)})
    assert len(digital) == len(analog["a1"]) == len(analog["a3"]) == 3


# -- Window and live capture ------------------------------------------------
class Capturing(FakeHardware):
    def __init__(self, analog=("a1", "a2"), error=None, digital=None):
        super().__init__()
        self.names, self.error, self.digital = analog, error, digital

    def capture(self, settings, stop_evt=None):
        if self.error:
            raise self.error
        flat = np.full(settings.num_samples, 1.65, dtype=np.float32)
        digital = (None if self.digital is None
                   else self.digital(settings.num_samples))
        return CaptureResult(sample_rate=100_000.0, digital=digital,
                             analog={name: flat for name in self.names})


def test_fixed_window_failures(tmp_path):
    store = SessionStore(tmp_path)
    plain = SimpleNamespace(get_metadata=FakeHardware().get_metadata,
                            get_capabilities=FakeHardware().get_capabilities)
    with pytest.raises(HardwareError, match="does not support"):
        run_rs485(plain, Rs485ModuleRequest(), store)
    with pytest.raises(HardwareError, match="link lost"):
        run_rs485(Capturing(error=HardwareError("link lost")),
                  Rs485ModuleRequest(de_pin=None, re_pin=None), store)
    with pytest.raises(HardwareError, match="both analog inputs"):
        run_rs485(Capturing(analog=("a1",)), Rs485ModuleRequest(), store)


def test_ro_with_data_on_a_flat_bus_and_a_clipping_input(tmp_path):
    def ro(samples):
        bits = _uart_bits(b"U", 100_000 / 9600)
        line = np.ones(samples, np.uint16)
        line[:len(bits)] = bits
        return line << 15

    result = run_rs485(Capturing(digital=ro), Rs485ModuleRequest(divider=2.0),
                       SessionStore(tmp_path))
    assert any("RO carries data" in w for w in result["warnings"])
    result = run_rs485(Capturing(), Rs485ModuleRequest(divider=2.0),
                       SessionStore(tmp_path))
    assert not any("3.3 V limit" in w for w in result["warnings"])

    class Clipped(Capturing):
        def capture(self, settings, stop_evt=None):
            out = super().capture(settings)
            out.analog = {k: np.full_like(v, 3.3) for k, v in out.analog.items()}
            return out

    result = run_rs485(Clipped(), Rs485ModuleRequest(ro_pin=None),
                       SessionStore(tmp_path))
    assert any("3.3 V limit" in w for w in result["warnings"])


class Streaming(FakeHardware):
    """A live stream of the given (a, b, digital, gaps) chunks."""

    def __init__(self, chunks, error=None):
        super().__init__()
        self.chunks, self.error = chunks, error

    def rs485_module_drive(self, **kwargs):
        self.calls.append("drive")

    def stream_capture(self, settings, stop_evt=None):
        if self.error:
            raise self.error
        key_a, key_b = (f"a{n}" for n in settings.analog_pair)
        for a, b, digital, gaps in self.chunks:
            yield CaptureResult(sample_rate=500_000.0, digital=digital,
                                analog={key_a: a, key_b: b}, gaps=gaps)


def _flat(n=4096, a=1.0, b=1.0, digital=None, gaps=0):
    return (np.full(n, a, np.float32), np.full(n, b, np.float32), digital, gaps)


def test_live_plan_refuses_a_baud_it_cannot_sample():
    device = FakeHardware(generation=8)
    request = Rs485ModuleRequest(a_adc=3, b_adc=4, trigger=True, baud=115200)
    assert rs485._live_plan(device, request)[0].mode == "analog_pair_continuous"
    with pytest.raises(HardwareError, match="too slow"):
        rs485._live_plan(device, request.model_copy(update={"baud": 400_000}))
    slow = Rs485ModuleRequest(trigger=True, baud=115200)       # inputs 1 and 2
    assert rs485._live_plan(device, slow)[0].mode == "analog_pair_continuous"


def test_live_chunks_without_controls_carry_ro_and_report_gaps():
    request = Rs485ModuleRequest(action="send", data_hex="55", de_pin=None,
                                 re_pin=None)
    digital = np.zeros(4000, np.uint16)
    device = Streaming([_flat(20_000, digital=digital, gaps=1)] * 2)
    settings = CaptureSettings(mode="mixed_continuous", sample_rate=500_000,
                               num_samples=4096, analog_pair=[1, 2])
    warnings: list = []
    chunks = list(rs485._live_chunks(device, request, settings, 4000.0,
                                     rs485.plan_drive(request), warnings,
                                     threading.Event()))
    assert len(chunks[0][0]) == len(chunks[0][2]) == 4000
    assert device.calls == ["drive", "release"]      # sent, then released
    assert warnings and "lost samples" in warnings[0]

    for error, text in ((HardwareError("gone"), "gone"),
                        (RuntimeError("boom"), "live capture failed: boom")):
        failing = Streaming([], error=error)
        with pytest.raises(HardwareError, match=text):
            list(rs485._live_chunks(failing, Rs485ModuleRequest(), settings,
                                    4000.0, None, [], threading.Event()))
    quiet = Streaming([_flat()])
    list(rs485._live_chunks(quiet, Rs485ModuleRequest(de_pin=None, re_pin=None),
                            settings, 4000.0, None, [], threading.Event()))
    assert quiet.calls == []


def test_triggered_capture_reports_what_cut_it_short(tmp_path):
    store = SessionStore(tmp_path)
    request = Rs485ModuleRequest(trigger=True, a_adc=3, b_adc=4, ro_pin=None,
                                 max_ms=20, wait_s=1)
    with pytest.raises(HardwareError, match="no samples"):
        run_rs485(Streaming([]), request, store)
    plain = SimpleNamespace(get_metadata=FakeHardware().get_metadata,
                            get_capabilities=FakeHardware().get_capabilities)
    with pytest.raises(HardwareError, match="does not support"):
        run_rs485(plain, request, store)
    busy = run_rs485(Streaming([_flat(a=3.0)] * 20), request, store)
    assert any("already over" in w for w in busy["warnings"])
    assert any("limit with the bus still active" in w for w in busy["warnings"])


def test_mock_chunks_without_digital():
    request = Rs485ModuleRequest(ro_pin=None)
    chunks = list(rs485._mock_chunks(request, 100_000.0))
    assert all(digital is None for _, _, digital in chunks)


# -- Bridge -----------------------------------------------------------------
def test_configs_refuse_shared_pins():
    with pytest.raises(ValidationError, match="different pins"):
        Rs485BridgeConfig(port="mcp", de_pin=15)
    with pytest.raises(ValidationError, match="different pins"):
        Rs485MonitorConfig(de_pin=15)


def test_uart_stream_ignores_a_glitch():
    bits = np.ones(400, np.uint8)
    bits[10:12] = 0
    assert UartStream(17.4, _fmt()).feed(bits) == (b"", 0)


def test_memory_port_stops_at_the_limit():
    port = MemoryPort()
    port.write(b"abcdef")
    assert port.take(1, 0.1, 4) == b"abcd"
    assert port.take(1, 0.1, 100) == b"ef"
    port.close()


def test_com_port_opens_through_pyserial(monkeypatch):
    import serial

    opened = MagicMock()
    monkeypatch.setattr(serial, "Serial", opened)
    rs485_bridge._open_port(Rs485BridgeConfig(port="COM7", baud=19200))
    assert opened.call_args.args == ("COM7",)
    assert opened.call_args.kwargs["baudrate"] == 19200


@pytest.mark.parametrize("posix", [True, False])
def test_com_port_is_exclusive_only_off_windows(monkeypatch, posix):
    import serial

    opened = MagicMock()
    monkeypatch.setattr(serial, "Serial", opened)
    monkeypatch.setattr(rs485_bridge, "_is_posix", lambda: posix)
    rs485_bridge._open_port(Rs485BridgeConfig(port="/dev/ttyUSB0"))
    assert ("exclusive" in opened.call_args.kwargs) is posix


def test_the_real_platform_check_follows_sys_platform(monkeypatch):
    monkeypatch.setattr(rs485_bridge.sys, "platform", "linux")
    assert rs485_bridge._is_posix()
    monkeypatch.setattr(rs485_bridge.sys, "platform", "win32")
    assert not rs485_bridge._is_posix()


@pytest.mark.parametrize("port", ["COM1", "COM999", "mcp", "/dev/ttyUSB0",
                                  "/dev/serial/by-id/usb-FTDI_x-if00"])
def test_good_ports_are_accepted(port):
    assert Rs485BridgeConfig(port=port).port == port


@pytest.mark.parametrize("port", ["/dev/../etc/x", "/dev/..", "/dev/a/../b",
                                  "COM0", "COM1000", "loop://"])
def test_bad_ports_are_rejected(port):
    with pytest.raises(ValidationError):
        Rs485BridgeConfig(port=port)


def test_memory_port_refuses_more_than_it_can_hold_to_send():
    for wide in (False, True):
        port = MemoryPort(wide=wide)
        port.send(bytes(rs485_bridge.MEMORY_LIMIT - 1) if not wide
                  else [0] * (rs485_bridge.MEMORY_LIMIT - 1))
        with pytest.raises(ValueError, match="not taking bytes"):
            port.send(bytes([1, 2]) if not wide else [1, 2])
        # Nothing queued was dropped and the refused bytes were not added.
        assert port.in_waiting == rs485_bridge.MEMORY_LIMIT - 1
        port.send(bytes([7]) if not wide else [7])
        tail = port.read(rs485_bridge.MEMORY_LIMIT)
        assert len(tail) == rs485_bridge.MEMORY_LIMIT
        assert list(tail[-1:]) == [7]


class BridgeStream(FakeHardware):
    def __init__(self, error=None, release_error=False):
        super().__init__()
        self.error, self.release_error = error, release_error

    def rs485_module_drive(self, **kwargs):
        self.calls.append("drive")

    def rs485_module_release(self):
        self.calls.append("release")
        if self.release_error:
            raise RuntimeError("release failed")

    def stream_capture(self, settings, stop_evt=None):
        if self.error:
            raise self.error
        while True:                 # ignores stop_evt: the caller must break
            yield CaptureResult(sample_rate=2_000_000.0, gaps=0,
                                digital=np.full(100, 1 << 15, np.uint16))
            time.sleep(0.002)


def test_bridge_refuses_a_second_start_and_a_busy_device():
    manager = Manager(_mock())
    bridge = Rs485Bridge(opener=lambda _: FakePort())
    bridge.start(Rs485BridgeConfig(port="COM9"), manager)
    with pytest.raises(HardwareError, match="already running"):
        bridge.start(Rs485BridgeConfig(port="COM9"), manager)
    bridge.stop()
    manager.reserved = True
    with pytest.raises(HardwareError, match="busy"):
        bridge.start(Rs485BridgeConfig(port="COM9"), manager)


def test_mock_bridge_counts_and_echoes_what_is_written():
    port = FakePort(b"ping")
    bridge = Rs485Bridge(opener=lambda _: port)
    bridge.start(Rs485BridgeConfig(port="COM9", echo=True), Manager(_mock()))
    _wait(lambda: bytes(port.written) == b"ping")
    assert bridge.stop()["tx_bytes"] == 4
    silent = FakePort(b"ping")
    bridge = Rs485Bridge(opener=lambda _: silent)
    bridge.start(Rs485BridgeConfig(port="COM9"), Manager(_mock()))
    _wait(lambda: bridge.tx_bytes == 4)
    bridge.stop()
    assert bytes(silent.written) == b""


@pytest.mark.parametrize("kwargs", [{"error": RuntimeError("usb fell off")},
                                    {"release_error": True}, {}])
def test_bridge_gives_the_hardware_back_after_a_failure(kwargs):
    manager = Manager(BridgeStream(**kwargs))
    port = FakePort()
    bridge = Rs485Bridge(opener=lambda _: port)
    bridge.start(Rs485BridgeConfig(port="COM9"), manager)
    if "error" in kwargs:
        _wait(lambda: not bridge.running)
        assert "usb fell off" in bridge.error
    else:
        time.sleep(0.05)
        bridge.stop()
    assert port.closed and not manager.reserved


def test_bridge_send_variants_and_delivery():
    bridge = Rs485Bridge()
    device = BridgeStream()
    config = Rs485BridgeConfig(port="COM9", re_pin=None)
    bridge._send(config, device, None, b"x")        # DE driven by output 1
    assert device.calls == ["drive", "release"]
    bridge._idle(device, None)
    assert device.calls == ["drive", "release"]

    echoes = deque([(ord("a"), time.monotonic() - 1)])
    assert bridge._without_echo([(0, ord("a"), True)], echoes) == [ord("a")]
    assert not echoes

    class Full(FakePort):
        def write(self, data):
            raise OSError("nobody is reading")

    bridge._deliver(Full(), b"abc")
    assert bridge.dropped == 3 and bridge.rx_bytes == 0


# -- Monitor ----------------------------------------------------------------
def test_modbus_summary_of_short_and_exception_frames():
    assert modbus_summary(b"\x01")["label"] == "short (1 bytes)"
    assert modbus_summary(bytes.fromhex("018302c0f1"))["exception"] is True


def test_monitor_refuses_a_busy_device():
    manager = Manager(_mock())
    manager.reserved = True
    with pytest.raises(HardwareError, match="busy"):
        Rs485Monitor().start(Rs485MonitorConfig(), manager)


@pytest.mark.parametrize("kwargs", [{"error": RuntimeError("usb fell off")},
                                    {"release_error": True}, {}])
def test_monitor_gives_the_hardware_back_after_a_failure(kwargs):
    manager = Manager(BridgeStream(**kwargs))
    monitor = Rs485Monitor()
    monitor.start(Rs485MonitorConfig(de_pin=None, re_pin=None), manager)
    if "error" in kwargs:
        _wait(lambda: not monitor.running)
        assert "usb fell off" in monitor.status()["error"]
    else:
        time.sleep(0.05)
        monitor.stop()
    assert not manager.reserved


def test_monitor_splits_frames_that_arrive_together(monkeypatch):
    monitor = Rs485Monitor()
    monitor._config = Rs485MonitorConfig()
    monitor._add([(0, 1, True), (100_000, 2, False)], 2_000_000.0)
    monitor._close(2_000_000.0)
    frames = monitor.log()["frames"]
    assert [f["data_hex"] for f in frames] == ["01", "02"]
    assert frames[1]["errors"] == 1
    monkeypatch.setattr(rs485_monitor, "FRAME_LIMIT", 2)
    monitor._add([(n * 2100, n, True) for n in range(3)], 2_000_000.0)
    monitor._close(2_000_000.0)
    assert monitor.log()["frames"][-2]["length"] == 2


# -- MCP tools --------------------------------------------------------------
@pytest.fixture()
def server(monkeypatch):
    from app.mcp import server

    monkeypatch.setattr(server, "capture_manager", Manager(_mock()))
    monkeypatch.setattr(server, "_claim_control", lambda force=False: {})
    return server


def test_mcp_send_needs_one_payload_and_a_running_bridge(server, monkeypatch):
    with pytest.raises(ToolError, match="either"):
        server.rs485_send()
    monkeypatch.setattr(server.rs485_bridge, "memory_port", MemoryPort)
    with pytest.raises(ToolError, match="not sent"):
        server.rs485_send(text="x")
    monkeypatch.undo()


def test_mcp_send_without_waiting_for_a_reply_and_status(server):
    server.rs485_open()
    try:
        assert server.rs485_send(data_hex="01", reply_timeout_ms=0) == {
            "sent_hex": "01"}
        assert server.rs485_status()["running"] is True
    finally:
        server.rs485_close()


@pytest.mark.parametrize("ro", [None, [{"byte": 65, "error": False}]])
def test_mcp_scope_summarises_the_run(server, monkeypatch, ro):
    run = {"mock": True, "session_id": "ses_1", "capture_id": "cap_1", "action": "listen",
           "sample_rate": 1000.0, "baud": 9600, "polarity": "A>B is 1",
           "triggered": None, "passed": None, "sent_hex": "", "warnings": [],
           "frames": None, "a_v": [0.0] * 10, "ro_bytes": ro,
           "bytes": [{"byte": 72, "error": False}, {"byte": 0, "error": True}]}
    monkeypatch.setattr(server, "rs485_run_result", lambda req, client: run)
    out = server.rs485_scope()
    assert out["bus"]["text"] == "H" and out["bus_errors"] == 1
    assert out["captured_ms"] == 10.0
    assert (out["ro"] is None) is (ro is None)
    assert out["capture_id"] == "cap_1"


def test_mcp_monitor_tools(server):
    assert server.rs485_monitor_start()["running"] is True
    try:
        assert "frames" in server.rs485_monitor_log()
    finally:
        assert server.rs485_monitor_stop()["running"] is False


def test_listen_with_nothing_to_drive(tmp_path):
    device = Capturing()
    run_rs485(device, Rs485ModuleRequest(de_pin=None, re_pin=None, ro_pin=None),
              SessionStore(tmp_path))
    assert "release" not in device.calls


def test_a_stream_that_never_opens_still_releases():
    class Unopened(Streaming):
        def stream_capture(self, settings, stop_evt=None):
            raise RuntimeError("no stream")

    device = Unopened([])
    settings = CaptureSettings(mode="mixed_continuous", sample_rate=500_000,
                               num_samples=4096, analog_pair=[1, 2])
    with pytest.raises(HardwareError, match="no stream"):
        list(rs485._live_chunks(device, Rs485ModuleRequest(), settings, 4000.0,
                                None, [], threading.Event()))
    assert device.calls == ["drive", "release"]


def test_untriggered_ro_noise_is_not_decoded(tmp_path):
    digital = np.zeros(4096, np.uint16)          # RO low: would decode as junk
    chunks = [_flat(digital=digital)] * 400
    result = run_rs485(Streaming(chunks), Rs485ModuleRequest(
        trigger=True, wait_s=1), SessionStore(tmp_path))
    assert result["triggered"] is False and result["ro_bytes"] == []


def test_a_triggered_send_that_does_not_come_back_is_explained(tmp_path):
    chunks = [_flat(a=3.0)] * 20
    result = run_rs485(Streaming(chunks), Rs485ModuleRequest(
        action="send", data_hex="55", trigger=True, a_adc=3, b_adc=4,
        ro_pin=None, max_ms=20), SessionStore(tmp_path))
    assert result["passed"] is False
    assert any("can garble it" in w for w in result["warnings"])


def test_bridge_ignores_a_port_that_reads_nothing():
    class Empty(FakePort):
        reads = 0
        in_waiting = 1

        def read(self, count):
            self.reads += 1
            return b""

    port = Empty()
    bridge = Rs485Bridge(opener=lambda _: port)
    bridge.start(Rs485BridgeConfig(port="COM9"), Manager(BridgeStream()))
    _wait(lambda: port.reads > 2)
    assert bridge.stop()["tx_bytes"] == 0
