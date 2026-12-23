"""The fast paths give the results of the plain algorithms they replaced, and a
Live capture reaches the disk without rewriting its window for every chunk."""
import threading
import time

import numpy as np
import pytest

from app.capture import session_store
from app.capture.capture_manager import CaptureManager
from app.capture.downsample import activity_density, edge_density
from app.capture.lod import LodPyramid
from app.capture.sample_format import WaveformData
from app.capture.session import CaptureSettings, Session
from app.capture.session_store import SessionStore
from app.hardware.base import CaptureResult
from app.measurements.digital import m_channel_skew, m_high_time, m_setup_hold
from app.waveform.analogue import (cross_correlation_delay, lowpass,
                                   threshold_to_digital)
from app.waveform.digital import debounce, min_pulse_filter


def _bits(rng, n, p):
    return (np.cumsum(rng.random(n) < p) & 1).astype(np.uint8)


# ── reference algorithms: one sample or edge at a time ───────────────────────

def _debounce_ref(bits, hold):
    out, stable, count = [], int(bits[0]), 0
    for bit in bits:
        count = 0 if bit == stable else count + 1
        if count >= hold:
            stable, count = int(bit), 0
        out.append(stable)
    return out


def _min_pulse_ref(bits, width):
    out = bits.copy()
    bounds = [0, *(np.flatnonzero(np.diff(bits.astype(np.int8))) + 1), len(bits)]
    for a, b in zip(bounds[1:-1], bounds[2:]):
        if b - a < width:
            out[a:b] = out[a - 1]
    return out.tolist()


def _threshold_ref(sig, level, hysteresis):
    out, state = [], int(sig[0] > level)
    for v in sig:
        if v > level + hysteresis / 2:
            state = 1
        elif v < level - hysteresis / 2:
            state = 0
        out.append(state)
    return out


def _lowpass_ref(sig, cutoff, rate):
    dt, rc = 1 / rate, 1 / (2 * np.pi * cutoff)
    out, acc = [], float(sig[0])
    for v in sig:
        acc += dt / (rc + dt) * (float(v) - acc)
        out.append(acc)
    return out


@pytest.mark.parametrize("n", [1, 2, 3, 16, 17, 250, 1001])
def test_filters_match_the_sample_by_sample_versions(n):
    rng = np.random.default_rng(n)
    for p in (0.0, 0.05, 0.3, 0.8):
        bits = _bits(rng, n, p)
        sig = np.cumsum(rng.normal(size=n)).astype(np.float32)
        for width in (2, 3, 8, 2000):
            assert debounce(bits, width).tolist() == _debounce_ref(bits, width)
            assert min_pulse_filter(bits, width).tolist() == _min_pulse_ref(bits, width)
        for hysteresis in (0.5, 4.0, 1000.0):
            assert (threshold_to_digital(sig, 0.2, hysteresis).tolist()
                    == _threshold_ref(sig, 0.2, hysteresis))
        for cutoff in (0.01, 20.0, 400.0):
            out = lowpass(sig, cutoff, 1000.0)
            assert out.dtype == np.float32
            np.testing.assert_allclose(out, _lowpass_ref(sig, cutoff, 1000.0),
                                       rtol=1e-6, atol=1e-6)


@pytest.mark.parametrize("kind", ["noise", "square", "sine", "flat"])
def test_correlation_picks_the_lag_of_the_direct_correlation(kind):
    rng = np.random.default_rng(5)
    for n in (2, 3, 100, 777):
        t = np.arange(n)
        a = {"noise": rng.normal(size=n), "square": (t % 20 < 10) * 3.3,
             "sine": np.sin(t / 9), "flat": np.zeros(n)}[kind].astype(np.float32)
        b = np.roll(a, 4)
        aa = a.astype(np.float64) - float(np.mean(a))
        bb = b.astype(np.float64) - float(np.mean(b))
        corr = np.correlate(aa, bb, mode="full")
        lags = np.flatnonzero(corr >= corr.max() - max(abs(corr.max()) * 1e-12, 1e-12)) - (n - 1)
        got = cross_correlation_delay(a, b, 1e6)
        assert got["lag_samples"] == max(lags.tolist(), key=abs)
        norm = float(np.linalg.norm(aa) * np.linalg.norm(bb))
        assert got["correlation"] == pytest.approx(corr.max() / norm if norm else 0.0)


def test_edge_timing_matches_a_scan_of_every_edge():
    rng = np.random.default_rng(3)
    for p in (0.02, 0.3):
        a, b = _bits(rng, 3000, p), _bits(rng, 3000, p)
        wf = WaveformData(sample_rate=1e4, digital=a.astype(np.uint16) | b.astype(np.uint16) << 1)

        class Ctx:
            sample_rate = wf.sample_rate
            settings: dict = {}

            @staticmethod
            def digital(ref):
                return wf.channel_bits(ref)

        data = np.flatnonzero(np.diff(a.astype(np.int8))) + 1
        clock = np.flatnonzero(np.diff(b.astype(np.int8)) > 0) + 1
        rise = np.flatnonzero(np.diff(a.astype(np.int8)) > 0) + 1
        fall = np.flatnonzero(np.diff(a.astype(np.int8)) < 0) + 1
        got = m_setup_hold(Ctx, ["d0", "d1"])
        assert got["min_setup"] == min(e - d for e in clock for d in data if d < e) / 1e4
        assert got["min_hold"] == min(d - e for e in clock for d in data if d > e) / 1e4
        near = [min(abs(int(x) - clock)) for x in rise]
        near = [d for d in near if d <= 10]
        got = m_channel_skew(Ctx, ["d0", "d1"])
        assert (got["pairs"], got["value"]) == (len(near), pytest.approx(np.mean(near) / 1e4))
        widths = [min(f - r for f in fall if f > r) for r in rise if (fall > r).any()]
        assert m_high_time(Ctx, ["d0"])["value"] == pytest.approx(np.mean(widths) / 1e4)


@pytest.mark.parametrize("n", [0, 1, 2, 5, 1024, 1025, 5000])
def test_activity_is_the_sum_of_every_channels_edges(n):
    packed = np.random.default_rng(n).integers(0, 65536, n).astype(np.uint16)
    for bins in (1, 7, 1024):
        got = activity_density(packed, bins)
        want = sum(edge_density((packed >> c & 1).astype(np.uint8), len(got))
                   for c in range(16))
        assert got.dtype == np.uint32 and got.tolist() == want.tolist()


# ── Live ─────────────────────────────────────────────────────────────────────

def _assert_same_lod(got: LodPyramid, want: LodPyramid):
    assert len(got.digital_levels) == len(want.digital_levels)
    for g, w in zip(got.digital_levels, want.digital_levels):
        assert g.bin_size == w.bin_size
        assert np.array_equal(g.and_mask, w.and_mask)
        assert np.array_equal(g.or_mask, w.or_mask)
        assert np.array_equal(g.edges, w.edges)
    assert got.analog_levels.keys() == want.analog_levels.keys()
    for name in want.analog_levels:
        for g, w in zip(got.analog_levels[name], want.analog_levels[name], strict=True):
            assert np.array_equal(g.vmin, w.vmin) and np.array_equal(g.vmax, w.vmax)


@pytest.mark.parametrize("chunks", [[64], [160, 16, 480], [50], [7, 16, 9, 32], [3000]])
@pytest.mark.parametrize("window", [1000, 2048])
def test_a_live_lod_extended_chunk_by_chunk_equals_a_fresh_one(tmp_path, chunks, window):
    rng = np.random.default_rng(window)
    manager = CaptureManager(SessionStore(tmp_path))
    wf, lod, position = None, None, 0
    for i in range(60):
        n = chunks[i % len(chunks)]
        result = CaptureResult(
            sample_rate=1e6, digital=rng.integers(0, 65536, n).astype(np.uint16),
            analog={"a1": rng.normal(size=n).astype(np.float32)})
        wf = manager._append_waveform(wf, result, window)
        position += n
        assert wf.origin == position - wf.num_samples
        if i % 3 == 2:                          # several chunks between fetches
            continue
        lod = LodPyramid(wf, previous=lod)
        _assert_same_lod(lod, LodPyramid(wf))


def test_a_window_whose_channels_moved_unequally_has_no_origin(tmp_path):
    manager = CaptureManager(SessionStore(tmp_path))
    digital = np.zeros(8, dtype=np.uint16)
    volts = np.zeros(8, dtype=np.float32)
    first = manager._append_waveform(
        None, CaptureResult(sample_rate=1, digital=digital, analog={"a1": volts}), 12)
    assert first.origin == 0
    missing = manager._append_waveform(first, CaptureResult(sample_rate=1, digital=digital), 12)
    assert missing.origin is None
    uneven = manager._append_waveform(
        None, CaptureResult(sample_rate=1, digital=digital, analog={"a1": volts[:5]}), 12)
    assert uneven.origin is None


def _window(value, n=100, origin=0):
    return WaveformData(sample_rate=1e6, origin=origin,
                        digital=np.full(n, value, dtype=np.uint16))


def _on_disk(root, session_id):
    return SessionStore(root).load_waveform(session_id)


def test_live_chunks_are_visible_at_once_and_written_at_most_once_an_interval(
        tmp_path, monkeypatch):
    monkeypatch.setattr(session_store, "LIVE_PERSIST_S", 0.3)
    store = SessionStore(tmp_path, cache_size=1)
    writes = []
    write = store._write_waveform
    monkeypatch.setattr(store, "_write_waveform",
                        lambda sid, wf: (writes.append(int(wf.digital[0])), write(sid, wf)))
    session = Session(name="live")
    for value in range(20):
        store.save_live(session, _window(value))
        # neither the file being behind nor other sessions pushing it out of
        # the cache may show an older window
        store._cache_put(store._wf_cache, "other", _window(0))
        assert store.load_waveform(session.id).digital[0] == value
        assert store.get(session.id) is session
    assert writes == []
    deadline = time.monotonic() + 5
    while not writes and time.monotonic() < deadline:
        time.sleep(0.02)
    assert writes == [19]                        # with no further chunk needed
    store.save_live(session, _window(20))
    store.finish_live(session.id)
    store.finish_live(session.id)
    assert writes == [19, 20]
    assert _on_disk(tmp_path, session.id).digital[0] == 20
    assert not store._live and not store._live_dirty


def test_flush_duplicate_and_delete_see_the_held_back_window(tmp_path):
    store = SessionStore(tmp_path)
    kept, gone = Session(name="kept"), Session(name="gone")
    store.save_live(kept, _window(7))
    store.save_live(gone, _window(8))
    copy = store.duplicate(kept.id)
    assert _on_disk(tmp_path, copy.id).digital[0] == 7
    assert store.delete(gone.id)
    store.save_live(kept, _window(9))
    store.flush_live()
    assert _on_disk(tmp_path, kept.id).digital[0] == 9
    assert not (tmp_path / gone.id).exists()
    assert store.load_waveform(gone.id) is None


def test_a_failed_background_write_reaches_the_capture_and_keeps_the_window(
        tmp_path, monkeypatch):
    monkeypatch.setattr(session_store, "LIVE_PERSIST_S", 0.01)
    store = SessionStore(tmp_path)
    write = store._write_waveform
    failed = threading.Event()

    def full(_sid, _wf):
        failed.set()
        raise OSError("disk full")

    monkeypatch.setattr(store, "_write_waveform", full)
    session = Session(name="live")
    store.save_live(session, _window(1))
    assert failed.wait(5)
    deadline = time.monotonic() + 5
    while store._live_error is None and time.monotonic() < deadline:
        time.sleep(0.01)
    with pytest.raises(OSError, match="disk full"):
        store.save_live(session, _window(2))
    monkeypatch.setattr(store, "_write_waveform", write)
    store.finish_live(session.id)
    assert _on_disk(tmp_path, session.id).digital[0] == 1


def test_the_live_lod_follows_the_window(tmp_path):
    store = SessionStore(tmp_path)
    session = Session(name="live")
    store.save_live(session, _window(1, 4096))
    first = store.get_lod(session.id)
    assert store.get_lod(session.id) is first
    store.save_live(session, _window(2, 4096, origin=64))
    second = store.get_lod(session.id)
    assert second is not first and second.origin == 64
    store.finish_live(session.id)


class _Streamer:
    """A device whose stream ends by itself, by Stop, or with an error."""

    def __init__(self, end):
        self.end = end

    def is_connected(self):
        return True

    def disconnect(self):
        pass

    def get_metadata(self):
        from app.capture.session import DeviceMetadata
        return DeviceMetadata(driver="test", device_name="t", connection="t", mock=True)

    def stream_capture(self, _settings, stop_evt=None):
        for value in range(1, 6):
            yield CaptureResult(sample_rate=1e6,
                                digital=np.full(64, value, dtype=np.uint16))
        if self.end == "error":
            raise RuntimeError("cable out")
        if self.end == "stop":
            stop_evt.set()
            yield CaptureResult(sample_rate=1e6, digital=np.zeros(64, dtype=np.uint16))


@pytest.mark.parametrize("end,state", [("end", "done"), ("stop", "cancelled"),
                                       ("error", "error")])
def test_a_live_capture_is_on_disk_however_it_ends(tmp_path, monkeypatch, end, state):
    monkeypatch.setattr(session_store, "LIVE_PERSIST_S", 60)
    manager = CaptureManager(SessionStore(tmp_path))
    manager.device = _Streamer(end)
    settings = CaptureSettings(mode="rolling", num_samples=256, sample_rate=1e6,
                               auto_rearm=True)
    manager._capture_worker(settings, "live")
    assert manager.capture_state == state
    saved = _on_disk(tmp_path, manager.last_session_id)
    assert saved.digital.tolist() == sum(([v] * 64 for v in (2, 3, 4, 5)), [])
    assert SessionStore(tmp_path).get(manager.last_session_id).num_samples == 256


def test_a_live_capture_that_cannot_be_saved_ends_in_error(tmp_path, monkeypatch):
    monkeypatch.setattr(session_store, "LIVE_PERSIST_S", 60)
    manager = CaptureManager(SessionStore(tmp_path))
    manager.device = _Streamer("end")

    def full(_session_id):
        raise OSError("disk full")

    monkeypatch.setattr(manager.store, "finish_live", full)
    manager._capture_worker(
        CaptureSettings(mode="rolling", num_samples=256, auto_rearm=True), "live")
    assert manager.capture_state == "error"
    assert "disk full" in manager.last_error


def test_threshold_with_hysteresis_of_an_empty_signal_is_empty():
    assert threshold_to_digital(np.zeros(0), 0.2, 0.5).tolist() == []


def test_a_rebuilt_lod_of_an_unchanged_window_reuses_every_bin():
    wf = WaveformData(sample_rate=1e6, origin=0,
                      digital=np.arange(4096, dtype=np.uint16))
    _assert_same_lod(LodPyramid(wf, previous=LodPyramid(wf)), LodPyramid(wf))


def test_an_ordinary_save_replaces_a_live_window(tmp_path):
    store = SessionStore(tmp_path)
    session = Session(name="live")
    store.save_live(session, _window(1))
    store.save_waveform(session.id, _window(2))
    assert store.load_waveform(session.id).digital[0] == 2
    assert not store._live_dirty
    store.finish_live(session.id)
    assert _on_disk(tmp_path, session.id).digital[0] == 2


def test_a_write_that_fails_after_the_session_ended_is_not_retried(tmp_path, monkeypatch):
    store = SessionStore(tmp_path)
    session = Session(name="live")
    store.save_live(session, _window(1))

    def ended_meanwhile(_sid, _wf):
        store._live.pop(session.id)
        raise OSError("disk full")

    monkeypatch.setattr(store, "_write_waveform", ended_meanwhile)
    with pytest.raises(OSError, match="disk full"):
        store.flush_live()
    assert not store._live_dirty


def test_a_lod_of_a_window_replaced_meanwhile_is_not_kept(tmp_path, monkeypatch):
    store = SessionStore(tmp_path)
    session = Session(name="live")
    store.save_live(session, _window(1, 4096))
    build = session_store.LodPyramid

    def replaced_meanwhile(wf, previous=None):
        store._live[session.id] = _window(2, 4096, origin=64)
        return build(wf, previous=previous)

    monkeypatch.setattr(session_store, "LodPyramid", replaced_meanwhile)
    assert store.get_lod(session.id).origin == 0
    assert session.id not in store._lod_cache
    store.finish_live(session.id)
