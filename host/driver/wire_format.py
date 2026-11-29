"""Wire-format parsing for OLS SPI capture data — pure functions, no device state.

Extracted from ols_spi_device.py to create a clean seam: the backend adapter
and capture strategies depend on this module, not on the concrete device class.

All functions operate on bytes/numpy arrays and are testable without hardware.
"""
from __future__ import annotations

import struct
from typing import List, Optional

import numpy as np

# ── capture mode flags ───────────────────────────────────────────────
# These are REG_FLAGS bit patterns the FPGA uses to select capture datapath.
# See the RTL comment blocks for the full bit assignment.

MODE_DIGITAL = 0
MODE_MIXED = 0x08
MODE_ANALOG_ONLY = 0x10
MODE_ANALOG_FAST = MODE_MIXED | MODE_ANALOG_ONLY
MODE_ANALOG_ALL = MODE_ANALOG_FAST | 0x20
MODE_ANALOG = MODE_ANALOG_FAST
MODE_NARROW_DIGITAL = 0x2000
MODE_PACKED_MSO = 0x100000

# Back-compat aliases (keep for external callers)
ANALOG_MODE_DIGITAL8 = MODE_DIGITAL
ANALOG_ENABLE_BIT = MODE_MIXED

NUM_CHANNELS = 16

# ── frame stride helpers ─────────────────────────────────────────────


def analog_frame_stride(mode: int) -> int:
    """Dense payload bytes per frame for *mode*.

    HDL frame formats (Fast_Logic_Analyzer_SDRAM.vhd):
      Digital-only (mode & MODE_MIXED == False): 2 bytes (16-bit sample)
      Mixed (MODE_MIXED): 5 bytes (2 digital + 3 ADC for 2 x 12-bit)
      Analog fast (analog-only, bit 0x20 clear): 2 bytes (one 12-bit result
        per frame; the one-channel 992 kS/s path decodes this on hardware)
      Legacy maximum-analog frame (analog-only | 0x20): 12 bytes (eight
        12-bit fields); four-channel analog now uses the packed MSO path
    Wire padding to 16-bit words is handled by analog_wire_stride.
    """
    if mode & MODE_MIXED and not (mode & MODE_ANALOG_ONLY):
        return 5   # mixed: 2 bytes digital + 3 bytes (2 x 12-bit ADC)
    if mode & MODE_ANALOG_ONLY:
        return 12 if mode & 0x20 else 2
    return 2  # digital-only


def analog_wire_stride(mode: int) -> int:
    """Bytes per frame as delivered over SPI (padded to whole 16-bit word)."""
    return 2 * ((analog_frame_stride(mode) + 1) // 2)


def align_mixed_wire(data: bytes, frame_count: Optional[int] = None):
    """Align raw mixed captures to the three-word frame boundary.

    Mixed frames are a digital word, a word containing the packed ADC low
    bytes, followed by an ADC high-byte word whose upper byte is guaranteed
    padding zero.  A stale SDRAM read can
    prepend one or two 16-bit words, rotating the otherwise valid stream.
    Score the three possible word offsets using that padding contract.  A
    shift is applied only when one non-zero offset is the *unique* winner and
    has at least two padding observations; ties intentionally retain offset
    zero rather than guessing.

    Returns ``(aligned_wire, offset_words, scores)``.  ``frame_count`` limits
    the returned stream to the requested number of complete frames.
    """
    words = len(data) // 2
    if words < 3:
        return data, 0, (0, 0, 0)
    requested = None if frame_count is None else max(0, int(frame_count))
    scores = []
    counts = []
    for offset in range(3):
        available = max(0, (words - offset) // 3)
        if requested is not None:
            available = min(available, requested)
        counts.append(available)
        scores.append(sum(
            1 for n in range(available)
            if data[(offset + 2 + n * 3) * 2 + 1] == 0
        ))

    offset = 0
    best = max(scores)
    winners = [i for i, score in enumerate(scores) if score == best]
    if best >= 2 and len(winners) == 1 and winners[0] != 0:
        offset = winners[0]

    start = offset * 2
    if requested is None:
        end = start + counts[offset] * 6
    else:
        end = start + requested * 6
    return data[start:min(len(data), end)], offset, tuple(scores)


def payload_to_wire(data: bytes, mode: int = MODE_DIGITAL) -> bytes:
    """Convert dense payload bytes to padded wire representation."""
    payload_stride = analog_frame_stride(mode)
    wire_stride = analog_wire_stride(mode)
    if payload_stride == wire_stride or not data:
        return data
    frames = len(data) // payload_stride
    out = bytearray(frames * wire_stride)
    for i in range(frames):
        src = i * payload_stride
        dst = i * wire_stride
        out[dst:dst + payload_stride] = data[src:src + payload_stride]
    return bytes(out)


def wire_to_payload(data: bytes, mode: int = MODE_DIGITAL) -> bytes:
    """Convert wire bytes to dense payload bytes, stripping per-frame padding."""
    payload_stride = analog_frame_stride(mode)
    wire_stride = analog_wire_stride(mode)
    if payload_stride == wire_stride or not data:
        return data
    frames = len(data) // wire_stride
    out = bytearray(frames * payload_stride)
    for i in range(frames):
        src = i * wire_stride
        dst = i * payload_stride
        out[dst:dst + payload_stride] = data[src:src + payload_stride]
    return bytes(out)


# ── narrow (packed) digital ──────────────────────────────────────────


# REG_FLAGS bits 22:21: log2 of the narrow lane count (image generation 5,
# IMAGE_FEATURE_NARROW_LANES). 0 = 1 channel, 1 = 2, 2 = 4, 3 = 8 channels.
NARROW_WIDTH_SHIFT = 21
NARROW_WIDTH_MASK = 0x3 << NARROW_WIDTH_SHIFT
# Every REG_FLAGS bit that belongs to narrow mode: enable (13), channel
# (17:14) and lane width (22:21).
NARROW_FLAGS_MASK = 0x3E000 | NARROW_WIDTH_MASK
NARROW_LANE_COUNTS = (1, 2, 4, 8)


def narrow_digital_flags(channel: int, lanes: int = 1) -> int:
    """REG_FLAGS bit pattern to enable narrow packed mode.

    *lanes* adjacent channels (1, 2, 4 or 8) are packed into each word; the
    FPGA aligns the group to *lanes*, so *channel* selects the group that
    contains it (channel 5 with 4 lanes captures D4-D7).
    """
    if lanes not in NARROW_LANE_COUNTS:
        raise ValueError(f"narrow lanes must be one of {NARROW_LANE_COUNTS}")
    ch = int(channel)
    if not 0 <= ch <= 15:
        raise ValueError(f"narrow channel {channel} is outside 0..15")
    width = NARROW_LANE_COUNTS.index(lanes)
    return MODE_NARROW_DIGITAL | (ch << 14) | (width << NARROW_WIDTH_SHIFT)


def narrow_lanes_from_flags(flags: int) -> int:
    """Lane count (1, 2, 4 or 8) encoded in a narrow REG_FLAGS value."""
    return 1 << ((int(flags) & NARROW_WIDTH_MASK) >> NARROW_WIDTH_SHIFT)


def narrow_samples_per_word(flags: int) -> int:
    """Samples per SDRAM word in narrow mode (16 / lanes)."""
    return 16 // narrow_lanes_from_flags(flags)


def narrow_group(channels) -> tuple[int, int]:
    """(base, lanes) of the smallest aligned narrow group holding *channels*.

    Raises ValueError when the channels do not fit one aligned group of at
    most 8 lanes (D0-D7 or D8-D15).
    """
    chans = sorted({int(c) for c in channels})
    if not chans:
        return 0, 1
    if chans[0] < 0 or chans[-1] > 15:
        raise ValueError("narrow channels must be within D0-D15")
    for lanes in NARROW_LANE_COUNTS:
        base = chans[0] - chans[0] % lanes
        if chans[-1] < base + lanes:
            return base, lanes
    raise ValueError("narrow mode packs at most 8 channels from one half "
                     "(D0-D7 or D8-D15)")


def unpack_narrow_digital_words(data: bytes, channel: int = 0,
                                sample_count: Optional[int] = None,
                                lanes: int = 1) -> np.ndarray:
    """Expand packed high-speed digital words to normal 16-bit samples.

    Each FPGA word holds 16 / *lanes* consecutive samples of *lanes* adjacent
    channels starting at the aligned group base that contains *channel*.
    Sample k occupies bits k*lanes .. k*lanes+lanes-1, lane j (channel
    base+j) at bit k*lanes+j, so bit 0 is the earliest sample of the lowest
    channel. Returns a uint16 array with only the group's channels populated.
    """
    if lanes not in NARROW_LANE_COUNTS:
        raise ValueError(f"narrow lanes must be one of {NARROW_LANE_COUNTS}")
    # Vectorised: the live narrow stream delivers up to 20 M samples/s, far
    # beyond a per-bit Python loop. Little-endian words with bit 0 earliest
    # are exactly the little-endian bit order of their bytes, so the packed
    # stream is one little-endian bit string of (sample, lane) pairs.
    if not 0 <= int(channel) <= 15:
        raise ValueError(f"narrow channel must be 0..15, not {channel}")
    raw = np.frombuffer(data[:len(data) - (len(data) % 2)], dtype=np.uint8)
    available = (len(raw) * 8) // lanes
    # Never pad: a short read used to come back as the requested length with
    # zeros at the end, which looks like a real low signal. Return what was
    # read; the caller sees the shortfall (the backend reports truncation).
    total = available if sample_count is None else min(int(sample_count), available)
    out = np.zeros(total, dtype=np.uint16)
    used = total
    ch = int(channel)
    base = ch - ch % lanes
    if lanes == 1:
        bits = np.unpackbits(raw, bitorder="little")[:used]
        out[:used] = bits.astype(np.uint16) << np.uint16(base)
        return out
    # A byte holds 8 / lanes whole samples, earliest in its low bits.
    per_byte = 8 // lanes
    nbytes = -(-used // per_byte)
    src = raw[:nbytes]
    fields = np.empty((nbytes, per_byte), dtype=np.uint8)
    for k in range(per_byte):
        fields[:, k] = (src >> (k * lanes)) & ((1 << lanes) - 1)
    out[:used] = fields.reshape(-1)[:used].astype(np.uint16) << np.uint16(base)
    return out


# ── digital glitch filter ────────────────────────────────────────────


def apply_glitch_filter(data: bytes, threshold: int,
                        num_channels: int = NUM_CHANNELS) -> bytes:
    """Software digital hysteresis / glitch filter.

    A channel transition is accepted only after *threshold* consecutive
    samples show the new level. Returns filtered bytes (same length).
    *threshold* is clamped to 0..7, the range of the FPGA's 3-bit filter
    field this mirrors.
    """
    threshold = max(0, min(7, int(threshold)))
    if threshold <= 0 or not data:
        return data
    n = len(data) // 2
    if n == 0:
        return data
    words = np.frombuffer(data[:n * 2], dtype="<u2")
    out = np.empty(n, dtype="<u2")
    stable = int(words[0])
    cnt = [0] * num_channels
    for i in range(n):
        raw = int(words[i])
        diff = raw ^ stable
        for ch in range(num_channels):
            m = 1 << ch
            if not (diff & m):
                cnt[ch] = 0
            elif cnt[ch] < threshold:
                cnt[ch] += 1
            else:
                stable ^= m
                cnt[ch] = 0
        out[i] = stable
    return out.tobytes() + data[n * 2:]


# ── analog / mixed frame parsing ─────────────────────────────────────


def _decode_adc(frame: bytes, offset: int = 2) -> List[int]:
    """Decode packed 12-bit ADC values from a mixed/analog frame.

    Uses 3-byte packing per adjacent pair of channels:
      byte 0 = low 8 bits of channel N
      byte 1 = high nibble of N | low nibble of N+1
      byte 2 = high 8 bits of N+1
    """
    adc: List[int] = []
    count = max(0, (len(frame) - offset) // 3 * 2)
    for ch in range(count // 2):
        lo = frame[offset + ch * 3]
        hi = (frame[offset + 1 + ch * 3] & 0x0F) << 8
        adc.append(lo | hi)
        lo = (frame[offset + 1 + ch * 3] >> 4)
        hi = frame[offset + 2 + ch * 3] << 4
        adc.append(lo | hi)
    return adc


def _pack_adc_pair(adc0: int, adc1: int) -> bytes:
    """Pack two 12-bit ADC values into 3 bytes."""
    adc0 = int(adc0) & 0x0FFF
    adc1 = int(adc1) & 0x0FFF
    return bytes((
        adc0 & 0xFF,
        ((adc0 >> 8) & 0x0F) | ((adc1 & 0x0F) << 4),
        (adc1 >> 4) & 0xFF,
    ))


def _pack_adc_lane_raw12(samples) -> bytes:
    """Pack a list of raw12 ADC sample values."""
    out = bytearray()
    for i in range(0, len(samples), 2):
        out.extend(_pack_adc_pair(samples[i], samples[i + 1]))
    return bytes(out)


def _unpack_adc_lane_raw12(data: bytes) -> List[int]:
    """Unpack raw12 lane bytes into ADC sample list."""
    out = []
    for i in range(0, len(data), 3):
        if i + 2 >= len(data):
            break
        lo0 = data[i]
        hi0 = data[i + 1] & 0x0F
        out.append(lo0 | (hi0 << 8))
        lo1 = (data[i + 1] >> 4) & 0x0F
        hi1 = data[i + 2]
        out.append(lo1 | (hi1 << 4))
    return out


def decode_analog_frames(data: bytes, mode: int) -> List[dict]:
    """Parse packed analog/mixed frames into [{digital, adc}, ...].

    Returns a list of dicts, one per frame:
      - "digital": uint16 digital word or None (analog-only modes)
      - "adc": list of int ADC values
    """
    stride = analog_frame_stride(mode)
    frames: List[dict] = []
    for i in range(0, len(data) // stride):
        frame = data[i * stride:(i + 1) * stride]
        if mode & MODE_ANALOG_ONLY:
            if mode & 0x20:
                row = {"digital": None, "adc": _decode_adc(frame, 0)}
            else:
                row = {"digital": None,
                       "adc": [frame[0] | ((frame[1] & 0x0F) << 8)]}
        else:
            row = {"digital": frame[0] | (frame[1] << 8), "adc": []}
            if mode & MODE_MIXED:
                row["adc"] = _decode_adc(frame)
        frames.append(row)
    return frames


# ── delta / RLE decompression ────────────────────────────────────────


def _decode_delta_group(words, anchor: int):
    """Decode one 6-word group whose absolute anchor is given.

    Returns ``(samples_bytes, last_prev)``. ``last_prev`` is the running value
    after the group: the carry into the next group of a chained stream.
    """
    out = bytearray(32)
    prev = anchor
    struct.pack_into('<H', out, 0, prev)
    si = 1
    for w in words[1:]:
        if w & 0x8000:
            prev = w & 0x7FFF
            struct.pack_into('<H', out, si * 2, prev)
            si += 1
            continue
        for off in (0, 5, 10):
            d = (w >> off) & 0x1F
            if d & 0x10:
                d |= 0xFFE0
            prev = (prev + d) & 0xFFFF
            struct.pack_into('<H', out, si * 2, prev)
            si += 1
    return bytes(out), prev


def decompress_delta_block(data: bytes) -> bytes:
    """Decompress a delta-packed block (6 words -> 16 samples)."""
    words = struct.unpack('<6H', data)
    return _decode_delta_group(words, words[0])[0]


def _sign_extend_5(values):
    """Sign-extend packed 5-bit delta lanes."""
    return ((values & 0x1F) ^ 0x10) - 0x10


def _decompress_delta_blocks_fast(blocks: np.ndarray) -> np.ndarray:
    """Vectorized delta-block decoder for blocks without keyframes."""
    n = blocks.shape[0]
    out = np.empty((n, 16), dtype=np.uint16)
    prev = blocks[:, 0].astype(np.uint32)
    out[:, 0] = prev.astype(np.uint16)
    pos = 1
    for wi in range(1, 6):
        w = blocks[:, wi].astype(np.uint32)
        d0 = _sign_extend_5(w)
        prev = (prev + d0) & 0xFFFF
        out[:, pos] = prev.astype(np.uint16)
        d1 = _sign_extend_5(w >> 5)
        prev = (prev + d1) & 0xFFFF
        out[:, pos + 1] = prev.astype(np.uint16)
        d2 = _sign_extend_5(w >> 10)
        prev = (prev + d2) & 0xFFFF
        out[:, pos + 2] = prev.astype(np.uint16)
        pos += 3
    return out


def _decompress_delta_chained_fast(blocks: np.ndarray) -> np.ndarray:
    """Vectorized chained-anchor decoder for blocks without keyframes.

    Every word0 is an increment: group 0's is the absolute start sample and
    group g's is the wrapping difference from group g-1's last sample. One
    cumulative sum over the flattened sample sequence therefore yields the
    absolute samples.
    """
    n = blocks.shape[0]
    inc = np.empty((n, 16), dtype=np.int64)
    inc[:, 0] = blocks[:, 0]
    w = blocks[:, 1:].astype(np.int64)
    deltas = np.stack(
        (_sign_extend_5(w), _sign_extend_5(w >> 5), _sign_extend_5(w >> 10)),
        axis=2,
    )
    inc[:, 1:] = deltas.reshape(n, 15)
    absolute = np.cumsum(inc.reshape(-1)) & 0xFFFF
    return absolute.astype('<u2').reshape(n, 16)


def _decompress_delta_chained_slow(blocks: np.ndarray) -> np.ndarray:
    """Group-by-group chained decoder; handles keyframe words (bit 15 set).

    The carry starts at 0, so group 0's anchor is its word0 unchanged.
    """
    n = blocks.shape[0]
    out = np.empty((n, 16), dtype='<u2')
    prev = 0
    for g in range(n):
        words = tuple(int(x) for x in blocks[g])
        anchor = (prev + words[0]) & 0xFFFF
        samples, prev = _decode_delta_group(words, anchor)
        out[g] = np.frombuffer(samples, dtype='<u2', count=16)
    return out


def decompress_delta_stream(data: bytes, chained: bool = False) -> bytes:
    """Decompress a stream of packed 12-byte delta blocks.

    Vectorized with numpy for the common keyframe-free case. With ``chained``
    (FPGA image generation 5+) only group 0's word0 is a verbatim sample; the
    anchors of later groups are wrapping differences from the previous group.
    """
    BLOCK_SAMPLES = 16
    BLOCK_BYTES = 12
    n_full = len(data) // BLOCK_BYTES
    if n_full == 0:
        return data
    payload = data[:n_full * BLOCK_BYTES]
    blocks = np.frombuffer(payload, dtype='<u2').reshape(-1, 6)
    key_mask = np.any(blocks[:, 1:] & 0x8000, axis=1)
    if chained:
        tail = data[n_full * BLOCK_BYTES:]
        if key_mask.any():
            out = _decompress_delta_chained_slow(blocks)
        else:
            out = _decompress_delta_chained_fast(blocks)
        return out.tobytes() + tail
    if not key_mask.any():
        out = _decompress_delta_blocks_fast(blocks)
        tail = data[n_full * BLOCK_BYTES:]
        return out.tobytes() + tail

    out = np.empty((n_full, 16), dtype=np.uint16)
    fast_idx = np.flatnonzero(~key_mask)
    if fast_idx.size:
        out[fast_idx] = _decompress_delta_blocks_fast(blocks[fast_idx])
    for idx in np.flatnonzero(key_mask):
        out[idx] = np.frombuffer(
            decompress_delta_block(blocks[idx].tobytes()),
            dtype='<u2',
            count=16,
        )
    tail = data[n_full * BLOCK_BYTES:]
    return out.tobytes() + tail


def decompress_rle_stream(data: bytes) -> bytes:
    """Decompress a stream of (count, value) uint16 pairs."""
    if not data or len(data) % 4 != 0:
        return b""
    words = np.frombuffer(data, dtype="<u2")
    counts = words[0::2].astype(np.int64)
    values = words[1::2]
    if counts.size == 0 or (counts <= 0).any():
        return b""
    if int(counts.sum()) > 512:
        return b""
    return np.repeat(values, counts).tobytes()


def decompress_block_readback_stream(data: bytes, *, codec: str = 'rle',
                                     chained: bool = False) -> bytes:
    """Decompress one compressed CMD_READ_CAPTURE block."""
    decoded = decompress_rle_stream(data)
    if codec in ('delta', 'delta_rle'):
        return decompress_delta_stream(decoded, chained=chained)
    return decoded


_DELTA_GROUP_BYTES = 12


def _decompress_delta_chained_blocks(words: np.ndarray,
                                     group_counts: np.ndarray) -> np.ndarray:
    """Chained fast decode of several blocks in one pass (no keyframes).

    ``words`` is (sum(group_counts), 6): each block's groups back to back.
    The running sum restarts at every block, so anchors chain within a block
    and never across blocks, exactly as one ``decompress_delta_stream`` call
    per block would produce.
    """
    n = words.shape[0]
    inc = np.empty((n, 16), dtype=np.int64)
    inc[:, 0] = words[:, 0]
    w = words[:, 1:].astype(np.int64)
    inc[:, 1:] = np.stack(
        (_sign_extend_5(w), _sign_extend_5(w >> 5), _sign_extend_5(w >> 10)),
        axis=2,
    ).reshape(n, 15)
    running = np.cumsum(inc.reshape(-1))
    samples = group_counts * 16
    first = np.concatenate(([0], np.cumsum(samples)[:-1]))
    # Carry = running sum just before each block's first sample (0 for block 0).
    carry = np.where(first > 0, running[np.maximum(first - 1, 0)], 0)
    running -= np.repeat(carry, samples)
    return (running & 0xFFFF).astype('<u2').reshape(n, 16)


def decompress_block_readback_streams(blocks, *, codec: str = 'rle',
                                      chained: bool = False) -> list:
    """Batch form of ``decompress_block_readback_stream`` over many blocks.

    Returns one ``bytes`` per input block, byte-identical to calling
    ``decompress_block_readback_stream`` on each block. For the delta codecs
    the RLE stage still runs per block (it is cheap), but the delta stage runs
    once over every block whose RLE output is a whole number of 12-byte groups
    and has no keyframe word. Those groups are decoded in one vectorised pass.
    Any other block (keyframe, misaligned or empty output) takes the per-block
    path unchanged, so its output length, and the raw-retry logic that keys on
    it, is exactly what it was.
    """
    blocks = list(blocks)
    if codec not in ('delta', 'delta_rle'):
        return [decompress_block_readback_stream(b, codec=codec, chained=chained)
                for b in blocks]
    out = [None] * len(blocks)
    decoded = [decompress_rle_stream(b) for b in blocks]
    fast = []
    for i, d in enumerate(decoded):
        if d and len(d) % _DELTA_GROUP_BYTES == 0:
            fast.append(i)
        else:
            out[i] = decompress_delta_stream(d, chained=chained)
    if not fast:
        return out
    group_counts = np.array(
        [len(decoded[i]) // _DELTA_GROUP_BYTES for i in fast], dtype=np.int64)
    words = np.frombuffer(
        b''.join(decoded[i] for i in fast), dtype='<u2').reshape(-1, 6)
    first_group = np.concatenate(([0], np.cumsum(group_counts)[:-1]))
    has_key_group = np.any(words[:, 1:] & 0x8000, axis=1)
    keyed = np.logical_or.reduceat(has_key_group, first_group)
    for k in np.flatnonzero(keyed):
        i = fast[k]
        out[i] = decompress_delta_stream(decoded[i], chained=chained)
    clean = np.flatnonzero(~keyed)
    if clean.size == 0:
        return out
    sel = words[np.repeat(~keyed, group_counts)]
    sel_counts = group_counts[clean]
    if chained:
        res = _decompress_delta_chained_blocks(sel, sel_counts)
    else:
        res = _decompress_delta_blocks_fast(sel)
    buf = res.astype('<u2').tobytes()
    pos = 0
    for k in clean:
        nbytes = int(group_counts[k]) * 32  # 16 samples of 2 bytes per group
        out[fast[k]] = buf[pos:pos + nbytes]
        pos += nbytes
    return out
