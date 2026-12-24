"""Waveform replay: the planner against a model of the Bit_Engine, the API,
the MCP tools and the generator paths underneath."""
from __future__ import annotations

import asyncio
import math
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.api import replay as replay_api
from app.generator import replay as replay_mod
from app.generator.replay import Lane, ReplayError, plan_replay
from app.hardware.base import HardwareDevice, HardwareError
from app.hardware.device_models import GeneratorConfig
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.hardware.mock_device import MockDevice
from app.main import app
from app.mcp import server
from app.capture.session import CaptureSettings, ChannelInfo, Session
from app.capture.sample_format import WaveformData
from app.state import capture_manager, store

SYS = 100e6


def wave(n, edges, level=1):
    """A uint16 line that changes at each sample index in *edges*."""
    x = np.full(n, level, np.uint16)
    for at in edges:
        x[at:] ^= 1
    return x


def engine(symbols, div):
    """Model of Bit_Engine.vhd: (clock, value) at which each symbol appears.

    One symbol per div + 1 clocks, and one more clock after every fourth for
    the fetch of the next byte.
    """
    out, clock = [], 0
    for index, value in enumerate(symbols):
        out.append((clock, value))
        clock += div + 1
        if index % 4 == 3:
            clock += 1
    return out, clock


def engine_edges(symbols, div, bit):
    timeline, _ = engine(symbols, div)
    last = (timeline[0][1] >> bit) & 1
    edges = []
    for clock, value in timeline[1:]:
        level = (value >> bit) & 1
        if level != last:
            edges.append(clock)
        last = level
    return (timeline[0][1] >> bit) & 1, np.array(edges, dtype=float)


def check_against_engine(result, lanes, fs, start, end, sys_clk=SYS):
    """Every edge of the capture, compared with the engine's, must give the
    reported errors."""
    report = result.report
    shift = report["start_shift_ns"] * 1e-9 * sys_clk
    errors = []
    for index, lane in enumerate(lanes):
        bits = (lane.samples[start:end] >> lane.bit) & 1
        source = (np.flatnonzero(np.diff(bits.astype(np.int8))) + 1) * sys_clk / fs
        level, played = engine_edges(result.symbols, result.divider, index)
        assert level == bits[0]
        assert len(played) == len(source) == report["edges_in"][index] \
            == report["edges_out"][index]
        errors.extend(np.abs(played - (source + shift)))
    errors = np.array(errors)
    assert errors.max() * 1e9 / sys_clk == pytest.approx(report["worst_error_ns"], abs=0.01)
    rms = math.sqrt(float(np.mean(errors ** 2))) * 1e9 / sys_clk
    assert rms == pytest.approx(report["rms_error_ns"], abs=0.01)
    _, total = engine(result.symbols, result.divider)
    loop = report["loop"]
    played_clocks = total if loop else engine(result.symbols, result.divider)[0][-1][0]
    assert played_clocks / sys_clk == pytest.approx(report["duration_played_s"])
    assert len(result.symbols) == report["symbol_count"] <= 1024
    assert len(result.symbols) % 4 == 0
    assert report["symbol_rate_hz"] == pytest.approx(sys_clk / (result.divider + 1.25))


def plan(lanes, fs, start=0, end=None, loop=False, divider_max=0xFFFFFF, sys_clk=SYS):
    end = len(lanes[0].samples) if end is None else end
    result = plan_replay(lanes, fs, start, end, sys_clk, divider_max, loop)
    check_against_engine(result, lanes, fs, start, end, sys_clk)
    return result


def uart_wave(data, baud=115200, fs=2e6, lead=200e-6):
    bit, at, level, edges = 1 / baud, lead, 1, []
    for byte in data:
        for value in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
            if value != level:
                edges.append(math.ceil(at * fs))
                level = value
            at += bit
    n = int((at + lead) * fs)
    return Lane("d0", wave(n, edges))


@pytest.mark.parametrize("loop", [False, True])
def test_uart_comes_out_at_a_multiple_of_its_bit_rate(loop):
    result = plan([uart_wave(b"Hello, World!")], 2e6, loop=loop)
    ratio = result.report["symbol_rate_hz"] / 115200
    assert ratio == pytest.approx(round(ratio), rel=0.002)
    assert round(ratio) == 1
    assert result.report["worst_error_pct"] < 6
    assert result.report["warnings"] == []


@pytest.mark.parametrize("data", [b"\x9f", b"\x9f\x00\xa5\x5a"])
@pytest.mark.parametrize("fs", [100e6, 8e6])
def test_spi_on_two_channels(fs, data):
    mosi, clock, at, level = [], [], 2e-6, 0
    for byte in data:
        for i in range(7, -1, -1):
            value = (byte >> i) & 1
            if value != level:
                mosi.append(round(at * fs))
                level = value
            clock += [round((at + 0.5e-6) * fs), round((at + 1e-6) * fs)]
            at += 1e-6
    n = int((at + 2e-6) * fs)
    both = np.stack((wave(n, mosi, 0), wave(n, clock, 0)))
    packed = (both[0] | (both[1] << 1)).astype(np.uint16)
    result = plan([Lane("d0", packed, 0), Lane("d1", packed, 1)], fs)
    assert result.report["edges_out"] == [len(mosi), len(clock)]
    assert result.report["worst_error_pct"] < 10
    # both lanes start low, and the engine idles high before symbol 0
    assert any("d0 and d1 start low" in w for w in result.report["warnings"])


@pytest.mark.parametrize("loop", [False, True])
@pytest.mark.parametrize("periods,duty", [(5, 0.25), (3, 0.3)])
def test_pwm_keeps_its_period(periods, duty, loop):
    fs, edges = 1e6, []
    for p in range(periods):
        if p:
            edges.append(p * 1000)
        edges.append(p * 1000 + round(duty * 1000))
    result = plan([Lane("d0", wave(periods * 1000, edges))], fs, loop=loop)
    assert result.report["worst_error_pct"] < 0.1
    if loop:
        assert abs(result.report["period_difference_ns"]) < 1000
        assert result.report["wrap_levels_equal"] is False
        assert any("loop wrap" in w for w in result.report["warnings"])
    else:
        assert result.report["wrap_levels_equal"] is None
        assert result.report["period_difference_ns"] is None
        assert result.report["duration_played_s"] >= result.report["duration_asked_s"]


@pytest.mark.parametrize("seed", range(6))
def test_random_edges_on_two_channels(seed):
    rng = np.random.default_rng(seed)
    n = 40_000
    lanes = []
    for name in ("d0", "d1"):
        edges = np.sort(rng.choice(np.arange(10, n - 10, 40), 60, replace=False))
        lanes.append(Lane(name, wave(n, edges, int(rng.integers(2)))))
    for loop in (False, True):
        plan(lanes, 1e6, loop=loop)


def test_only_the_selected_range_is_read_and_it_may_start_anywhere():
    lane = Lane("d0", wave(10_000, [100, 5_000, 5_100, 9_000]))
    result = plan([lane], 1e6, start=4_900, end=5_300)
    assert result.report["edges_in"] == [2]
    assert result.report["duration_asked_s"] == pytest.approx(400e-6)


@pytest.mark.parametrize("loop,symbols", [(False, 1023), (True, 1024)])
def test_the_exact_limit_and_one_past_it(loop, symbols):
    # one sample per symbol at div 99, (99 + 1.25) clocks, and an edge on each:
    # every symbol of the range is needed
    fs = SYS / 100.25
    edges = list(range(1, symbols))
    ok = plan([Lane("d0", wave(symbols, edges))], fs, loop=loop)
    assert ok.report["symbol_count"] == 1024 and ok.divider == 99
    assert ok.report["worst_error_ns"] == pytest.approx(0, abs=10)
    over = Lane("d0", wave(symbols + 1, edges))
    with pytest.raises(ReplayError, match="A pulse would disappear.*should fit"):
        plan_replay([over], fs, 0, symbols + 1, SYS, 0xFFFFFF, loop)


def test_a_fit_never_exceeds_the_fifo():
    assert replay_mod._fit(1, [np.array([50.0])], 1e6, False) is None


def test_the_pattern_is_padded_to_whole_bytes_with_the_last_level():
    result = plan([Lane("d0", wave(5, [2]))], 1e6, loop=True)
    assert len(result.symbols) % 4 == 0
    # one channel: the second bit idles high
    assert all(s & 2 for s in result.symbols)


def test_too_many_edges():
    lane = Lane("d0", wave_toggle(3000))
    with pytest.raises(ReplayError, match="Too many edges: d0.*A range shorter than 1.024 ms"):
        plan_replay([lane], 1e6, 0, 3000, SYS, 0xFFFFFF)


def wave_toggle(n):
    return (np.arange(n) & 1).astype(np.uint16)


def test_the_edge_count_stops_a_long_read_early(monkeypatch):
    monkeypatch.setattr(replay_mod, "_CHUNK", 1000)
    with pytest.raises(ReplayError, match="Too many edges"):
        plan_replay([Lane("d0", wave_toggle(10_000))], 1e6, 0, 10_000, SYS, 0xFFFFFF)


def test_edges_on_a_chunk_boundary_are_counted_once(monkeypatch):
    monkeypatch.setattr(replay_mod, "_CHUNK", 100)
    result = plan([Lane("d0", wave(400, [100, 200, 201, 300]))], 1e6)
    assert result.report["edges_in"] == [4]


@pytest.mark.parametrize("args,message", [
    ((0, 0), "Empty or reversed range"),
    ((50, 10), "Empty or reversed range"),
    ((-1, 10), "outside the capture"),
    ((0, 101), "outside the capture"),
    ((60, 100), "No edges: d0 stays at one level"),
])
def test_range_refusals(args, message):
    with pytest.raises(ReplayError, match=message):
        plan_replay([Lane("d0", wave(100, [50]))], 1e6, *args, SYS, 0xFFFF)


def test_other_refusals():
    lane = Lane("d0", wave(100, [50]))
    with pytest.raises(ReplayError, match="one or two channels"):
        plan_replay([], 1e6, 0, 100, SYS, 0xFFFF)
    with pytest.raises(ReplayError, match="one or two channels"):
        plan_replay([lane] * 3, 1e6, 0, 100, SYS, 0xFFFF)
    with pytest.raises(ReplayError, match="no usable clock"):
        plan_replay([lane], 0, 0, 100, SYS, 0xFFFF)
    with pytest.raises(ReplayError, match="No edges: d0 and d1 stay at"):
        flat = Lane("d0", wave(100, []))
        plan_replay([flat, Lane("d1", flat.samples)], 1e6, 0, 100, SYS, 0xFFFF)


def test_a_range_too_long_for_the_divider():
    lane = Lane("d0", wave(2_000, [1_000]))
    with pytest.raises(ReplayError, match="slowest symbol rate .* fits at most 670.4 ms"):
        plan_replay([lane], 1e3, 0, 2_000, SYS, 0xFFFF)
    # the wide divider takes it
    plan([lane], 1e3)


def test_a_pulse_far_shorter_than_the_generator_makes():
    lane = Lane("d0", wave(1_000_000, [500, 501]))
    with pytest.raises(ReplayError, match="A pulse would disappear: the shortest is 5 ns"):
        plan_replay([lane], 200e6, 0, 1_000_000, SYS, 0xFFFFFF)


def test_no_rate_keeps_the_pulses(monkeypatch):
    """Even when a rate is in reach, one that loses a pulse is never used."""
    monkeypatch.setattr(replay_mod, "_fit", lambda *args: None)
    with pytest.raises(ReplayError, match="should fit"):
        plan_replay([Lane("d0", wave(100, [50]))], 1e6, 0, 100, SYS, 0xFFFF)


def test_warnings_for_a_bent_wave_a_coarse_source_and_a_moved_start():
    rng = np.random.default_rng(3)
    edges = np.cumsum(rng.integers(2, 9, 200))
    result = plan([Lane("d0", wave(int(edges[-1]) + 3, edges))], 1e6)
    text = " ".join(result.report["warnings"])
    assert result.report["worst_error_pct"] > 10
    assert "% of the shortest pulse out" in text
    assert "only 2 samples long" in text
    # a slow pattern cannot keep a tiny lead-in
    result = plan([Lane("d0", wave(32_000, [1, 9_000]))], 1e5)
    assert any("before the first edge lasts" in w for w in result.report["warnings"])


def test_one_sample_wording_and_a_single_low_lane():
    result = plan([Lane("d0", wave(100, [10, 11], 0))], 1e6)
    text = " ".join(result.report["warnings"])
    assert "only 1 sample long" in text and "d0 starts low" in text


def test_a_loop_period_that_differs_says_so():
    # 1,022 symbols of range, each needed: the loop takes 1,024
    result = plan([Lane("d0", wave(1022, list(range(1, 1022))))], SYS / 100.25, loop=True)
    assert result.report["period_difference_ns"] > 0
    assert any("loop period is 2.005 us longer" in w for w in result.report["warnings"])


def test_a_huge_range_is_quick():
    n = 16_000_000
    x = wave(n, [int(v) for v in np.linspace(1000, n - 1000, 500)])
    began = time.perf_counter()
    result = plan([Lane("d0", x)], 100e6)
    assert time.perf_counter() - began < 20
    assert result.report["edges_in"] == [500]


# ── API ─────────────────────────────────────────────────────────────

def save(n=4_000, fs=1e6, channels=None, **waveform):
    x = wave(n, [1000, 1100, 1200, 1500]) | (wave(n, [1050, 1150], 0) << 1)
    session = Session(name="replay", sample_rate=fs, num_samples=n,
                      channels=channels if channels is not None else [
                          ChannelInfo(id="d0", name="D0"),
                          ChannelInfo(id="d1", name="D1"),
                          ChannelInfo(id="a0", name="A0", type="analog"),
                          ChannelInfo(id="x1", name="X1", type="derived")])
    store.save(session)
    store.save_waveform(session.id, waveform.get("wf") or WaveformData(
        sample_rate=fs, digital=x,
        analog={"a0": np.zeros(n, np.float32)},
        derived_digital={"x1": wave(n, [2000, 2100]).astype(np.uint8)}))
    return session.id


@pytest.fixture
def client():
    # not entered as a context: the app's lifespan can only run once per process
    c = TestClient(app, base_url="http://localhost:8000",
                   headers={"Authorization": "Bearer test-token"})
    capture_manager.control.acquire("t", "test", force=True)
    assert c.post("/api/connect", json={"device_id": "mock"},
                  headers={"X-Client-Id": "t"}).status_code == 200
    yield c
    capture_manager.disconnect()
    for who in ("t", "other", "mcp-agent"):
        capture_manager.control.release(who)


def post(client, path, body, who="t"):
    return client.post(f"/api/generator/replay/{path}", json=body,
                       headers={"X-Client-Id": who})


def test_preview_reports_and_draws(client):
    sid = save()
    r = post(client, "preview", {"session_id": sid, "channel": "d0", "channel2": "d1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["simulated"] is True and body["clock_assumed"] is False
    assert (body["start"], body["end"]) == (0, 4000)
    assert body["edges_in"] == [4, 2]
    assert len(body["lanes"][0]["source_edges_s"]) == 4
    assert body["lanes"][1]["initial"] == 0
    one = post(client, "preview", {"session_id": sid, "channel": "x1",
                                   "start": 1900, "end": 2200, "loop": True}).json()
    assert one["edges_in"] == [2] and one["loop"] is True
    assert "symbols" not in one


@pytest.mark.parametrize("body,message", [
    ({"channel": "a0"}, "is analog"),
    ({"channel": "d7"}, "no digital channel d7"),
    ({"channel": "d16"}, "no digital channel d16"),
    ({"channel": "nope"}, "no digital channel nope"),
    ({"channel": "d0", "channel2": "d0"}, "same as the first"),
    ({"channel": "d0", "start": 10, "end": 10}, "Empty or reversed"),
])
def test_preview_refusals(client, body, message):
    r = post(client, "preview", {"session_id": save(), **body})
    assert r.status_code == 400 and message in r.json()["detail"]


def test_an_analog_waveform_without_a_channel_list(client):
    n = 100
    sid = save(n, channels=[], wf=WaveformData(
        sample_rate=1e6, analog={"a0": np.zeros(n, np.float32)}))
    assert "is analog" in post(client, "preview",
                               {"session_id": sid, "channel": "a0"}).json()["detail"]
    r = post(client, "preview", {"session_id": sid, "channel": "d0"})
    assert "no digital channel d0" in r.json()["detail"]


def test_missing_session_and_no_device(client):
    assert post(client, "preview", {"session_id": "ses_nope",
                                    "channel": "d0"}).status_code == 404
    sid = save()
    empty = Session(name="no waveform", sample_rate=1e6)
    store.save(empty)
    assert post(client, "preview", {"session_id": empty.id,
                                    "channel": "d0"}).status_code == 404
    capture_manager.disconnect()
    body = post(client, "preview", {"session_id": sid, "channel": "d0"}).json()
    assert body["clock_assumed"] is True and body["simulated"] is False
    assert body["sys_clk_hz"] == 100e6
    r = post(client, "play", {"session_id": sid, "channel": "d0", "pin": 8})
    assert r.status_code == 502


def test_play_once_and_loop_then_stop(client):
    sid = save()
    dev = capture_manager.require_device()
    r = post(client, "play", {"session_id": sid, "channel": "d0", "pin": 8})
    assert r.status_code == 200, r.text
    assert r.json()["playing"] and r.json()["pins"] == [8]
    cfg = dev._gen_cfg
    assert cfg.protocol == "bitbang" and cfg.tx_pin == cfg.scl_pin == 8
    assert cfg.continuous is False and dev._gen_live is False
    assert cfg.extra["divider"] == r.json()["divider"]
    assert len(cfg.extra["symbols"]) == r.json()["symbol_count"]
    r = post(client, "play", {"session_id": sid, "channel": "d0", "channel2": "d1",
                              "pin": 8, "pin2": 9, "loop": True})
    assert r.json()["pins"] == [8, 9]
    assert dev._gen_live is True and dev.generator_status().running
    assert client.post("/api/generator/stop",
                       headers={"X-Client-Id": "t"}).status_code == 200
    assert not dev.generator_status().running


@pytest.mark.parametrize("body,status,message", [
    ({"channel": "d0", "pin": 8, "pin2": 9}, 400, "go together"),
    ({"channel": "d0", "channel2": "d1", "pin": 8}, 400, "go together"),
    ({"channel": "d0", "channel2": "d1", "pin": 8, "pin2": 8}, 400, "must be different"),
    ({"channel": "d0", "pin": 23}, 422, ""),
    ({"channel": "d0"}, 422, ""),
])
def test_play_refusals_send_nothing(client, body, status, message):
    dev = capture_manager.require_device()
    dev._gen_cfg = None
    r = post(client, "play", {"session_id": save(), **body})
    assert r.status_code == status, r.text
    assert message in str(r.json()["detail"])
    assert dev._gen_cfg is None


def test_play_needs_control_and_a_free_generator(client, monkeypatch):
    sid = save()
    body = {"session_id": sid, "channel": "d0", "pin": 8}
    capture_manager.control.acquire("other", "other", force=True)
    assert post(client, "play", body).status_code == 409
    assert post(client, "preview", {"session_id": sid,
                                    "channel": "d0"}).status_code == 200
    capture_manager.control.acquire("t", "test", force=True)

    def busy():
        raise HardwareError("RS-485 is using the signal generator")
    monkeypatch.setattr(capture_manager, "check_generator_free", busy)
    assert post(client, "play", body).status_code == 409


def test_a_device_failure_is_reported(client, monkeypatch):
    dev = capture_manager.require_device()

    def fail(live=False):
        raise HardwareError("load failed")
    monkeypatch.setattr(dev, "generator_start", fail)
    r = post(client, "play", {"session_id": save(), "channel": "d0", "pin": 8})
    assert r.status_code == 502 and "load failed" in r.json()["detail"]


def test_the_mock_shows_a_looped_replay_in_its_captures(client):
    sid = save()
    body = post(client, "play", {"session_id": sid, "channel": "d0", "channel2": "d1",
                                 "pin": 2, "pin2": 3, "loop": True}).json()
    dev = capture_manager.require_device()
    result = dev.capture(CaptureSettings(sample_rate=1e6, num_samples=9_000))
    cfg = dev._gen_cfg
    index = (np.arange(9_000) / 1e6 * 100e6 / (cfg.extra["divider"] + 1.25)).astype(int)
    played = np.array(cfg.extra["symbols"])[index % body["symbol_count"]]
    assert np.array_equal((result.digital >> 2) & 1, played & 1)
    assert np.array_equal((result.digital >> 3) & 1, (played >> 1) & 1)
    # a single output, and one the capture does not reach
    post(client, "play", {"session_id": sid, "channel": "d0", "pin": 20, "loop": True})
    dev.capture(CaptureSettings(sample_rate=1e6, num_samples=100))
    dev.generator_stop()


# ── MCP ─────────────────────────────────────────────────────────────

def test_mcp_has_both_tools_with_the_same_checks(client):
    names = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    assert {"replay_preview", "replay_play"} <= names
    sid = save()
    capture_manager.control.release("t")
    preview = server.replay_preview(sid, "d0")
    assert preview["edges_in"] == [4] and "lanes" not in preview
    played = server.replay_play(sid, "d0", pin=8, loop=True)
    assert played["playing"] and "lanes" not in played
    assert capture_manager.require_device().generator_status().running
    capture_manager.require_device().generator_stop()
    with pytest.raises(server.ToolError, match="is analog"):
        server.replay_preview(sid, "a0")
    with pytest.raises(server.ToolError, match="is analog"):
        server.replay_play(sid, "a0", pin=8)
    capture_manager.control.acquire("other", "other", force=True)
    with pytest.raises(server.ToolError, match="held by another client"):
        server.replay_play(sid, "d0", pin=8)


# ── the generator paths underneath ──────────────────────────────────

class FakeDriver:
    sys_clk = 100_000_000
    gen_div_mask = 0xFFFFFF
    live_gen_active = False

    def __init__(self):
        self.calls = []
        self.pkt = self

    def get_status(self):
        return {}

    def send_raw_symbols(self, symbols, **kwargs):
        self.calls.append(("once", kwargs))

    def set_live_gen(self, packed, **kwargs):
        self.calls.append(("live", kwargs))

    def clear_live_gen(self):
        pass

    def actual_symbol_rate(self, rate):
        return rate + 0.5

    def _uart_baud_div(self, rate):
        return 10

    def _aux_pins(self):
        pass


def adapter_with(extra):
    adapter = ExistingHostAdapter()
    adapter._dev = FakeDriver()
    adapter.generator_configure(GeneratorConfig(
        protocol="bitbang", tx_pin=8, scl_pin=8, baud=1000,
        extra={"symbols": [0, 3, 0, 3], **extra}))
    return adapter


def test_the_adapter_hands_the_exact_divider_to_the_driver():
    adapter = adapter_with({"divider": 100_000})
    adapter.generator_start()
    adapter.generator_start(live=True)
    assert [call[1]["divider"] for call in adapter._dev.calls] == [100_000, 100_000]
    status = adapter.generator_status()
    assert status.actual_symbol_rate == pytest.approx(1e8 / 100_001.25)
    assert status.below_floor is False
    assert adapter.generator_clock() == (1e8, 0xFFFFFF)


def test_without_a_divider_the_rate_is_used_as_before():
    adapter = adapter_with({})
    adapter.generator_start()
    assert "divider" not in adapter._dev.calls[0][1]
    assert adapter.generator_status().actual_symbol_rate == 1000.5


@pytest.mark.parametrize("bad", [0, 1 << 24, 2.5, True, "9"])
def test_the_adapter_refuses_a_bad_divider(bad):
    adapter = adapter_with({"divider": bad})
    with pytest.raises(HardwareError, match="divider must be"):
        adapter.generator_start()
    assert adapter._dev.calls == []


def test_clock_of_a_missing_or_plain_device():
    with pytest.raises(HardwareError, match="not connected"):
        ExistingHostAdapter().generator_clock()
    assert HardwareDevice.generator_clock(MockDevice()) == (100e6, 0xFFFF)
    assert replay_api._ASSUMED_SYS_CLK == 100e6
