"""Single analog captures longer than one packed capture (about 21 ms)."""
import threading
import time
from unittest.mock import Mock

import numpy as np
import pytest

from app.capture.capture_manager import CaptureManager
from app.capture.session import CaptureSettings, TriggerConfig
from app.capture.session_store import SessionStore
from app.hardware import existing_host_adapter as host_adapter
from app.hardware.base import HardwareError
from app.hardware.existing_host_adapter import _StallStop
from app.hardware.mock_device import MockDevice
from app.tests.test_analog_pair import FULL, PACKED, _blocks, _gen
from app.tests.test_live_ring_stream import _adapter

# One block: four lanes (or two pair inputs) of BLOCK samples each.
CHUNK = _blocks(*[(100, 200, 300, 400)] * 500)
BLOCK = {"analog_all": 2000, "analog_pair": 4000}
# One packed capture at 200 MHz: 4,194,304 sample clocks.
LIMIT = {"analog_all": 5201, "analog_pair": 10350}


def _items(count, chunk=CHUNK):
    words = len(chunk) // 2
    return [(chunk, (i + 1) * words, words, 0, i * words, {})
            for i in range(count)]


def _long(chunks, *, seen=None):
    adapter, dev = _adapter(chunks, seen=seen)
    _gen(8, dev)
    dev.packed_analog_only = True
    dev.capture.return_value = _blocks((100, 200, 300, 400))
    dev._raw_flags = 0x1
    dev.analog_mode = 0
    return adapter, dev


def _settings(mode="analog_all", num_samples=12_000, **kw):
    return CaptureSettings(mode=mode, analog_enabled=True, enabled_digital=[],
                           sample_rate=FULL / 4, num_samples=num_samples, **kw)


@pytest.mark.parametrize("mode", ["analog_all", "analog_pair"])
def test_finite_limit_comes_from_the_sample_clock_and_lane_rate(mode):
    adapter, dev = _long([])
    assert adapter._finite_analog_limit(_settings(mode)) == LIMIT[mode]
    dev.sample_clk = 100_000_000
    assert adapter._finite_analog_limit(_settings(mode)) >= 2 * LIMIT[mode]


@pytest.mark.parametrize("mode", ["analog_all", "analog_pair"])
def test_a_long_capture_is_read_from_the_ring_with_the_exact_length(mode):
    seen, progress = {}, []
    adapter, dev = _long(_items(20), seen=seen)
    settings = _settings(mode, num_samples=13_001)
    result = adapter.capture(settings, progress=lambda *p: progress.append(p))
    dev.capture.assert_not_called()
    keys = ["a1", "a2", "a3", "a4"] if mode == "analog_all" else ["a1", "a2"]
    assert sorted(result.analog) == keys
    assert {len(v) for v in result.analog.values()} == {13_001}
    assert result.digital is None and result.warnings == [] and result.gaps == 0
    assert result.sample_rate == pytest.approx(
        FULL / (4 if mode == "analog_all" else 2))
    # read so far / total, ending at the total
    assert progress[0] == (BLOCK[mode], 13_001, "capturing")
    assert progress[-1] == (13_001, 13_001, "capturing")
    # the live stream's setup, then everything as it was
    assert seen["flags"] & PACKED and dev._raw_flags == 0x1
    assert dev.set_analog_config.call_args.args == (0,)
    assert settings.mode == mode


@pytest.mark.parametrize("mode", ["analog_all", "analog_pair"])
def test_a_capture_within_the_limit_stays_finite(mode):
    adapter, dev = _long(_items(20))
    adapter.capture(_settings(mode, num_samples=LIMIT[mode]))
    dev.capture.assert_called_once()
    dev.stream_ring_capture.assert_not_called()


@pytest.mark.parametrize("mode, kw, image, reason", [
    ("analog_all", {"trigger": TriggerConfig(type="rising", channels=[1])},
     {}, "it uses a trigger"),
    ("analog_pair", {"analog_pair_digital": True}, {},
     "it also records the digital pins"),
    ("analog_all", {}, {"packed_analog_only": False},
     "this FPGA image cannot stream it"),
])
def test_captures_that_cannot_stream_stay_finite_and_say_so(
        monkeypatch, mode, kw, image, reason):
    adapter, dev = _long([])
    for name, value in image.items():
        setattr(dev, name, value)
    if kw.get("analog_pair_digital"):
        monkeypatch.setattr(
            "app.hardware.strategies.analog_pair.digital_on_analog_time",
            lambda data, clk, rate, n: np.zeros(n, dtype=np.uint16))
    dev.capture.return_value = _blocks(*[(1, 2, 3, 4)] * 100)
    settings = _settings(mode, **kw)
    result = adapter.capture(settings)
    dev.stream_ring_capture.assert_not_called()
    got = BLOCK[mode] // 5
    (note,) = result.warnings       # one warning, not a digital one as well
    assert note.startswith(f"Short capture: {got:,} of 12,000 requested")
    assert note.endswith(reason)
    (finding,) = [f for f in adapter.validate_settings(settings)
                  if f["level"] == "warning"]
    assert f"Only about {LIMIT[mode]:,} of the 12,000" in finding["message"]
    assert finding["message"].endswith(reason)


def test_no_finding_when_the_capture_can_be_completed():
    adapter, dev = _long([])
    trigger = TriggerConfig(type="rising", channels=[1])
    for settings in (_settings(), _settings("analog_pair"),
                     _settings(num_samples=LIMIT["analog_all"], trigger=trigger),
                     _settings("analog_fast", trigger=trigger)):
        assert not [f for f in adapter.validate_settings(settings)
                    if f["level"] == "warning"]
    # an image without the pair sweep has its error, not a length warning too
    _gen(7, dev)
    findings = adapter.validate_settings(
        _settings("analog_pair", analog_pair_digital=True))
    assert [f["level"] for f in findings if "generation 8" in f["message"]] == ["error"]
    assert not [f for f in findings if f["level"] == "warning"]


@pytest.mark.parametrize("requested, frames, warned", [
    (1024, 250, False),     # 1000 of 1024: what a complete capture returns
    (1030, 250, True),
])
def test_the_normal_shortfall_of_a_complete_capture_is_not_reported(
        requested, frames, warned):
    adapter, dev = _long([])
    dev.capture.return_value = _blocks(*[(1, 2, 3, 4)] * frames)
    result = adapter.capture(_settings(num_samples=requested))
    assert bool(result.warnings) is warned
    assert all("ends after" not in w for w in result.warnings)


def test_a_short_one_channel_capture_is_reported():
    adapter, dev = _long([])
    dev.capture.return_value = b"\x01\x00" * 10
    result = adapter.capture(_settings("analog_fast", num_samples=11))
    assert result.warnings == [
        "Short capture: 10 of 11 requested samples per input returned"]


def test_ring_gaps_and_dropped_samples_are_reported():
    def lose(dev):
        dev.consume_stream_gap.side_effect = [True] + [False] * 20
        dev.dropped_samples = 3

    first, *rest = _items(8)
    adapter, dev = _long([first, lose, *rest])
    result = adapter.capture(_settings())
    assert len(result.analog["a1"]) == 12_000
    assert result.gaps == 1 and result.dropped_samples == 3
    assert any("not continuous" in w for w in result.warnings)
    assert "The FPGA reported 3 dropped samples" in result.warnings


def test_a_stream_that_ends_early_returns_what_there_is():
    adapter, _ = _long(_items(2))
    result = adapter.capture(_settings())
    assert len(result.analog["a1"]) == 4000
    assert result.warnings == [
        "Short capture: the ring stream ended after 4,000 of 12,000 requested "
        "samples per input"]


def test_a_stream_without_data_is_an_error():
    adapter, dev = _long([])
    with pytest.raises(HardwareError, match="delivered no samples"):
        adapter.capture(_settings())
    assert dev._raw_flags == 0x1


def test_a_silent_stream_is_given_up_after_the_stall_time(monkeypatch):
    monkeypatch.setattr(host_adapter, "LONG_ANALOG_STALL_S", 0.05)
    adapter, dev = _long([])

    def stream(**kwargs):
        stop = kwargs["stop_evt"]
        while not stop.is_set():        # as the driver waits for ring data
            stop.wait(0.001)
        yield from ()

    dev.stream_ring_capture = Mock(side_effect=stream)
    started = time.monotonic()
    with pytest.raises(HardwareError, match="delivered no samples"):
        adapter.capture(_settings(), stop_evt=threading.Event())
    assert time.monotonic() - started < 2.0


def test_the_stall_stop_follows_the_callers_stop():
    stop = threading.Event()
    watch = _StallStop(stop, 60)
    assert not watch.wait(0.001) and not watch.wait()
    stop.set()
    assert watch.is_set() and watch.wait(10)
    assert not _StallStop(None, 60).is_set()


@pytest.mark.parametrize("after_chunk", [True, False])
def test_a_stopped_long_capture_is_cancelled_without_recovery(after_chunk):
    stop = threading.Event()
    chunks = _items(8)
    chunks.insert(1 if after_chunk else 0, lambda dev: stop.set())
    adapter, dev = _long(chunks)
    with pytest.raises(HardwareError, match="cancelled"):
        adapter.capture(_settings(), stop_evt=stop)
    dev.reset.assert_not_called()
    assert dev._raw_flags == 0x1


def test_an_error_mid_stream_restores_flags_and_recovers():
    def fail(dev):
        raise RuntimeError("link lost")

    adapter, dev = _long([*_items(2), fail])
    with pytest.raises(HardwareError, match="link lost"):
        adapter.capture(_settings())
    dev.reset.assert_called()
    assert dev._raw_flags == 0x1


def test_a_long_capture_under_the_lock_holds_others_off_without_deadlock(
        monkeypatch):
    # would start _read_ahead's thread, which would wait for the lock held here
    monkeypatch.setattr(host_adapter, "LIVE_READ_AHEAD_MIN_WORDS_S", -1.0)
    order = []
    started = threading.Event()

    def other():
        started.set()
        adapter.capture(_settings(num_samples=64))
        order.append("other")

    thread = threading.Thread(target=other, daemon=True)

    def interleave(dev):
        thread.start()
        started.wait(1)
        time.sleep(0.05)
        order.append("long")

    def run():
        with adapter._lock:     # as analog_trace calls capture
            adapter.capture(_settings())

    adapter, dev = _long([*_items(2), interleave, *_items(8)])
    caller = threading.Thread(target=run, daemon=True)
    caller.start()
    caller.join(5)
    assert not caller.is_alive()
    thread.join(5)
    assert order == ["long", "other"]


def _run_manager(manager, settings):
    manager.start_capture(settings)
    manager._cap_thread.join(10)
    assert not manager._cap_thread.is_alive()


def test_the_session_stays_a_single_capture_and_keeps_its_gaps(tmp_path):
    manager = CaptureManager(SessionStore(tmp_path))
    first, *rest = _items(8)

    def lose(dev):
        dev.consume_stream_gap.side_effect = [True] + [False] * 20
        dev.dropped_samples = 2

    manager.device, _ = _long([first, lose, *rest])
    manager.device._meta = MockDevice().connect()
    _run_manager(manager, _settings())
    assert manager.capture_state == "done", manager.last_error
    session = manager.store.get(manager.last_session_id)
    assert session.settings.mode == "analog_all"
    assert session.num_samples == 12_000
    assert manager.capture_health["gaps"] == 1
    assert manager.capture_health["dropped_samples"] == 2
    assert any("not continuous" in d["message"] for d in session.diagnostics)


def test_the_mock_device_returns_a_long_capture_as_asked():
    device = MockDevice()
    device.connect()
    result = device.capture(_settings(num_samples=20_000))
    assert {len(v) for v in result.analog.values()} == {20_000}
    assert result.warnings == []
    assert not [f for f in device.validate_settings(_settings(num_samples=20_000))
                if f["level"] == "warning"]
