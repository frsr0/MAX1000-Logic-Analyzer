"""Waveform data endpoints: binary windows, overview, edges, value lookup,
derived channels, spectrum."""
from __future__ import annotations

import math
from typing import List, Optional

import numpy as np
from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel

from ..capture.chunk_store import clamp_window, value_at
from ..capture.sample_format import ADC_VREF, find_edges
from ..capture.waveform_query import WaveformQuery
from ..config import MAX_RAW_POINTS
from ..diagnostics.sanity_checks import run_sanity_checks
from ..state import capture_manager, store
from ..waveform.analogue import (cross_correlation_delay, envelope, spectrum,
                                  spectrum_peaks, spectrogram)
from ..waveform.bus import bus_values, format_bus_value
from ..waveform.derived import create_derived_channel
from ..waveform.persistence import apply_holdoff, find_triggers, render
from .deps import get_session_or_404, get_waveform_or_404

router = APIRouter(tags=["waveform"])

BINARY = "application/octet-stream"


def _units(session, channel: str) -> str:
    return next((c.units for c in session.channels if c.id == channel), "") or "V"


def _channels_param(channels: Optional[str]) -> Optional[List[str]]:
    if not channels:
        return None
    return [c.strip() for c in channels.split(",") if c.strip()]


@router.get("/api/sessions/{session_id}/metadata")
def waveform_metadata(session_id: str):
    session = get_session_or_404(session_id)
    wf = store.load_waveform(session_id)
    return {
        "session": session.model_dump(),
        "has_waveform": wf is not None,
        "num_samples": wf.num_samples if wf else 0,
        "sample_rate": wf.sample_rate if wf else 0,
        "duration_s": wf.duration_s if wf else 0,
        "analog_channels": list(wf.analog.keys()) if wf else [],
        "derived_channels": list(wf.derived_digital.keys()) if wf else [],
    }


@router.get("/api/sessions/{session_id}/waveform")
def waveform_window(session_id: str,
                    start: int = 0, end: int = -1,
                    resolution: int = Query(default=0, le=MAX_RAW_POINTS * 4),
                    channels: Optional[str] = None):
    get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    if end < 0:
        end = wf.num_samples
    first, last = clamp_window(wf, start, end)
    # A window short enough to be sent raw needs no LOD.
    raw = last - first <= (resolution or MAX_RAW_POINTS)
    query = WaveformQuery(wf, None if raw else store.get_lod(session_id))
    payload = query.window(session_id, start, end,
                           max_points=resolution or 0,
                           channels=_channels_param(channels))
    return Response(content=payload, media_type=BINARY)


@router.get("/api/sessions/{session_id}/raw")
def waveform_raw(session_id: str, start: int = 0, end: int = -1,
                 channels: Optional[str] = None):
    """Raw sample window as JSON (small windows only — inspector use)."""
    get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    if end < 0:
        end = wf.num_samples
    query = WaveformQuery(wf)
    return query.raw_window(session_id, start, end,
                            channels=_channels_param(channels))


@router.get("/api/sessions/{session_id}/overview")
def waveform_overview(session_id: str, bins: int = Query(default=1024, le=8192)):
    get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    query = WaveformQuery(wf)
    return Response(content=query.overview(session_id, bins),
                    media_type=BINARY)


@router.get("/api/sessions/{session_id}/edges")
def waveform_edges(session_id: str, channel: str,
                   start: int = 0, end: int = -1,
                   kind: str = "any", limit: int = Query(default=5000, le=50000),
                   last: bool = False):
    """Edges landing in [start, end). ``last=True`` returns the final
    ``limit`` edges of the window instead of the first ones, so callers can
    find the edge nearest *before* a position without paging."""
    get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    if end < 0:
        end = wf.num_samples
    start, end = clamp_window(wf, start, end)
    # Include one sample of left context so an edge landing exactly on
    # ``start`` is reported (find_edges needs the preceding sample).
    lo = max(0, start - 1)
    try:
        bits = wf.channel_bits(channel)[lo:end]
    except KeyError as e:
        raise HTTPException(404, str(e))
    edges = find_edges(bits, kind) + lo
    edges = edges[edges >= start]
    truncated = len(edges) > limit
    edges = edges[-limit:] if (last and limit > 0) else edges[:limit]
    rate = wf.sample_rate
    return {"channel": channel, "kind": kind, "count": int(len(edges)),
            "truncated": truncated,
            "edges": [int(e) for e in edges],
            "times": [float(e / rate) for e in edges]}


@router.get("/api/sessions/{session_id}/value-at")
def waveform_value_at(session_id: str, sample: int, channels: str):
    session = get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    chans = _channels_param(channels) or []
    values = value_at(wf, sample, chans)
    buses = {}
    for c in session.channels:
        if c.type == "bus" and c.id in chans:
            v = int(bus_values(wf, c.members, sample, sample + 1)[0]) \
                if c.members and wf.num_samples else 0
            buses[c.id] = {"value": v,
                           "formatted": format_bus_value(v, c.display_base,
                                                         len(c.members))}
    return {"sample": sample, "time_s": sample / wf.sample_rate,
            "values": values, "buses": buses}


class DerivedChannelRequest(BaseModel):
    source: str
    derive: dict
    name: Optional[str] = None


@router.post("/api/sessions/{session_id}/derived-channels")
def add_derived_channel(session_id: str, req: DerivedChannelRequest):
    """Add a derived channel; raw data is never changed.

    `derive.kind` is one of majority3, debounce (hold), min_pulse (min_width),
    glitch_suppress (max_glitch), threshold (level, hysteresis), the analog
    filters moving_average, median (window), lowpass, highpass (cutoff_hz),
    baseline (window), or the analog math kinds subtract and add. Math takes
    `source` as A and `derive.source2` as B, two different analog channels,
    and stores (A - B) or (A + B) times `derive.gain` (finite, not zero,
    default 1) in `derive.units` (at most 8 characters, default "V").
    """
    session = get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    try:
        info = create_derived_channel(session, wf, req.source, req.derive,
                                      req.name)
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e))
    store.save_waveform(session_id, wf)
    store.save(session)
    store.invalidate_lod(session_id)
    return info.model_dump()


@router.get("/api/sessions/{session_id}/spectrum")
def analog_spectrum(session_id: str, channel: str,
                    start: int = 0, end: int = -1):
    get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    if channel not in wf.analog:
        raise HTTPException(404, f"No analog channel: {channel}")
    if end < 0:
        end = wf.num_samples
    start, end = clamp_window(wf, start, end)
    freqs, mag = spectrum(wf.analog[channel][start:end], wf.sample_rate)
    return {"channel": channel, "freqs": freqs.tolist(),
            "magnitude": mag.tolist(), "peaks": spectrum_peaks(freqs, mag)}


@router.get("/api/sessions/{session_id}/spectrogram")
def analog_spectrogram(session_id: str, channel: str,
                       start: int = 0, end: int = -1,
                       window: int = 256, hop: int = 128):
    get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    if channel not in wf.analog:
        raise HTTPException(404, f"No analog channel: {channel}")
    if end < 0:
        end = wf.num_samples
    start, end = clamp_window(wf, start, end)
    freqs, times, values = spectrogram(wf.analog[channel][start:end],
                                       wf.sample_rate, window, hop)
    return {"channel": channel, "freqs": freqs.tolist(),
            "times": (times + start / wf.sample_rate).tolist(),
            "magnitude": values.tolist()}


@router.get("/api/sessions/{session_id}/correlation")
def analog_correlation(session_id: str, channel_a: str, channel_b: str,
                       start: int = 0, end: int = -1):
    get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    if channel_a not in wf.analog or channel_b not in wf.analog:
        raise HTTPException(404, "Both correlation channels must be analog")
    if end < 0:
        end = wf.num_samples
    start, end = clamp_window(wf, start, end)
    return {"channel_a": channel_a, "channel_b": channel_b,
            **cross_correlation_delay(wf.analog[channel_a][start:end],
                                      wf.analog[channel_b][start:end],
                                      wf.sample_rate)}


@router.get("/api/sessions/{session_id}/envelope")
def analog_envelope(session_id: str, channel: str, bins: int = 512):
    session = get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    if channel not in wf.analog:
        raise HTTPException(404, f"No analog channel: {channel}")
    low, high = envelope(wf.analog[channel], bins)
    return {"channel": channel, "min": low.tolist(), "max": high.tolist(),
            "units": _units(session, channel)}


@router.get("/api/sessions/{session_id}/threshold-sweep")
def analog_threshold_sweep(session_id: str, channel: str, levels: int = 16):
    session = get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    if channel not in wf.analog:
        raise HTTPException(404, f"No analog channel: {channel}")
    signal = wf.analog[channel]
    low, high = float(np.min(signal)), float(np.max(signal))
    rows = []
    for level in np.linspace(low, high, max(2, min(128, int(levels)))):
        bits = (signal > level).astype(np.uint8)
        edges = find_edges(bits, "rising")
        rows.append({"level": float(level), "rising_edges": int(len(edges)),
                     "frequency_hz": (float(len(edges) - 1) / wf.duration_s
                                       if len(edges) > 1 and wf.duration_s else 0.0)})
    return {"channel": channel, "levels": rows,
            "units": _units(session, channel)}


@router.get("/api/sessions/{session_id}/event-correlation")
def analog_digital_event_correlation(session_id: str, analog_channel: str,
                                     digital_channel: str,
                                     threshold: Optional[float] = None,
                                     edge: str = "rising",
                                     tolerance_samples: int = 0,
                                     limit: int = 5000):
    """Align analog threshold crossings with digital edges and decoder events."""
    session = get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    if analog_channel not in wf.analog:
        raise HTTPException(404, f"No analog channel: {analog_channel}")
    try:
        digital = wf.channel_bits(digital_channel)
    except KeyError as e:
        raise HTTPException(404, str(e))
    if edge not in ("rising", "falling", "any"):
        raise HTTPException(400, "edge must be rising, falling, or any")
    limit = max(1, min(20_000, int(limit)))
    signal = np.asarray(wf.analog[analog_channel])
    level = float(threshold) if threshold is not None else float((np.min(signal) + np.max(signal)) / 2)
    analog_bits = (signal > level).astype(np.uint8)
    analog_edges = find_edges(analog_bits, edge)
    digital_edges = find_edges(digital, edge)
    tolerance = int(tolerance_samples) if tolerance_samples else max(1, int(wf.sample_rate * 0.01))
    events = []
    for decoder in session.decoders:
        if decoder.status == "done":
            events.extend(store.load_decoder_events(session_id, decoder.id))
    pairs = []
    for sample in analog_edges[:limit]:
        index = int(np.searchsorted(digital_edges, sample))
        candidates = []
        if index < len(digital_edges): candidates.append(int(digital_edges[index]))
        if index > 0: candidates.append(int(digital_edges[index - 1]))
        if not candidates: continue
        nearest = min(candidates, key=lambda value: abs(value - int(sample)))
        delta = nearest - int(sample)
        if abs(delta) > tolerance: continue
        related = [
            {"type": event.get("type", "unknown"), "label": event.get("label", ""),
             "severity": event.get("severity", "normal"), "start_sample": int(event.get("start_sample", 0))}
            for event in events
            if int(event.get("start_sample", 0)) <= max(int(sample), nearest) + tolerance
            and int(event.get("end_sample", event.get("start_sample", 0))) >= min(int(sample), nearest) - tolerance
        ][:16]
        pairs.append({"analog_sample": int(sample), "digital_sample": nearest,
                      "lag_samples": int(delta), "lag_s": float(delta / wf.sample_rate),
                      "events": related})
    return {"session_id": session_id, "analog_channel": analog_channel,
            "digital_channel": digital_channel, "threshold": level,
            "units": _units(session, analog_channel),
            "edge": edge, "tolerance_samples": tolerance,
            "analog_edge_count": int(len(analog_edges)),
            "digital_edge_count": int(len(digital_edges)), "pairs": pairs}


@router.get("/api/sessions/{session_id}/eye")
def digital_eye_diagram(session_id: str, channel: str, baud: float,
                        ui_width: float = 2.0, bins_x: int = 160,
                        bins_y: int = 64, subtract: Optional[str] = None,
                        threshold: Optional[float] = None,
                        hysteresis_pct: float = 10.0, edge: str = "both",
                        holdoff_ui: float = 0.5, max_traces: int = 10_000):
    """Fold a channel into a normalized-unit-interval eye diagram.

    Shared parameters (clamped): ``ui_width`` 1..4 UI (window length),
    ``bins_x`` 16..512, ``bins_y`` 8..128, ``max_traces`` 1..50000, ``edge``
    ``both|rising|falling`` (400 otherwise).  Every trace window is aligned so
    the bit centre (0.5 UI after the triggering edge) is the window's centre,
    i.e. the window starts ``ui_width/2 - 0.5`` UI before the edge, for any
    ``ui_width``.

    Digital/derived channel: the 0/1 bits are folded on a fixed grid that
    starts at the first edge of the chosen direction (``rising`` for ``both``)
    and steps one unit interval (UI) at a time (``kind: "digital"``, edge
    timing only).  ``hysteresis_pct`` and ``holdoff_ui`` do not apply.

    Analog channel (``kind: "analog"``): the voltage is folded.  ``subtract``
    names a second analog channel subtracted sample by sample (differential,
    e.g. RS-485 A-B).  ``threshold`` is the crossing level (default: midpoint
    of the 1st..99th percentile range of the signal).  One trace is triggered
    on every threshold crossing in the ``edge`` direction(s), with hysteresis
    of ``hysteresis_pct`` percent (0..45, default 10) of that range each side
    (so a line idling on the threshold does not trigger; 0 gives plain
    crossings, a sample exactly on the level counting as neither side),
    skipping crossings closer than ``holdoff_ui`` UI (0..ui_width, default 0.5)
    to the previous one used (async serial re-synchronises on every start
    bit, so a fixed grid would smear).  Each trace is ``ui_width`` UI long,
    sampled at fractional positions with linear interpolation; consecutive
    points are joined by vertical runs so edges are drawn.  The y axis spans
    the robust range plus a 5% margin (``v_min``..``v_max``; row 0 is the top).
    The effective (clamped) settings are echoed in the response.

    Metrics come from the hit grid, ignoring counts.  The eye is closed (both
    metrics None) when the three rows around the threshold are hit in the
    centre column.  Otherwise ``eye_height_v`` is the run of empty rows around
    the threshold row in the centre column, and ``eye_width_ui`` is the run of
    columns with no hits in those three rows, expanded left and right from the
    centre column.
    """
    session = get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    is_analog = channel in wf.analog
    bits = None
    if not is_analog:
        try:
            bits = wf.channel_bits(channel).astype(np.float32)
        except KeyError as e:
            raise HTTPException(404, str(e))
    if baud <= 0:
        raise HTTPException(400, "baud must be positive")
    unit_samples = wf.sample_rate / float(baud)
    if unit_samples < 2:
        raise HTTPException(400, "capture sample rate is too low for an eye diagram at this baud")
    if edge not in ("both", "rising", "falling"):
        raise HTTPException(400, "edge must be both, rising or falling")
    bins_x = max(16, min(512, int(bins_x)))
    bins_y = max(8, min(128, int(bins_y)))
    width = _clamp_float(ui_width, 1.0, 4.0, 2.0)
    max_traces = max(1, min(50_000, int(max_traces)))
    echo = {"ui_width": width, "bins_x": bins_x, "bins_y": bins_y,
            "max_traces": max_traces}
    if is_analog:
        signal = np.asarray(wf.analog[channel], dtype=np.float64)
        if subtract is not None:
            if subtract == channel:
                raise HTTPException(400, "subtract must differ from channel")
            if subtract not in wf.analog:
                known = subtract in wf.derived_digital or (
                    subtract.startswith("d") and subtract[1:].isdigit())
                if known:
                    raise HTTPException(400, f"subtract channel is not analog: {subtract}")
                raise HTTPException(404, f"No analog channel: {subtract}")
            other = np.asarray(wf.analog[subtract], dtype=np.float64)
            length = min(len(signal), len(other))
            signal = signal[:length] - other[:length]
        hysteresis = _clamp_float(hysteresis_pct, 0.0, 45.0, 10.0)
        holdoff = _clamp_float(holdoff_ui, 0.0, width, 0.5)
        result = _analog_eye(signal, unit_samples, width, bins_x, bins_y, threshold,
                             hysteresis, edge, holdoff, max_traces)
        return {"channel": channel, "baud": float(baud),
                "unit_samples": float(unit_samples), "kind": "analog",
                "units": _units(session, channel),
                "subtract": subtract, "hysteresis_pct": hysteresis, "edge": edge,
                "holdoff_ui": holdoff, **echo, **result}
    starts = find_edges(bits.astype(np.uint8), "falling" if edge == "falling" else "rising")
    origin = int(starts[0]) if len(starts) else 0
    span = unit_samples * width
    lead = (width / 2.0 - 0.5) * unit_samples  # bit centre = window centre
    grid = np.zeros((bins_y, bins_x), dtype=np.float64)
    trace_count = 0
    trace = 0
    while trace_count < max_traces:
        base = origin + trace * unit_samples - lead
        trace += 1
        if base < 0: continue
        if base + span >= len(bits): break
        sample_positions = np.linspace(base, base + span, bins_x, endpoint=False)
        values = bits[np.clip(sample_positions.astype(int), 0, len(bits) - 1)]
        for x, value in enumerate(values):
            y = min(bins_y - 1, max(0, int(round((1.0 - float(value)) * (bins_y - 1)))))
            grid[y, x] += 1
        trace_count += 1
    if trace_count:
        grid /= float(trace_count)
    return {"channel": channel, "baud": float(baud),
            "unit_samples": float(unit_samples), "traces": trace_count,
            "grid": grid.tolist(), "kind": "digital", **echo}


def _clamp_float(value: float, low: float, high: float, default: float) -> float:
    """Clamp to [low, high]; NaN/inf fall back to the default."""
    value = float(value)
    if not math.isfinite(value):
        return default
    return max(low, min(high, value))


def _analog_eye(signal: np.ndarray, unit: float, width: float, bins_x: int,
                bins_y: int, threshold: Optional[float], hysteresis_pct: float,
                edge: str, holdoff_ui: float, max_traces: int) -> dict:
    """Threshold-triggered voltage eye; see digital_eye_diagram docstring."""
    lo, hi = (float(v) for v in np.percentile(signal, [1, 99]))
    if hi - lo < 1e-9:
        hi = lo + 1e-9
    margin = (hi - lo) * 0.05
    v_min, v_max = lo - margin, hi + margin
    level = float(threshold) if threshold is not None else (lo + hi) / 2.0
    span = unit * width
    grid = np.zeros((bins_y, bins_x), dtype=np.float64)
    # Schmitt-trigger crossings: an edge counts only once the signal leaves a
    # band of +/-10% of the range around the threshold on the far side. A bus
    # that idles on the threshold (RS-485 A-B with the driver off sits at 0 V)
    # would otherwise trigger a trace on every noise wiggle and close the eye.
    # With hysteresis 0 a sample exactly on the level is on neither side.
    hyst = hysteresis_pct / 100.0 * (hi - lo)
    side = np.where(signal > level + hyst, 1, np.where(signal < level - hyst, -1, 0))
    known = np.flatnonzero(side)
    crossings = np.zeros(0)
    if len(known):
        held = side[known]
        change = np.flatnonzero(held[1:] != held[:-1]) + 1
        if edge != "both":
            change = change[(held[change] > 0) == (edge == "rising")]
        idx = known[change]  # first sample past the far band edge
        band_edge = np.where(held[change] > 0, level + hyst, level - hyst)
        # signal[idx - 1] is not past that edge, so the denominator is never zero
        crossings = (idx - 1) + (band_edge - signal[idx - 1]) / (signal[idx] - signal[idx - 1])
    starts: List[float] = []
    last = -np.inf
    lead = (width / 2.0 - 0.5) * unit  # bit centre (0.5 UI after the edge) = window centre
    for c in crossings.tolist():
        if c - last < holdoff_ui * unit:
            continue
        start = c - lead
        if start < 0 or start + span > len(signal) - 1:
            continue
        starts.append(start)
        last = c
        if len(starts) >= max_traces:
            break
    traces = len(starts)
    if traces:
        pos = np.asarray(starts)[:, None] + np.linspace(0, span, bins_x, endpoint=False)[None, :]
        i0 = np.floor(pos).astype(np.int64)
        frac = pos - i0
        vals = signal[i0] * (1.0 - frac) + signal[i0 + 1] * frac
        rows = np.rint((vals - v_min) / (v_max - v_min) * (bins_y - 1))
        rows = (bins_y - 1) - np.clip(rows, 0, bins_y - 1).astype(np.int64)
        # Join each point to the one before it with a vertical run, like a
        # scope trace: a fast edge spans one sample, so plain points would
        # leave the transitions (and the eye's sides) undrawn.
        top = np.concatenate((rows[:, :1], np.minimum(rows[:, 1:], rows[:, :-1])), axis=1)
        bottom = np.concatenate((rows[:, :1], np.maximum(rows[:, 1:], rows[:, :-1])), axis=1)
        for r in range(bins_y):
            grid[r] += ((top <= r) & (r <= bottom)).sum(axis=0)
    hits = grid > 0
    if traces:
        grid /= float(traces)
    thr_row = int(np.clip((bins_y - 1) - round((level - v_min) / (v_max - v_min) * (bins_y - 1)),
                          0, bins_y - 1))
    centre = bins_x // 2
    height = width_ui = None
    band = hits[max(0, thr_row - 1):thr_row + 2].any(axis=0)
    if traces and not band[centre]:
        column = hits[:, centre]
        up = thr_row
        while up > 0 and not column[up - 1]:
            up -= 1
        down = thr_row
        while down < bins_y - 1 and not column[down + 1]:
            down += 1
        height = (down - up + 1) * (v_max - v_min) / (bins_y - 1)
        left = right = centre
        while left > 0 and not band[left - 1]:
            left -= 1
        while right < bins_x - 1 and not band[right + 1]:
            right += 1
        width_ui = (right - left + 1) * width / bins_x
    return {"traces": traces, "grid": grid.tolist(), "v_min": v_min,
            "v_max": v_max, "threshold": level,
            "eye_height_v": None if height is None else float(height),
            "eye_width_ui": None if width_ui is None else float(width_ui)}


# Largest persistence window in samples (bounds the range tables and answers).
MAX_PERSISTENCE_WINDOW = 1 << 23
# Digital channels are two levels and the lines between them: fixed rows.
DIGITAL_ROWS, DIGITAL_RANGE = 32, (-0.2, 1.2)


def _persistence_source(session, wf, channel: str):
    """(samples, is analog) of a channel; 404 for one the capture has not."""
    if channel in wf.analog:
        return np.asarray(wf.analog[channel], dtype=np.float32), True
    try:
        if channel[:1] == "d" and channel[1:].isdigit() and int(channel[1:]) > 15:
            raise KeyError(f"unknown digital channel reference: {channel}")
        return wf.channel_bits(channel), False
    except (KeyError, ValueError) as e:
        raise HTTPException(404, str(e))


@router.get("/api/sessions/{session_id}/persistence")
def persistence(session_id: str, channel: str, trigger: Optional[str] = None,
                edge: str = "rising", before: Optional[float] = None,
                after: Optional[float] = None, bins_x: int = 400,
                bins_y: int = 128, holdoff: float = 0.0,
                level: Optional[float] = None,
                hysteresis: Optional[float] = None,
                v_min: Optional[float] = None, v_max: Optional[float] = None,
                start: int = 0, end: int = -1, since: Optional[float] = None,
                armed: bool = False, max_passes: int = 2000):
    """Persistence display: overlay every pass of ``channel``, aligned on an
    edge of ``trigger`` (default: the same channel), as a density grid.

    A pass is the window from ``before`` to ``after`` seconds around one
    ``edge`` (rising or falling) of the trigger. Give both or neither; without
    them they are 0.25 and 1.75 trigger periods (``period_s``). ``grid`` is
    ``bins_y`` rows (row 0 is ``v_max``) by ``bins_x`` columns; a cell counts
    the passes that cross it. Each column covers all the signal between its
    edges (interpolated at the edges, every sample inside), so fast edges and
    glitches show. ``kind`` is analog (``units``) or digital (0/1, always 32
    rows from -0.2 to 1.2, ``bins_y`` is ignored).

    An analog trigger is a Schmitt trigger at ``level`` (default: the
    channel's threshold) with ``hysteresis`` each side (default: 5% of its
    range); the pass is aligned on the interpolated crossing of ``level``.
    ``holdoff`` seconds blank further triggers after one is used. ``v_min``
    and ``v_max`` (both or neither) fix the scale of an analog channel; values
    outside it are drawn on the edge row and counted in ``clipped_low`` /
    ``clipped_high`` (pass columns), with ``data_min`` / ``data_max`` the true
    extremes. ``start`` / ``end`` limit the samples used (end exclusive).
    Only whole windows count. Above ``max_passes`` (1..10000) the newest are
    kept and the rest reported in ``skipped``.

    Following Live: pass ``next`` of one answer as ``since`` of the following
    one, and its ``armed`` as ``armed``, with the same settings (echo
    ``before``, ``after``, ``v_min``, ``v_max`` and ``hysteresis``). ``next``
    stays at a level crossing that is not yet ``hysteresis`` past, and
    ``armed`` carries the trigger's state to it, so an edge confirmed only by
    later samples is still counted. Positions are samples of the stream since it
    began, so each pass is counted exactly once although the windows overlap,
    and one not yet complete is counted by a later call. ``gap`` is true when
    the window moved past positions never looked at, ``restarted`` when
    ``since`` lies beyond the stream. A capture read back from disk has no
    stream position: ``tracked`` is false and ``next`` null (replace, do not
    add). Samples lost inside the stream are not recorded per position, so a
    pass across such a splice is drawn as it is; ``stream_gaps`` counts the
    interruptions the capture that made this session reported (null if
    unknown). ``too_short``: the capture is shorter than the window.
    """
    session = get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    trigger = trigger or channel
    for name, value in (("before", before), ("after", after),
                        ("holdoff", holdoff), ("level", level),
                        ("hysteresis", hysteresis), ("v_min", v_min),
                        ("v_max", v_max), ("since", since)):
        if value is not None and not math.isfinite(value):
            raise HTTPException(400, f"{name} must be a finite number")
    if edge not in ("rising", "falling"):
        raise HTTPException(400, "edge must be rising or falling")
    for name, value, low, high in (("bins_x", bins_x, 16, 1024),
                                   ("bins_y", bins_y, 8, 256),
                                   ("max_passes", max_passes, 1, 10_000)):
        if not low <= value <= high:
            raise HTTPException(400, f"{name} must be {low}..{high}")
    if holdoff < 0 or (hysteresis is not None and hysteresis < 0):
        raise HTTPException(400, "holdoff and hysteresis must not be negative")
    if (v_min is None) != (v_max is None):
        raise HTTPException(400, "give both v_min and v_max, or neither")
    if v_min is not None and not (v_max - v_min > 0 and math.isfinite(v_max - v_min)):
        raise HTTPException(400, "v_max must be above v_min")
    if (before is None) != (after is None):
        raise HTTPException(400, "give both before and after, or neither")
    rate = wf.sample_rate
    if before is not None:
        if before < 0 or after < 0 or (before + after) * rate < 1:
            raise HTTPException(400, "the window must be at least one sample, "
                                     "with before and after not negative")
        if (before + after) * rate > MAX_PERSISTENCE_WINDOW:
            raise HTTPException(400, f"the window is longer than {MAX_PERSISTENCE_WINDOW} samples")
    signal, analog = _persistence_source(session, wf, channel)
    source, trigger_analog = _persistence_source(session, wf, trigger)
    length = min(len(signal), len(source))
    signal, source = signal[:length], source[:length]
    if not length:
        raise HTTPException(400, "the capture has no samples")
    first, last = clamp_window(wf, start, length if end < 0 else end)
    last = min(last, length)

    if trigger_analog:
        if level is None:
            info = next((c for c in session.channels if c.id == trigger), None)
            level = info.threshold if info else wf.thresholds.get(trigger, ADC_VREF / 2)
        if hysteresis is None:
            part = source[first:last]
            hysteresis = float(part.max() - part.min()) * 0.05 if len(part) else 0.0
    else:
        level, hysteresis = None, 0.0
    origin = wf.origin
    base = origin or 0
    restarted = since is not None and origin is not None \
        and since > origin + length + holdoff * rate
    if restarted:
        since = None
    # The last sample at or before ``since`` that is still here.
    at = -1 if since is None or origin is None or since < base \
        else min(int(since - base), last - 1)
    found = find_triggers(source[:last], edge, level, hysteresis,
                          at if armed else -1)
    whole, frac = found.whole, found.frac
    positions = whole + frac
    period = float(np.median(np.diff(positions))) / rate if len(positions) > 1 else None
    found_triggers = int(np.count_nonzero(positions >= first))
    if before is None:
        span = period * rate if period else max(1.0, (last - first) / 20)
        span = min(span, MAX_PERSISTENCE_WINDOW / 2)
        before, after = 0.25 * span / rate, 1.75 * span / rate
    before_s, after_s = before * rate, after * rate
    lead = max(before_s, 1.0)          # a crossing needs a sample before it

    gap = since is not None and (origin is None or since < origin + lead)
    if origin is None:
        since = None
    # Absolute positions: integers first, so every window computes them alike.
    absolute = (whole + base) + frac
    limit = (base + last - 1) - after_s
    wanted = (absolute - lead >= base + first) & (absolute <= limit)
    if since is not None:
        wanted &= absolute >= since
    chosen = np.flatnonzero(wanted)
    chosen = chosen[apply_holdoff(absolute[chosen], holdoff * rate)]
    nxt = since
    if limit >= base + first + lead:
        done = float(np.nextafter(limit, np.inf))
        if found.pending:
            # Stop short of an edge that may still be confirmed.
            pending = (found.pending[0] + base) + found.pending[1]
            if pending - lead >= base + first:
                done = min(done, pending)
        if len(chosen):
            done = max(done, float(absolute[chosen[-1]] + holdoff * rate))
        nxt = done if since is None else max(since, done)
    still_armed = nxt is not None and origin is not None \
        and found.armed(min(int(np.floor(nxt)) - base, last - 1))
    skipped = max(0, len(chosen) - max_passes)
    chosen = chosen[skipped:]

    if analog:
        units = _units(session, channel)
        if v_min is None:
            part = signal[first:last]
            low, high = (float(part.min()), float(part.max())) if len(part) else (0.0, 0.0)
            margin = (high - low) * 0.05 if high - low > 1e-9 else 0.5
            v_min, v_max = low - margin, high + margin
    else:
        units, bins_y = "", DIGITAL_ROWS
        v_min, v_max = DIGITAL_RANGE
    drawn = render(signal, whole[chosen], frac[chosen], before_s, after_s,
                   bins_x, bins_y, v_min, v_max, step=not analog)
    health = capture_manager.capture_health
    return {"channel": channel, "trigger": trigger, "edge": edge,
            "kind": "analog" if analog else "digital", "units": units,
            "before_s": before, "after_s": after, "period_s": period,
            "bins_x": bins_x, "bins_y": bins_y, "v_min": v_min, "v_max": v_max,
            "level": level, "hysteresis": hysteresis, "holdoff_s": holdoff,
            "trigger_units": _units(session, trigger) if trigger_analog else "",
            "triggers": found_triggers, "passes": int(len(chosen)),
            "skipped": skipped, "grid": drawn["grid"].tolist(),
            "clipped_low": drawn["clipped_low"],
            "clipped_high": drawn["clipped_high"],
            "data_min": drawn["data_min"], "data_max": drawn["data_max"],
            "too_short": before_s + after_s > last - first - 1,
            "data_s": (last - first) / rate,
            "next": nxt if origin is not None else None,
            "armed": bool(still_armed),
            "gap": bool(gap), "restarted": bool(restarted),
            "tracked": origin is not None,
            "stream_gaps": int(health.get("gaps") or 0)
            if capture_manager.last_session_id == session_id else None}


@router.get("/api/sessions/{session_id}/timing-suspects")
def timing_suspects(session_id: str, channel: str, sigma: float = 3.0,
                    limit: int = 200):
    """Find pulse/gap widths that are outliers for a digital channel."""
    get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    try:
        bits = wf.channel_bits(channel)
    except KeyError as e:
        raise HTTPException(404, str(e))
    edges = find_edges(bits, "any")
    boundaries = np.concatenate(([0], edges, [len(bits)]))
    widths = np.diff(boundaries).astype(np.float64)
    if len(widths) < 3:
        return {"channel": channel, "median_samples": None, "mad_samples": None, "suspects": []}
    median = float(np.median(widths))
    mad = float(np.median(np.abs(widths - median)))
    threshold = max(2.0, float(sigma) * max(mad, 1.0), median * 0.5)
    suspects = []
    for index, width in enumerate(widths):
        deviation = abs(float(width) - median)
        if deviation <= threshold:
            continue
        start = int(boundaries[index]); end = int(boundaries[index + 1])
        suspects.append({"start_sample": start, "end_sample": end,
                         "level": int(bits[start]) if start < len(bits) else 0,
                         "duration_s": float(width / wf.sample_rate),
                         "duration_samples": int(width),
                         "median_samples": median,
                         "deviation_samples": deviation,
                         "kind": "pulse" if index else "leading-gap"})
    suspects.sort(key=lambda item: item["deviation_samples"], reverse=True)
    return {"channel": channel, "median_samples": median,
            "mad_samples": mad, "threshold_samples": threshold,
            "suspects": suspects[:max(1, min(2000, int(limit)))]}


@router.get("/api/sessions/{session_id}/sanity")
def waveform_sanity(session_id: str):
    session = get_session_or_404(session_id)
    wf = get_waveform_or_404(session_id)
    return {"findings": run_sanity_checks(session, wf)}
