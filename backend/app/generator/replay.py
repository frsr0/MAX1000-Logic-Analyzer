"""Turn captured digital channels into a Bit_Engine pattern (waveform replay).

Pure: no device and no session. The caller hands in the sample arrays, the
range and the generator's clock and divider limit; the result is the symbols,
the divider and a report of how far the replay is from the capture.

The engine (hdl/rtl/Bit_Engine.vhd) starts symbol k at
``k * (div + 1) + k // 4`` clocks after symbol 0: ``div + 1`` clocks a symbol
and one more clock to fetch the next byte, so ``div + 1.25`` on average. Every
edge is placed against that by its own absolute time.

A one-shot burst releases the pins about a clock after its last symbol starts,
so a one-shot keeps one symbol after the range that only holds the last level.
A loop has no such symbol: its period is the whole pattern.

Edge errors are measured after one common shift of the whole pattern (the
range's first sample is an arbitrary instant; the shift only lengthens or
shortens the level before the first edge and is reported).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence

import numpy as np

from .bitbang import MAX_SYMBOLS

# A receiver samples mid-bit (UART) or half a bit after the data changes (SPI),
# so it stands a shift of a few tens of percent of the shortest pulse. A tenth
# leaves most of that margin to the receiver and still flags a visibly bent wave.
WARN_ERROR_FRACTION = 0.10
# Below this many samples in the shortest pulse the capture itself places edges
# no better than a quarter of the pulse.
MIN_SOURCE_SAMPLES = 4
# Rates whose errors are within one source sample, but never more than this
# fraction of the shortest pulse, are equally good: the capture cannot tell them
# apart, so the one with fewer symbols wins.
EQUAL_ERROR_FRACTION = 0.05
# Symbols by which a pattern may fall short of the range: half a symbol for a
# loop period, next to nothing (rounding noise) for a one-shot.
_LOOP_SLACK = 0.5
_SHOT_SLACK = 0.01
# Every divider is tried when there are no more than this many of them.
_EXHAUSTIVE = 4096
_CHUNK = 1 << 20


class ReplayError(ValueError):
    """This range cannot be replayed; the message says why."""


@dataclass(frozen=True)
class Lane:
    """One captured channel: bit *bit* of every element of *samples*."""
    name: str
    samples: np.ndarray
    bit: int = 0


@dataclass
class Replay:
    symbols: List[int]
    divider: int
    report: dict
    lanes: List[dict]


def symbol_start(k, div: int):
    """Clocks from the start of symbol 0 to the start of symbol *k*."""
    return k * (div + 1) + k // 4


def _seconds_text(seconds: float) -> str:
    for scale, unit in ((1.0, "s"), (1e-3, "ms"), (1e-6, "us")):
        if seconds >= scale:
            return f"{seconds / scale:.4g} {unit}"
    return f"{seconds / 1e-9:.4g} ns"


def _edges(lane: Lane, start: int, end: int, sample_rate: float):
    """(level at *start*, sample offsets of the level changes) of the range.

    Reads the range a chunk at a time and stops as soon as there are more edges
    than a pattern can hold.
    """
    level = last = int(lane.samples[start] >> lane.bit) & 1
    found: List[np.ndarray] = []
    count = 0
    for base in range(start, end, _CHUNK):
        bits = ((lane.samples[base:min(end, base + _CHUNK)] >> lane.bit) & 1).astype(np.int8)
        where = np.flatnonzero(np.diff(bits, prepend=np.int8(last)))
        last = int(bits[-1])
        if len(where):
            found.append(where + (base - start))
            count += len(where)
        if count >= MAX_SYMBOLS:
            first = np.concatenate(found)[MAX_SYMBOLS - 1]
            raise ReplayError(
                f"Too many edges: {lane.name} has more than {MAX_SYMBOLS - 1} in the "
                f"range and a pattern holds {MAX_SYMBOLS} symbols. A range shorter "
                f"than {_seconds_text(float(first) / sample_rate)} from the same "
                "start has few enough. Nothing was sent.")
    edges = np.concatenate(found) if found else np.zeros(0, dtype=np.int64)
    return level, edges.astype(np.int64)


@dataclass
class _Fit:
    divider: int
    count: int                  # symbols in the pattern
    shift: float                # clocks added to every source time
    places: List[np.ndarray]    # symbol index of each edge, per lane
    errors: np.ndarray          # clocks, all lanes


def _nearest(times: np.ndarray, div: int) -> np.ndarray:
    """The symbol whose start is closest to each time."""
    guess = np.floor(times / (div + 1.25)).astype(np.int64)
    options = np.stack((guess - 1, guess, guess + 1, guess + 2))
    best = np.argmin(np.abs(symbol_start(options, div) - times), axis=0)
    return options[best, np.arange(len(times))]


def _fit(div: int, times: List[np.ndarray], duration: float, loop: bool) -> Optional[_Fit]:
    """The pattern at *div*, or None if it does not fit or loses a pulse."""
    period = div + 1.25
    # A loop takes the whole number of symbols nearest the range (its period);
    # a one-shot covers all of it.
    content = max(1, math.ceil(duration / period - (_LOOP_SLACK if loop else _SHOT_SLACK)))
    count = 4 * math.ceil((content + (0 if loop else 1)) / 4)
    if count > MAX_SYMBOLS:
        return None
    last = count - 1 if loop else count - 2
    everything = np.concatenate(times)
    # Put the earliest edge on a symbol start, then centre what is left over.
    first = float(everything.min())
    shift = float(symbol_start(max(1, round(first / period)), div)) - first
    k = np.clip(_nearest(everything + shift, div), 1, max(1, last))
    offsets = symbol_start(k, div) - everything
    shift = float(offsets.max() + offsets.min()) / 2
    k = np.clip(_nearest(everything + shift, div), 1, max(1, last))
    places, at = [], 0
    for lane in times:
        part = k[at:at + len(lane)]
        at += len(lane)
        if last < 1 or np.any(np.diff(part) <= 0):
            return None
        places.append(part)
    offsets = symbol_start(k, div) - everything
    shift = float(offsets.max() + offsets.min()) / 2
    return _Fit(div, count, shift, places, offsets - shift)


def _candidates(times: List[np.ndarray], duration: float, shortest: float,
                low: int, high: int) -> Sequence[int]:
    """Dividers worth trying between *low* and *high*."""
    if high - low <= _EXHAUSTIVE:
        return range(low, high + 1)
    everything = np.unique(np.concatenate(times))
    span = float(everything[-1] - everything[0])
    gaps = np.concatenate([np.diff(lane) for lane in times])
    # The bit time of a protocol: the mean of the gaps near the shortest one.
    unit = float(gaps[gaps < 1.5 * shortest].mean()) if len(gaps) else shortest
    periods = [np.array([unit, shortest]) / m for m in range(1, 65)]
    counts = np.arange(1, MAX_SYMBOLS + 1, dtype=np.float64)
    periods.append(duration / counts)
    if span > 0:
        offsets = everything - everything[0]
        fitted = []
        for period in span / counts:
            k = np.rint(offsets / period)
            fitted.append(float(k @ offsets) / float(k @ k))
        periods.append(np.array(fitted))
        periods.append(span / counts)
    near = np.floor(np.concatenate(periods) - 1.25)
    dividers = np.concatenate((near, near + 1, np.rint(np.geomspace(low, high, 512)),
                               [low, high])).astype(np.int64)
    return np.unique(dividers[(dividers >= low) & (dividers <= high)]).tolist()


def _symbols(levels: List[int], fit: _Fit) -> List[int]:
    lanes = []
    for level, places in zip(levels, fit.places):
        toggles = np.zeros(fit.count, dtype=np.int64)
        toggles[places] = 1
        lanes.append(level ^ (np.cumsum(toggles) & 1))
    if len(lanes) == 1:
        lanes.append(np.ones(fit.count, dtype=np.int64))     # second bit idles high
    return (lanes[0] | (lanes[1] << 1)).tolist()


def plan_replay(lanes: Sequence[Lane], sample_rate: float, start: int, end: int,
                sys_clk_hz: float, divider_max: int, loop: bool = False) -> Replay:
    """Plan the replay of samples ``start`` up to (not including) ``end``."""
    if not 1 <= len(lanes) <= 2:
        raise ReplayError("A replay takes one or two channels")
    if not sample_rate > 0 or not sys_clk_hz > 0:
        raise ReplayError("The capture or the generator has no usable clock")
    if end <= start:
        raise ReplayError(f"Empty or reversed range: start {start}, end {end}. "
                          "Nothing was sent.")
    total = min(len(lane.samples) for lane in lanes)
    if start < 0 or end > total:
        raise ReplayError(f"The range {start}..{end} is outside the capture "
                          f"(0..{total}). Nothing was sent.")

    levels, edges = [], []
    for lane in lanes:
        level, where = _edges(lane, start, end, sample_rate)
        levels.append(level)
        edges.append(where)
    if not any(len(where) for where in edges):
        names = " and ".join(lane.name for lane in lanes)
        raise ReplayError(f"No edges: {names} stay{'s' if len(lanes) == 1 else ''} at "
                          "one level over the range, so there is nothing to replay. "
                          "Nothing was sent.")

    clocks = sys_clk_hz / sample_rate                       # clocks per sample
    duration = (end - start) * clocks
    times = [where * clocks for where in edges]
    gaps = [np.diff(where) for where in edges if len(where) > 1]
    if gaps:
        shortest_samples = int(min(int(g.min()) for g in gaps))
    else:   # no whole pulse: the shortest piece the range cuts off
        shortest_samples = int(min(min(int(w[0]), end - start - int(w[0]))
                                   for w in edges if len(w)))
    shortest = shortest_samples * clocks

    limit = MAX_SYMBOLS if loop else MAX_SYMBOLS - 1        # symbols of range
    reach = limit + (_LOOP_SLACK if loop else _SHOT_SLACK)
    low = max(1, math.ceil(duration / reach - 1.25))
    if low > divider_max:
        longest = reach * (divider_max + 1.25) / sys_clk_hz
        raise ReplayError(
            f"The range lasts {_seconds_text(duration / sys_clk_hz)} and the slowest "
            f"symbol rate ({sys_clk_hz / (divider_max + 1.25):.4g} Hz) fits at most "
            f"{_seconds_text(longest)} in {MAX_SYMBOLS} symbols. Nothing was sent.")

    # Above twice the shortest pulse two edges always fall on one symbol.
    high = min(divider_max, int(2 * shortest))
    best, best_key = None, None
    tolerance = max(2.0, min(clocks, EQUAL_ERROR_FRACTION * shortest))
    lead = float(min(t[0] for t in times if len(t)))        # before the first edge
    if high >= low:
        for div in _candidates(times, duration, shortest, low, high):
            fit = _fit(div, times, duration, loop)
            if fit is None:
                continue
            worst = float(np.abs(fit.errors).max())
            mismatch = abs(symbol_start(fit.count, div) - duration) if loop else 0.0
            # The shift is not an edge error, but it must not swamp the level
            # before the first edge; a loop repeats the range's period as well.
            stretched = max(0.0, abs(fit.shift) - max(tolerance, lead / 2))
            key = (round(max(worst, tolerance)), round(stretched),
                   mismatch > tolerance, fit.count, worst,
                   float(np.mean(fit.errors ** 2)))
            if best_key is None or key < best_key:
                best, best_key = fit, key
    if best is None:
        room = min(limit * shortest, duration / 2) / sys_clk_hz
        raise ReplayError(
            f"A pulse would disappear: the shortest is "
            f"{_seconds_text(shortest / sys_clk_hz)} and the range lasts "
            f"{_seconds_text(duration / sys_clk_hz)}, too much for {MAX_SYMBOLS} "
            f"symbols. A range of about {_seconds_text(room)} or less should fit. "
            "Nothing was sent.")

    div = best.divider
    symbols = _symbols(levels, best)
    to_ns = 1e9 / sys_clk_hz
    worst = float(np.abs(best.errors).max())
    pattern = np.array(symbols, dtype=np.int64)
    edges_out = [int(np.count_nonzero(np.diff((pattern >> i) & 1)))
                 for i in range(len(lanes))]
    played = symbol_start(best.count if loop else best.count - 1, div)
    wrap_equal = bool(symbols[0] == symbols[-1]) if loop else None
    difference = (played - duration) * to_ns if loop else None
    report = {
        "symbol_count": best.count,
        "divider": div,
        "symbol_rate_hz": sys_clk_hz / (div + 1.25),
        "sys_clk_hz": sys_clk_hz,
        "duration_asked_s": duration / sys_clk_hz,
        "duration_played_s": played / sys_clk_hz,
        "edges_in": [int(len(where)) for where in edges],
        "edges_out": edges_out,
        "worst_error_ns": worst * to_ns,
        "rms_error_ns": math.sqrt(float(np.mean(best.errors ** 2))) * to_ns,
        "worst_error_pct": 100 * worst / shortest,
        "shortest_pulse_s": shortest / sys_clk_hz,
        "start_shift_ns": best.shift * to_ns,
        "loop": loop,
        "wrap_levels_equal": wrap_equal,
        "period_difference_ns": difference,
    }

    warnings = []
    if worst > WARN_ERROR_FRACTION * shortest:
        warnings.append(
            f"Edges are up to {100 * worst / shortest:.0f}% of the shortest pulse out "
            f"(more than {100 * WARN_ERROR_FRACTION:.0f}%): the receiver may not read "
            "it. A shorter range allows a faster symbol rate.")
    if shortest_samples < MIN_SOURCE_SAMPLES:
        warnings.append(
            f"The shortest pulse is only {shortest_samples} sample"
            f"{'' if shortest_samples == 1 else 's'} long in the capture: capture "
            "faster to know where its edges are.")
    low_first = [lane.name for lane, level in zip(lanes, levels) if not level]
    if low_first:
        warnings.append(
            f"{' and '.join(low_first)} start{'s' if len(low_first) == 1 else ''} low, "
            "but the generator drives its pins high for about one symbol "
            f"({_seconds_text((div + 1) / sys_clk_hz)}) before the pattern starts.")
    if abs(best.shift) > max(lead / 2, tolerance):
        warnings.append(
            f"The level before the first edge lasts "
            f"{_seconds_text(max(0.0, lead + best.shift) / sys_clk_hz)} instead of "
            f"{_seconds_text(lead / sys_clk_hz)}.")
    if loop and not wrap_equal:
        warnings.append("The loop wrap joins different levels: there is an edge at "
                        "every repeat (right if the range is a whole number of "
                        "periods, an extra edge otherwise).")
    if loop and abs(played - duration) > WARN_ERROR_FRACTION * shortest:
        warnings.append(
            f"The loop period is {_seconds_text(abs(played - duration) / sys_clk_hz)} "
            f"{'longer' if played > duration else 'shorter'} than the range.")
    report["warnings"] = warnings

    drawn = []
    for lane, level, where, places in zip(lanes, levels, times, best.places):
        drawn.append({
            "channel": lane.name,
            "initial": level,
            "source_edges_s": (where / sys_clk_hz).tolist(),
            "replay_edges_s": ((symbol_start(places, div) - best.shift)
                               / sys_clk_hz).tolist(),
        })
    return Replay(symbols, div, report, drawn)
