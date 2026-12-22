"""Digital channel measurements."""
from __future__ import annotations

from typing import List

import numpy as np

from ..capture.sample_format import find_edges
from .base import MeasurementContext, MeasurementType, register


def _bits(ctx: MeasurementContext, channels: List[str]) -> np.ndarray:
    if not channels:
        raise ValueError("measurement needs a channel")
    return ctx.digital(channels[0])


def _periods(ctx, channels) -> np.ndarray:
    rises = find_edges(_bits(ctx, channels), "rising")
    return np.diff(rises) / ctx.sample_rate if len(rises) >= 2 else np.zeros(0)


def m_frequency(ctx, channels):
    p = _periods(ctx, channels)
    if len(p) == 0:
        return {"value": None, "note": "fewer than 2 rising edges"}
    mean_p = float(np.mean(p))
    return {"value": 1.0 / mean_p if mean_p > 0 else None,
            "min": 1.0 / float(np.max(p)), "max": 1.0 / float(np.min(p)),
            "cycles": int(len(p))}


def m_period(ctx, channels):
    p = _periods(ctx, channels)
    if len(p) == 0:
        return {"value": None, "note": "fewer than 2 rising edges"}
    return {"value": float(np.mean(p)), "min": float(np.min(p)),
            "max": float(np.max(p)), "std": float(np.std(p))}


def _stats(values: np.ndarray) -> dict:
    if len(values) == 0:
        return {"value": None, "min": None, "max": None, "mean": None, "median": None, "count": 0}
    return {"value": float(np.mean(values)), "min": float(np.min(values)),
            "max": float(np.max(values)), "mean": float(np.mean(values)),
            "median": float(np.median(values)), "count": int(len(values))}


def m_period_stats(ctx, channels):
    return _stats(_periods(ctx, channels))


def _pulse_widths(ctx, channels, level: int) -> np.ndarray:
    bits = _bits(ctx, channels)
    start_kind = "rising" if level == 1 else "falling"
    end_kind = "falling" if level == 1 else "rising"
    starts = find_edges(bits, start_kind)
    ends = find_edges(bits, end_kind)
    nxt = np.searchsorted(ends, starts, side="right")   # first end after each start
    closed = nxt < len(ends)
    return (ends[nxt[closed]] - starts[closed]) / ctx.sample_rate


def m_duty(ctx, channels):
    bits = _bits(ctx, channels)
    rises = find_edges(bits, "rising")
    if len(rises) < 2:
        return {"value": None, "note": "fewer than 2 cycles"}
    a, b = int(rises[0]), int(rises[-1])
    span = bits[a:b]
    return {"value": float(np.mean(span)) * 100.0, "cycles": int(len(rises) - 1)}


def m_high_time(ctx, channels):
    w = _pulse_widths(ctx, channels, 1)
    if len(w) == 0:
        return {"value": None}
    return {"value": float(np.mean(w)), "min": float(np.min(w)),
            "max": float(np.max(w)), "count": int(len(w))}


def m_low_time(ctx, channels):
    w = _pulse_widths(ctx, channels, 0)
    if len(w) == 0:
        return {"value": None}
    return {"value": float(np.mean(w)), "min": float(np.min(w)),
            "max": float(np.max(w)), "count": int(len(w))}


def m_pulse_stats(ctx, channels):
    hi = _pulse_widths(ctx, channels, 1)
    lo = _pulse_widths(ctx, channels, 0)
    return {"high": _stats(hi), "low": _stats(lo),
            "count": int(len(hi) + len(lo))}


def m_pulse_histogram(ctx, channels):
    hi = _pulse_widths(ctx, channels, 1)
    lo = _pulse_widths(ctx, channels, 0)
    values = np.concatenate([hi, lo]) if len(hi) or len(lo) else np.zeros(0)
    bins = max(2, min(64, int(ctx.settings.get("bins", 16))))
    if len(values) == 0:
        return {"value": None, "bins": [], "counts": []}
    counts, edges = np.histogram(values, bins=bins)
    return {"value": float(np.mean(values)), "bins": [float(x) for x in edges],
            "counts": [int(x) for x in counts]}


def m_edges(kind):
    def fn(ctx, channels):
        return int(len(find_edges(_bits(ctx, channels), kind)))
    return fn


def m_pulse_count(ctx, channels):
    return int(len(_pulse_widths(ctx, channels, 1)))


def m_min_pulse(ctx, channels):
    hi = _pulse_widths(ctx, channels, 1)
    lo = _pulse_widths(ctx, channels, 0)
    allw = np.concatenate([hi, lo]) if len(hi) or len(lo) else np.zeros(0)
    if len(allw) == 0:
        return {"value": None}
    return {"value": float(np.min(allw)),
            "min_high": float(np.min(hi)) if len(hi) else None,
            "min_low": float(np.min(lo)) if len(lo) else None}


def m_max_pulse(ctx, channels):
    hi = _pulse_widths(ctx, channels, 1)
    lo = _pulse_widths(ctx, channels, 0)
    allw = np.concatenate([hi, lo]) if len(hi) or len(lo) else np.zeros(0)
    return {"value": float(np.max(allw)) if len(allw) else None}


def m_glitch_count(ctx, channels):
    """Pulses narrower than the configured threshold (default 3 samples)."""
    thresh_s = float(ctx.settings.get("glitch_threshold_s",
                                      3.0 / ctx.sample_rate))
    hi = _pulse_widths(ctx, channels, 1)
    lo = _pulse_widths(ctx, channels, 0)
    allw = np.concatenate([hi, lo]) if len(hi) or len(lo) else np.zeros(0)
    glitches = allw[allw < thresh_s]
    return {"value": int(len(glitches)), "threshold_s": thresh_s,
            "density": float(len(glitches) / max(ctx.duration_s, 1e-12)),
            "duration_mean": float(np.mean(glitches)) if len(glitches) else None,
            "duration_max": float(np.max(glitches)) if len(glitches) else None}


def m_transitions_per_s(ctx, channels):
    edges = len(find_edges(_bits(ctx, channels), "any"))
    d = ctx.duration_s
    return {"value": edges / d if d > 0 else None, "edges": int(edges)}


def m_jitter(ctx, channels):
    periods = _periods(ctx, channels)
    if len(periods) < 2:
        return {"value": None, "note": "fewer than 3 rising edges"}
    mean = float(np.mean(periods))
    deviations = periods - mean
    return {"value": float(np.std(periods)), "mean": mean,
            "rms": float(np.sqrt(np.mean(deviations ** 2))),
            "peak_to_peak": float(np.ptp(periods)),
            "cycles": int(len(periods))}


def m_period_histogram(ctx, channels):
    periods = _periods(ctx, channels)
    bins = max(2, min(64, int(ctx.settings.get("bins", 16))))
    if len(periods) == 0:
        return {"value": None, "bins": [], "counts": []}
    counts, edges = np.histogram(periods, bins=bins)
    return {"value": float(np.mean(periods)),
            "bins": [float(x) for x in edges],
            "counts": [int(x) for x in counts]}


def m_bus_value_at(ctx, channels):
    """Value of the listed digital channels (LSB first) at region start."""
    val = 0
    for i, ref in enumerate(channels):
        bits = ctx.digital(ref)
        if len(bits):
            val |= int(bits[0]) << i
    return {"value": val, "hex": f"0x{val:X}"}


def m_setup_hold(ctx, channels):
    if len(channels) < 2:
        raise ValueError("setup/hold measurement needs data and clock channels")
    data = ctx.digital(channels[0])
    clock = ctx.digital(channels[1])
    data_edges = find_edges(data, "any")
    clock_edges = find_edges(clock, "rising")
    if len(data_edges) == 0 or len(clock_edges) == 0:
        return {"value": None, "note": "no data/clock edges"}
    before = np.searchsorted(data_edges, clock_edges, side="left") - 1
    after = np.searchsorted(data_edges, clock_edges, side="right")
    has_before, has_after = before >= 0, after < len(data_edges)
    setup = clock_edges[has_before] - data_edges[before[has_before]]
    hold = data_edges[after[has_after]] - clock_edges[has_after]
    min_setup = float(setup.min() / ctx.sample_rate) if len(setup) else None
    min_hold = float(hold.min() / ctx.sample_rate) if len(hold) else None
    return {"value": min((v for v in (min_setup, min_hold) if v is not None),
                         default=None),
            "min_setup": min_setup,
            "min_hold": min_hold,
            "clock_edges": int(len(clock_edges))}


def m_channel_skew(ctx, channels):
    if len(channels) < 2:
        raise ValueError("skew measurement needs two channels")
    a = find_edges(ctx.digital(channels[0]), "rising")
    b = find_edges(ctx.digital(channels[1]), "rising")
    if len(a) == 0 or len(b) == 0:
        return {"value": None, "note": "fewer than 1 rising edge on both channels"}
    tolerance = max(1, int(ctx.sample_rate * 1e-3))
    after = np.searchsorted(b, a)
    distance = np.minimum(np.abs(a - b[np.maximum(after - 1, 0)]),
                          np.abs(b[np.minimum(after, len(b) - 1)] - a))
    nearest = distance[distance <= tolerance]
    if len(nearest) == 0:
        return {"value": None, "note": "no corresponding edges"}
    return {"value": float(np.mean(nearest)) / ctx.sample_rate,
            "min": float(np.min(nearest)) / ctx.sample_rate,
            "max": float(np.max(nearest)) / ctx.sample_rate,
            "pairs": int(len(nearest))}


for mt in [
    MeasurementType("dig_frequency", "Frequency", "digital", "Hz", fn=m_frequency),
    MeasurementType("dig_period", "Period", "digital", "s", fn=m_period),
    MeasurementType("dig_period_stats", "Period statistics", "digital", "s", fn=m_period_stats),
    MeasurementType("dig_duty", "Duty cycle", "digital", "%", fn=m_duty),
    MeasurementType("dig_high_time", "High pulse width", "digital", "s", fn=m_high_time),
    MeasurementType("dig_low_time", "Low pulse width", "digital", "s", fn=m_low_time),
    MeasurementType("dig_pulse_stats", "Pulse-width statistics", "digital", "s", fn=m_pulse_stats),
    MeasurementType("dig_pulse_histogram", "Pulse-width histogram", "digital", "s", fn=m_pulse_histogram),
    MeasurementType("dig_edge_count", "Edge count (any)", "digital", "", fn=m_edges("any")),
    MeasurementType("dig_rising_edges", "Rising edge count", "digital", "", fn=m_edges("rising")),
    MeasurementType("dig_falling_edges", "Falling edge count", "digital", "", fn=m_edges("falling")),
    MeasurementType("dig_pulse_count", "Pulse count", "digital", "", fn=m_pulse_count),
    MeasurementType("dig_min_pulse", "Min pulse width", "digital", "s", fn=m_min_pulse),
    MeasurementType("dig_max_pulse", "Max pulse width", "digital", "s", fn=m_max_pulse),
    MeasurementType("dig_glitch_count", "Glitch count", "digital", "", fn=m_glitch_count),
    MeasurementType("dig_transition_rate", "Transitions per second", "digital", "1/s",
                    fn=m_transitions_per_s),
    MeasurementType("dig_jitter", "Period jitter", "digital", "s",
                    fn=m_jitter),
    MeasurementType("dig_period_histogram", "Period histogram", "digital", "s",
                    fn=m_period_histogram),
    MeasurementType("dig_bus_value", "Bus value at cursor", "digital", "",
                    fn=m_bus_value_at),
    MeasurementType("dig_setup_hold", "Setup/hold timing", "digital", "s",
                    fn=m_setup_hold),
    MeasurementType("dig_channel_skew", "Channel skew", "digital", "s",
                    fn=m_channel_skew),
]:
    register(mt)
