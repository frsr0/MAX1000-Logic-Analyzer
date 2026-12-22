"""On-the-fly peak-detect downsampling for arbitrary windows that don't line
up with the precomputed LOD pyramid."""
from __future__ import annotations

from typing import Tuple

import numpy as np


def downsample_digital(packed: np.ndarray, bins: int) -> Tuple[np.ndarray, np.ndarray]:
    """(and_mask, or_mask) per bin for a packed uint16 digital slice."""
    n = len(packed)
    if n == 0 or bins <= 0:
        return (np.zeros(0, dtype=np.uint16), np.zeros(0, dtype=np.uint16))
    bins = min(bins, n)
    edges = np.linspace(0, n, bins + 1).astype(np.int64)
    # reduceat reduces edges[i]:edges[i+1], and the last bin to the end
    and_mask = np.bitwise_and.reduceat(packed, edges[:-1])
    or_mask = np.bitwise_or.reduceat(packed, edges[:-1])
    return and_mask, or_mask


def downsample_analog(sig: np.ndarray, bins: int) -> Tuple[np.ndarray, np.ndarray]:
    """(min, max) per bin."""
    n = len(sig)
    if n == 0 or bins <= 0:
        return (np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32))
    bins = min(bins, n)
    edges = np.linspace(0, n, bins + 1).astype(np.int64)
    vmin = np.minimum.reduceat(sig, edges[:-1]).astype(np.float32)
    vmax = np.maximum.reduceat(sig, edges[:-1]).astype(np.float32)
    return vmin, vmax


def _density(counts: np.ndarray, n: int, bins: int) -> np.ndarray:
    """Sum *counts* (one per pair of neighbouring samples of n) into bins."""
    bins = min(bins, n)
    edges = np.linspace(0, len(counts), bins + 1).astype(np.int64)
    out = np.add.reduceat(counts, edges[:-1], dtype=np.uint32)
    # reduceat yields the single element at an empty bin, which has no edges
    out[edges[1:] == edges[:-1]] = 0
    return out


def edge_density(bits: np.ndarray, bins: int) -> np.ndarray:
    """Transition count per bin for one digital channel slice."""
    n = len(bits)
    if n < 2 or bins <= 0:
        return np.zeros(max(bins, 0), dtype=np.uint32)
    return _density(bits[1:] != bits[:-1], n, bins)


def activity_density(packed: np.ndarray, bins: int) -> np.ndarray:
    """Transition count per bin over all 16 channels of a packed capture."""
    n = len(packed)
    bins = min(bins, max(1, n))
    if n < 2 or bins <= 0:
        return np.zeros(max(bins, 0), dtype=np.uint32)
    return _density(np.bitwise_count(packed[1:] ^ packed[:-1]), n, bins)
