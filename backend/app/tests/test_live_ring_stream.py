"""Live ring streaming: vectorised decode, per-mode setup, gaps and routing."""
import threading
from unittest.mock import Mock, call

import numpy as np
import pytest

from app.capture import capture_manager as capture_manager_module
from app.capture.capture_manager import CaptureManager
from app.capture.sample_format import adc_to_volts
from app.capture.session import CaptureSettings, DeviceMetadata
from app.capture.session_store import SessionStore
from app.hardware import existing_host_adapter as host_adapter
from app.hardware.adc_rates import ADC_LEGACY_FRAME_RATE_HZ
from app.hardware.base import CaptureResult, HardwareError
from app.hardware.existing_host_adapter import ExistingHostAdapter, _read_ahead
from app.hardware.mock_device import MockDevice
from app.hardware.stream_decode import (
    MixedStreamDecoder,
    decode_analog_fast_words,
    decode_digital_words,
    decode_mixed_frames,
)
from app.tests.test_existing_host_adapter import FakeHostDevice
from driver.wire_format import (
    MODE_ANALOG_FAST,
    MODE_MIXED,
    decode_analog_frames,
    wire_to_payload,
)


def _mixed_wire(frames: int, seed: int = 1) -> bytes:
    """Random mixed wire frames: digital word, ADC low-bytes word (non-zero
    high byte so alignment can score it), ADC high word with a zero pad byte."""
    rng = np.random.default_rng(seed)
    raw = rng.integers(0, 256, size=(frames, 6), dtype=np.uint8)
    raw[:, 3] = rng.integers(1, 256, size=frames, dtype=np.uint8)
    raw[:, 5] = 0
    return raw.tobytes()


# ── vectorised decode equals the reference decoder ───────────────────

def test_vectorised_mixed_decode_equals_decode_analog_frames():
    wire = _mixed_wire(500)
    reference = decode_analog_frames(wire_to_payload(wire, MODE_MIXED), MODE_MIXED)
    digital, adc1, adc2 = decode_mixed_frames(wire)
    assert digital.dtype == adc1.dtype == adc2.dtype == np.uint16
    assert digital.tolist() == [fr["digital"] for fr in reference]
    assert adc1.tolist() == [fr["adc"][0] for fr in reference]
    assert adc2.tolist() == [fr["adc"][1] for fr in reference]


def test_vectorised_mixed_decode_ignores_a_trailing_partial_frame():
    wire = _mixed_wire(4)
    digital, adc1, _ = decode_mixed_frames(wire + b"\x01\x02\x03")
    assert len(digital) == len(adc1) == 4
    assert decode_mixed_frames(b"")[0].size == 0


def test_vectorised_analog_fast_decode_equals_decode_analog_frames():
    rng = np.random.default_rng(7)
    # includes words whose upper nibble is set: the reference masks it too
    words = rng.integers(0, 65536, size=1000, dtype=np.uint16)
    wire = words.astype("<u2").tobytes()
    reference = decode_analog_frames(wire_to_payload(wire), MODE_ANALOG_FAST)
    codes = decode_analog_fast_words(wire)
    assert codes.dtype == np.uint16
    assert codes.tolist() == [fr["adc"][0] for fr in reference]


def test_digital_word_decode_ignores_a_trailing_odd_byte():
    assert decode_digital_words(b"\x34\x12\x78\x56\x99").tolist() == [0x1234, 0x5678]


# ── mixed alignment, carry and gap recovery ──────────────────────────

def _decode_in_windows(decoder, wire, words_per_window, gaps=()):
    out = [[], [], []]
    step = words_per_window * 2
    for index, start in enumerate(range(0, len(wire), step)):
        parts = decoder.feed(wire[start:start + step], gap=index in gaps)
        for dest, part in zip(out, parts):
            dest.extend(part.tolist())
    return out


@pytest.mark.parametrize("words_per_window", [3, 7, 10, 3000])
def test_mixed_decoder_carries_frames_that_straddle_windows(words_per_window):
    wire = _mixed_wire(2000, seed=3)
    expected = [x.tolist() for x in decode_mixed_frames(wire)]
    got = _decode_in_windows(MixedStreamDecoder(), wire, words_per_window)
    # windows that are not a multiple of three words must not lose a frame
    assert got == expected


def test_mixed_decoder_aligns_the_first_data_past_a_stale_leading_word():
    wire = _mixed_wire(300, seed=4)
    expected = [x.tolist() for x in decode_mixed_frames(wire)]
    decoder = MixedStreamDecoder()
    digital, _, _ = decoder.feed(b"\xff\xff" + wire[:600])
    rest = decoder.feed(wire[600:])
    assert digital.tolist() + rest[0].tolist() == expected[0]


def test_mixed_decoder_realigns_after_a_gap_and_drops_the_partial_frame():
    wire = _mixed_wire(400, seed=5)
    frames = decode_mixed_frames(wire)
    decoder = MixedStreamDecoder()
    # first window ends two words into a frame: 2 words carried
    first = decoder.feed(wire[:6 * 100 + 4])
    assert len(first[0]) == 100
    # the ring resyncs at a point that is not a frame boundary: the next
    # window starts one word into frame 200
    resumed = wire[6 * 200 + 2:]
    after = decoder.feed(resumed[:6 * 150], gap=True)
    # alignment recovers frame boundaries (frames 201..) and the stale carry is
    # not glued to the new data
    assert after[0].tolist() == frames[0][201:201 + len(after[0])].tolist()
    assert len(after[0]) >= 148
    # without a gap the next window just continues
    cont = decoder.feed(resumed[6 * 150:6 * 150 + 6 * 10])
    assert len(cont[0]) in (9, 10)


def test_mixed_decoder_handles_data_too_short_to_align():
    decoder = MixedStreamDecoder()
    digital, _, _ = decoder.feed(b"\x34\x12")
    assert digital.size == 0
    digital, adc1, _ = decoder.feed(b"\x05\x01\x00\x00")
    assert digital.tolist() == [0x1234] and adc1.tolist() == [0x105]


# ── adapter ring stream: setup, decode and teardown per mode ─────────

def _adapter(chunks, *, seen=None):
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()

    def stream_ring_capture(**kwargs):
        if seen is not None:
            seen.update(kwargs, flags=dev._raw_flags)
        for chunk in chunks:
            if callable(chunk):
                chunk(dev)
                continue
            yield chunk

    dev.stream_ring_capture = Mock(side_effect=stream_ring_capture)
    adapter._dev = dev
    return adapter, dev


def test_rolling_stream_is_raw_16_channel_and_restores_flags_and_analog():
    words = np.arange(2000, dtype="<u2")
    seen = {}
    adapter, dev = _adapter([(words.tobytes(), 2000, 16384, 0)], seen=seen)
    dev._raw_flags = 0x100000 | 0x2000 | 0x1
    dev.analog_mode = MODE_MIXED
    dev.analog_channel = 3

    results = list(adapter.stream_capture(CaptureSettings(
        mode="rolling", auto_rearm=True, sample_rate=1_000_000,
        num_samples=100, readback_compression="rle")))

    dev.set_readback_compression.assert_called_once_with("raw")
    assert seen["flags"] == 0x1                  # packed + narrow bits cleared
    assert seen["rate_hz"] == 1_000_000
    assert seen["window_samples"] == 50_000
    assert dev.set_analog_config.call_args_list[0] == call(0)
    assert len(results) == 1
    result = results[0]
    # every word is kept: the window is not tied to the small retention window
    assert result.digital.tolist() == words.tolist()
    assert result.sample_rate == 1_000_000 and result.divider == 199
    assert result.gaps == 0 and result.analog == {}
    # teardown restores what the adapter changed
    assert dev._raw_flags == 0x100000 | 0x2000 | 0x1
    assert dev.set_analog_config.call_args_list[-1] == call(MODE_MIXED, adc_channel=3)


@pytest.mark.parametrize("rate,mode,window", [
    (10_000, "rolling", 1024),
    (100_000, "continuous", 5000),
    (500_000, "rolling", 25_000),
    (1_000_000, "continuous", 50_000),
    (1_250_000, "rolling", 62_500),
    (1_500_000, "rolling", 65_536),
])
def test_live_digital_window_is_fifty_milliseconds_clamped(rate, mode, window):
    seen = {}
    adapter, _ = _adapter([], seen=seen)
    list(adapter.stream_capture(CaptureSettings(
        mode=mode, auto_rearm=True, sample_rate=rate, num_samples=10)))
    assert seen["window_samples"] == window


def test_narrow_stream_counts_words_and_keeps_every_unpacked_sample():
    seen = {}
    adapter, dev = _adapter([(b"\x01\x00" * 4, 4, 4, 0)], seen=seen)
    results = list(adapter.stream_capture(CaptureSettings(
        mode="digital_narrow", sample_rate=1_000_000, num_samples=1,
        enabled_digital=[0])))
    dev.set_readback_compression.assert_called_once_with("raw")
    # 1 MS/s is 62.5 k words/s: a 50 ms window is 3125 words
    assert seen["window_samples"] == 3125
    # the retention window (num_samples=1) never truncates the chunk
    assert len(results[0].digital) == 4 * 16
    assert results[0].warnings == ["Packed 1-channel narrow digital mode on d0"]
    assert dev._raw_flags == 0


def test_narrow_stream_window_at_20_mhz_is_fifty_milliseconds():
    seen = {}
    adapter, _ = _adapter([], seen=seen)
    list(adapter.stream_capture(CaptureSettings(
        mode="digital_narrow", sample_rate=20_000_000, num_samples=1,
        enabled_digital=[0])))
    # 1.25 M words/s: 62,500 words, under the 65,536-word cap
    assert seen["window_samples"] == 62_500


def test_stream_window_is_clamped_to_the_cap():
    assert ExistingHostAdapter._stream_window(10e6) == 65_536
    assert ExistingHostAdapter._stream_window(10e6, multiple=3) == 3 * 65_536


def test_narrow_mode_note_is_sent_on_the_first_chunk_only():
    chunk = (bytes([1, 0]) * 4, 4, 4, 0)
    adapter, _ = _adapter([chunk, chunk, chunk])
    results = list(adapter.stream_capture(CaptureSettings(
        mode="digital_narrow", sample_rate=1_000_000, num_samples=1,
        enabled_digital=[0])))
    assert [r.warnings for r in results] == [
        ["Packed 1-channel narrow digital mode on d0"], [], []]


def test_analog_stream_decodes_the_low_twelve_bits_as_channel_a1():
    codes = np.array([0, 1, 0x0FFF, 0x0123, 0x0800], dtype="<u2")
    seen = {}
    adapter, dev = _adapter([(codes.tobytes(), 5, 4970, 0)], seen=seen)
    results = list(adapter.stream_capture(CaptureSettings(
        mode="analog_continuous", auto_rearm=True, sample_rate=1_000_000,
        num_samples=10)))
    dev.set_analog_config.assert_any_call(MODE_ANALOG_FAST, adc_channel=1)
    assert seen["rate_hz"] == 99_400 and seen["window_samples"] == 4970
    result = results[0]
    assert result.digital is None and result.divider is None
    assert result.sample_rate == 99_400.0 == ADC_LEGACY_FRAME_RATE_HZ
    assert list(result.analog) == ["a1"]
    assert np.array_equal(result.analog["a1"], adc_to_volts(codes))


def test_mixed_stream_keeps_frames_across_windows_and_realigns_after_a_gap():
    wire = _mixed_wire(600, seed=9)
    frames = [x.tolist() for x in decode_mixed_frames(wire)]
    seen = {}

    def gap_next(dev):
        dev.consume_stream_gap.return_value = True

    # window 1 ends mid-frame, window 2 continues, window 3 follows a gap and
    # starts one word into a frame
    chunks = [
        (wire[:6 * 100 + 4], 0, 0, 0),
        (wire[6 * 100 + 4:6 * 200], 0, 0, 0),
        gap_next,
        (wire[6 * 300 + 2:6 * 400], 0, 0, 1),
    ]
    adapter, dev = _adapter(chunks, seen=seen)
    results = list(adapter.stream_capture(CaptureSettings(
        mode="mixed_continuous", auto_rearm=True, sample_rate=125_000,
        num_samples=10)))

    dev.set_analog_config.assert_any_call(MODE_MIXED)
    assert seen["rate_hz"] == pytest.approx(49_700 * 3)
    assert seen["window_samples"] == 7455 and seen["window_samples"] % 3 == 0
    assert [r.gaps for r in results] == [0, 0, 1]
    assert all(r.sample_rate == 49_700.0 == ADC_LEGACY_FRAME_RATE_HZ / 2 for r in results)
    # no frame lost across the first two windows
    joined = results[0].digital.tolist() + results[1].digital.tolist()
    assert joined == frames[0][:200]
    # the post-gap window is realigned to real frame boundaries (frame 301...)
    assert results[2].digital.tolist() == frames[0][301:301 + len(results[2].digital)]
    assert len(results[2].digital) >= 98
    assert sorted(results[2].analog) == ["a1", "a2"]
    assert np.array_equal(results[0].analog["a1"],
                          adc_to_volts(decode_mixed_frames(wire[:6 * 100])[1]))


def test_empty_chunks_are_skipped():
    adapter, _ = _adapter([(b"", 0, 1, 0), (b"\x01", 0, 1, 0),
                           (b"\x01\x00", 1, 1, 0)])
    results = list(adapter.stream_capture(CaptureSettings(
        mode="rolling", auto_rearm=True, sample_rate=100_000, num_samples=10)))
    assert [r.digital.tolist() for r in results] == [[1]]


# ── gap accounting ───────────────────────────────────────────────────

def test_gaps_count_only_new_discontinuities_not_the_cumulative_overrun():
    word = b"\x01\x00"
    chunks = [(word, 1, 1, o) for o in (0, 0, 3, 3, 3, 4)]
    adapter, _ = _adapter(chunks)
    results = list(adapter.stream_capture(CaptureSettings(
        mode="rolling", auto_rearm=True, sample_rate=100_000, num_samples=10)))
    assert [r.gaps for r in results] == [0, 0, 1, 0, 0, 1]
    # the warning is added only for the chunk that saw the discontinuity
    assert [bool(r.warnings) for r in results] == [False, False, True, False, False, True]
    assert "overrun count is 3" in results[2].warnings[0]


def test_a_driver_gap_flag_without_an_overrun_increase_counts_once():
    word = b"\x01\x00"

    def flag(dev):
        dev.consume_stream_gap.side_effect = [True, False]

    adapter, dev = _adapter([flag, (word, 1, 1, 0), (word, 1, 1, 0)])
    results = list(adapter.stream_capture(CaptureSettings(
        mode="continuous", auto_rearm=True, sample_rate=100_000, num_samples=10)))
    assert [r.gaps for r in results] == [1, 0]
    # a gap flagged together with a rising overrun count is still one gap
    adapter, dev = _adapter([flag, (word, 1, 1, 5)])
    dev.consume_stream_gap.side_effect = [True]
    assert [r.gaps for r in adapter.stream_capture(CaptureSettings(
        mode="continuous", auto_rearm=True, sample_rate=100_000,
        num_samples=10))] == [1]


def test_chunk_dropped_deltas_are_reported_for_every_stream_mode():
    word = b"\x01\x00"

    def drops(value):
        return lambda dev: setattr(dev, "dropped_samples", value)

    adapter, _ = _adapter([drops(5), (word, 1, 1, 0), drops(9),
                           (word, 1, 1, 0), drops(2), (word, 1, 1, 0)])
    results = list(adapter.stream_capture(CaptureSettings(
        mode="rolling", auto_rearm=True, sample_rate=100_000, num_samples=10)))
    assert [r.dropped_samples for r in results] == [5, 4, 2]


# ── fast Live: compressed 16-channel readback above the raw ceiling ──

@pytest.mark.parametrize("mode", ["rolling", "continuous"])
def test_fast_live_reads_back_rle_above_the_raw_ceiling_then_restores_raw(mode):
    words = (np.arange(500) // 50).astype("<u2")
    seen = {}
    adapter, dev = _adapter([(words.tobytes(), 500, 500, 0)], seen=seen)
    results = list(adapter.stream_capture(CaptureSettings(
        mode=mode, auto_rearm=True, sample_rate=5_000_000, fast_live=True)))
    assert dev.set_readback_compression.call_args_list == [call("rle"), call("raw")]
    assert seen["window_samples"] == 250_000     # 50 ms, above the raw cap
    assert results[0].digital.tolist() == words.tolist()


@pytest.mark.parametrize("settings", [
    dict(mode="rolling", sample_rate=1_250_000),
    dict(mode="digital_narrow", sample_rate=20_000_000, enabled_digital=[0]),
    dict(mode="analog_continuous", sample_rate=2_000_000),
])
def test_fast_live_stays_raw_wherever_raw_keeps_every_sample(settings):
    seen = {}
    adapter, dev = _adapter([], seen=seen)
    list(adapter.stream_capture(CaptureSettings(
        auto_rearm=True, fast_live=True, **settings)))
    dev.set_readback_compression.assert_called_once_with("raw")
    assert seen["window_samples"] <= 65_536


def _busy(n=1000):
    return (np.arange(n) % 2).astype("<u2").tobytes()


def _item(data, start, overrun=0, backlog=0):
    n = len(data) // 2
    return (data, start + n, n, overrun, start, {"source_backlog_samples": backlog})


def _fast(adapter):
    return list(adapter.stream_capture(CaptureSettings(
        mode="rolling", auto_rearm=True, sample_rate=5_000_000, fast_live=True)))


def _two_streams(first, second):
    adapter, dev = _adapter([])
    dev.stream_ring_capture = Mock(side_effect=[iter(first), iter(second)])
    return adapter, dev


def test_fast_live_goes_uncompressed_before_showing_signals_it_cannot_carry():
    quiet = bytes(2000)
    adapter, dev = _two_streams([_item(_busy(), 0)], [_item(_busy(), 0), _item(quiet, 1000)])
    results = _fast(adapter)
    assert [r.sample_rate for r in results] == pytest.approx([1.5e6] * 2, rel=0.01)
    assert [r.gaps for r in results] == [0, 0]       # nothing was shown, nothing lost
    assert [bool(r.warnings) for r in results] == [True, False]
    assert "Live runs at 1.5 MHz, which keeps every sample" in results[0].warnings[0]
    assert results[0].span_seconds == pytest.approx(1000 / 1_500_000, rel=0.01)
    assert [c.args for c in dev.set_readback_compression.call_args_list] == [
        ("rle",), ("raw",), ("raw",)]


@pytest.mark.parametrize("overrun,backlog", [(0, 3_000_000), (1, 0)])
def test_fast_live_moves_on_once_when_signals_turn_busy(overrun, backlog):
    quiet = bytes(2000)
    adapter, _ = _two_streams(
        [_item(quiet, 0), _item(_busy(), 1000), _item(_busy(), 2000, overrun, backlog),
         _item(quiet, 3000)],
        [_item(_busy(), 0)])
    results = _fast(adapter)
    # a busy moment the ring can absorb is kept
    assert [r.sample_rate for r in results] == pytest.approx(
        [5e6, 5e6, 1.5e6], rel=0.01)
    assert [r.gaps for r in results] == [0, 0, 1]
    # the samples left behind count as time that was not recorded
    assert results[2].span_seconds >= (1000 + backlog) / 5_000_000


def _slowing_item(data, start, slow_from, overrun=0, slow_busy=True):
    item = _item(data, start, overrun, 3_000_000)
    item[5].update(slow_from=slow_from, slow_busy=slow_busy)
    return item


def _able(items):
    seen = {}
    adapter, dev = _adapter(items, seen=seen)
    dev.running_rate_change = True
    return adapter, dev, seen


@pytest.mark.parametrize("rate,factor", [
    (5_000_000, 4), (4_000_000, 3), (3_000_000, 2), (2_500_000, 2), (2_000_000, 2)])
def test_fast_live_lets_the_driver_slow_a_running_capture(rate, factor):
    adapter, _, seen = _able([])
    list(adapter.stream_capture(CaptureSettings(
        mode="rolling", auto_rearm=True, sample_rate=rate, fast_live=True)))
    assert seen["slow_factor"] == factor


def test_fast_live_without_a_running_rate_change_does_not_ask_for_one():
    seen = {}
    adapter, _ = _adapter([], seen=seen)
    _fast(adapter)
    assert "slow_factor" not in seen


def test_fast_live_slows_down_mid_run_without_a_gap():
    quiet = bytes(2000)
    ramp = np.arange(1000, dtype="<u2")
    adapter, dev, _ = _able([
        _slowing_item(quiet, 0, None),
        _slowing_item(_busy(), 1000, 5000),          # still before the change
        _slowing_item(ramp.tobytes(), 2000, 2400),   # the change is inside
        _slowing_item(ramp.tobytes(), 3000, 2400)])
    results = _fast(adapter)
    assert [r.sample_rate for r in results] == [5_000_000] * 4
    assert [r.gaps for r in results] == [0] * 4
    # one time base: samples taken at a quarter of the rate are held four long
    assert results[1].digital.tolist() == np.frombuffer(_busy(), "<u2").tolist()
    assert results[2].digital.tolist() == (
        ramp[:400].tolist() + np.repeat(ramp[400:], 4).tolist())
    assert results[3].digital.tolist() == np.repeat(ramp, 4).tolist()
    assert [len(r.digital) / 5e6 for r in results] == pytest.approx(
        [r.span_seconds for r in results])
    assert [len(r.warnings) for r in results] == [0, 1, 0, 0]
    assert [r.held_from_rate for r in results] == [None] + [1_250_000] * 3
    assert "now samples at 1.25 MHz. No samples were lost" in results[1].warnings[0]
    dev.stream_ring_capture.assert_called_once()


def test_a_slowed_run_outlasts_the_ring_index():
    n = 1000
    adapter, _, _ = _able([
        _slowing_item(bytes(2 * n), start & 0xFFFFFFFF, 0)
        for start in (0, 2**31 - 5, 2**31 + 5, 2**32 - n, 2**32)])
    assert [len(r.digital) for r in _fast(adapter)] == [4 * n] * 5


def test_a_slow_computer_is_not_blamed_on_the_signals():
    adapter, _, _ = _able([_slowing_item(bytes(2000), 0, 0, slow_busy=False)])
    assert "computer could not keep up with 5 MHz" in _fast(adapter)[0].warnings[0]


def test_time_missed_after_the_slow_down_counts_at_the_low_rate():
    adapter, _, _ = _able([_slowing_item(bytes(2000), 1000, 0),
                           _slowing_item(bytes(2000), 2500, 0, overrun=1)])
    results = _fast(adapter)
    assert results[1].gaps == 1
    assert results[1].span_seconds == pytest.approx(1500 * 4 / 5e6)


def test_fast_live_flags_a_gap_on_quiet_signals_and_stays_compressed():
    quiet = bytes(2000)
    adapter, dev = _adapter([_item(quiet, 0), _item(quiet, 1000, overrun=1)])
    results = _fast(adapter)
    assert [r.gaps for r in results] == [0, 1]
    assert "overrun count is 1" in results[1].warnings[0]
    dev.stream_ring_capture.assert_called_once()


def test_fast_live_restores_raw_readback_when_the_stream_fails():
    def boom(dev):
        raise RuntimeError("link lost")

    adapter, dev = _adapter([boom])
    with pytest.raises(RuntimeError, match="link lost"):
        list(adapter.stream_capture(CaptureSettings(
            mode="rolling", auto_rearm=True, sample_rate=2_500_000, fast_live=True)))
    assert dev.set_readback_compression.call_args_list[-1] == call("raw")


def test_fast_live_validates_up_to_five_megahertz():
    adapter, _ = _adapter([])
    ok = CaptureSettings(mode="rolling", auto_rearm=True, fast_live=True,
                         sample_rate=5_000_000, num_samples=1024)
    assert not [f for f in adapter.validate_settings(ok) if f["level"] == "error"]
    errors = [f["message"] for f in adapter.validate_settings(
        ok.model_copy(update={"sample_rate": 10_000_000})) if f["level"] == "error"]
    assert len(errors) == 1
    assert "exceeds the 5 MHz limit for fast (compressed)" in errors[0]


# ── rejection, unsupported modes, teardown on failure ────────────────

@pytest.mark.parametrize("settings,limit", [
    (dict(mode="rolling", sample_rate=2_000_000), "1.5 MHz"),
    (dict(mode="continuous", sample_rate=50_000_000), "1.5 MHz"),
    (dict(mode="digital_narrow", sample_rate=25_000_000, enabled_digital=[0]),
     "24 MHz"),
])
def test_stream_capture_rejects_rates_above_the_ceiling(settings, limit):
    adapter, dev = _adapter([])
    with pytest.raises(HardwareError, match=f"exceeds the {limit} limit"):
        list(adapter.stream_capture(CaptureSettings(auto_rearm=True, **settings)))
    dev.stream_ring_capture.assert_not_called()
    dev.set_readback_compression.assert_not_called()


def test_stream_capture_does_not_apply_a_rate_ceiling_to_analog_modes():
    adapter, _ = _adapter([])
    assert list(adapter.stream_capture(CaptureSettings(
        mode="analog_continuous", auto_rearm=True, sample_rate=1_000_000))) == []


@pytest.mark.parametrize("mode", ["single", "mixed"])
def test_stream_capture_rejects_modes_without_a_ring_stream(mode):
    adapter, _ = _adapter([])
    with pytest.raises(HardwareError, match="only implemented"):
        list(adapter.stream_capture(CaptureSettings(mode=mode)))


def test_four_channel_analog_streaming_needs_a_generation_6_image():
    adapter, dev = _adapter([])
    assert adapter.supports_packed_analog_stream is False
    with pytest.raises(HardwareError, match="generation 6"):
        list(adapter.stream_capture(CaptureSettings(
            mode="analog_all_continuous", auto_rearm=True)))
    dev.stream_ring_capture.assert_not_called()


def test_stream_capture_needs_a_connected_device():
    with pytest.raises(HardwareError, match="not connected"):
        list(ExistingHostAdapter().stream_capture(CaptureSettings(
            mode="rolling", auto_rearm=True)))


def test_stream_capture_restores_flags_and_analog_when_the_stream_fails():
    def boom(dev):
        raise RuntimeError("link lost")

    adapter, dev = _adapter([boom])
    dev._raw_flags = 0x2000
    dev.analog_mode = 0
    with pytest.raises(RuntimeError, match="link lost"):
        list(adapter.stream_capture(CaptureSettings(
            mode="mixed_continuous", auto_rearm=True)))
    assert dev._raw_flags == 0x2000
    assert dev.set_analog_config.call_args_list[-1] == call(0, adc_channel=None)


# ── capture manager routing ──────────────────────────────────────────

class _Streamer:
    def stream_capture(self, settings, stop_evt=None):  # pragma: no cover
        yield


@pytest.mark.parametrize("settings,expected", [
    (dict(mode="digital_narrow"), True),
    (dict(mode="rolling", auto_rearm=True), True),
    (dict(mode="continuous", auto_rearm=True), True),
    (dict(mode="analog_continuous", auto_rearm=True), True),
    (dict(mode="mixed_continuous", auto_rearm=True), True),
    (dict(mode="analog_all_continuous", auto_rearm=True), False),
    (dict(mode="rolling", auto_rearm=True, packed_mode=True), False),
    (dict(mode="rolling"), False),
    (dict(mode="mixed_continuous"), False),
    (dict(mode="single"), False),
])
def test_ring_stream_routing(settings, expected):
    assert CaptureManager._use_ring_stream(
        _Streamer(), CaptureSettings(**settings)) is expected


def test_four_channel_analog_streams_only_on_a_capable_image():
    class Capable(_Streamer):
        supports_packed_analog_stream = True
    settings = CaptureSettings(mode="analog_all_continuous", auto_rearm=True)
    assert CaptureManager._use_ring_stream(Capable(), settings) is True
    assert CaptureManager._use_ring_stream(_Streamer(), settings) is False


def test_devices_without_a_ring_stream_keep_the_repeated_capture_path():
    for mode in ("digital_narrow", "rolling", "analog_continuous"):
        assert CaptureManager._use_ring_stream(
            MockDevice(), CaptureSettings(mode=mode, auto_rearm=True)) is False


def test_worker_streams_analog_live_chunks_into_one_retained_session(tmp_path):
    class AnalogStream:
        def __init__(self):
            self.settings = None

        def get_metadata(self):
            return MockDevice().get_metadata()

        def stream_capture(self, settings, stop_evt=None):
            self.settings = settings
            for value in (1, 2, 3):
                yield CaptureResult(
                    sample_rate=99_400.0,
                    analog={"a1": np.full(4, value, dtype=np.float32)})

    manager = CaptureManager(SessionStore(tmp_path / "analog-stream"))
    manager.device = AnalogStream()
    manager._capture_worker(CaptureSettings(
        mode="analog_continuous", auto_rearm=True, num_samples=8), "")
    assert manager.capture_state == "done"
    wf = manager.store.load_waveform(manager.last_session_id)
    assert wf.sample_rate == 99_400.0
    # the retention window (8 samples) keeps the newest chunks
    assert wf.analog["a1"].tolist() == [2, 2, 2, 2, 3, 3, 3, 3]

def test_stream_chunks_report_the_real_time_their_ring_span_covers():
    words = np.arange(1000, dtype="<u2").tobytes()
    # 1000 words at cursor 0, then 1000 at 1000 (contiguous), then a lap skip
    # to 5000 (3000 skipped words), then a chunk that decodes to nothing and
    # one more contiguous chunk: its span carries the empty chunk's too.
    adapter, dev = _adapter([
        (words, 1000, 1000, 0, 0, {}),
        (words, 2000, 1000, 0, 1000, {}),
        (words, 3000, 1000, 1, 5000, {}),
        (b"", 3000, 1000, 1, 6000, {}),
        (words, 4000, 1000, 1, 6000, {}),
    ])
    results = list(adapter.stream_capture(CaptureSettings(
        mode="rolling", auto_rearm=True, sample_rate=1_000_000,
        num_samples=10)))
    rate = 200_000_000 / 200
    assert [r.span_seconds * rate for r in results] == pytest.approx(
        [1000, 1000, 4000, 1000])
    assert [r.gaps for r in results] == [0, 0, 1, 0]


def test_narrow_stream_span_counts_packed_words():
    adapter, _ = _adapter([(bytes(8), 4, 4, 0, 0xFFFFFFFE, {}),
                           (bytes(8), 8, 4, 0, 2, {})])
    results = list(adapter.stream_capture(CaptureSettings(
        mode="digital_narrow", sample_rate=5_000_000, num_samples=1,
        enabled_digital=[0, 1, 2, 3])))
    # four words of four 4-lane samples each, across the 32-bit index wrap
    assert [len(r.digital) for r in results] == [16, 16]
    assert [r.span_seconds for r in results] == pytest.approx(
        [16 / 5_000_000, 16 / 5_000_000])


def test_stream_without_a_cursor_reports_no_span():
    adapter, _ = _adapter([(np.arange(4, dtype="<u2").tobytes(), 4, 4, 0)])
    (result,) = adapter.stream_capture(CaptureSettings(
        mode="rolling", auto_rearm=True, sample_rate=1_000_000, num_samples=4))
    assert result.span_seconds is None


def _packed_words(blocks, start=100):
    """v2 packed blocks with flat (width 0) payloads: lane i holds start+i+b."""
    words = []
    for b in range(blocks):
        words += [0x0400] + [start + i + b for i in range(4)]
    return np.array(words, dtype="<u2").tobytes()


def test_four_channel_analog_streams_the_packed_ring_without_digital():
    from driver.mso_packed import REG_FLAGS_PACKED_ANALOG_ONLY_MASK
    seen = {}
    chunk = _packed_words(3)
    words = len(chunk) // 2
    adapter, dev = _adapter([
        (chunk, words, words, 0, 0, {}),
        (chunk, 2 * words, words, 0, words, {}),
        # a lap skip of 2 chunks' worth of words, flagged as a gap
        (chunk, 3 * words, words, 1, 4 * words, {}),
    ], seen=seen)
    dev.packed_analog_only = True
    dev._raw_flags = 0x1
    assert adapter.supports_packed_analog_stream is True
    results = list(adapter.stream_capture(CaptureSettings(
        mode="analog_all_continuous", auto_rearm=True, num_samples=16)))
    assert seen["flags"] == 0x1 | 0x100000 | REG_FLAGS_PACKED_ANALOG_ONLY_MASK
    dev.set_analog_config.assert_any_call(0)
    assert seen["window_samples"] == 3046          # 50 ms of ~61 k words/s
    first = results[0]
    assert sorted(first.analog) == ["a1", "a2", "a3", "a4"]
    assert first.digital is None
    lane_rate = 99_400 / 4
    assert first.sample_rate == pytest.approx(lane_rate)
    # each flat block gives every lane 4 samples of its anchor
    assert len(first.analog["a1"]) == 12
    assert first.analog["a2"][0] == pytest.approx(adc_to_volts(np.array([101]))[0])
    # coverage: decoded time, plus skipped words at seconds per kept word
    assert first.span_seconds == pytest.approx(12 / lane_rate)
    assert results[1].span_seconds == pytest.approx(12 / lane_rate)
    assert results[2].gaps == 1
    assert results[2].span_seconds == pytest.approx(3 * 12 / lane_rate)
    assert dev._raw_flags == 0x1


def test_stopping_a_live_stream_tells_every_screen(tmp_path, monkeypatch):
    """Without the event, open pages stayed on "capturing" after Stop."""
    class StoppedStream:
        def get_metadata(self):
            return MockDevice().get_metadata()

        def stream_capture(self, settings, stop_evt=None):
            yield CaptureResult(sample_rate=1000.0,
                                digital=np.ones(4, dtype=np.uint16))
            stop_evt.set()

    events = []
    manager = CaptureManager(SessionStore(tmp_path))
    manager.device = StoppedStream()
    monkeypatch.setattr(
        capture_manager_module.manager, "publish_threadsafe",
        lambda topic, kind, data: events.append((topic, kind, manager.capture_state)))
    manager._capture_worker(CaptureSettings(mode="digital_narrow", num_samples=4), "")

    # Sent last, once the state is already settled, so a refresh reads it.
    assert events[-1] == ("capture", "capture_cancelled", "cancelled")


def test_a_live_window_restarts_when_the_rate_changes(tmp_path):
    manager = CaptureManager(SessionStore(tmp_path / "rate-change"))
    settings = CaptureSettings(mode="rolling", auto_rearm=True, fast_live=True,
                               sample_rate=5_000_000, num_samples=400)

    def chunk(rate, value, n=300):
        return CaptureResult(sample_rate=rate, digital=np.full(n, value, np.uint16),
                             analog={}, divider=1)

    wf = manager._append_waveform(None, chunk(5e6, 1), 400)
    slower = manager._append_waveform(wf, chunk(1.25e6, 2), 400)
    assert slower.sample_rate == 1.25e6
    assert slower.digital.tolist() == [2] * 300
    # the stream position moves past everything recorded at the old rate
    assert slower.origin == 300
    wf.origin = None
    assert manager._append_waveform(wf, chunk(1.25e6, 2), 400).origin is None

    # the window keeps its duration, so it holds fewer samples
    manager.device = _MetaDevice()
    session = manager._result_to_live_session(settings, chunk(5e6, 1), "n", 1, None)
    for run in (2, 3):
        session = manager._result_to_live_session(
            settings, chunk(1.25e6, 2), "n", run, session)
    assert session.sample_rate == 1.25e6 and session.num_samples == 100


class _MetaDevice:
    def get_metadata(self):
        return DeviceMetadata(driver="mock", device_name="MAX1000")


# ── the read-ahead thread ────────────────────────────────────────────

def test_the_next_window_is_read_while_the_consumer_works():
    reads = iter([1, 2, 3, None])
    second = threading.Event()

    def step():
        value = next(reads)
        if value == 2:
            second.set()
        return value

    windows = _read_ahead(step)
    assert next(windows) == 1
    assert second.wait(5)            # nobody asked for the second one yet
    assert list(windows) == [2, 3]


def test_a_failed_read_reaches_the_consumer_after_the_good_ones():
    reads = iter([1, 2])

    def step():
        try:
            return next(reads)
        except StopIteration:
            raise HardwareError("link lost") from None

    windows = _read_ahead(step)
    assert [next(windows), next(windows)] == [1, 2]
    with pytest.raises(HardwareError, match="link lost"):
        next(windows)


def test_closing_ends_a_reader_that_waits_for_room():
    before = set(threading.enumerate())
    calls = []
    full = threading.Event()

    def step():
        calls.append(1)
        if len(calls) == 4:          # one handed over, two waiting, one blocked
            full.set()
        return len(calls)

    windows = _read_ahead(step, depth=2)
    assert next(windows) == 1
    assert full.wait(5)
    windows.close()
    assert set(threading.enumerate()) <= before


def test_closing_waits_for_the_read_in_progress():
    release, reading = threading.Event(), threading.Event()
    finished = []

    def step():
        if not finished:
            finished.append("first")
            return 1
        reading.set()
        release.wait(5)
        finished.append("second")
        return 2

    windows = _read_ahead(step)
    assert next(windows) == 1
    assert reading.wait(5)
    threading.Timer(0.05, release.set).start()
    windows.close()                  # the device is free only after this
    assert finished == ["first", "second"]


@pytest.mark.parametrize("rate,threads", [(1_250_000, 0), (1_500_000, 1)])
def test_only_fast_streams_are_read_ahead(monkeypatch, rate, threads):
    started = []

    def spy(step, *args):
        started.append(1)
        return _read_ahead(step, *args)

    monkeypatch.setattr(host_adapter, "_read_ahead", spy)
    adapter, _ = _adapter([_item(bytes(20), 0), _item(bytes(20), 10)])
    results = list(adapter.stream_capture(CaptureSettings(
        mode="rolling", auto_rearm=True, sample_rate=rate)))
    assert [len(r.digital) for r in results] == [10, 10]
    assert len(started) == threads
