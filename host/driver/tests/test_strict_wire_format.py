"""Strict boundary contracts for capture wire-format conversion."""
from __future__ import annotations

import struct

import numpy as np
import pytest

from driver import wire_format as wire


def _delta_block(first: int, packed: int, *, keyframe: bool = False) -> bytes:
    words = [first] + [packed] * 5
    if keyframe:
        words[1] = 0x8000 | (packed & 0x7FFF)
    return struct.pack("<6H", *words)


def test_narrow_unpack_honours_partial_sample_count_and_rejects_bad_channels():
    unpacked = wire.unpack_narrow_digital_words(
        struct.pack("<H", 0xFFFF), channel=15, sample_count=3)
    assert unpacked.tolist() == [0x8000, 0x8000, 0x8000]
    # asking for more than was read returns what was read, never zero padding
    short = wire.unpack_narrow_digital_words(
        struct.pack("<H", 0xFFFF), channel=0, sample_count=40)
    assert len(short) == 16 and set(short.tolist()) == {1}
    for bad in (99, -1, 16):
        with pytest.raises(ValueError, match="0..15"):
            wire.unpack_narrow_digital_words(b"\xff\xff", channel=bad)


def _narrow_reference(data, channel, sample_count):
    """The original per-bit loop the vectorised unpacker must match."""
    words = np.frombuffer(data[:len(data) - (len(data) % 2)], dtype="<u2")
    available = len(words) * 16
    total = available if sample_count is None else min(int(sample_count), available)
    out = np.zeros(total, dtype=np.uint16)
    mask = 1 << max(0, min(15, int(channel)))
    idx = 0
    for word in words:
        for bit in range(16):
            if idx >= total:
                return out
            if int(word) & (1 << bit):
                out[idx] = mask
            idx += 1
    return out


def test_narrow_unpack_matches_the_per_bit_reference():
    rng = np.random.default_rng(7)
    data = rng.integers(0, 256, size=2 * 257, dtype=np.uint8).tobytes()
    for channel, count in ((0, None), (5, 1000), (15, 257 * 16), (3, 257 * 16 + 9)):
        got = wire.unpack_narrow_digital_words(data + b"\x01", channel=channel,
                                               sample_count=count)
        assert got.dtype == np.uint16
        assert np.array_equal(got, _narrow_reference(data, channel, count))


def _lanes_reference(data, channel, sample_count, lanes):
    """Per-bit reference for the multi-lane narrow layout.

    Sample k, lane j (channel base+j) is bit k*lanes+j of the little-endian
    word stream.
    """
    words = np.frombuffer(data[:len(data) - (len(data) % 2)], dtype="<u2")
    bits = [(int(w) >> b) & 1 for w in words for b in range(16)]
    available = len(bits) // lanes
    total = available if sample_count is None else min(int(sample_count), available)
    base = channel - channel % lanes
    out = np.zeros(total, dtype=np.uint16)
    for k in range(min(total, available)):
        for j in range(lanes):
            if bits[k * lanes + j]:
                out[k] |= 1 << (base + j)
    return out


def test_multi_lane_unpack_matches_the_per_bit_reference():
    rng = np.random.default_rng(11)
    data = rng.integers(0, 256, size=2 * 129, dtype=np.uint8).tobytes()
    for lanes, channel, count in ((2, 15, None), (2, 3, 1000), (4, 5, 129 * 4),
                                  (4, 12, 129 * 4 + 7), (8, 9, 3), (8, 0, None)):
        got = wire.unpack_narrow_digital_words(
            data + b"\x01", channel=channel, sample_count=count, lanes=lanes)
        assert got.dtype == np.uint16
        assert np.array_equal(got, _lanes_reference(data, channel, count, lanes))


def test_multi_lane_unpack_layout_is_sample_major():
    # two lanes on D6-D7: samples 0..7 of word 0x1B27 are 3, 1, 2, 0, 3, 2, 1, 0
    got = wire.unpack_narrow_digital_words(
        struct.pack("<H", 0x1B27), channel=6, lanes=2)
    assert (got >> 6).tolist() == [3, 1, 2, 0, 3, 2, 1, 0]
    # eight lanes: each byte is one sample
    got = wire.unpack_narrow_digital_words(bytes([0x5A, 0xC3]), channel=8, lanes=8)
    assert got.tolist() == [0x5A00, 0xC300]


def test_narrow_flags_and_lane_helpers():
    assert wire.narrow_digital_flags(3) == wire.MODE_NARROW_DIGITAL | (3 << 14)
    flags = wire.narrow_digital_flags(9, lanes=8)
    assert flags == wire.MODE_NARROW_DIGITAL | (9 << 14) | (3 << 21)
    assert flags & ~wire.NARROW_FLAGS_MASK == 0
    for lanes in wire.NARROW_LANE_COUNTS:
        f = wire.narrow_digital_flags(0, lanes=lanes)
        assert wire.narrow_lanes_from_flags(f) == lanes
        assert wire.narrow_samples_per_word(f) == 16 // lanes
    with pytest.raises(ValueError):
        wire.narrow_digital_flags(0, lanes=3)
    # Same contract as unpack_narrow_digital_words: refuse, never clamp.
    for bad in (-1, 16):
        with pytest.raises(ValueError, match="outside 0..15"):
            wire.narrow_digital_flags(bad)
    with pytest.raises(ValueError):
        wire.unpack_narrow_digital_words(b"\x00\x00", lanes=16)


def test_narrow_group_picks_the_smallest_aligned_group():
    assert wire.narrow_group([]) == (0, 1)
    assert wire.narrow_group([5]) == (5, 1)
    assert wire.narrow_group([4, 5]) == (4, 2)
    assert wire.narrow_group([5, 6]) == (4, 4)
    assert wire.narrow_group([1, 2]) == (0, 4)
    assert wire.narrow_group([3, 4]) == (0, 8)
    assert wire.narrow_group([15, 8, 8]) == (8, 8)
    with pytest.raises(ValueError, match="at most 8 channels"):
        wire.narrow_group([7, 8])
    with pytest.raises(ValueError, match="D0-D15"):
        wire.narrow_group([16])


def test_glitch_filter_passthroughs_empty_partial_and_disabled_inputs():
    assert wire.payload_to_wire(b"\x01\x02", wire.MODE_DIGITAL) == b"\x01\x02"
    assert wire.payload_to_wire(b"", wire.MODE_MIXED) == b""
    assert wire.apply_glitch_filter(b"\x01\x02", 0) == b"\x01\x02"
    assert wire.apply_glitch_filter(b"", 3) == b""
    assert wire.apply_glitch_filter(b"\x7f", 3) == b"\x7f"


def test_raw12_unpack_ignores_trailing_partial_triplet():
    packed = wire._pack_adc_pair(0x123, 0xABC)
    assert wire._unpack_adc_lane_raw12(packed + b"\xff") == [0x123, 0xABC]


def test_delta_block_sign_extends_negative_five_bit_values():
    decoded = np.frombuffer(
        wire.decompress_delta_block(_delta_block(10, 0x7FFF)), dtype="<u2")
    assert decoded[0] == 10
    assert decoded[1] == 9
    assert decoded[-1] == (10 - 15) & 0xFFFF


def test_delta_stream_handles_short_keyframe_only_and_mixed_blocks():
    assert wire.decompress_delta_stream(b"short") == b"short"
    keyed = _delta_block(10, 20, keyframe=True)
    keyed_out = wire.decompress_delta_stream(keyed)
    assert len(keyed_out) == 32

    fast = _delta_block(100, 0x0421)
    mixed = wire.decompress_delta_stream(fast + keyed + b"tail")
    assert len(mixed) == 68
    assert mixed[-4:] == b"tail"
    assert np.frombuffer(mixed[:32], dtype="<u2").tolist() == list(range(100, 116))


def test_rle_rejects_empty_misaligned_zero_and_oversized_runs():
    assert wire.decompress_rle_stream(b"") == b""
    assert wire.decompress_rle_stream(b"abc") == b""
    assert wire.decompress_rle_stream(struct.pack("<HH", 0, 7)) == b""
    assert wire.decompress_rle_stream(struct.pack("<HH", 513, 7)) == b""
    assert np.frombuffer(
        wire.decompress_rle_stream(struct.pack("<HHHH", 2, 7, 1, 9)),
        dtype="<u2").tolist() == [7, 7, 9]
