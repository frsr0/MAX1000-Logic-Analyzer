"""Incremental decoding of a streamed packed analog capture."""
import random
import struct

import pytest

from driver.mso_packed import (
    PACKED_ANALOG_ONLY_MIN_GENERATION,
    REG_FLAGS_PACKED_ANALOG_ONLY_MASK,
    PackedAnalogStream,
    decode_analog_words,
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


@pytest.mark.parametrize("width", [12, 15])
def test_widths_the_packer_cannot_emit_are_not_headers(width):
    from driver.mso_packed import _is_v2_header
    assert not _is_v2_header(0x0400 | (width << 11))
    assert _is_v2_header(0x0400 | (11 << 11))


def test_a_chunk_with_no_header_is_dropped_whole():
    words, expect = _stream(blocks=2)
    dec = PackedAnalogStream()
    assert dec.feed(_bytes([0x7FFF] * 7)) == [[], [], [], []]
    assert dec.skipped_words == 7
    assert dec.feed(_bytes(words)) == expect
