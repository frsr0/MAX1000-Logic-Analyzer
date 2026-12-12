"""Host-side decoder for the parallel bit-packing capture mode.

The FPGA `mso_capture` front end (enabled by REG_FLAGS bit 20) writes a single
16-bit word stream in which bit 15 routes each word to one of two interleaved
sub-streams:

  * bit15 = 0  -> Analog Packed Block Frame
        v1 header: bits[14:11] = 4-bit width W (bits/sample, 0..12),
                   bits[10:0]  = reserved.
                   Words 1..N  : 16 signed W-bit deltas packed LSB-first
                                 into consecutive 15-bit slots.
                                 N = ceil(16*W/15).
        v2 header: bits[14:11] = 4-bit width W (bits/sample, 0..12),
                   bit10 = 1    => inline anchors present,
                   bits[9:0] = reserved.
                   Words 1..4  : 12-bit verbatim anchors for channels 0..3.
                   Words 5..N  : 12 signed W-bit deltas packed LSB-first
                                 into consecutive 15-bit slots.
                                 N = 4 + ceil(12*W/15).
        Samples are in ADC round-robin order, so sample k belongs to
        channel k % 4. In v1 all samples are reconstructed by a running sum.
        In v2 the first sample for each channel in the block comes from the
        anchor word, then the remaining three samples/channel are reconstructed
        from the packed deltas.
        Deltas are added modulo 4096. From image generation 8 the FPGA
        wraps them that way (width up to 12), so every step decodes
        exactly; earlier images saturated them to signed 11 bits, and a
        step over 1023 codes read wrong until the next block's anchor.

  * bit15 = 1  -> Digital RLE packet (value-carrying)
        bits[14:13] = 2-bit slice ID (0..3, each slice = 4 of the 16 pins)
        bits[12:9]  = 4-bit slice value held during the run
        bits[8:0]   = 9-bit dwell (run length - 1)

Because the arbiter never reorders words within a producer, filtering by bit 15
recovers each ordered sub-stream intact -- that is the whole point of the flag.

Known limitations:
  * The FPGA packer can leave reset part-way through the ADC sweep, when Run
    rises after the ADC started: a capture that waits for a trigger. Anchors
    are still stored by channel, but the deltas then begin on another lane
    (see find_first_lane).
  * A v1 analog block (no anchor flag) reconstructs each channel from 0. A
    capture whose initial ADC code is far from 0 can therefore carry a
    constant per-channel offset. v2 anchored blocks remove that limitation.
  * The analog and digital sub-streams have independent time bases (ADC sample
    index vs fast-clock cycles) with no shared timestamp, so they cannot be
    aligned sample-accurately in v1.
  * A slice with no packet in a sub-512-cycle window has an unknown value; the
    still-in-progress tail run of each slice is not emitted until it ends.
"""

import struct

import numpy as np

# REG_FLAGS bit that selects packed capture mode (matches OLS_Interface).
REG_FLAGS_PACKED_BIT = 20
REG_FLAGS_PACKED_MASK = 1 << REG_FLAGS_PACKED_BIT

WORD_ROUTE_MASK = 0x8000  # bit 15
ANALOG_HEADER_ANCHOR_MASK = 0x0400  # bit 10 in analog header
# Widest delta a block can carry (12 from image generation 8, 11 before).
MAX_DELTA_WIDTH = 12


def _words(data):
    """Yield 16-bit little-endian words from a byte stream."""
    n = len(data) // 2
    return struct.unpack('<%dH' % n, data[:n * 2])


def _sign_extend(v, bits):
    """Interpret the low `bits` of v as a two's-complement signed value."""
    if bits and (v & (1 << (bits - 1))):
        return v - (1 << bits)
    return v


def decode_analog_words(analog_words, channels=4, block_samples=16,
                        code_mask=0xFFF, first_lane=0):
    """Reconstruct per-channel ADC samples from the bit15=0 sub-stream.

    Returns a list of `channels` lists of integer sample codes. Samples are
    assigned round-robin (sample k -> channel k % channels), matching the ADC
    controller's scan order and the FPGA block alignment (block boundaries fall
    on channel 0). *first_lane* is the lane of an anchored block's first
    delta, when the packer did not start on channel 0.
    """
    out = [[] for _ in range(channels)]
    prev = [0] * channels
    i = 0
    n = len(analog_words)
    sample_idx = 0
    while i < n:
        hdr = analog_words[i]
        i += 1
        w = (hdr >> 11) & 0xF
        has_anchors = bool(hdr & ANALOG_HEADER_ANCHOR_MASK)
        if has_anchors:
            if i + channels > n:
                # End-of-capture can stop mid-block; treat a partial tail as
                # trailing garbage and return the fully decoded prefix.
                break
            anchors = analog_words[i:i + channels]
            i += channels
            for ch, anchor in enumerate(anchors):
                prev[ch] = anchor & code_mask
                out[ch].append(prev[ch])
                sample_idx += 1
            delta_samples = block_samples - channels
        else:
            delta_samples = block_samples

        if w == 0:
            # Flat tail: emitted values stay at the current per-channel anchor/prev.
            for _ in range(delta_samples):
                ch = sample_idx % channels
                out[ch].append(prev[ch])
                sample_idx += 1
            continue

        n_payload = -(-(delta_samples * w) // 15)
        payload = analog_words[i:i + n_payload]
        if len(payload) < n_payload:
            # Likewise for an incomplete packed payload at the tail.
            break
        i += n_payload

        # Unpack delta_samples W-bit signed deltas, LSB-first across 15-bit slots.
        acc = 0
        nbits = 0
        got = 0
        mask = (1 << w) - 1
        for pw in payload:
            acc |= (pw & 0x7FFF) << nbits
            nbits += 15
            while nbits >= w and got < delta_samples:
                d = _sign_extend(acc & mask, w)
                acc >>= w
                nbits -= w
                ch = (sample_idx + (first_lane if has_anchors else 0)) % channels
                prev[ch] = (prev[ch] + d) & code_mask
                out[ch].append(prev[ch])
                sample_idx += 1
                got += 1
    return out


# find_first_lane: the words it looks at, how far past the anchors' range a
# code must be to count (above the ADC's noise), and how many must be there.
FIRST_LANE_WORDS = 200_000
FIRST_LANE_SLACK = 96
FIRST_LANE_MIN_OUTSIDE = 2


def find_first_lane(analog_words, channels=4, block_samples=16,
                    code_mask=0xFFF):
    """The lane an anchored capture's deltas start on (0 when in step).

    A block's anchors are stored by channel, its deltas by arrival. With the
    wrong lane, one channel's edges are added to another, which carries it
    past the range that channel's anchors (verbatim ADC readings) cover. Lane
    0 is kept unless another leaves far fewer codes outside, so a quiet
    capture stays as it is. In a two-input sweep, lanes *n* and *n* + 2 carry
    one signal, so their two starts differ only where an edge falls between
    them; with no such edge either may be returned, and both decode within the
    signal's levels.
    """
    words = analog_words[:FIRST_LANE_WORDS]
    if not words or not words[0] & ANALOG_HEADER_ANCHOR_MASK:
        return 0
    per = block_samples // channels
    outside = []
    for first in range(channels):
        lanes = np.array(decode_analog_words(
            words, channels, block_samples, code_mask, first), dtype=np.int32)
        if not lanes.size:
            return 0
        anchors = lanes[:, ::per]
        low = anchors.min(axis=1, keepdims=True) - FIRST_LANE_SLACK
        high = anchors.max(axis=1, keepdims=True) + FIRST_LANE_SLACK
        outside.append(int(((lanes < low) | (lanes > high)).sum()))
    best = outside.index(min(outside))
    if outside[0] >= FIRST_LANE_MIN_OUTSIDE and 4 * outside[best] <= outside[0]:
        return best
    return 0


def decode_digital_words(digital_words, slices=4, slice_bits=4):
    """Reconstruct the digital timeline from the bit15=1 sub-stream.

    Returns (words, runs):
      words -- list of reconstructed (slices*slice_bits)-bit values, one per
               fast-clock cycle, up to the shortest fully-described slice.
      runs  -- per-slice list of (value, length) completed runs, for callers
               that want the raw RLE rather than the expanded timeline.
    """
    runs = [[] for _ in range(slices)]
    slice_mask = (1 << slice_bits) - 1
    for w in digital_words:
        sl = (w >> 13) & 0x3
        val = (w >> 9) & slice_mask
        dwell = w & 0x1FF
        runs[sl].append((val, dwell + 1))

    # Expand each slice to a per-cycle value list.
    timelines = []
    for sl in range(slices):
        tl = []
        for val, length in runs[sl]:
            tl.extend([val] * length)
        timelines.append(tl)

    if any(len(tl) == 0 for tl in timelines):
        return [], runs  # at least one slice never described -> cannot combine

    n = min(len(tl) for tl in timelines)
    words = []
    for c in range(n):
        word = 0
        for sl in range(slices):
            word |= timelines[sl][c] << (sl * slice_bits)
        words.append(word)
    return words, runs


def decode_packed_stream(data, channels=4, block_samples=16,
                         find_start=False):
    """Split a packed capture into its analog and digital sub-streams and decode.

    Returns a dict:
      'analog'        : list[channels] of ADC sample-code lists
      'digital'       : per-cycle reconstructed digital words
      'digital_runs'  : per-slice (value, length) run lists

    *find_start* is for a capture that waited for a trigger: the packer may
    not have started on channel 0. The lanes are then put back in step, so
    that sample k of every lane comes from the same sweep.
    """
    words = _words(data)
    analog_words = [w for w in words if not (w & WORD_ROUTE_MASK)]
    digital_words = [w for w in words if (w & WORD_ROUTE_MASK)]

    first = (find_first_lane(analog_words, channels, block_samples)
             if find_start else 0)
    analog = decode_analog_words(analog_words, channels=channels,
                                 block_samples=block_samples, first_lane=first)
    if first:
        # Lanes from *first* up were converted before lane 0's first sample.
        analog = [lane[1:] if c >= first else lane
                  for c, lane in enumerate(analog)]
        shortest = min(len(lane) for lane in analog)
        analog = [lane[:shortest] for lane in analog]
    digital, digital_runs = decode_digital_words(digital_words)
    return {
        'analog': analog,
        'digital': digital,
        'digital_runs': digital_runs,
    }


# REG_FLAGS bit 23 (image generation 6): a packed capture carries analog blocks
# only. Without it every digital slice emits a packet at least every 512 fast
# clocks, about 1.6 M words/s, which no host link can stream; analog alone is
# about 61 k words/s for four lanes.
REG_FLAGS_PACKED_ANALOG_ONLY_BIT = 23
REG_FLAGS_PACKED_ANALOG_ONLY_MASK = 1 << REG_FLAGS_PACKED_ANALOG_ONLY_BIT
PACKED_ANALOG_ONLY_MIN_GENERATION = 6


def _is_v2_header(word):
    """A v2 analog block header: bit15 0, anchor flag set, reserved bits 0
    and a width the packer can emit (0..12; 12 from image generation 8)."""
    return ((word & 0x87FF) == ANALOG_HEADER_ANCHOR_MASK
            and ((word >> 11) & 0xF) <= MAX_DELTA_WIDTH)


# REG_FLAGS bit 7 (image generation 8): the packed sweep converts two lanes,
# A, B, A, B, instead of the four inputs. REG_FLAGS bits 9:8 name lane A and
# bits 11:10 lane B; lane i is ADC mux channel i + 1 (AIN3, AIN1, AIN4,
# AIN6). Each of the two is converted every other ADC slot, evenly, so it
# runs at half the ADC rate. The packer still emits four lanes: slots 0 and
# 2 carry A, slots 1 and 3 carry B (see merge_pair_lanes).
REG_FLAGS_PACKED_PAIR_BIT = 7
REG_FLAGS_PACKED_PAIR_MASK = 1 << REG_FLAGS_PACKED_PAIR_BIT
REG_FLAGS_PACKED_PAIR_LANES_MASK = 0xF << 8
PACKED_PAIR_MIN_GENERATION = 8


def packed_pair_flags(lane_a, lane_b):
    """REG_FLAGS bits for a two-lane packed sweep of lanes *lane_a*, *lane_b*
    (0..3, distinct)."""
    if not (0 <= lane_a <= 3 and 0 <= lane_b <= 3) or lane_a == lane_b:
        raise ValueError("a packed pair needs two different lanes 0..3")
    return REG_FLAGS_PACKED_PAIR_MASK | (lane_a << 8) | (lane_b << 10)


def merge_pair_lanes(lanes):
    """Two time-ordered sample lists from a two-lane sweep's four lanes.

    Sweep slot 0 converts before slot 2 in every sweep, so lane A is
    lanes[0][0], lanes[2][0], lanes[0][1], ... and lane B likewise from
    lanes 1 and 3.
    """
    merged = []
    for first, second in ((lanes[0], lanes[2]), (lanes[1], lanes[3])):
        n = min(len(first), len(second))
        out = [0] * (2 * n)
        out[0::2] = first[:n]
        out[1::2] = second[:n]
        if len(first) > n:
            out.append(first[n])
        merged.append(out)
    return merged


class PackedAnalogStream:
    """Incremental decoder for a streamed packed analog capture.

    ``feed(data, gap)`` takes the next chunk of the packed word stream and
    returns ``channels`` lists of the 12-bit codes completed so far. A block
    split across chunks is carried to the next call. The decoder starts, and
    restarts after a gap (``gap=True``: samples were skipped), unsynchronised:
    it drops words until a v2 block header followed by ``channels`` valid
    anchor words, so every lane restarts from a verbatim anchor and the lanes
    stay in step. Digital packets (bit15=1) are ignored.
    """

    def __init__(self, channels=4, block_samples=16, code_mask=0xFFF):
        self.channels = channels
        self.block_samples = block_samples
        self.code_mask = code_mask
        self._pending = []
        self._prev = [0] * channels
        self._synced = False
        self.skipped_words = 0

    def _sync(self, words, i):
        n = len(words)
        ch = self.channels
        while i < n:
            if _is_v2_header(words[i]):
                if i + ch >= n:
                    return i, False          # need more words to confirm
                if all(not (w & 0xF000) for w in words[i + 1:i + 1 + ch]):
                    return i, True
            i += 1
            self.skipped_words += 1
        return i, False

    def feed(self, data, gap=False):
        if gap:
            self._pending = []
            self._synced = False
        words = self._pending + [w for w in _words(data)
                                 if not (w & WORD_ROUTE_MASK)]
        ch = self.channels
        out = [[] for _ in range(ch)]
        prev = self._prev
        code_mask = self.code_mask
        n = len(words)
        i = 0
        while i < n:
            if not self._synced:
                i, self._synced = self._sync(words, i)
                if not self._synced:
                    break
            hdr = words[i]
            w = (hdr >> 11) & 0xF
            anchored = bool(hdr & ANALOG_HEADER_ANCHOR_MASK)
            delta_samples = self.block_samples - (ch if anchored else 0)
            n_payload = -(-(delta_samples * w) // 15) if w else 0
            size = 1 + (ch if anchored else 0) + n_payload
            if i + size > n:
                break                        # block continues in the next chunk
            j = i + 1
            sample_idx = 0
            if anchored:
                for c in range(ch):
                    prev[c] = words[j + c] & code_mask
                    out[c].append(prev[c])
                j += ch
                sample_idx = ch
            if w == 0:
                for _ in range(delta_samples):
                    c = sample_idx % ch
                    out[c].append(prev[c])
                    sample_idx += 1
            else:
                acc = 0
                nbits = 0
                mask = (1 << w) - 1
                sign = 1 << (w - 1)
                got = 0
                for pw in words[j:j + n_payload]:
                    acc |= (pw & 0x7FFF) << nbits
                    nbits += 15
                    while nbits >= w and got < delta_samples:
                        dv = acc & mask
                        if dv & sign:
                            dv -= 1 << w
                        acc >>= w
                        nbits -= w
                        c = sample_idx % ch
                        prev[c] = (prev[c] + dv) & code_mask
                        out[c].append(prev[c])
                        sample_idx += 1
                        got += 1
            i += size
        self._pending = words[i:]
        return out

