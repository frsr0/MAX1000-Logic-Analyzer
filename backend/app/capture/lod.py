"""Level-of-detail pyramid for fast zoomed-out waveform rendering.

For each level k the capture is divided into bins of LOD_BASE * LOD_FACTOR**k
samples. Per bin we keep:
  digital: and_mask (bit=1 if channel high for the whole bin),
           or_mask  (bit=1 if channel high at least once),
           edges[channel] (transition count per bin, uint32)
  analog:  min/max float32 per bin

A bin where and-bit==0 and or-bit==1 contains both levels -> rendered as a
transition-density block. Raw data is never modified.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np

from ..config import LOD_BASE, LOD_FACTOR
from .sample_format import WaveformData


@dataclass
class DigitalLodLevel:
    bin_size: int
    and_mask: np.ndarray   # uint16 per bin
    or_mask: np.ndarray    # uint16 per bin
    edges: np.ndarray      # uint32 [16, bins]


@dataclass
class AnalogLodLevel:
    bin_size: int
    vmin: np.ndarray
    vmax: np.ndarray


def _pad_to(arr: np.ndarray, length: int, value) -> np.ndarray:
    if len(arr) == length:
        return arr
    out = np.full(length, value, dtype=arr.dtype)
    out[: len(arr)] = arr
    return out


@dataclass
class _Reuse:
    """The finest level of an earlier window of the same stream: its bins
    [skip, skip + keep) are bins [0, keep) of the new window."""
    level: object
    skip: int
    keep: int


def _joined(old: Optional[np.ndarray], new: np.ndarray) -> np.ndarray:
    return new if old is None else np.concatenate((old, new), axis=-1)


def _finest_digital_level(digital: np.ndarray, num_channels: int,
                          reuse: Optional[_Reuse]) -> DigitalLodLevel:
    size = LOD_BASE

    def reduce(first: int, last: int):
        """and/or masks and edge counts of bins [first, last)."""
        a, b = first * size, min(last * size, len(digital))
        diff = np.zeros((last - first) * size, dtype=np.uint16)
        lead = 1 if a == 0 else 0           # sample 0 has no predecessor
        diff[lead:b - a] = digital[a + lead:b] ^ digital[a + lead - 1:b - 1]
        rows = _pad_to(digital[a:b], len(diff), digital[-1]).reshape(-1, size)
        diff = diff.reshape(-1, size)
        edges = np.empty((num_channels, last - first), dtype=np.uint32)
        for c in range(num_channels):
            edges[c] = ((diff >> c) & 1).sum(axis=1)
        return (np.bitwise_and.reduce(rows, axis=1),
                np.bitwise_or.reduce(rows, axis=1), edges)

    bins = (len(digital) + size - 1) // size
    if reuse is None:
        return DigitalLodLevel(size, *reduce(0, bins))
    old, part = reuse.level, slice(reuse.skip, reuse.skip + reuse.keep)
    and_mask, or_mask, edges = old.and_mask[part], old.or_mask[part], old.edges[:, part]
    if reuse.keep < bins:
        new = reduce(reuse.keep, bins)
        and_mask, or_mask, edges = (_joined(and_mask, new[0]),
                                    _joined(or_mask, new[1]), _joined(edges, new[2]))
    if reuse.skip:
        # The old count of the first bin includes the step from a sample that
        # has since left the window.
        edges = edges.copy()
        edges[:, :1] = reduce(0, 1)[2]
    return DigitalLodLevel(size, and_mask, or_mask, edges)


def build_digital_levels(digital: np.ndarray, num_channels: int = 16,
                         reuse: Optional[_Reuse] = None) -> List[DigitalLodLevel]:
    levels: List[DigitalLodLevel] = []
    n = len(digital)
    if n == 0:
        return levels
    bin_size = LOD_BASE
    while bin_size < n:
        bins = (n + bin_size - 1) // bin_size
        if levels:
            prev = levels[-1]
            factor = bin_size // prev.bin_size
            pb = (len(prev.and_mask) + factor - 1) // factor
            pa = _pad_to(prev.and_mask, pb * factor, np.uint16(0xFFFF)).reshape(pb, factor)
            po = _pad_to(prev.or_mask, pb * factor, np.uint16(0)).reshape(pb, factor)
            and_mask = np.bitwise_and.reduce(pa, axis=1)[:bins]
            or_mask = np.bitwise_or.reduce(po, axis=1)[:bins]
            pe = prev.edges
            pe_pad = np.zeros((num_channels, pb * factor), dtype=np.uint32)
            pe_pad[:, : pe.shape[1]] = pe
            edges = pe_pad.reshape(num_channels, pb, factor).sum(axis=2).astype(np.uint32)[:, :bins]
            levels.append(DigitalLodLevel(bin_size, and_mask, or_mask, edges))
        else:
            levels.append(_finest_digital_level(digital, num_channels, reuse))
        bin_size *= LOD_FACTOR
    return levels


def build_analog_levels(samples: np.ndarray,
                        reuse: Optional[_Reuse] = None) -> List[AnalogLodLevel]:
    levels: List[AnalogLodLevel] = []
    n = len(samples)
    if n == 0:
        return levels
    bin_size = LOD_BASE
    while bin_size < n:
        bins = (n + bin_size - 1) // bin_size
        if levels:
            prev = levels[-1]
            factor = bin_size // prev.bin_size
            pb = (len(prev.vmin) + factor - 1) // factor
            pmin = _pad_to(prev.vmin, pb * factor, np.float32(np.inf)).reshape(pb, factor)
            pmax = _pad_to(prev.vmax, pb * factor, np.float32(-np.inf)).reshape(pb, factor)
            vmin = pmin.min(axis=1)[:bins]
            vmax = pmax.max(axis=1)[:bins]
        else:
            first = reuse.keep if reuse else 0
            s = _pad_to(samples[first * bin_size:], (bins - first) * bin_size,
                        samples[-1]).reshape(bins - first, bin_size)
            vmin = s.min(axis=1)
            vmax = s.max(axis=1)
            if reuse:
                part = slice(reuse.skip, reuse.skip + reuse.keep)
                vmin = _joined(reuse.level.vmin[part], vmin)
                vmax = _joined(reuse.level.vmax[part], vmax)
        levels.append(AnalogLodLevel(bin_size, vmin.astype(np.float32), vmax.astype(np.float32)))
        bin_size *= LOD_FACTOR
    return levels


class LodPyramid:
    """All LOD levels for one session's waveform data.

    ``previous`` may be the pyramid of an earlier window of the same Live
    stream: the finest level (nearly all the work) is then only computed for
    the samples that arrived since. The result is identical either way.
    """

    def __init__(self, wf: WaveformData, previous: Optional["LodPyramid"] = None):
        self.num_samples = wf.num_samples
        self.origin = wf.origin

        def reuse(old_levels, length: int) -> Optional[_Reuse]:
            if (previous is None or not old_levels or length != wf.num_samples
                    or wf.origin is None or previous.origin is None):
                return None
            shift = wf.origin - previous.origin
            if shift < 0 or shift % LOD_BASE:
                return None
            skip = shift // LOD_BASE
            # only bins that were complete in the old window
            keep = previous.num_samples // LOD_BASE - skip
            keep = min(keep, wf.num_samples // LOD_BASE)
            return _Reuse(old_levels[0], skip, keep) if keep > 0 else None

        self.digital_levels = (
            build_digital_levels(
                wf.digital,
                reuse=reuse(previous and previous.digital_levels, len(wf.digital)))
            if wf.digital is not None else []
        )
        self.analog_levels: Dict[str, List[AnalogLodLevel]] = {
            name: build_analog_levels(
                arr, reuse(previous and previous.analog_levels.get(name), len(arr)))
            for name, arr in wf.analog.items()
        }
        self.derived_levels: Dict[str, List[DigitalLodLevel]] = {}
        for name, bits in wf.derived_digital.items():
            self.derived_levels[name] = build_digital_levels(
                bits.astype(np.uint16), num_channels=1
            )

    def pick_level(self, window: int, max_points: int) -> Optional[int]:
        """Index of the coarsest-enough level, or None to use raw samples."""
        if window <= max_points:
            return None
        sizes = [lvl.bin_size for lvl in self.digital_levels] or [
            lvl.bin_size for lvls in self.analog_levels.values() for lvl in lvls
        ]
        if not sizes:
            return None
        # unique sorted bin sizes; levels are parallel across channels
        n_levels = len(self.digital_levels) or len(next(iter(self.analog_levels.values()), []))
        for i in range(n_levels):
            if window / (LOD_BASE * LOD_FACTOR ** i) <= max_points:
                return i
        return n_levels - 1 if n_levels else None
