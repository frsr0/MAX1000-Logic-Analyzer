"""Hardware-stats plumbing: image-independent live health for the web app."""
from types import SimpleNamespace

import numpy as np
import pytest

from app.capture.capture_manager import CaptureManager
from app.capture.session import CaptureSettings
from app.capture.session_store import SessionStore
from app.hardware.base import CaptureResult
from app.hardware.mock_device import MockDevice


def test_status_reports_capture_health_and_active_live_state(tmp_path):
    manager = CaptureManager(SessionStore(tmp_path / "health-status"))
    health = manager.status()["capture_health"]
    assert health == {
        "mode": "", "dropped_samples": None, "gaps": 0,
        "truncated_captures": 0,
        "observed_seconds": 0.0, "elapsed_seconds": 0.0,
        "observed_fraction": None, "active": False,
    }
    manager.capture_state = "capturing"
    assert manager.status()["capture_health"]["active"] is True


def test_record_live_result_accumulates_dropped_samples_gaps_and_time(
        monkeypatch, tmp_path):
    import app.capture.capture_manager as manager_module
    manager = CaptureManager(SessionStore(tmp_path / "health-record"))
    live = {"first_sample_at": None, "mode": "rolling", "observed_seconds": 0.0,
            "dropped_samples": None, "gaps": 0}

    monkeypatch.setattr(manager_module.time, "monotonic",
                        lambda: next(times))
    times = iter([100.0, 102.0, 104.0, 106.0])

    manager._record_live_result(
        live, CaptureResult(sample_rate=0, digital=np.zeros(3, dtype=np.uint16)))
    assert manager.capture_health == {
        "mode": "rolling", "dropped_samples": None, "gaps": 0,
        "truncated_captures": 0,
        "observed_seconds": 0.0, "elapsed_seconds": 0.0,
        "observed_fraction": None,
    }

    manager._record_live_result(
        live, CaptureResult(sample_rate=1000, digital=np.zeros(10, dtype=np.uint16),
                            dropped_samples=5, gaps=1))
    assert manager.capture_health["dropped_samples"] == 5
    assert manager.capture_health["gaps"] == 1
    assert manager.capture_health["observed_seconds"] == 0.01
    assert manager.capture_health["observed_fraction"] == 0.005

    manager._record_live_result(
        live, CaptureResult(sample_rate=1000, digital=np.zeros(10, dtype=np.uint16),
                            dropped_samples=8, gaps=2))
    assert manager.capture_health["dropped_samples"] == 13
    assert manager.capture_health["gaps"] == 3
    assert manager.capture_health["observed_seconds"] == 0.02

    live["dropped_samples"] = 65530
    manager._record_live_result(
        live, CaptureResult(sample_rate=1000, digital=np.zeros(10, dtype=np.uint16),
                            dropped_samples=10))
    assert manager.capture_health["dropped_samples"] == 0xFFFF


def test_health_names_the_rate_a_slowed_live_really_samples_at(tmp_path):
    manager = CaptureManager(SessionStore(tmp_path))
    live = {"mode": "rolling", "observed_seconds": 0.0, "dropped_samples": None, "gaps": 0}
    chunk = dict(sample_rate=5e6, digital=np.zeros(8, dtype=np.uint16))
    manager._record_live_result(live, CaptureResult(**chunk))
    assert "held_from_rate" not in manager.capture_health
    manager._record_live_result(live, CaptureResult(**chunk, held_from_rate=1.25e6))
    assert manager.capture_health["held_from_rate"] == 1.25e6


def test_narrow_stream_worker_reports_drop_and_gap_health(tmp_path):
    class StreamDevice:
        def get_metadata(self):
            return MockDevice().get_metadata()

        def stream_capture(self, settings, stop_evt=None):
            yield CaptureResult(sample_rate=1_000_000,
                                digital=np.ones(4, dtype=np.uint16),
                                dropped_samples=5, gaps=1)
            yield CaptureResult(sample_rate=1_000_000,
                                digital=np.ones(4, dtype=np.uint16),
                                dropped_samples=3)

    manager = CaptureManager(SessionStore(tmp_path / "health-stream"))
    manager.device = StreamDevice()
    manager._capture_worker(
        CaptureSettings(mode="digital_narrow", num_samples=4), "")
    health = manager.capture_health
    assert manager.capture_state == "done"
    assert health["dropped_samples"] == 8
    assert health["gaps"] == 1
    assert health["observed_seconds"] == 8 / 1_000_000


def test_finite_live_worker_accumulates_dropped_samples(tmp_path):
    class LiveDevice:
        def __init__(self):
            self.calls = 0

        def get_metadata(self):
            return MockDevice().get_metadata()

        def capture(self, settings, progress=None, stop_evt=None):
            self.calls += 1
            if self.calls == 2:
                stop_evt.set()
            return CaptureResult(sample_rate=1_000_000,
                                 digital=np.ones(4, dtype=np.uint16),
                                 dropped_samples=7, gaps=1)

    manager = CaptureManager(SessionStore(tmp_path / "health-finite"))
    manager.device = LiveDevice()
    manager._capture_worker(CaptureSettings(
        mode="continuous", num_samples=4, auto_rearm=True), "")
    assert manager.capture_state == "cancelled"
    assert manager.capture_health["dropped_samples"] == 14
    assert manager.capture_health["gaps"] == 2


def test_over_driven_stream_error_is_kept_as_user_readable_state(tmp_path):
    class OverdrivenDevice:
        def stream_capture(self, settings, stop_evt=None):
            raise RuntimeError(
                "capture is over-driven: the FPGA cannot store "
                "50.0 MS/s without loss; lower the sample rate")
            yield  # pragma: no cover - generator contract

    manager = CaptureManager(SessionStore(tmp_path / "health-overdriven"))
    manager.device = OverdrivenDevice()
    manager._capture_worker(
        CaptureSettings(mode="digital_narrow", num_samples=4), "")
    assert manager.capture_state == "error"
    assert "capture is over-driven" in manager.last_error
    assert "lower the sample rate" in manager.last_error


def test_truncated_captures_are_counted_separately_from_dropped_samples(
        monkeypatch, tmp_path):
    """A finite capture that outran the SDRAM pump reported no dropped samples
    (the counter is continuous-only), so truncation needs its own counter."""
    import app.capture.capture_manager as manager_module
    manager = CaptureManager(SessionStore(tmp_path / "health-truncated"))
    live = {"first_sample_at": None, "mode": "rolling", "observed_seconds": 0.0,
            "dropped_samples": None, "gaps": 0, "truncated_captures": 0}
    monkeypatch.setattr(manager_module.time, "monotonic", lambda: 102.0)

    manager._record_live_result(live, CaptureResult(
        sample_rate=1000, digital=np.zeros(10, dtype=np.uint16),
        dropped_samples=4, gaps=0, truncated=True))
    assert manager.capture_health["truncated_captures"] == 1
    assert manager.capture_health["dropped_samples"] == 4

    manager._record_live_result(live, CaptureResult(
        sample_rate=1000, digital=np.zeros(10, dtype=np.uint16),
        truncated=True))
    assert manager.capture_health["truncated_captures"] == 2

    manager._record_live_result(live, CaptureResult(
        sample_rate=1000, digital=np.zeros(10, dtype=np.uint16)))
    assert manager.capture_health["truncated_captures"] == 2
    assert manager.capture_health["dropped_samples"] == 4


def test_single_shot_worker_counts_a_truncated_capture(tmp_path):
    """Single-shot captures have no accumulated live window; the counter is
    still reported for the run so the status snapshot is honest."""
    class TruncatedDevice:
        def get_metadata(self):
            return MockDevice().get_metadata()

        def capture(self, settings, progress=None, stop_evt=None):
            return CaptureResult(sample_rate=1_000_000,
                                 digital=np.ones(2, dtype=np.uint16),
                                 truncated=True)

    manager = CaptureManager(SessionStore(tmp_path / "health-single"))
    manager.device = TruncatedDevice()
    manager._capture_worker(CaptureSettings(mode="single", num_samples=4), "")

    assert manager.capture_state == "done"
    assert manager.capture_health["truncated_captures"] == 1
    assert manager.capture_health["dropped_samples"] is None


def test_start_capture_rejects_live_rates_above_the_ceiling(tmp_path):
    import pytest
    from app.hardware.base import HardwareError
    from app.capture.session import DeviceMetadata
    from app.hardware.existing_host_adapter import ExistingHostAdapter

    manager = CaptureManager(SessionStore(tmp_path / "live-ceiling"))
    adapter = ExistingHostAdapter()
    adapter._dev = SimpleNamespace(sample_clk=200_000_000)
    adapter._meta = DeviceMetadata(driver="ols_spi", device_name="MAX1000")
    manager.device = adapter
    manager.device_kind = "hardware"
    for settings, limit in [
            (CaptureSettings(mode="rolling", auto_rearm=True,
                             sample_rate=2_000_000), "1.25 MHz"),
            (CaptureSettings(mode="digital_narrow", enabled_digital=[0],
                             sample_rate=25_000_000), "20 MHz")]:
        with pytest.raises(HardwareError, match=f"exceeds the {limit} limit"):
            manager.start_capture(settings)
        assert manager.capture_state not in ("armed", "capturing")

def _health_after(monkeypatch, tmp_path, chunks):
    """capture_health after (arrival time, samples, rate) chunks."""
    import app.capture.capture_manager as manager_module
    manager = CaptureManager(SessionStore(tmp_path / "health-clock"))
    live = {"first_sample_at": None, "mode": "rolling", "observed_seconds": 0.0,
            "dropped_samples": None, "gaps": 0}
    for at, samples, rate in chunks:
        monkeypatch.setattr(manager_module.time, "monotonic", lambda at=at: at)
        manager._record_live_result(live, CaptureResult(
            sample_rate=rate, digital=np.zeros(samples, dtype=np.uint16)))
    return manager.capture_health


def test_gap_free_stream_reads_all_real_time_from_its_first_sample(
        monkeypatch, tmp_path):
    # Setup took 3 s before the first sample; then 50 ms windows arrive every
    # 50 ms, each a constant read latency after its last sample.
    chunks = [(103.0 + 0.05 * i, 50, 1000) for i in range(1, 41)]
    health = _health_after(monkeypatch, tmp_path, chunks)
    assert health["observed_seconds"] == pytest.approx(2.0)
    assert health["elapsed_seconds"] == pytest.approx(2.0)
    assert health["observed_fraction"] == pytest.approx(1.0)


def test_repeated_captures_with_dead_time_read_below_full_real_time(
        monkeypatch, tmp_path):
    # 10 ms captures one second apart: about 1% of real time is recorded.
    chunks = [(100.0 + i, 10, 1000) for i in range(11)]
    health = _health_after(monkeypatch, tmp_path, chunks)
    assert health["observed_fraction"] == pytest.approx(0.11 / 10.01)


def test_read_latency_jitter_never_reports_more_than_all_real_time(
        monkeypatch, tmp_path):
    # The second window arrives 10 ms early.
    health = _health_after(monkeypatch, tmp_path,
                           [(100.0, 50, 1000), (100.04, 50, 1000)])
    assert health["observed_seconds"] == pytest.approx(0.1)
    assert health["observed_fraction"] == 1.0

def test_reconnecting_keeps_the_callers_control_but_disconnect_releases_it(
        tmp_path):
    # The web app auto-connects on load; a second connect racing it replaces
    # the device and must not drop the control the caller just acquired.
    manager = CaptureManager(SessionStore(tmp_path / "health-control"))
    manager.control.acquire("owner", "playwright")
    manager.connect("mock")
    manager.connect("mock")
    assert manager.control.holder == "owner"
    assert manager.device_kind == "mock"
    manager.disconnect()
    assert manager.control.holder is None


def test_ring_span_replaces_the_clock_when_chunks_report_it(
        monkeypatch, tmp_path):
    import app.capture.capture_manager as manager_module
    manager = CaptureManager(SessionStore(tmp_path / "health-span"))
    live = {"first_sample_at": None, "mode": "rolling", "observed_seconds": 0.0,
            "dropped_samples": None, "gaps": 0}
    monkeypatch.setattr(manager_module.time, "monotonic", lambda: 500.0)
    # arrival times say nothing: 2 kept of 2 covered, then 1 kept of 3
    manager._record_live_result(live, CaptureResult(
        sample_rate=1000, digital=np.zeros(2000, dtype=np.uint16),
        span_seconds=2.0))
    assert manager.capture_health["observed_fraction"] == 1.0
    assert manager.capture_health["elapsed_seconds"] == 2.0
    manager._record_live_result(live, CaptureResult(
        sample_rate=1000, digital=np.zeros(1000, dtype=np.uint16),
        span_seconds=3.0, gaps=1))
    assert manager.capture_health["observed_fraction"] == pytest.approx(3 / 5)
    assert manager.capture_health["elapsed_seconds"] == 5.0
