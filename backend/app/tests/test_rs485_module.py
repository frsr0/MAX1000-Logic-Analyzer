"""MAX485 module app: pin routing, capture, decode and the endpoint rules."""
import numpy as np
import pytest
from pydantic import ValidationError

from app.capture.session_store import SessionStore
from app.hardware.base import CaptureResult, HardwareError
from app.hardware.mock_device import MockDevice
from app.mil import rs485
from app.mil.rs485 import Rs485ModuleRequest, frame_symbols, plan_drive, run_rs485


@pytest.mark.parametrize("parity,stop_bits", [("none", 1), ("even", 2), ("odd", 1)])
def test_frame_symbols_hold_second_output_and_need_no_padding(parity, stop_bits):
    symbols = frame_symbols(b"\x00\xa5\xff", parity, stop_bits, 0)
    assert len(symbols) % 4 == 0
    assert {s >> 1 for s in symbols} == {0}
    assert {s >> 1 for s in frame_symbols(b"\x55", parity, stop_bits, 1)} == {1}


def test_longest_message_fits_the_generator_fifo():
    assert len(frame_symbols(bytes(rs485.MAX_SEND_BYTES), "even", 2, 1)) <= 1024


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
    {"data_hex": "00" * (rs485.MAX_SEND_BYTES + 1)},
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

    def capture(self, settings):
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
        def capture(self, settings):
            result = super().capture(settings)
            result.analog["a1"] = result.analog["a1"].copy()
            result.analog["a1"][:3] = 1.2
            return result

    result = run_rs485(Blip(), Rs485ModuleRequest(ro_pin=None),
                       SessionStore(tmp_path))
    assert any("idle or not wired" in w for w in result["warnings"])


def test_inputs_that_move_together_fail_the_run(tmp_path):
    class Mirrored(FakeHardware):
        def capture(self, settings):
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
        def capture(self, settings):
            result = super().capture(settings)
            half = settings.num_samples // 2
            result.analog = {k: v[:half] for k, v in result.analog.items()}
            return result

    result = run_rs485(Short(), Rs485ModuleRequest(ro_pin=None),
                       SessionStore(tmp_path))
    assert any("window was captured" in w for w in result["warnings"])


def test_second_output_is_enabled_in_the_pin_mux():
    from app.hardware.existing_host_adapter import ExistingHostAdapter
    from driver.spi_protocol import GEN_FLAG_SPI_TEST

    calls = []

    class Driver:
        def _aux_pins(self, **kwargs):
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
