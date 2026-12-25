"""Unusual pulse widths on one digital line.

Real signals have several normal widths: a UART line is high or low for whole
bit times, a PWM output has one high and one low width. So a width is only
reported when it is rare *and* far from every width the line repeats."""
from __future__ import annotations

from typing import Optional

import numpy as np

from ..capture.sample_format import find_edges

# A line with fewer complete pulses of a level than this has nothing to compare with.
MIN_PULSES = 5
# Longest run, in bit times, still read as data on a line that shows a bit time.
MAX_UNITS = 12
# This many long rare widths or more are idle time between bursts, not faults.
IDLE_GAPS = 3


def _need(pulses: int) -> int:
    """How many pulses must share a width (roughly) for it to be a normal one."""
    return max(3, int(np.ceil(0.02 * pulses)))


def _common_widths(widths: np.ndarray, frac: float):
    """Distinct widths, their counts, and which of them the line repeats."""
    values, inverse, counts = np.unique(widths, return_inverse=True, return_counts=True)
    tol = np.maximum(1.5, frac * values)
    total = np.concatenate(([0], np.cumsum(counts)))
    near = (total[np.searchsorted(values, values + tol, side="right")]
            - total[np.searchsorted(values, values - tol, side="left")])
    return values, inverse, counts, near >= _need(len(widths))


def find_unusual_widths(bits: np.ndarray, sigma: float = 3.0,
                        limit: int = 200) -> Optional[dict]:
    """Rare widths far from the common ones; None with under three complete pulses.

    Only pulses with an edge at both ends count: the first and last widths are
    cut off by the capture. ``sigma`` scales how far is far (3 = 20 %)."""
    edges = find_edges(bits, "any")
    if len(edges) < 4:
        return None
    widths = np.diff(edges)
    levels = bits[edges[:-1]]
    frac = max(0.02, float(sigma) / 15.0)

    groups = []
    for level in (0, 1):
        where = np.flatnonzero(levels == level)
        if len(where) >= MIN_PULSES:
            groups.append((where, *_common_widths(widths[where], frac)))

    # The shortest repeated width is the bit time, if longer ones are multiples of it.
    unit = None
    shortest = [values[common][0] for _, values, _, _, common in groups if common.any()]
    if shortest:
        low = min(shortest)
        near = (widths >= low) & (widths <= low + max(1.5, frac * low))
        base = float(widths[near].mean())
        steps = np.rint(widths / base)
        multiple = ((steps >= 2) & (steps <= MAX_UNITS)
                    & (np.abs(widths - steps * base) <= max(1.5, frac * base)))
        if int(multiple.sum()) >= _need(len(widths)):
            unit = base

    found_at, expected, typical = [], [], []
    for where, values, inverse, counts, common in groups:
        if not common.any():
            continue        # nothing repeats, so nothing is out of the ordinary
        usual = values[common]
        after = np.searchsorted(usual, values)
        below = usual[np.clip(after - 1, 0, len(usual) - 1)]
        above = usual[np.clip(after, 0, len(usual) - 1)]
        nearest = np.where(np.abs(values - below) <= np.abs(values - above), below, above)
        normal = np.abs(values - nearest) <= np.maximum(1.5, frac * nearest)
        longest = 3.0 * usual[-1]
        if unit is not None:
            steps = np.rint(values / unit)
            normal |= ((steps >= 1) & (steps <= MAX_UNITS)
                       & (np.abs(values - steps * unit) <= max(1.5, frac * unit)))
            longest = MAX_UNITS * unit
        gaps = ~normal & (values > longest)
        if int(counts[gaps].sum()) >= IDLE_GAPS:
            normal |= gaps
        rare = ~normal[inverse]
        if rare.any():
            found_at.append(where[rare])
            expected.append(nearest[inverse][rare])
            typical.append(np.full(int(rare.sum()), float(np.median(widths[where]))))

    median = float(np.median(widths))
    values, _, counts = np.unique(widths, return_inverse=True, return_counts=True)
    result = {"median_samples": median,
              "mad_samples": float(np.median(np.abs(widths - median))),
              "threshold_samples": float(max(1.5, frac * values[np.argmax(counts)])),
              "pulses": int(len(widths)), "count": 0, "suspects": []}
    if not found_at:
        return result
    index = np.concatenate(found_at)
    expect = np.concatenate(expected)
    typical_width = np.concatenate(typical)
    deviation = np.abs(widths[index] - expect)
    order = np.lexsort((index, -deviation))[:max(1, min(2000, int(limit)))]
    result["count"] = int(len(index))
    for i in order:
        at = int(index[i])
        result["suspects"].append({
            "start_sample": int(edges[at]), "end_sample": int(edges[at + 1]),
            "level": int(levels[at]), "duration_samples": int(widths[at]),
            "median_samples": float(typical_width[i]),
            "expected_samples": int(expect[i]),
            "deviation_samples": float(deviation[i]), "kind": "pulse"})
    return result
