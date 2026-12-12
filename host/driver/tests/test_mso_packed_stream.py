"""Incremental decoding of a streamed packed analog capture."""
import random
import struct

import pytest

from driver.mso_packed import (
    PACKED_ANALOG_ONLY_MIN_GENERATION,
    PACKED_PAIR_MIN_GENERATION,
    REG_FLAGS_PACKED_ANALOG_ONLY_MASK,
    PackedAnalogStream,
    decode_analog_words,
    decode_packed_stream,
    find_first_lane,
    merge_pair_lanes,
    packed_pair_flags,
)


def _v2_block(samples, width):
    """Encode 16 round-robin samples (4 per lane) as a v2 anchored block."""
    words = [0x0400 | (width << 11)]
    words += [s & 0xFFF for s in samples[:4]]
    if width == 0:
        return words                 # flat block: anchors only
    prev = list(samples[:4])
    bits = 0
    nbits = 0
    for k, s in enumerate(samples[4:], start=4):
        d = s - prev[k % 4]
        prev[k % 4] = s
        assert -(1 << (width - 1)) <= d < (1 << (width - 1))
        bits |= (d & ((1 << width) - 1)) << nbits
        nbits += width
    for _ in range(-(-(12 * width) // 15)):
        words.append(bits & 0x7FFF)
        bits >>= 15
    return words


def _stream(blocks=60, seed=3):
    rng = random.Random(seed)
    lanes = [rng.randrange(200, 3800) for _ in range(4)]
    words = []
    expect = [[], [], [], []]
    for _ in range(blocks):
        width = rng.choice([0, 3, 6, 11])
        samples = []
        for k in range(16):
            if width and k >= 4:
                step = (1 << (width - 1)) - 1
                lanes[k % 4] = max(0, min(4095, lanes[k % 4]
                                          + rng.randint(-step, step)))
            samples.append(lanes[k % 4])
        if width == 0:
            samples = samples[:4] * 4
        words += _v2_block(samples, width)
        for k, s in enumerate(samples):
            expect[k % 4].append(s)
    return words, expect


def _bytes(words):
    return struct.pack("<%dH" % len(words), *words)


def _sweep_from(first, sweeps=400, high=2950, low=1030):
    """A capture whose packer started at lane *first*: A on lanes 0 and 2,
    B (its inverse) on lanes 1 and 3, a square wave with a little noise.

    Returns the words and each lane's codes from the first lane-0 sample on.
    """
    rng = random.Random(first)
    codes = []                                     # in conversion order
    for n in range(first, first + 4 * sweeps):
        level = (n // 90) % 2
        level = level if n % 2 == 0 else 1 - level
        codes.append((high if level else low) + rng.randint(-15, 15))
    words = []
    for start in range(0, len(codes) - 15, 16):
        block = codes[start:start + 16]
        anchors = [block[(lane - first) % 4] for lane in range(4)]
        prev = list(anchors)
        bits = nbits = 0
        for k in range(4, 16):
            lane = (first + k) % 4
            d = block[k] - prev[lane]
            prev[lane] = block[k]
            bits |= (d & 0xFFF) << nbits
            nbits += 12
        words += [0x0400 | (12 << 11)] + anchors
        words += [(bits >> (15 * i)) & 0x7FFF for i in range(10)]
    skip = (4 - first) % 4
    lanes = [codes[skip + lane::4] for lane in range(4)]
    return words, lanes


@pytest.mark.parametrize("first", [0, 1, 2, 3])
def test_capture_that_started_mid_sweep_is_put_back_in_step(first):
    words, lanes = _sweep_from(first)
    assert find_first_lane(words) == first
    got = decode_packed_stream(_bytes(words), find_start=True)["analog"]
    n = len(got[0])
    assert n >= 390
    assert [len(lane) for lane in got] == [n] * 4
    assert got == [lane[:n] for lane in lanes]


@pytest.mark.parametrize("seed", range(5))
def test_aligned_capture_is_not_realigned(seed):
    words, expect = _stream(seed=seed)
    assert find_first_lane(words) == 0
    assert decode_packed_stream(_bytes(words), find_start=True)["analog"] == expect


@pytest.mark.parametrize("first", [1, 2, 3])
def test_one_edge_never_decodes_past_the_levels(first):
    # One edge cannot tell a start of 0 from 2 (or 1 from 3): both readings of
    # an input see the same signal. Either choice keeps the codes at the levels.
    words, _ = _sweep_from(first, sweeps=40)
    assert (find_first_lane(words) - first) % 2 == 0
    got = decode_packed_stream(_bytes(words), find_start=True)["analog"]
    assert all(950 < code < 3030 for lane in got for code in lane)


def test_quiet_capture_is_not_realigned():
    words, _ = _sweep_from(0, high=2000, low=2000)
    assert find_first_lane(words) == 0


def test_flag_and_generation_constants():
    assert REG_FLAGS_PACKED_ANALOG_ONLY_MASK == 1 << 23
    assert PACKED_ANALOG_ONLY_MIN_GENERATION == 6


def test_chunked_stream_decodes_like_the_whole_capture():
    words, expect = _stream()
    assert decode_analog_words(words) == expect
    rng = random.Random(9)
    dec = PackedAnalogStream()
    got = [[], [], [], []]
    i = 0
    while i < len(words):
        n = rng.randint(1, 23)
        for lane, part in zip(got, dec.feed(_bytes(words[i:i + n]))):
            lane.extend(part)
        i += n
    assert got == expect
    assert dec.skipped_words == 0


def test_digital_packets_are_ignored():
    words, expect = _stream(blocks=8)
    mixed = []
    for w in words:
        mixed += [0x8000 | 0x1FF, w]
    assert PackedAnalogStream().feed(_bytes(mixed)) == expect


def test_a_mid_block_start_resynchronises_on_the_next_header():
    words, expect = _stream(blocks=10)
    first = 1 + 4 + -(-(12 * ((words[0] >> 11) & 0xF)) // 15)
    dec = PackedAnalogStream()
    got = dec.feed(_bytes(words[3:]))
    assert got == [lane[4:] for lane in expect]
    assert dec.skipped_words == first - 3


def test_a_gap_drops_the_partial_block_and_resyncs():
    words, expect = _stream(blocks=12)
    dec = PackedAnalogStream()
    # first chunk ends inside block 2; after the gap the stream resumes
    # inside block 5 (blocks 2-4 and the start of 5 were skipped)
    sizes, pos = [], 0
    while pos < len(words):
        w = (words[pos] >> 11) & 0xF
        sizes.append(1 + 4 + -(-(12 * w) // 15))
        pos += sizes[-1]
    b2 = sum(sizes[:2])
    b5 = sum(sizes[:5])
    a = dec.feed(_bytes(words[:b2 + 2]))
    b = dec.feed(_bytes(words[b5 + 1:]), gap=True)
    assert a == [lane[:8] for lane in expect]
    assert b == [lane[24:] for lane in expect]


def test_an_unconfirmed_header_waits_for_its_anchors():
    words, expect = _stream(blocks=2)
    dec = PackedAnalogStream()
    assert dec.feed(_bytes(words[:3])) == [[], [], [], []]
    rest = dec.feed(_bytes(words[3:]))
    assert rest == expect


def test_a_header_lookalike_without_anchors_is_skipped():
    words, expect = _stream(blocks=3)
    # 0x0400 looks like a header, but the next word has bits 15:12 set
    fake = [0x0400, 0x7FFF, 0x7FFF, 0x7FFF, 0x7FFF]
    dec = PackedAnalogStream()
    assert dec.feed(_bytes(fake + words)) == expect
    assert dec.skipped_words == len(fake)


def test_v1_blocks_after_sync_continue_from_the_running_values():
    words, expect = _stream(blocks=1)
    # a v1 block (no anchors) of 16 zero deltas at width 2
    v1 = [2 << 11] + [0, 0, 0]
    got = PackedAnalogStream().feed(_bytes(words + v1))
    assert got == [lane + [lane[-1]] * 4 for lane in expect]


@pytest.mark.parametrize("width", [13, 15])
def test_widths_the_packer_cannot_emit_are_not_headers(width):
    from driver.mso_packed import _is_v2_header
    assert not _is_v2_header(0x0400 | (width << 11))
    assert _is_v2_header(0x0400 | (11 << 11))
    assert _is_v2_header(0x0400 | (12 << 11))     # generation 8


def test_a_chunk_with_no_header_is_dropped_whole():
    words, expect = _stream(blocks=2)
    dec = PackedAnalogStream()
    assert dec.feed(_bytes([0x7FFF] * 7)) == [[], [], [], []]
    assert dec.skipped_words == 7
    assert dec.feed(_bytes(words)) == expect


def _wrapped_block(samples, width):
    """Encode 16 samples as a generation-8 packer does: deltas modulo 4096."""
    words = [0x0400 | (width << 11)] + [s & 0xFFF for s in samples[:4]]
    prev = list(samples[:4])
    bits = nbits = 0
    for k, s in enumerate(samples[4:], start=4):
        d = (s - prev[k % 4] + 2048) % 4096 - 2048
        prev[k % 4] = s
        assert -(1 << (width - 1)) <= d < (1 << (width - 1))
        bits |= (d & ((1 << width) - 1)) << nbits
        nbits += width
    for _ in range(-(-(12 * width) // 15)):
        words.append(bits & 0x7FFF)
        bits >>= 15
    return words


def test_wrapped_deltas_decode_full_scale_steps_exactly():
    rng = random.Random(5)
    samples, ramp = [], 700
    for k in range(16):
        lane, i = k % 4, k // 4
        if lane == 0:
            samples.append(4095 if i % 2 else 0)
        elif lane == 1:
            ramp = (ramp + 1500) % 4096
            samples.append(ramp)
        elif lane == 2:
            samples.append(rng.randrange(4096))
        else:
            samples.append(3000 if i % 2 else 100)
    words = _wrapped_block(samples, 12)
    expect = [[s for k, s in enumerate(samples) if k % 4 == lane] for lane in range(4)]
    assert decode_analog_words(words) == expect
    assert PackedAnalogStream().feed(_bytes(words)) == expect
    # a full-scale square wave wraps to +-1: two-bit deltas
    square = [4095 if (k // 4) % 2 else 0 for k in range(16)]
    assert decode_analog_words(_wrapped_block(square, 2))[0] == [0, 4095, 0, 4095]


def test_pair_flags_and_lane_merge():
    assert PACKED_PAIR_MIN_GENERATION == 8
    assert packed_pair_flags(2, 3) == (1 << 7) | (2 << 8) | (3 << 10)
    for bad in ((1, 1), (0, 4), (-1, 2)):
        with pytest.raises(ValueError):
            packed_pair_flags(*bad)
    # sweep slots convert A, B, A, B: lane 0 then lane 2 is A in time order
    lanes = [[0, 4], [1, 5], [2, 6], [3, 7]]
    assert merge_pair_lanes(lanes) == [[0, 2, 4, 6], [1, 3, 5, 7]]
    assert merge_pair_lanes([[0, 4], [1], [2], [3]]) == [[0, 2, 4], [1, 3]]


def test_first_lane_is_zero_when_there_is_nothing_to_decode():
    from driver.mso_packed import ANALOG_HEADER_ANCHOR_MASK
    assert find_first_lane([]) == 0
    # An anchored header whose block never arrived holds no samples.
    assert find_first_lane([ANALOG_HEADER_ANCHOR_MASK]) == 0
