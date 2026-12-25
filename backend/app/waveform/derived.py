"""Derived channel creation — filters, analog thresholds and analog math
produce new channels stored alongside (never instead of) raw data."""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

from ..capture.sample_format import WaveformData
from ..capture.session import ChannelInfo, Session, new_id
from . import analogue, digital

# Analog math kinds: A op B on two analog channels.
MATH_KINDS = ("subtract", "add")
_SIGNS = {"subtract": "-", "add": "+"}


def _analog_info(session: Session, ref: str) -> Optional[ChannelInfo]:
    return next((c for c in session.channels
                 if c.id == ref and c.type == "analog"), None)


def _short_name(info: ChannelInfo) -> str:
    """"AIN3 J1/5" is just "AIN3" in a math channel's name; other names stay."""
    label = info.board_label
    if label and info.name in (f"{label} {info.header}", f"{label} unmapped"):
        return label
    return info.name


def _volts_per_div(signal: np.ndarray) -> float:
    """The 1-2-5 step that fits the signal in a row (4 divisions each way)."""
    peak = float(np.max(np.abs(signal))) if len(signal) else 0.0
    if peak <= 0:
        return 1.0
    need = max(peak / 3.5, 0.01)
    power = 10.0 ** math.floor(math.log10(need))
    return next(m * power for m in (1, 2, 5, 10) if m * power >= need * (1 - 1e-9))


def _math_channel(session: Session, wf: WaveformData, source: str,
                  derive: dict, name: Optional[str]) -> ChannelInfo:
    """(A op B) * gain. Everything is checked before anything is added."""
    kind = derive["kind"]
    second = derive.get("source2")
    if second is None:
        raise ValueError("math needs a second analog channel (source2)")
    inputs = []
    for ref in (source, second):
        info = _analog_info(session, ref) if isinstance(ref, str) else None
        if info is None or ref not in wf.analog:
            raise ValueError(f"math needs analog channels, got {ref!r}")
        inputs.append(info)
    if source == second:
        raise ValueError("math needs two different channels")
    gain = derive.get("gain", 1.0)
    if isinstance(gain, bool) or not isinstance(gain, (int, float)):
        raise ValueError(f"gain must be a number, got {gain!r}")
    try:
        gain = float(gain)
    except OverflowError:
        raise ValueError("gain is too large")
    if not math.isfinite(gain) or gain == 0:
        raise ValueError("gain must be a finite number other than zero")
    units = derive.get("units", "V")
    if (not isinstance(units, str) or not 1 <= len(units.strip()) <= 8
            or not units.isprintable() or "(" in units or ")" in units):
        raise ValueError("units must be 1 to 8 characters without brackets")
    units = units.strip()
    a, b = wf.analog[source], wf.analog[second]
    if len(a) != len(b):
        raise ValueError(f"channels have different lengths: {source} has "
                         f"{len(a)} samples, {second} has {len(b)}")
    with np.errstate(over="ignore", invalid="ignore"):
        x, y = a.astype(np.float64), b.astype(np.float64)
        result = ((x - y if kind == "subtract" else x + y) * gain).astype(np.float32)
    if not np.all(np.isfinite(result)):
        raise ValueError("the result is not a finite number everywhere")

    if not name:
        base = f"{_short_name(inputs[0])} {_SIGNS[kind]} {_short_name(inputs[1])}"
        taken = {c.name for c in session.channels}
        name, n = base, 2
        while name in taken:
            name, n = f"{base} {n}", n + 1
    # A difference switches around zero; a sum around the sum of the levels.
    threshold = 0.0 if kind == "subtract" else (
        inputs[0].threshold + inputs[1].threshold) * gain
    ch_id = f"x{new_id('drv')[4:]}"
    info = ChannelInfo(
        id=ch_id, name=name, type="analog", source=source,
        derive={"kind": kind, "source2": second, "gain": gain, "units": units},
        units=units, threshold=threshold, volts_per_div=_volts_per_div(result),
        color="#80cbc4")
    wf.analog[ch_id] = result
    wf.thresholds[ch_id] = threshold
    session.channels.append(info)
    return info


def create_derived_channel(session: Session, wf: WaveformData,
                           source: str, derive: dict,
                           name: Optional[str] = None) -> ChannelInfo:
    """Compute a derived channel and register it on the session.
    derive: {"kind": "majority3"|"debounce"|"min_pulse"|"glitch_suppress"
                     |"threshold", ...params}, an analog filter, or analog
    math {"kind": "subtract"|"add", "source2": id, "gain": 1, "units": "V"}."""
    kind = derive.get("kind")
    if kind in MATH_KINDS:
        return _math_channel(session, wf, source, derive, name)
    origin = _analog_info(session, source)
    # A source that is itself derived hands on its level and scale.
    derived_origin = origin if origin is not None and origin.derive else None
    if source in wf.analog and kind in ("moving_average", "median", "lowpass", "highpass", "baseline"):
        signal = wf.analog[source]
        if kind == "moving_average":
            filtered = analogue.moving_average(signal, int(derive.get("window", 5)))
        elif kind == "median":
            filtered = analogue.median_filter(signal, int(derive.get("window", 5)))
        elif kind == "lowpass":
            filtered = analogue.lowpass(signal, float(derive.get("cutoff_hz", 1_000)),
                                        wf.sample_rate)
        elif kind == "highpass":
            filtered = analogue.highpass(signal, float(derive.get("cutoff_hz", 1_000)),
                                         wf.sample_rate)
        else:
            filtered = analogue.baseline_remove(signal, int(derive.get("window", 0)))
        ch_id = f"x{new_id('drv')[4:]}"
        wf.analog[ch_id] = filtered.astype(np.float32)
        info = ChannelInfo(id=ch_id, name=name or f"{source}:{kind}",
                           type="analog", source=source, derive=derive,
                           units=origin.units if origin else "V",
                           color="#80cbc4")
        if derived_origin:
            # Without its DC part a signal switches around zero.
            info.threshold = 0.0 if kind in ("highpass", "baseline") \
                else derived_origin.threshold
            info.volts_per_div = derived_origin.volts_per_div
        wf.thresholds[ch_id] = info.threshold
        session.channels.append(info)
        return info
    if kind == "threshold":
        if source not in wf.analog:
            raise ValueError(f"threshold derive needs an analog source, got {source}")
        bits = analogue.threshold_to_digital(
            wf.analog[source],
            float(derive.get("level", derived_origin.threshold
                             if derived_origin else 1.65)),
            float(derive.get("hysteresis", 0.0)))
    else:
        src_bits = wf.channel_bits(source)
        bits = digital.apply_filter(src_bits, kind, derive)

    ch_id = f"x{new_id('drv')[4:]}"
    wf.derived_digital[ch_id] = bits.astype(np.uint8)
    info = ChannelInfo(
        id=ch_id,
        name=name or f"{source}:{kind}",
        type="derived", source=source, derive=derive, color="#80cbc4")
    session.channels.append(info)
    return info
