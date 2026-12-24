"""MAX485 module app: pin routing, capture, decode and the endpoint rules."""
import threading
import time

import numpy as np
import pytest
from pydantic import ValidationError

from app.capture.session_store import SessionStore
from app.hardware.base import CaptureResult, HardwareError
from app.hardware.mock_device import MockDevice
from app.mil.rs485 import frame_symbols
from app.mil.uart_format import UartFormat
from app.mil.rs485_bridge import (MemoryPort, Rs485Bridge, Rs485BridgeConfig,
                                  UartStream)
from app.mil.rs485_monitor import Rs485Monitor, Rs485MonitorConfig
from app.mil import rs485
from app.mil.rs485 import Rs485ModuleRequest, frame_symbols, plan_drive, run_rs485


def _fmt(parity="none", stop_bits=1):
    return UartFormat(parity=parity, stop_bits=stop_bits)


@pytest.mark.parametrize("parity,stop_bits", [("none", 1), ("even", 2), ("odd", 1)])
def test_frame_symbols_hold_second_output_and_need_no_padding(parity, stop_bits):
    symbols = frame_symbols(b"\x00\xa5\xff", _fmt(parity, stop_bits), 0, 20)
    assert len(symbols) % 4 == 0
    assert {s >> 1 for s in symbols} == {0}
    assert {s >> 1 for s in frame_symbols(b"\x55", _fmt(parity, stop_bits), 1, 20)} == {1}


def test_longest_message_fits_the_generator_fifo():
    assert len(frame_symbols(bytes(rs485.MAX_SEND_BYTES), _fmt("even", 2), 1, 20)) <= 1024


def test_send_routes_di_re_and_de():
    drive = plan_drive(Rs485ModuleRequest(action="send", data_hex="55"))
    assert (drive["out0_pin"], drive["out1_pin"], drive["de_pin"]) == (18, 16, 17)
    assert {s >> 1 for s in drive["symbols"]} == {0}       # RE low: listening


def test_send_with_re_wired_to_de_holds_de_high():
    drive = plan_drive(Rs485ModuleRequest(action="send", data_hex="55",
                                          re_pin=None))
    assert (drive["out1_pin"], drive["de_pin"]) == (17, None)
    assert {s >> 1 for s in drive["symbols"]} == {1}


def test_listen_holds_controls_low_and_never_drives_di():
    drive = plan_drive(Rs485ModuleRequest())
    assert (drive["out0_pin"], drive["out1_pin"]) == (17, 16)
    assert set(drive["symbols"]) == {0}
    single = plan_drive(Rs485ModuleRequest(re_pin=None))
    assert (single["out0_pin"], single["out1_pin"]) == (17, None)
    assert {s & 1 for s in single["symbols"]} == {0}
    assert plan_drive(Rs485ModuleRequest(de_pin=None, re_pin=None)) is None


@pytest.mark.parametrize("fields", [
    {"di_pin": 17},
    {"a_adc": 2},
    {"ro_pin": 16},
    {"action": "send"},
    {"action": "send", "data_hex": "5"},
    {"action": "send", "data_hex": "55", "di_pin": None},
    {"action": "send", "data_hex": "00" * (rs485.MAX_SEND_BYTES + 1)},
])
def test_invalid_requests_are_refused(fields):
    with pytest.raises(ValidationError):
        Rs485ModuleRequest(**fields)


@pytest.mark.parametrize("ro_pin", [15, None])
def test_ro_is_captured_with_any_pair_of_analog_inputs(ro_pin):
    request = Rs485ModuleRequest(a_adc=3, b_adc=4, ro_pin=ro_pin)
    settings, _ = rs485._plan_capture(FakeHardware(), request, None)
    assert settings.mode == "analog_pair"
    assert settings.analog_pair_digital is (ro_pin is not None)


def test_pair_digital_is_placed_on_the_analog_time_base():
    from app.hardware.strategies.analog_pair import (PACKED_ANALOG_START_S,
                                                     digital_on_analog_time)

    clk, rate = 200e6, 500e3
    rise = int(round((PACKED_ANALOG_START_S + 10 / rate) * clk))
    words = []
    # Slice 3 holds channel 15: low until the tenth analog sample, then high.
    for value, cycles in ((0, rise - 100), (8, 20_000)):
        while cycles > 0:
            run = min(cycles, 512)
            words.append(0x8000 | (3 << 13) | (value << 9) | (run - 1))
            cycles -= run
    data = np.array(words, dtype="<u2").tobytes()
    digital = digital_on_analog_time(data, clk, rate, 20)
    # The slice rose 100 cycles before sample 10 was taken.
    assert (digital >> 15).tolist() == [0] * 10 + [1] * 10


def _mock():
    device = MockDevice()
    device.connect()
    return device


@pytest.mark.parametrize("baud", [9600, 115200])
def test_mock_send_decodes_bus_and_ro_and_saves_a_session(tmp_path, baud):
    store = SessionStore(tmp_path)
    result = run_rs485(_mock(), Rs485ModuleRequest(
        action="send", data_hex="01 03 00 00 00 02 c4 0b", baud=baud,
        modbus=True), store)
    assert result["passed"] is True
    assert result["polarity"] == "A>B is 1"
    assert bytes.fromhex("010300000002c40b") in bytes(
        row["byte"] for row in result["ro_bytes"])
    assert any("Read Holding Regs" in f["label"] for f in result["frames"])
    assert len(result["a_v"]) == len(result["b_v"]) == len(result["ro"])
    session = store.get(result["session_id"])
    assert [d.decoder_id for d in session.decoders] == ["rs485", "uart"]
    assert {c.name for c in session.channels} >= {
        "RS-485 A (AIN3)", "RS-485 B (AIN1)", "RS-485 RO"}


def test_mock_listen_without_ro_on_other_inputs(tmp_path):
    result = run_rs485(_mock(), Rs485ModuleRequest(
        a_adc=3, b_adc=4, ro_pin=None, window_ms=30), SessionStore(tmp_path))
    assert result["ro"] is None and result["passed"] is None
    assert bytes.fromhex("010300000002C40B") in bytes(
        row["byte"] for row in result["bytes"])


class FakeHardware:
    """Records the drive/capture/release order and returns divided volts."""

    def __init__(self, fail=False, generation=8):
        self.calls = []
        self.fail = fail
        self.mock = MockDevice()
        self.generation = generation

    def get_metadata(self):
        return self.mock.get_metadata().model_copy(update={"mock": False})

    def get_capabilities(self):
        return self.mock.get_capabilities().model_copy(
            update={"image_generation": self.generation})

    def rs485_module_drive(self, **kwargs):
        self.calls.append("drive")

    def rs485_module_release(self):
        self.calls.append("release")

    def capture(self, settings, stop_evt=None):
        self.calls.append(settings.mode)
        if self.fail:
            raise RuntimeError("usb fell off")
        flat = np.full(settings.num_samples, 1.65, dtype=np.float32)
        return CaptureResult(sample_rate=100_000.0, analog={"a1": flat, "a2": flat})


def test_hardware_run_scales_by_the_divider_and_releases(tmp_path):
    device = FakeHardware()
    result = run_rs485(device, Rs485ModuleRequest(ro_pin=None, divider=3.0),
                       SessionStore(tmp_path))
    assert device.calls == ["drive", "mixed", "release"]
    assert result["a_v"][0] == pytest.approx(4.95, abs=1e-3)
    assert any("idle or not wired" in w for w in result["warnings"])


def test_unsettled_first_samples_do_not_hide_a_flat_bus(tmp_path):
    class Blip(FakeHardware):
        def capture(self, settings, stop_evt=None):
            result = super().capture(settings)
            result.analog["a1"] = result.analog["a1"].copy()
            result.analog["a1"][:3] = 1.2
            return result

    result = run_rs485(Blip(), Rs485ModuleRequest(ro_pin=None),
                       SessionStore(tmp_path))
    assert any("idle or not wired" in w for w in result["warnings"])


def test_inputs_that_move_together_fail_the_run(tmp_path):
    class Mirrored(FakeHardware):
        def capture(self, settings, stop_evt=None):
            result = super().capture(settings)
            wave = np.where(np.arange(settings.num_samples) % 64 < 32,
                            0.85, 2.35).astype(np.float32)
            wave_late = np.roll(wave, 1)
            result.analog = {"a1": wave, "a2": wave_late}
            return result

    result = run_rs485(Mirrored(), Rs485ModuleRequest(
        action="send", data_hex="55", ro_pin=None), SessionStore(tmp_path))
    assert result["passed"] is False
    assert any("same direction" in w for w in result["warnings"])


def test_a_short_capture_is_reported(tmp_path):
    class Short(FakeHardware):
        def capture(self, settings, stop_evt=None):
            result = super().capture(settings)
            half = settings.num_samples // 2
            result.analog = {k: v[:half] for k, v in result.analog.items()}
            result.warnings = ["Short capture: from the adapter"]
            return result

    result = run_rs485(Short(), Rs485ModuleRequest(ro_pin=None),
                       SessionStore(tmp_path))
    (note,) = [w for w in result["warnings"] if "captured" in w.lower()
               or "Short capture" in w]
    assert "window was captured: Wait for a signal" in note


def _fed(window, a, chunk=64):
    flat = np.zeros_like(a)
    for i in range(0, len(a), chunk):
        if window.feed(a[i:i + chunk], flat[i:i + chunk], None):
            break
    return window


def test_trigger_window_keeps_the_signal_and_waits_for_quiet():
    # 100 kS/s: 2 ms before the trigger, arming after 20 ms, 5 ms of quiet.
    a = np.zeros(20_000, dtype=np.float32)
    a[5000:5100] = 3.0
    a[5400:5500] = 3.0          # 3 ms later: still the same signal
    a[9000:9100] = 3.0          # 35 ms later: not part of it
    window = _fed(rs485.TriggerWindow(100_000, 0.5, 0.005, 0.5), a)
    kept, _, _ = window.arrays()
    assert window.triggered and window.done and not window.limited
    # 200 before the trigger, up to 500 after the last sample over the level.
    assert len(kept) == 200 + 499 + 500
    assert kept[200] == 3.0 and kept[199] == 0.0


def test_trigger_window_stops_at_the_longest_capture_and_ignores_one_sample():
    a = np.zeros(20_000, dtype=np.float32)
    a[3000] = 3.0               # a single noisy sample does not trigger
    a[5000:] = 3.0
    window = _fed(rs485.TriggerWindow(100_000, 0.5, 0.005, 0.02), a)
    assert window.limited and len(window.arrays()[0]) == 2000
    quiet = _fed(rs485.TriggerWindow(100_000, 0.5, 0.005, 0.02),
                 np.zeros(20_000, dtype=np.float32))
    assert not quiet.triggered and len(quiet.arrays()[0]) < 2100


@pytest.mark.parametrize("a_adc,b_adc,has_ro", [(1, 2, True), (3, 4, False)])
def test_triggered_mock_run(tmp_path, a_adc, b_adc, has_ro):
    result = run_rs485(_mock(), Rs485ModuleRequest(
        action="send", data_hex="0A0B0C", trigger=True,
        a_adc=a_adc, b_adc=b_adc), SessionStore(tmp_path))
    assert result["passed"] is True and result["triggered"] is True
    assert (result["ro"] is not None) is has_ro


class LiveHardware(FakeHardware):
    """Streams an idle bus; the burst appears only once a send is driven."""

    def rs485_module_drive(self, **kwargs):
        if kwargs["symbol_rate"] == 9600:
            self.sent = kwargs
        self.calls.append("send" if kwargs["symbol_rate"] == 9600 else "hold")

    def stream_capture(self, settings, stop_evt=None):
        self.calls.append(settings.mode)
        rate = 500_000.0
        n = 0
        try:
            while not stop_evt.is_set():
                a = np.full(4096, 1.0, dtype=np.float32)
                b = a.copy()
                if "send" in self.calls and n < 8192:
                    a[:] = np.where(np.arange(4096) % 104 < 52, 2.0, 0.5)
                    b[:] = 2.5 - a
                    n += 4096
                yield CaptureResult(sample_rate=rate,
                                    analog={"a3": a, "a1": b})
        finally:
            self.calls.append("closed")


def test_triggered_send_is_driven_once_after_arming_and_released(tmp_path):
    device = LiveHardware()
    result = run_rs485(device, Rs485ModuleRequest(
        action="send", data_hex="55", trigger=True, a_adc=3, b_adc=1,
        ro_pin=None), SessionStore(tmp_path))
    assert result["triggered"] is True
    assert device.calls == ["hold", "analog_pair_continuous", "send", "hold",
                            "closed", "release"]
    # Once through, with an idle tail: a looping frame would start again.
    assert device.sent["repeat"] is False
    assert len(device.sent["symbols"]) == 1024
    assert set(device.sent["symbols"][-500:]) == {device.sent["symbols"][-1]}


def test_a_trigger_that_never_comes_shows_the_idle_bus(tmp_path):
    device = LiveHardware()
    result = run_rs485(device, Rs485ModuleRequest(
        trigger=True, wait_s=1, a_adc=3, b_adc=1, ro_pin=None),
        SessionStore(tmp_path))
    assert result["triggered"] is False and result["bytes"] == []
    assert any("idle bus" in w for w in result["warnings"])
    assert device.calls[-2:] == ["closed", "release"]


def _uart_bits(data, spb, parity="none"):
    symbols = frame_symbols(data, _fmt(parity), 1, 20)
    index = (np.arange(int(len(symbols) * spb)) / spb).astype(np.int64)
    return np.array([s & 1 for s in symbols], dtype=np.uint8)[index]


@pytest.mark.parametrize("parity", ["none", "even", "odd"])
@pytest.mark.parametrize("chunk", [7, 1000, 100_000])
def test_uart_stream_decodes_bytes_split_across_chunks(parity, chunk):
    bits = _uart_bits(bytes(range(0, 256, 7)), 17.4, parity)
    decoder = UartStream(17.4, _fmt(parity))
    got, errors = bytearray(), 0
    for i in range(0, len(bits), chunk):
        data, bad = decoder.feed(bits[i:i + chunk])
        got += data
        errors += bad
    assert bytes(got) == bytes(range(0, 256, 7)) and errors == 0


class FakePort:
    def __init__(self, incoming=b""):
        self.incoming = bytearray(incoming)
        self.written = bytearray()
        self.closed = False

    @property
    def in_waiting(self):
        return len(self.incoming)

    def read(self, count):
        data = bytes(self.incoming[:count])
        del self.incoming[:count]
        return data

    def write(self, data):
        self.written += data

    def close(self):
        self.closed = True


class BridgeHardware(FakeHardware):
    """RO echoes each send, then a reply arrives."""

    def __init__(self, bridge_config):
        super().__init__()
        self.config = bridge_config
        self.pending = []

    def rs485_module_drive(self, symbols, symbol_rate, repeat=True, **pins):
        if not repeat:
            self.calls.append("send")
            sent, _ = UartStream(1, _fmt()).feed(
                np.array([s & 1 for s in symbols], dtype=np.uint8))
            self.pending += [sent, b"reply"]
        else:
            self.calls.append("hold")

    def stream_capture(self, settings, stop_evt=None):
        spb = 2_000_000 / self.config.baud
        while not stop_evt.is_set():
            data = self.pending.pop(0) if self.pending else b""
            bits = _uart_bits(data, spb) if data else np.ones(1000, np.uint8)
            yield CaptureResult(sample_rate=2_000_000.0,
                                digital=bits.astype(np.uint16) << 15)
            stop_evt.wait(0.005)


class Manager:
    def __init__(self, device):
        self.device, self.reserved = device, False

    def require_device(self):
        return self.device

    def reserve_accelerometer(self, *args, **kwargs):
        was, self.reserved = self.reserved, True
        return not was

    def release_accelerometer(self):
        self.reserved = False


@pytest.mark.parametrize("echo,expected", [(False, b"reply"),
                                           (True, b"helloreply")])
def test_bridge_sends_port_bytes_and_returns_what_the_bus_says(echo, expected):
    config = Rs485BridgeConfig(port="COM9", echo=echo)
    port = FakePort(b"hello")
    device = BridgeHardware(config)
    manager = Manager(device)
    bridge = Rs485Bridge(opener=lambda _: port)
    bridge.start(config, manager)
    deadline = time.monotonic() + 5
    while bytes(port.written) != expected and time.monotonic() < deadline:
        time.sleep(0.01)
    status = bridge.stop()
    assert bytes(port.written) == expected
    assert status["tx_bytes"] == 5 and status["error"] is None
    assert device.calls[:3] == ["hold", "send", "hold"]
    assert device.calls[-1] == "release"
    assert port.closed and not manager.reserved and not status["running"]


def test_bridge_gives_the_hardware_back_when_the_port_will_not_open():
    def broken(_):
        raise OSError("no such port")

    manager = Manager(_mock())
    with pytest.raises(HardwareError, match="Cannot open COM9"):
        Rs485Bridge(opener=broken).start(Rs485BridgeConfig(port="COM9"), manager)
    assert not manager.reserved
    with pytest.raises(ValidationError):
        Rs485BridgeConfig(port="loop://")


def test_memory_port_returns_one_message_at_a_time():
    port = MemoryPort()
    assert port.take(0.05, 0.05, 100) == b""
    port.write(b"abc")
    threading.Timer(0.02, port.write, (b"def",)).start()
    assert port.take(1, 0.2, 100) == b"abcdef"
    port.send(b"xy")
    assert port.in_waiting == 2 and port.read(10) == b"xy"
    port.write(bytes(70_000))
    assert port.lost == 70_000 - 65_536


def test_mcp_tools_open_send_receive_and_close(monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError

    from app.mcp import server

    config = Rs485BridgeConfig(port="mcp")
    manager = Manager(BridgeHardware(config))
    monkeypatch.setattr(server, "capture_manager", manager)
    monkeypatch.setattr(server, "_claim_control", lambda force=False: {})
    with pytest.raises(ToolError, match="rs485_open"):
        server.rs485_receive(timeout_ms=0)
    assert server.rs485_open()["running"]
    try:
        out = server.rs485_send(text="hello", quiet_ms=100)
        assert out["sent_hex"] == "68 65 6c 6c 6f"
        assert out["reply"]["text"] == "reply"
        with pytest.raises(ToolError, match="80 words"):
            server.rs485_send(data_hex="00" * 81)
    finally:
        server.rs485_close()
    assert not manager.reserved


class BusHardware(FakeHardware):
    """RO carries each block of bits in turn, then stays idle."""

    def __init__(self, blocks):
        super().__init__()
        self.blocks = list(blocks)

    def rs485_module_drive(self, **kwargs):
        self.calls.append("hold")

    def stream_capture(self, settings, stop_evt=None):
        while not stop_evt.is_set():
            bits = (self.blocks.pop(0) if self.blocks
                    else np.ones(20_000, np.uint8))
            yield CaptureResult(sample_rate=2_000_000.0,
                                digital=bits.astype(np.uint16) << 15)
            stop_evt.wait(0.002)


def _logged(monitor, count):
    deadline = time.monotonic() + 5
    while monitor.log()["frames_total"] < count and time.monotonic() < deadline:
        time.sleep(0.01)
    return monitor.log()["frames"]


def test_monitor_splits_frames_at_gaps_and_checks_modbus():
    spb = 2_000_000 / 9600
    request = bytes.fromhex("010300000002C40B")
    # Two frames 20 ms apart, the first split across stream chunks.
    first = _uart_bits(request, spb)
    quiet = np.ones(40_000, np.uint8)
    bits = np.concatenate([first, quiet, _uart_bits(b"hi", spb)])
    device = BusHardware(np.array_split(bits, 9))
    manager = Manager(device)
    monitor = Rs485Monitor()
    monitor.start(Rs485MonitorConfig(), manager)
    frames = _logged(monitor, 2)
    status = monitor.stop()
    assert [f["data_hex"] for f in frames] == [request.hex(" "), "68 69"]
    assert frames[0]["modbus"]["label"] == "addr 1  Read Holding Regs"
    assert frames[0]["modbus"]["crc_ok"] and not frames[1]["modbus"]["crc_ok"]
    gap = frames[1]["t_s"] - frames[0]["t_s"]
    assert gap == pytest.approx((len(first) + len(quiet)) / 2_000_000, abs=0.001)
    assert monitor.log(since=frames[0]["seq"])["frames"][0]["data_hex"] == "68 69"
    assert status["error"] is None and not manager.reserved
    assert device.calls == ["hold", "release"]
    assert monitor.clear()["frames_total"] == 2 and monitor.log()["frames"] == []


def test_monitor_on_the_mock_device_logs_frames():
    manager = Manager(_mock())
    monitor = Rs485Monitor()
    monitor.start(Rs485MonitorConfig(), manager)
    with pytest.raises(HardwareError, match="already running"):
        monitor.start(Rs485MonitorConfig(), manager)
    frames = _logged(monitor, 2)
    monitor.stop()
    assert all(frame["modbus"]["crc_ok"] for frame in frames)
    assert not manager.reserved


def test_second_output_is_enabled_in_the_pin_mux():
    from app.hardware.existing_host_adapter import ExistingHostAdapter
    from driver.spi_protocol import GEN_FLAG_SPI_TEST

    calls = []

    class Driver:
        def _aux_pins(self, **kwargs):
            pass

        def clear_live_gen(self):
            pass

        def set_live_gen(self, packed, **kwargs):
            calls.append(kwargs["flags"])

    adapter = ExistingHostAdapter()
    adapter._dev = Driver()
    adapter.rs485_module_drive([1] * 4, 9600, 18, 16, 17)
    adapter.rs485_module_drive([2] * 4, 9600, 17)
    assert calls == [GEN_FLAG_SPI_TEST, 0]


def test_pins_are_released_when_the_capture_fails(tmp_path):
    device = FakeHardware(fail=True)
    with pytest.raises(HardwareError, match="usb fell off"):
        run_rs485(device, Rs485ModuleRequest(), SessionStore(tmp_path))
    assert device.calls == ["drive", "mixed", "release"]


def test_baud_too_fast_for_a_legacy_adc_is_refused_before_driving(tmp_path):
    device = FakeHardware(generation=0)
    with pytest.raises(HardwareError, match="too slow"):
        run_rs485(device, Rs485ModuleRequest(baud=115200), SessionStore(tmp_path))
    assert device.calls == []


def test_unsaved_run_leaves_no_session(tmp_path):
    store = SessionStore(tmp_path)
    result = run_rs485(_mock(), Rs485ModuleRequest(save=False), store)
    assert result["session_id"] is None and result["bytes"]
    assert not any(tmp_path.iterdir())


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from app.api import mil
    from app.main import app
    monkeypatch.setattr(mil, "require_control", lambda client_id: None)
    return TestClient(app, base_url="http://localhost:8000",
                      headers={"Authorization": "Bearer test-token",
                               "X-Client-Id": "rs485"})


def test_endpoint_refuses_while_a_capture_runs(client, monkeypatch):
    from app.state import capture_manager
    monkeypatch.setattr(capture_manager, "capture_state", "capturing")
    response = client.post("/api/mil/rs485/run", json={})
    assert response.status_code == 409
    assert "current capture" in response.json()["detail"]
