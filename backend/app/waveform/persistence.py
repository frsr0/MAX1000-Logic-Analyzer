"""Persistence display: many passes of a signal, each aligned on a trigger edge,
counted into one density grid.

Positions are absolute stream positions (``origin`` + sample), and everything
that depends on where the data starts is done on integers, so a long stream fed
as overlapping rolling windows gives exactly the grid of one call over it all.
"""
from __future__ import annotations

from typing import Dict, NamedTuple, Optional, Tuple

import numpy as np

# Passes rendered at a time: bounds the working arrays to batch x (bins_x + 1).
BATCH = 500


class Triggers(NamedTuple):
    """Edges found in a signal, each at whole sample + fraction."""
    whole: np.ndarray
    frac: np.ndarray
    # A level already crossed but not yet ``hysteresis`` past: (whole, fraction)
    # of an edge that later samples may still confirm.
    pending: Optional[Tuple[int, float]] = None
    # Samples where the Schmitt trigger saw a side, and which (+1 is fired).
    known: np.ndarray = np.zeros(0, dtype=np.int64)
    held: np.ndarray = np.zeros(0, dtype=np.int8)

    def armed(self, sample: int) -> bool:
        """Whether the trigger is waiting for an edge after ``sample``."""
        i = int(np.searchsorted(self.known, sample, "right"))
        return bool(i and self.held[i - 1] < 0)


def find_triggers(signal: np.ndarray, edge: str, level: Optional[float],
                  hysteresis: float, armed_at: int = -1) -> Triggers:
    """Trigger positions in ``signal``.

    ``level`` None: ``signal`` is 0/1 bits and the position is the first sample
    with the new value. Otherwise a Schmitt trigger: an edge counts once the
    signal gets ``hysteresis`` past ``level`` after being that far on the other
    side, and its position is the crossing of ``level`` before that, linearly
    interpolated. ``armed_at``: the signal is known to have been on that other
    side as of this sample, although what showed it may be gone from
    ``signal``.
    """
    none = Triggers(np.zeros(0, dtype=np.int64), np.zeros(0))
    if len(signal) < 2:
        return none
    rising = edge == "rising"
    if level is None:
        step = np.diff(signal.astype(np.int8))
        whole = np.flatnonzero(step > 0 if rising else step < 0) + 1
        return Triggers(whole.astype(np.int64), np.zeros(len(whole)))
    # Turned over for a falling edge, so only rising needs writing.
    values = signal.astype(np.float64) - level
    if not rising:
        values = -values
    below = values < 0 if rising else values <= 0
    side = np.zeros(len(values), dtype=np.int8)
    if hysteresis > 0:
        side[values >= hysteresis] = 1
        side[values < -hysteresis] = -1
        # Only where the samples up to there say nothing themselves.
        if armed_at >= 0 and not side[:armed_at + 1].any():
            side[0] = -1
    else:
        # A sample exactly on the level counts as high, as for edges elsewhere.
        side[:] = np.where(below, -1, 1)
    known = np.flatnonzero(side)
    held = side[known]
    fired = known[1:][(held[1:] > 0) & (held[:-1] < 0)]
    index = np.arange(len(values))
    last_below = np.maximum.accumulate(np.where(below, index, -1))
    # An edge whose crossing is no longer in the signal is lost.
    fired = fired[last_below[fired - 1] >= 0]
    whole = last_below[fired - 1].astype(np.int64)
    lo, hi = values[whole], values[whole + 1]
    frac = -lo / (hi - lo)
    pending = None
    at = int(last_below[-1])
    if len(held) and held[-1] < 0 and 0 <= at < len(values) - 1:
        lo, hi = values[at], values[at + 1]
        pending = at, float(-lo / (hi - lo))
    return Triggers(whole, frac, pending, known, held)


def apply_holdoff(positions: np.ndarray, holdoff: float) -> np.ndarray:
    """Indices of the triggers kept when each one blanks the next ``holdoff``
    samples."""
    count = len(positions)
    if holdoff <= 0 or count < 2 or np.min(np.diff(positions)) >= holdoff:
        return np.arange(count)
    kept = []
    i = 0
    while i < count:
        kept.append(i)
        i = max(i + 1, int(np.searchsorted(positions, positions[i] + holdoff)))
    return np.asarray(kept, dtype=np.int64)


def _range_tables(signal: np.ndarray, levels: range, op) -> Dict[int, np.ndarray]:
    """tables[k][i] = op over signal[i : i + 2**k]; only the levels asked for
    are kept."""
    tables = {}
    current = signal
    for k in range(levels.stop):
        if k in levels:
            tables[k] = current
        if k + 1 < levels.stop:
            current = op(current[:-(1 << k)], current[1 << k:])
    return tables


def render(signal: np.ndarray, whole: np.ndarray, frac: np.ndarray,
           before: float, after: float, bins_x: int, bins_y: int,
           v_min: float, v_max: float, step: bool) -> dict:
    """Count the passes at ``whole + frac`` into ``grid`` (row 0 is ``v_max``).

    A column covers the signal from one column edge to the next: the values at
    both edges (linearly interpolated, or held when ``step``) and every sample
    between them. A pass marks every row from that column's lowest to its
    highest value, once. Fast edges and one-sample glitches therefore show
    whether a column holds many samples or less than one.

    The caller has checked that ``[t - before, t + after]`` is in ``signal``.
    """
    grid = np.zeros((bins_y, bins_x), dtype=np.int64)
    found = {"grid": grid, "clipped_low": 0, "clipped_high": 0,
             "data_min": None, "data_max": None}
    if not len(whole):
        return found
    signal = np.asarray(signal, dtype=np.float32)
    last = len(signal) - 1
    width = (before + after) / bins_x
    offsets = np.arange(bins_x + 1) * width - before
    # Samples strictly inside a column number about ``width``, one more or less.
    shortest, longest = max(1, int(width) - 1), int(width) + 2
    levels = range(shortest.bit_length() - 1,
                   min(longest.bit_length(), len(signal).bit_length()))
    low = _range_tables(signal, levels, np.minimum)
    high = _range_tables(signal, levels, np.maximum)
    scale = (bins_y - 1) / (v_max - v_min)
    columns = np.arange(bins_x)
    diff = np.zeros((bins_y + 1) * bins_x, dtype=np.int64)
    data_min, data_max = np.inf, -np.inf
    for first in range(0, len(whole), BATCH):
        base = whole[first:first + BATCH, None]
        rel = frac[first:first + BATCH, None] + offsets
        down = np.floor(rel)
        part = rel - down
        index = np.clip(base + down.astype(np.int64), 0, last)
        value = signal[index].astype(np.float64)
        if not step:
            value = value * (1.0 - part) + signal[np.minimum(index + 1, last)] * part
        bottom = np.minimum(value[:, :-1], value[:, 1:])
        top = np.maximum(value[:, :-1], value[:, 1:])
        start, stop = index[:, :-1] + 1, index[:, 1:]      # inclusive
        length = stop - start + 1
        for k in levels:
            here = (length >> k) == 1 if k < levels.stop - 1 else (length >> k) >= 1
            if not here.any():
                continue
            a, b = start[here], stop[here] - (1 << k) + 1
            bottom[here] = np.minimum(bottom[here], np.minimum(low[k][a], low[k][b]))
            top[here] = np.maximum(top[here], np.maximum(high[k][a], high[k][b]))
        data_min, data_max = min(data_min, bottom.min()), max(data_max, top.max())
        found["clipped_low"] += int(np.count_nonzero(bottom < v_min))
        found["clipped_high"] += int(np.count_nonzero(top > v_max))
        upper = bins_y - 1 - np.clip(np.rint((top - v_min) * scale), 0, bins_y - 1).astype(np.int64)
        lower = bins_y - 1 - np.clip(np.rint((bottom - v_min) * scale), 0, bins_y - 1).astype(np.int64)
        diff += np.bincount((upper * bins_x + columns).ravel(), minlength=diff.size)
        diff -= np.bincount(((lower + 1) * bins_x + columns).ravel(), minlength=diff.size)
    grid += np.cumsum(diff.reshape(bins_y + 1, bins_x), axis=0)[:bins_y]
    found["data_min"], found["data_max"] = float(data_min), float(data_max)
    return found
