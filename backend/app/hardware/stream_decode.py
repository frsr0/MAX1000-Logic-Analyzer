"""Vectorised decoders for the live ring stream.

The live ring delivers raw 16-bit wire words at up to 1 M words/s, so the
per-frame Python loops of ``driver.wire_format.decode_analog_frames`` are far
too slow here.  These functions produce exactly the same values with numpy and
are covered by tests that compare them against ``decode_analog_frames``.
"""
from __future__ import annotations

from typing import Tuple

import numpy as np

from driver.wire_format import align_mixed_wire

MIXED_WIRE_BYTES = 6        # three 16-bit words per mixed frame


def decode_digital_words(data: bytes) -> np.ndarray:
    """Little-endian uint16 digital words (a trailing odd byte is ignored)."""
    return np.frombuffer(data[:len(data) // 2 * 2], dtype="<u2")


def decode_analog_fast_words(data: bytes) -> np.ndarray:
    """One-channel analog frames: a 12-bit code in the low bits of each word."""
    return decode_digital_words(data) & np.uint16(0x0FFF)


def decode_mixed_frames(wire: bytes) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Decode aligned 6-byte mixed frames into (digital, adc1, adc2) uint16.

    Frame layout (see ``decode_analog_frames``): bytes 0-1 digital word, then
    the two packed 12-bit ADC results in bytes 2-4; byte 5 is padding.
    """
    frames = len(wire) // MIXED_WIRE_BYTES
    raw = np.frombuffer(wire[:frames * MIXED_WIRE_BYTES], dtype=np.uint8)
    raw = raw.reshape(frames, MIXED_WIRE_BYTES).astype(np.uint16)
    digital = raw[:, 0] | (raw[:, 1] << 8)
    adc1 = raw[:, 2] | ((raw[:, 3] & 0x0F) << 8)
    adc2 = (raw[:, 3] >> 4) | (raw[:, 4] << 4)
    return digital, adc1, adc2


class MixedStreamDecoder:
    """Decode a mixed ring stream delivered in arbitrary word windows.

    Frames are three words, so a window can end mid-frame: the remainder is
    carried into the next window.  Frame alignment is recovered with
    ``align_mixed_wire`` on the first data and again after every stream gap,
    because the ring's resync points are not multiples of three words.
    """

    def __init__(self) -> None:
        self._carry = b""
        self._aligned = False

    def feed(self, data: bytes, gap: bool = False):
        if gap or not self._aligned:
            self._carry = b""
            # Only the leading offset is wanted: align_mixed_wire also trims
            # the tail to whole frames, which would lose a word that belongs
            # to the frame continuing in the next window.
            _, offset, _ = align_mixed_wire(data)
            data = data[offset * 2:]
            self._aligned = True
        buf = self._carry + data
        frames = len(buf) // MIXED_WIRE_BYTES
        self._carry = buf[frames * MIXED_WIRE_BYTES:]
        return decode_mixed_frames(buf[:frames * MIXED_WIRE_BYTES])
