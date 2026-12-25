"""Persistence display: trigger alignment, the density grid, and following a
Live stream through overlapping windows without losing or repeating a pass."""
from __future__ import annotations

import numpy as np
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import waveform as waveform_api
from app.capture.sample_format import WaveformData
from app.capture.session import Session, default_analog_channels, default_digital_channels
from app.main import app
from app.state import capture_manager, store
from app.waveform.persistence import apply_holdoff, find_triggers, render

RATE = 1_000_000.0
US = 1e-6


def _session(digital=None, analog=None, rate=RATE, origin=None, derived=None):
    analog = {k: np.asarray(v, dtype=np.float32) for k, v in (analog or {}).items()}
    channels = default_digital_channels(16) if digital is not None else []
    ids = default_analog_channels(len(analog))
    for info, key in zip(ids, analog):
        info.id = key
    session = Session(name="persist", channels=channels + ids)
    store.save(session)
    _put(session, digital, analog, rate, origin, derived)
    return session


def _put(session, digital=None, analog=None, rate=RATE, origin=None, derived=None):
    store.save_waveform(session.id, WaveformData(
        sample_rate=rate, digital=None if digital is None else np.asarray(digital, dtype=np.uint16),
        analog={k: np.asarray(v, dtype=np.float32) for k, v in (analog or {}).items()},
        derived_digital=derived or {}, origin=origin))


def _get(session, channel, **kwargs):
    return waveform_api.persistence(session.id, channel, **kwargs)


def _square(n=4000, period=100):
    return (np.arange(n) % period >= period // 2).astype(np.uint16)


def test_known_jitter_shows_the_known_spread():
    # d0 rises every 100 samples; d1 rises 20, 21, 22 or 23 samples later.
    d0 = _square(4000, 100)
    d1 = np.zeros(4000, dtype=np.uint16)
    delays = []
    for k in range(39):
        rise = 50 + 100 * k
        delay = 20 + k % 4
        d1[rise + delay:rise + 60] = 1
        delays.append(delay)
    session = _session(digital=d0 | (d1 << 1))
    # 1 column per sample, the trigger at column 10's left edge
    got = _get(session, "d1", trigger="d0", before=10 * US, after=54 * US, bins_x=64)
    assert got["kind"] == "digital" and got["units"] == "" and got["passes"] == 39
    assert (got["bins_y"], got["v_min"], got["v_max"]) == (32, -0.2, 1.2)
    grid = np.array(got["grid"])
    high, low = 31 - round(1.2 / 1.4 * 31), 31 - round(0.2 / 1.4 * 31)
    mid = grid[16]
    # the vertical lines of the transitions: one column per delay, sharing evenly
    edges = {10 + d - 1: delays.count(d) for d in (20, 21, 22, 23)}
    assert {int(c): int(mid[c]) for c in np.flatnonzero(mid)} == edges
    assert grid[low][0] == 39 and grid[high][0] == 0
    assert grid[high][45] == 39 and grid[low][45] == 0


def test_analog_spread_and_subsample_alignment():
    # A ramped edge whose start moves by up to 3 samples against the trigger.
    n = 3000
    trig = _square(n, 200)
    shown = np.zeros(n)
    for k, rise in enumerate(range(100, n, 200)):
        start = rise + 30 + (k % 2) * 3
        shown[start:start + 10] = np.linspace(0.3, 3.0, 10)
        shown[start + 10:start + 60] = 3.0
    session = _session(digital=trig, analog={"a0": shown})
    got = _get(session, "a0", trigger="d0", before=10 * US, after=90 * US,
               bins_x=100, bins_y=64, v_min=0.0, v_max=3.3)
    grid = np.array(got["grid"])
    mid = grid[32]
    assert got["kind"] == "analog" and got["units"] == "V" and got["trigger_units"] == ""
    # 1.65 V is crossed 4.5 samples into the ramp: columns 44 and 47 only
    half = got["passes"] // 2
    assert np.flatnonzero(mid[:90]).tolist() == [44, 47]
    assert abs(int(mid[44]) - half) <= 1 and mid[44] + mid[47] == got["passes"]


@pytest.mark.parametrize("window,step", [(700, 130), (500, 37), (2000, 1500), (640, 1)])
def test_rolling_windows_give_exactly_the_grid_of_one_call(window, step):
    rng = np.random.default_rng(window + step)
    n = 6000
    edges = np.cumsum(rng.integers(20, 90, 300))
    edges = edges[edges < n]
    levels = np.zeros(n)
    for a, b in zip(edges[::2], edges[1::2]):
        levels[a:b] = 3.0
    signal = (np.convolve(levels, np.ones(7) / 7, mode="same")
              + rng.normal(0, 0.05, n)).astype(np.float32)
    digital = (signal > 1.0).astype(np.uint16)
    fixed = dict(trigger="a0", before=40.3 * US, after=81.7 * US, bins_x=48, bins_y=32,
                 level=1.5, hysteresis=0.3, v_min=-0.5, v_max=3.5, max_passes=10_000)
    for channel, holdoff in (("a0", 0.0), ("a0", 150 * US), ("d0", 0.0)):
        session = _session(digital=digital, analog={"a0": signal}, origin=0)
        whole = _get(session, channel, holdoff=holdoff, **fixed)
        assert whole["passes"] > 10
        total = np.zeros_like(np.array(whole["grid"]))
        passes, since = 0, None
        end = int(rng.integers(1, window))
        while True:
            origin = max(0, end - window)
            _put(session, digital[origin:end], {"a0": signal[origin:end]}, origin=origin)
            got = _get(session, channel, holdoff=holdoff, since=since, **fixed)
            assert not got["gap"] and not got["restarted"] and got["tracked"]
            total += np.array(got["grid"])
            passes, since = passes + got["passes"], got["next"]
            if end == n:
                break
            end = min(n, end + int(rng.integers(1, step + 1)) if step > 1 else end + 97)
        assert passes == whole["passes"]
        assert np.array_equal(total, np.array(whole["grid"]))


def test_passes_at_the_window_borders():
    d = np.zeros(100, dtype=np.uint16)
    d[10:20] = 1
    d[90:] = 1
    session = _session(digital=d, origin=0)
    # exactly from sample 0 to sample 99
    both = _get(session, "d0", before=10 * US, after=9 * US, bins_x=19)
    assert both["passes"] == 2
    assert _get(session, "d0", before=11 * US, after=9 * US)["passes"] == 1
    late = _get(session, "d0", before=10 * US, after=10 * US)
    assert late["passes"] == 1
    # the pass at 90 is incomplete: not lost, counted once there is more
    _put(session, np.concatenate((d, np.ones(10, dtype=np.uint16))), origin=0)
    assert _get(session, "d0", before=10 * US, after=10 * US, since=late["next"])["passes"] == 1
    # start/end limit what a pass may use
    assert _get(session, "d0", before=10 * US, after=9 * US, start=1)["passes"] == 1
    assert _get(session, "d0", before=10 * US, after=9 * US, end=99)["passes"] == 1
    empty = _get(session, "d0", before=10 * US, after=9 * US, start=50, end=50)
    assert empty["passes"] == 0 and empty["too_short"] and empty["next"] is None


def test_gap_restart_and_untracked_capture():
    session = _session(digital=_square(1000), origin=0)
    first = _get(session, "d0", before=10 * US, after=10 * US)
    _put(session, _square(1000), origin=5000)
    moved = _get(session, "d0", before=10 * US, after=10 * US, since=first["next"])
    assert moved["gap"] and not moved["restarted"] and moved["passes"] == 10
    restarted = _get(session, "d0", before=10 * US, after=10 * US, since=1e9)
    assert restarted["restarted"] and not restarted["gap"] and restarted["passes"] == 10
    # a long holdoff puts next past the end without that being a restart
    held = _get(session, "d0", before=10 * US, after=10 * US, holdoff=5000 * US)
    again = _get(session, "d0", before=10 * US, after=10 * US, holdoff=5000 * US,
                 since=held["next"])
    assert held["passes"] == 1 and not again["restarted"] and again["passes"] == 0
    _put(session, _square(1000))
    lost = _get(session, "d0", before=10 * US, after=10 * US, since=first["next"])
    assert lost["gap"] and not lost["tracked"] and lost["next"] is None
    assert lost["passes"] == 10
    # nothing complete yet: since is handed back, not advanced
    _put(session, _square(15), origin=0)
    short = _get(session, "d0", before=10 * US, after=10 * US, since=3.0)
    assert short["too_short"] and short["next"] == 3.0 and short["data_s"] == pytest.approx(15 * US)


def test_stream_gaps_come_from_the_capture_that_made_the_session():
    session = _session(digital=_square(300))
    assert _get(session, "d0")["stream_gaps"] is None
    before = capture_manager.last_session_id, capture_manager.capture_health
    capture_manager.last_session_id, capture_manager.capture_health = session.id, {"gaps": 3}
    try:
        assert _get(session, "d0")["stream_gaps"] == 3
    finally:
        capture_manager.last_session_id, capture_manager.capture_health = before


def test_default_window_comes_from_the_trigger_period():
    session = _session(digital=_square(1000, 100))
    got = _get(session, "d0")
    assert got["period_s"] == pytest.approx(100 * US)
    assert got["before_s"] == pytest.approx(25 * US) and got["after_s"] == pytest.approx(175 * US)
    flat = _session(digital=np.zeros(1000))
    none = _get(flat, "d0")
    assert none["triggers"] == 0 and none["passes"] == 0 and none["period_s"] is None
    assert none["before_s"] + none["after_s"] == pytest.approx(100 * US)
    assert none["data_min"] is None and not np.array(none["grid"]).any()


def test_falling_edge_cap_and_level():
    session = _session(analog={"a0": np.tile(np.r_[np.full(50, 0.2), np.full(50, 0.8)], 20)})
    fixed = dict(before=10 * US, after=10 * US, bins_x=20, bins_y=16)
    # the channel's threshold (1.65 V) is never crossed
    default = _get(session, "a0", **fixed)
    assert default["triggers"] == 0 and default["level"] == pytest.approx(1.65)
    got = _get(session, "a0", level=0.5, edge="falling", max_passes=5, **fixed)
    assert (got["passes"], got["skipped"]) == (5, 19 - 5)
    assert got["hysteresis"] == pytest.approx(0.03)
    assert got["v_min"] == pytest.approx(0.17) and got["v_max"] == pytest.approx(0.83)
    grid = np.array(got["grid"])
    assert grid[1, 0] == 5 and grid[-2, -1] == 5 and grid[1, -1] == 0


def test_clipping_negative_values_and_a_flat_channel():
    trig = _square(600)
    session = _session(digital=trig, analog={"a0": np.where(trig, 4.0, -4.0), "a1": np.ones(600)})
    got = _get(session, "a0", trigger="d0", before=10 * US, after=10 * US,
               bins_x=20, bins_y=9, v_min=-1.0, v_max=1.0)
    assert got["clipped_low"] > 0 and got["clipped_high"] > 0
    assert (got["data_min"], got["data_max"]) == (-4.0, 4.0)
    assert np.array(got["grid"])[0].sum() > 0 and np.array(got["grid"])[-1].sum() > 0
    flat = _get(session, "a1", trigger="d0", before=10 * US, after=10 * US)
    assert (flat["v_min"], flat["v_max"]) == (0.5, 1.5)
    nothing = _get(session, "a1", trigger="a1", start=5, end=5)
    assert nothing["passes"] == 0 and nothing["hysteresis"] == 0.0
    assert (nothing["v_min"], nothing["v_max"]) == (-0.5, 0.5)


def test_derived_channels_and_their_thresholds():
    wave = np.tile(np.r_[np.full(20, -2.0), np.full(20, 3.0)], 10)
    session = _session(analog={"a0": wave},
                       derived={"x1": (wave > 0).astype(np.uint8)})
    got = _get(session, "x1", before=5 * US, after=5 * US)
    assert got["kind"] == "digital" and got["passes"] == 10
    # a channel the session does not list still has a level
    session.channels = []
    store.save(session)
    assert _get(session, "a0", before=5 * US, after=5 * US)["level"] == pytest.approx(1.65)


@pytest.mark.parametrize("kwargs", [
    {"edge": "both"}, {"before": float("nan"), "after": 1e-6}, {"level": float("inf")},
    {"since": float("nan")}, {"holdoff": -1.0}, {"hysteresis": -0.1},
    {"before": 1e-6}, {"after": 1e-6}, {"before": 0.0, "after": 0.0},
    {"before": -1e-6, "after": 5e-6}, {"before": 5e-6, "after": -1e-6},
    {"before": 0.0, "after": 100.0}, {"bins_x": 15}, {"bins_x": 2000}, {"bins_y": 7},
    {"max_passes": 0}, {"v_min": 0.0}, {"v_max": 0.0}, {"v_min": 1.0, "v_max": 1.0},
    {"v_min": -1.7e308, "v_max": 1.7e308},
])
def test_bad_input_is_a_clear_400(kwargs):
    session = _session(digital=_square(200))
    with pytest.raises(HTTPException) as caught:
        _get(session, "d0", **kwargs)
    assert caught.value.status_code == 400 and caught.value.detail


@pytest.mark.parametrize("channel,trigger", [("nope", None), ("d0", "a9"), ("d16", None)])
def test_unknown_channels_are_404(channel, trigger):
    session = _session(digital=_square(200))
    with pytest.raises(HTTPException) as caught:
        _get(session, channel, trigger=trigger)
    assert caught.value.status_code == 404


def test_analog_only_capture_has_no_digital_channel_and_empty_is_400():
    session = _session(analog={"a0": np.zeros(10)})
    with pytest.raises(HTTPException) as caught:
        _get(session, "d0")
    assert caught.value.status_code == 404
    _put(session, analog={"a0": np.zeros(0)})
    with pytest.raises(HTTPException) as caught:
        _get(session, "a0")
    assert caught.value.status_code == 400


def test_over_http():
    session = _session(digital=_square(500))
    client = TestClient(app, base_url="http://localhost:8000",
                        headers={"Authorization": "Bearer test-token"})
    url = f"/api/sessions/{session.id}/persistence"
    ok = client.get(url, params={"channel": "d0", "before": 1e-5, "after": 1e-5, "bins_x": 20})
    assert ok.status_code == 200, ok.text
    assert ok.json()["passes"] == 5
    assert client.get(url, params={"channel": "d0", "since": "nan"}).status_code == 400


def test_trigger_positions():
    # armed beforehand: the first sample past the level is then an edge
    late = np.array([0.8, 1.2, 1.6, 2.0])
    assert find_triggers(late, "rising", 1.0, 0.5).whole.tolist() == []
    assert find_triggers(late, "rising", 1.0, 0.5, armed_at=0).whole.tolist() == [0]
    assert find_triggers(late[1:], "rising", 1.0, 0.5, armed_at=0).whole.tolist() == []
    waiting = find_triggers(np.array([0.0, 1.2]), "rising", 1.0, 0.5)
    assert waiting.pending == (0, pytest.approx(1 / 1.2)) and waiting.armed(1)
    assert not waiting.armed(-1)
    bits = np.array([0, 0, 1, 1, 0, 1], dtype=np.uint8)
    assert find_triggers(bits, "rising", None, 0).whole.tolist() == [2, 5]
    assert find_triggers(bits, "falling", None, 0).whole.tolist() == [4]
    assert find_triggers(bits[:1], "rising", None, 0).whole.tolist() == []
    ramp = np.array([0.0, 0.4, 0.8, 1.2, 1.6, 0.6, 0.2])
    whole, frac = find_triggers(ramp, "rising", 1.0, 0.0)[:2]
    assert (whole + frac).tolist() == [2.5]
    whole, frac = find_triggers(ramp, "falling", 1.0, 0.2)[:2]
    assert (whole + frac).tolist() == pytest.approx([4.6])
    # noise inside the hysteresis band does not trigger
    noisy = np.array([0.0, 1.1, 0.9, 1.1, 0.9, 2.0, 0.0])
    whole, frac = find_triggers(noisy, "rising", 1.0, 0.5)[:2]
    assert len(whole) == 1 and 3 < whole[0] + frac[0] < 5
    assert find_triggers(np.full(5, 1.0), "rising", 1.0, 0.0).whole.tolist() == []


def test_holdoff_and_render_edges():
    positions = np.array([0.0, 3.0, 10.0, 12.0, 25.0])
    assert apply_holdoff(positions, 0).tolist() == [0, 1, 2, 3, 4]
    assert apply_holdoff(positions, 2).tolist() == [0, 1, 2, 3, 4]
    assert apply_holdoff(positions, 5).tolist() == [0, 2, 4]
    empty = render(np.zeros(4), np.zeros(0, dtype=np.int64), np.zeros(0),
                   1, 1, 16, 8, 0, 1, False)
    assert not empty["grid"].any()


def test_a_one_sample_glitch_shows_with_many_samples_per_column():
    signal = np.zeros(10_000)
    signal[7003] = 3.0
    drawn = render(signal, np.array([5000]), np.array([0.0]), 5000, 4999, 16, 8, 0, 3, False)
    assert drawn["grid"][0].sum() == 1 and drawn["data_max"] == 3.0
    # less than one sample per column: the ramp between samples is continuous
    fine = render(np.array([0.0, 0.0, 3.0, 3.0]), np.array([1]), np.array([0.0]),
                  1, 2, 30, 16, 0, 3, False)
    assert (fine["grid"].sum(axis=0) >= 1).all() and (fine["grid"].sum(axis=1) >= 1).all()


def _follow(session, signal, window, steps, **kwargs):
    """Feed ``signal`` as rolling windows ending every few samples and add up
    the answers, handing each one's place in the stream to the next."""
    total, passes, carry = 0, 0, {}
    end = next(steps)
    while True:
        origin = max(0, end - window)
        _put(session, analog={"a0": signal[origin:end]}, origin=origin)
        got = _get(session, "a0", **carry, **kwargs)
        assert not got["gap"] and not got["restarted"], (end, carry)
        assert got["next"] is None or got["next"] >= carry.get("since", 0.0)
        total += np.array(got["grid"])
        passes += got["passes"]
        if got["next"] is not None:
            carry = {"since": got["next"]}
            if "armed" in got:
                carry["armed"] = got["armed"]
        if end == len(signal):
            return total, passes
        end = min(len(signal), end + next(steps))


def _ramps(rng, n=7_200):
    """A slow noisy triangle: hundreds of samples inside a wide hysteresis."""
    t = np.arange(n) + rng.integers(0, 1200)
    period = 1200.0
    triangle = 3.0 * (1 - np.abs((t % period) / (period / 2) - 1))
    return triangle + rng.normal(0, 0.04, n)


def _shelves(rng, n=6_000):
    """Low, a long wait just short of the level, high, a brief stop just past
    it on the way down."""
    parts = []
    while sum(map(len, parts)) < n:
        for value, length in ((0.0, rng.integers(20, 90)), (1.2, rng.integers(300, 600)),
                              (3.0, rng.integers(20, 90)), (1.8, rng.integers(5, 40))):
            parts.append(np.full(int(length), value))
    return np.concatenate(parts)[:n] + rng.normal(0, 0.02, n)


@pytest.mark.parametrize("edge", ["rising", "falling"])
@pytest.mark.parametrize("shape,window,step,hysteresis", [
    (_ramps, 420, 19, 0.8), (_ramps, 600, 90, 1.0), (_ramps, 2000, 700, 0.8),
    (_shelves, 120, 37, 0.8), (_shelves, 400, 150, 1.0),
])
def test_edges_confirmed_late_are_counted_exactly_once(edge, shape, window, step, hysteresis):
    for seed, after, holdoff in ((1, 0.0, 0.0), (2, 0.0, 1500.0), (3, 9.0, 0.0), (4, 0.0, 450.0),
                                 (5, 40.0, 2000.0)):
        rng = np.random.default_rng([seed, window, step])
        signal = shape(rng)
        if edge == "falling":
            signal = 3.0 - signal
        signal = signal.astype(np.float32)
        fixed = dict(edge=edge, before=6 * US, after=after * US, holdoff=holdoff * US,
                     level=1.5, hysteresis=hysteresis, v_min=-0.5, v_max=3.5,
                     bins_x=16, bins_y=16)
        session = _session(analog={"a0": signal}, origin=0)
        whole = _get(session, "a0", **fixed)
        assert whole["passes"] >= 2
        steps = iter(lambda: int(rng.integers(1, step + 1)), 0)
        total, passes = _follow(session, signal, window, steps, **fixed)
        assert passes == whole["passes"], (seed, after, holdoff)
        assert np.array_equal(total, np.array(whole["grid"]))


def test_a_pending_edge_that_leaves_the_window_is_a_gap():
    # over the level but never past the hysteresis, for longer than the window
    signal = np.r_[np.zeros(50), np.full(400, 1.7), np.full(50, 3.0)].astype(np.float32)
    session = _session(analog={"a0": signal[:100]}, origin=0)
    fixed = dict(before=5 * US, after=0.0 + US, level=1.5, hysteresis=1.0)
    first = _get(session, "a0", **fixed)
    assert first["passes"] == 0 and first["next"] == pytest.approx(49 + 1.5 / 1.7)
    _put(session, analog={"a0": signal[200:300]}, origin=200)
    lost = _get(session, "a0", since=first["next"], **fixed)
    assert lost["gap"] and lost["passes"] == 0
    _put(session, analog={"a0": signal[400:]}, origin=400)
    done = _get(session, "a0", since=lost["next"], armed=lost.get("armed", False), **fixed)
    assert done["passes"] == 0 and done["next"] > lost["next"]


def test_a_pending_edge_without_room_before_it_does_not_hold_next():
    session = _session(analog={"a0": np.r_[np.zeros(2), np.full(98, 1.7)]}, origin=0)
    got = _get(session, "a0", before=5 * US, after=5 * US, level=1.5, hysteresis=1.0)
    assert got["passes"] == 0 and got["next"] == pytest.approx(94.0) and got["armed"]
