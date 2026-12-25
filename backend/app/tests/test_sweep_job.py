"""The timing-margin sweep job: no hidden retry, receiver tolerance, one
session per cell, and every way it can end."""
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.capture.capture_manager import CaptureManager
from app.capture.session import CaptureSettings
from app.capture.session_store import SessionStore
from app.generator import sweep_job
from app.generator.sweep_job import (SweepBusy, SweepJob, SweepJobRequest,
                                     capture_samples, check_request, judge_cell)
from app.hardware import mock_device
from app.hardware.base import HardwareDevice, HardwareError
from app.hardware.device_models import GeneratorConfig
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.hardware.mock_device import MockDevice
from app.main import app
from app.state import capture_manager

HDR = {"X-Client-Id": "test-client", "Authorization": "Bearer test-token"}
UART = {"protocol": "uart", "data_hex": "55555555", "baud": 115200, "tx_pin": 0}


class FakeDevice(MockDevice):
    """The mock, counting captures; ``hook(number)`` may act during one, and
    the captures numbered in ``bad`` come back with a dead line."""

    def __init__(self):
        super().__init__()
        self.captures = 0
        self.bad = set()
        self.hook = None
        self.stops = 0

    def capture_with_generator(self, settings, cfg, progress=None, stop_evt=None):
        self.captures += 1
        number = self.captures
        if self.hook:
            self.hook(number)
        result = super().capture_with_generator(settings, cfg)
        if number in self.bad:
            result.digital = np.ones(len(result.digital), dtype=np.uint16)
        return result

    def generator_stop(self):
        self.stops += 1
        super().generator_stop()


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(mock_device.time, "sleep", lambda seconds: None)


@pytest.fixture
def rig(tmp_path):
    mgr = CaptureManager(SessionStore(tmp_path / "sessions"))
    device = FakeDevice()
    device.connect()
    mgr.device, mgr.device_kind = device, "mock"
    mgr.control.check("me")
    return SimpleNamespace(mgr=mgr, device=device, job=SweepJob(mgr))


def request(axes=None, base=None, **kwargs):
    axes = axes or [("baud", [115200])]
    return SweepJobRequest(base={**UART, **(base or {})},
                           axes=[{"field": f, "values": v} for f, v in axes],
                           **kwargs)


def run(rig, req):
    rig.job.start(req, "me")
    rig.job.wait()
    return rig.job.status()


def released(rig):
    return not rig.mgr._accelerometer_reserved and not rig.job.running


def test_one_failure_in_five_is_four_of_five_and_is_not_retried(rig):
    rig.device.bad = {3}
    result = run(rig, request(repeats=5))
    cell = result["cells"][0]
    assert rig.device.captures == 5
    assert (cell["runs"], cell["passes"], cell["status"]) == (5, 4, "marginal")
    assert "got nothing" in cell["detail"]
    assert result["state"] == "done" and result["runs_done"] == 5
    assert rig.device.stops == 1 and released(rig)
    # the failing run is the one kept, and the only one
    sessions = rig.mgr.store.list_sessions()
    assert [s.id for s in sessions] == [cell["session_id"]]
    assert sessions[0].tags == ["generator", "sweep"]
    assert sessions[0].name == "Sweep UART: baud 115200"
    assert rig.mgr.store.load_waveform(sessions[0].id).digital.min() == 1
    assert rig.mgr.last_session_id is None


def test_receiver_tolerance_matches_theory_on_one_capture_per_repeat(rig):
    # 8N1 sampled mid-bit: the tenth bit's centre is 9.5 bit times in, so the
    # receiver may be out by about half a bit in 9.5, 5.3 %
    result = run(rig, request([("rx_error_pct", [-6, -5, -4, 0, 4, 5, 6])],
                              repeats=2))
    assert [c["status"] for c in result["cells"]] == [
        "fail", "ok", "ok", "ok", "ok", "ok", "fail"]
    assert rig.device.captures == 2 and result["captures_total"] == 2
    assert result["cells"][0]["actual"]["rx_baud"] == pytest.approx(115200 * 0.94)
    assert result["cells"][0]["actual"]["baud"] == 115200
    # only the failures are kept, each with its own receiver's decode
    kept = {c["index"]: c["session_id"] for c in result["cells"] if c["session_id"]}
    assert set(kept) == {0, 6}
    session = rig.mgr.store.get(kept[6])
    assert session.name == "Sweep UART: receiver error +6 %"
    assert session.decoders[0].settings["baud"] == pytest.approx(115200 * 1.06)


@pytest.mark.parametrize("keep,count", [("failures", 1), ("all", 2), ("none", 0)])
def test_keep_saves_at_most_one_session_per_cell(rig, keep, count):
    rig.device.bad = {1}            # the first cell fails once, then passes
    result = run(rig, request([("baud", [57600, 115200])], repeats=3, keep=keep))
    assert len(rig.mgr.store.list_sessions()) == count
    assert sum(bool(c["session_id"]) for c in result["cells"]) == count
    if count:
        first = rig.mgr.store.load_waveform(result["cells"][0]["session_id"])
        assert first.digital.min() == 1          # the failing run, not a later pass


def test_two_axes_fill_row_by_row_and_publish_progress(rig, monkeypatch):
    sent = []
    monkeypatch.setattr(sweep_job.manager, "publish_threadsafe",
                        lambda topic, kind, data: sent.append((topic, kind, data)))
    result = run(rig, request([("rx_error_pct", [0, 20]), ("baud", [9600, 19200])],
                              repeats=1))
    assert [(c["x"], c["y"], c["index"], c["status"]) for c in result["cells"]] == [
        (0, 0, 0, "ok"), (1, 0, 1, "fail"), (0, 1, 2, "ok"), (1, 1, 3, "fail")]
    progress = [data for _topic, kind, data in sent if kind == "sweep_progress"]
    assert [len(p["cells"]) for p in progress] == [2, 1, 2, 1, 4]
    assert progress[-1]["state"] == "done"
    assert [p["seq"] for p in progress] == [1, 2, 3, 4, 5]


@pytest.mark.parametrize("base,axis", [
    ({"protocol": "rs485", "scl_pin": 1}, ("data_len", [1, 6])),
    ({"protocol": "spi", "baud": 100000}, ("data_hex", ["a55a", "00ff"])),
    ({"protocol": "i2c", "baud": 100000, "tx_pin": 2, "data_hex": "1234"},
     ("capture_rate", [2_000_000, 4_000_000])),
    ({"protocol": "swd", "baud": 100000, "tx_pin": 1, "scl_pin": 0,
      "extra": {"requests": [{"read": True, "addr": 0}]}}, ("baud", [100000, 200000])),
])
def test_every_protocol_with_a_decoder_passes_on_the_mock(rig, base, axis):
    result = run(rig, request([axis], base=base, repeats=1))
    assert [c["status"] for c in result["cells"]] == ["ok", "ok"], result["cells"]


def test_session_names_say_the_cells_values(rig):
    for axis, name in [(("data_len", [2]), "2 bytes"),
                       (("data_hex", ["AA"]), "data aa"),
                       (("capture_rate", [2e6]), "capture 2e+06 Hz")]:
        rig.device.bad = {rig.device.captures + 1}
        cell = run(rig, request([axis], repeats=1))["cells"][0]
        assert rig.mgr.store.get(cell["session_id"]).name == f"Sweep UART: {name}"


def test_capture_errors_are_counted_and_the_sweep_goes_on(rig):
    def fail(number):
        if number <= 3:
            raise HardwareError("link lost a frame")
    rig.device.hook = fail
    cells = run(rig, request([("baud", [9600, 19200])], repeats=2))["cells"]
    assert (cells[0]["status"], cells[0]["errors"], cells[0]["runs"]) == ("error", 2, 2)
    assert cells[0]["detail"] == "link lost a frame"
    assert (cells[1]["status"], cells[1]["errors"], cells[1]["passes"]) == (
        "marginal", 1, 1)
    assert rig.mgr.store.list_sessions() == []


def test_requests_that_cannot_be_made_are_not_failures(rig):
    rig.device.SAMPLE_CLK = 100e6            # a board slower than the last rate
    result = run(rig, request([("capture_rate", [2_000_000, 100, 200_000_000])],
                              base={"protocol": "swd", "baud": 100000, "tx_pin": 1,
                                    "scl_pin": 0,
                                    "extra": {"requests": [{"read": True}]}}))
    assert [c["status"] for c in result["cells"]] == ["ok", "not_possible",
                                                      "not_possible"]
    assert "samples per SWCLK" in result["cells"][1]["detail"]
    assert result["runs_total"] == 5 and result["captures_total"] == 5


def test_device_findings_make_a_cell_not_possible(rig, monkeypatch):
    monkeypatch.setattr(rig.device, "validate_settings", lambda settings: [
        {"level": "error", "message": "too fast"}, {"level": "info", "message": "n"}])
    result = run(rig, request())
    assert result["cells"][0]["status"] == "not_possible"
    assert result["cells"][0]["detail"] == "too fast"
    assert result["state"] == "done" and rig.device.captures == 0


def test_stop_takes_effect_within_the_present_capture(rig):
    rig.device.hook = lambda n: n == 3 and rig.job.stop()
    result = run(rig, request([("baud", [9600, 19200])], repeats=5, keep="all"))
    first, second = result["cells"]
    assert (result["state"], result["reason"]) == ("stopped", "stopped")
    assert (first["runs"], first["passes"]) == (2, 2)     # the third is dropped
    assert first["session_id"] and second["status"] == "not_run"
    assert rig.device.captures == 3 and rig.device.stops == 1 and released(rig)
    assert rig.job.stop()["state"] == "stopped"           # stopping twice is nothing


def test_a_stopped_capture_that_raises_is_not_an_error(rig):
    def stop(number):
        rig.job.stop()
        raise HardwareError("Capture cancelled")
    rig.device.hook = stop
    result = run(rig, request())
    assert result["cells"][0]["runs"] == 0 and result["state"] == "stopped"


def test_stop_between_two_rows_ends_before_the_next(rig, monkeypatch):
    real = rig.job._save

    def save_then_stop(*args):
        real(*args)
        rig.job.stop()
    monkeypatch.setattr(rig.job, "_save", save_then_stop)
    result = run(rig, request([("baud", [9600, 19200])], repeats=1))
    assert [c["status"] for c in result["cells"]] == ["ok", "not_run"]
    assert result["state"] == "stopped"


def test_the_apps_stop_button_ends_the_sweep(rig):
    rig.device.hook = lambda n: rig.mgr.stop_capture()
    assert run(rig, request())["state"] == "stopped"


def test_a_disconnect_ends_it_with_the_reason(rig):
    closing = []

    def disconnect(number):
        if number == 2:
            closing.append(threading.Thread(target=rig.mgr.disconnect))
            closing[0].start()
            assert rig.job._stop.wait(5)
    rig.device.hook = disconnect
    result = run(rig, request(repeats=5))
    closing[0].join(5)
    assert (result["state"], result["reason"]) == (
        "stopped", "the device was disconnected")
    assert result["cells"][0]["passes"] == 1
    assert rig.mgr.device is None and not rig.mgr.disconnecting and released(rig)


def test_a_vanished_device_ends_it(rig):
    rig.device.hook = lambda n: setattr(rig.device, "_connected", False)
    rig.device.bad = set()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(MockDevice, "capture_with_generator",
                      lambda self, settings, cfg, progress=None, stop_evt=None:
                      (_ for _ in ()).throw(HardwareError("unplugged")))
        result = run(rig, request(repeats=5))
    assert result["reason"] == "the device was disconnected"
    assert rig.device.captures == 1 and released(rig)


def test_lost_control_ends_it(rig):
    rig.device.hook = lambda n: rig.mgr.control.acquire("other", force=True)
    result = run(rig, request(repeats=5))
    assert (result["state"], result["reason"]) == (
        "stopped", "control of the hardware was lost")
    assert result["cells"][0]["runs"] == 1 and released(rig)


def test_an_unexpected_fault_ends_it_without_holding_anything(rig, monkeypatch):
    monkeypatch.setattr(sweep_job, "judge_loopback",
                        lambda *a: (_ for _ in ()).throw(RuntimeError("decoder broke")))
    monkeypatch.setattr(rig.device, "generator_stop",
                        lambda: (_ for _ in ()).throw(HardwareError("gone")))
    result = run(rig, request())
    assert (result["state"], result["reason"]) == ("error", "decoder broke")
    assert released(rig)


def test_while_it_runs_other_users_are_refused(rig):
    entered, leave = threading.Event(), threading.Event()

    def hold(number):
        entered.set()
        assert leave.wait(5)
    rig.device.hook = hold
    started = rig.job.start(request(repeats=1), "me")
    assert started["state"] == "running" and entered.wait(5)
    try:
        with pytest.raises(SweepBusy, match="already running"):
            rig.job.start(request(), "me")
        with pytest.raises(HardwareError, match="The generator sweep"):
            rig.mgr.check_generator_free()
        with pytest.raises(HardwareError, match="The generator sweep"):
            rig.mgr.start_capture(CaptureSettings())
        assert rig.mgr.status()["run_active"]
    finally:
        leave.set()
    rig.job.wait()
    assert rig.job.status()["state"] == "done" and released(rig)


def test_start_needs_the_hardware_and_an_idle_generator(rig):
    assert rig.mgr.reserve_accelerometer("Someone")
    with pytest.raises(SweepBusy, match="busy"):
        rig.job.start(request(), "me")
    rig.mgr.release_accelerometer()
    rig.device.generator_configure(GeneratorConfig(**UART))
    rig.device.generator_start(live=True)
    with pytest.raises(SweepBusy, match="Stop the signal generator"):
        rig.job.start(request(), "me")
    assert released(rig) and rig.job.status()["state"] == "idle"
    rig.job.wait()                  # nothing to wait for


@pytest.mark.parametrize("req,message", [
    (dict(base={"protocol": "bitbang"}), "has none"),
    (dict(axes=[("baud", [1]), ("baud", [2])]), "different fields"),
    (dict(axes=[("rx_error_pct", [0])], base={"protocol": "spi"}), "clock line"),
    (dict(axes=[("data_len", [1]), ("data_hex", ["aa"])]), "not both"),
    (dict(axes=[("data_len", [1])], base={"protocol": "swd"}), "no payload"),
    (dict(axes=[("data_len", [1])], expected_hex="55"), "payload axis"),
    (dict(expected_hex="5"), "non-hexadecimal|fromhex"),
    (dict(axes=[("baud", ["x"])]), "baud values"),
    (dict(axes=[("baud", [True])]), "baud values"),
    (dict(axes=[("baud", [1.5])]), "whole numbers"),
    (dict(axes=[("rx_error_pct", [90])]), "receiver error values"),
    (dict(axes=[("data_hex", [""])]), "hex text"),
    (dict(axes=[("data_hex", [5])]), "hex text"),
    (dict(axes=[("baud", [9600, 9600])]), "repeats a value"),
    (dict(axes=[("baud", list(range(1, 130))), ("capture_rate", [1e6, 2e6])]),
     "258 cells"),
    (dict(axes=[("baud", list(range(1, 130)))], repeats=20), "2580 runs"),
])
def test_requests_that_mean_nothing_are_refused(rig, req, message):
    with pytest.raises(ValueError, match=message):
        rig.job.start(request(**req), "me")
    assert released(rig)


def test_hardware_i2c_reads_the_sensor():
    i2c = {"protocol": "i2c"}
    with pytest.raises(ValueError, match="payload has no effect"):
        check_request(request([("data_len", [1])], base=i2c), mock=False)
    with pytest.raises(ValueError, match="WHO_AM_I"):
        check_request(request(base=i2c), mock=False)
    assert check_request(request(base=i2c, expected_hex="33"), mock=False)


def test_capture_sizes():
    long = GeneratorConfig(protocol="uart", data_hex="55" * 100, baud=50)
    with pytest.raises(ValueError, match="raise the rate"):
        capture_samples(long, 2_000_000)
    assert capture_samples(GeneratorConfig(protocol="uart", data_hex="",
                                           baud=115200), 2_000_000) == 4_000
    assert capture_samples(GeneratorConfig(protocol="spi", data_hex="55" * 8,
                                           baud=1000), 100_000) == 10_500


def judged(passed, decoded=b"AB", events=(), detail="", mismatches=(), warnings=()):
    return SimpleNamespace(passed=passed, decoded=decoded, events=list(events),
                           detail=detail, mismatches=list(mismatches),
                           decoder_warnings=list(warnings))


def frame(framing=False, parity=False):
    return {"type": "uart_byte",
            "fields": {"framing_error": framing, "parity_error": parity}}


def test_judging_a_cell():
    assert judge_cell(judged(True, events=[frame(), frame()]), b"AB", "uart") == (True, "")
    # an error before the matched bytes is not the pattern's
    assert judge_cell(judged(True, b"?AB", [frame(True), frame(), frame()]),
                      b"AB", "uart")[0]
    assert judge_cell(judged(True, events=[frame(), frame(True)]), b"AB", "uart") == (
        False, "framing error at byte 1")
    assert judge_cell(judged(True, events=[frame(parity=True)]), b"AB", "rs485")[1] == (
        "parity error at byte 0")
    assert judge_cell(judged(False, b"\x55\xa8", mismatches=[1], warnings=["slow"]),
                      b"\x55\xaa", "spi") == (
        False, "sent 55AA, got 55A8 at byte 1 (slow)")
    long = judge_cell(judged(False, b"", mismatches=[0]), bytes(30), "spi")[1]
    assert long.endswith("..., got nothing at byte 0")
    assert judge_cell(judged(False, detail="FAIL - I2C slave did not ACK (NACK)"),
                      b"A", "i2c") == (False, "I2C slave did not ACK (NACK)")
    assert judge_cell(judged(False, detail="FAIL - held"), b"", "swd") == (False, "FAIL - held")
    assert judge_cell(judged(True), b"", "swd") == (True, "")


def test_default_device_rates_are_exact():
    device = MockDevice()
    assert HardwareDevice.generator_actual_rate(device, GeneratorConfig(baud=9600)) == 9600
    assert HardwareDevice.capture_actual_rate(device, 3e6) == 3e6


def test_hardware_reports_the_rates_it_can_make():
    adapter = ExistingHostAdapter.__new__(ExistingHostAdapter)
    adapter._dev = SimpleNamespace(sys_clk=100_000_000, sample_clk=200_000_000,
                                   gen_div_mask=0xFFFF)

    def rate(protocol, baud, data="55"):
        return adapter.generator_actual_rate(GeneratorConfig(
            protocol=protocol, baud=baud, data_hex=data))
    assert rate("uart", 115200) == pytest.approx(1e8 / 868.25)
    assert rate("spi", 1_000_000) == pytest.approx(1e8 / (2 * 50.25))
    assert rate("i2c", 100_000) == pytest.approx(1e8 / (4 * 251.25))
    assert rate("swd", 100_000) == pytest.approx(1e8 / (2 * 500.25))
    with pytest.raises(HardwareError, match="divider floor"):
        rate("uart", 1200)
    with pytest.raises(HardwareError, match="above the fastest"):
        rate("uart", 90_000_000)
    with pytest.raises(HardwareError, match="generator holds"):
        rate("uart", 115200, "55" * 200)
    assert adapter.capture_actual_rate(2_000_000) == 2_000_000
    assert adapter.capture_actual_rate(3_000_000) == pytest.approx(2e8 / 66)
    assert adapter.capture_actual_rate(300_000_000) == 200_000_000
    adapter._dev = None
    with pytest.raises(HardwareError):
        rate("uart", 9600)
    with pytest.raises(HardwareError):
        adapter.capture_actual_rate(1e6)


def test_sweep_endpoints(monkeypatch):
    body = {"base": UART, "axes": [{"field": "baud", "values": [115200]}],
            "repeats": 1}
    with TestClient(app, base_url="http://localhost:8000", headers=HDR) as client:
        capture_manager.disconnect()
        try:
            assert client.post("/api/generator/sweep", json=body).status_code == 502
            capture_manager.connect("mock")
            client.post("/api/control/acquire", json={"force": True})
            bad = {**body, "base": {"protocol": "bitbang"}}
            assert client.post("/api/generator/sweep", json=bad).status_code == 400
            assert client.post("/api/generator/sweep",
                               json={**body, "repeats": 21}).status_code == 422
            started = client.post("/api/generator/sweep", json=body)
            assert started.status_code == 200, started.text
            sweep_job.generator_sweep.wait()
            assert client.get("/api/generator/sweep").json()["state"] == "done"
            assert client.post("/api/generator/sweep/stop").json()["state"] == "done"

            def busy(req, client_id):
                raise SweepBusy("A sweep is already running")
            monkeypatch.setattr(sweep_job.generator_sweep, "start", busy)
            assert client.post("/api/generator/sweep", json=body).status_code == 409
            # the older one-request sweep is refused while the generator is held
            assert capture_manager.reserve_accelerometer("Someone", stop=lambda: None)
            try:
                for path in ("sweep-capture", "sweep"):
                    reply = client.post(f"/api/generator/{path}", json=body
                                        if path == "sweep" else {"base": UART})
                    assert reply.status_code == 409
            finally:
                capture_manager.release_accelerometer()
        finally:
            capture_manager.disconnect()
