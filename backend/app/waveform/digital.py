"""Digital software filters. All filters produce NEW derived arrays —
raw capture data is never modified."""
from __future__ import annotations

import numpy as np


def majority3(bits: np.ndarray) -> np.ndarray:
    """3-sample majority vote."""
    if len(bits) < 3:
        return bits.copy()
    b = bits.astype(np.int16)
    s = b.copy()
    s[1:-1] = b[:-2] + b[1:-1] + b[2:]
    s[0] = b[0] * 3
    s[-1] = b[-1] * 3
    return (s >= 2).astype(np.uint8)


def debounce(bits: np.ndarray, hold: int) -> np.ndarray:
    """Accept a new level only after `hold` consecutive samples (the legacy
    host glitch_filter semantics)."""
    if hold <= 1 or len(bits) == 0:
        return bits.copy()
    # A run of equal samples is accepted at its hold-th sample if it gets that
    # far; between acceptances the output keeps the last accepted level.
    starts = np.concatenate(([0], np.flatnonzero(bits[1:] != bits[:-1]) + 1))
    lengths = np.diff(np.append(starts, len(bits)))
    accepted = starts[lengths >= hold]
    accepted_at = np.concatenate(([0], accepted + hold - 1, [len(bits)]))
    levels = np.concatenate((bits[:1], bits[accepted]))
    return np.repeat(levels, np.diff(accepted_at))


def min_pulse_filter(bits: np.ndarray, min_width: int) -> np.ndarray:
    """Remove pulses narrower than min_width samples (both polarities)."""
    if min_width <= 1 or len(bits) == 0:
        return bits.copy()
    starts = np.concatenate(([0], np.flatnonzero(bits[1:] != bits[:-1]) + 1))
    lengths = np.diff(np.append(starts, len(bits)))
    # A narrow run takes the level of the last run kept before it; the first
    # run has nothing before it and always stays.
    kept = lengths >= min_width
    kept[0] = True
    source = np.maximum.accumulate(np.where(kept, np.arange(len(starts)), 0))
    return np.repeat(bits[starts[source]], lengths)


def glitch_suppress(bits: np.ndarray, max_glitch: int) -> np.ndarray:
    """Alias for min-pulse filtering tuned for glitches (<= max_glitch samples)."""
    return min_pulse_filter(bits, max_glitch + 1)


FILTERS = {
    "majority3": lambda bits, p: majority3(bits),
    "debounce": lambda bits, p: debounce(bits, int(p.get("hold", 3))),
    "min_pulse": lambda bits, p: min_pulse_filter(bits, int(p.get("min_width", 3))),
    "glitch_suppress": lambda bits, p: glitch_suppress(bits, int(p.get("max_glitch", 2))),
}


def apply_filter(bits: np.ndarray, kind: str, params: dict) -> np.ndarray:
    if kind not in FILTERS:
        raise ValueError(f"unknown digital filter: {kind}")
    return FILTERS[kind](bits, params or {})
