"""Protocol detection: which decoders would make sense for this capture.

Cheap candidate generation per line (or pair of lines) on a bounded window of
the busiest part of the capture, then every candidate is VERIFIED by running
the real decoder from the registry on that window and scoring the events it
read against the errors it raised. That verify step is what keeps UART, CAN
and PWM honest: a candidate whose test decode is mostly errors is dropped.

Everything here is best effort and never raises: odd data gives no suggestion.
"""
from __future__ import annotations

import math
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import numpy as np

from ..capture.sample_format import WaveformData, find_edges
from ..waveform.derived import MATH_KINDS
from . import registry
from .base import DecodeContext, DecoderResult
from .rs485 import _differential_bits
from .uart import autobaud_estimate

WINDOW_SAMPLES = 200_000      # most samples analysed and test-decoded
BLOCK_SAMPLES = 4_096         # granularity for finding the busiest window
VERIFY_EDGES = 8_000          # a test decode never sees more edges than this
MIN_EDGES = 6                 # a line needs this many edges to be considered
MAX_SUGGESTIONS = 4
MIN_CONFIDENCE = 0.35
BAUD_TOLERANCE = 0.04
STANDARD_BAUD = (300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 28800, 31250,
                 38400, 57600, 76800, 115200, 230400, 250000, 460800, 500000,
                 921600, 1_000_000, 1_500_000, 2_000_000, 3_000_000)
CAN_BIT_RATES = (125_000, 250_000, 500_000, 1_000_000)
RS485_MIN_SWING_V = 0.6
RS485_MAX_CORRELATION = -0.5


class _Line:
    """One digital line over the analysed window."""

    def __init__(self, ref: str, bits: np.ndarray):
        self.ref = ref
        self.bits = bits
        self.edges = find_edges(bits, "any")

    def longest_high(self) -> int:
        """Longest stretch at 1, counting the ends of the window."""
        levels, lengths = self.runs()
        inner = int(lengths[levels == 1].max()) if np.any(levels == 1) else 0
        head = int(self.edges[0]) if self.bits[0] == 1 else 0
        tail = len(self.bits) - int(self.edges[-1]) if self.bits[-1] == 1 else 0
        return max(inner, head, tail)

    def runs(self) -> Tuple[np.ndarray, np.ndarray]:
        """(levels, lengths) of the complete constant runs between edges."""
        return self.bits[self.edges[:-1]], np.diff(self.edges)


class _Window:
    """The analysed slice of the capture: lines, analog arrays, a sliced
    WaveformData for test decodes."""

    def __init__(self, session, wf: WaveformData):
        self.rate = float(wf.sample_rate)
        start, end = _busiest_window(wf)
        # Math channels only repeat their inputs: never suggest from them.
        math_ids = {c.id for c in session.channels
                    if c.derive and c.derive.get("kind") in MATH_KINDS}
        self.wf = WaveformData(
            sample_rate=self.rate,
            digital=None if wf.digital is None else wf.digital[start:end],
            analog={k: v[start:end] for k, v in wf.analog.items()
                    if k not in math_ids})
        self.lines: Dict[str, _Line] = {}
        # A capture of a few lanes leaves the others reading echoes of them.
        wired = set(session.settings.enabled_digital) or set(range(16))
        if self.wf.digital is not None:
            for channel in session.channels:
                match = re.fullmatch(r"d(\d+)", channel.id)
                if (channel.type != "digital" or not match
                        or int(match[1]) not in wired):
                    continue
                line = _Line(channel.id, self.wf.digital_channel(int(match[1])))
                if len(line.edges) >= MIN_EDGES:
                    self.lines[channel.id] = line

    def refs(self, claimed: Set[str]) -> List[_Line]:
        return [line for ref, line in self.lines.items() if ref not in claimed]


def _busiest_window(wf: WaveformData) -> Tuple[int, int]:
    n = wf.num_samples
    if n <= WINDOW_SAMPLES:
        return 0, n
    active = np.zeros(n - 1, dtype=bool)
    if wf.digital is not None:
        active |= wf.digital[1:] != wf.digital[:-1]
    for samples in wf.analog.values():
        active |= np.abs(np.diff(samples)) > 0.3
    starts = np.arange(0, n - 1, BLOCK_SAMPLES)
    blocks = np.add.reduceat(active.view(np.uint8), starts, dtype=np.int64)
    span = min(len(blocks), WINDOW_SAMPLES // BLOCK_SAMPLES)
    totals = np.convolve(blocks, np.ones(span, dtype=np.int64), mode="valid")
    start = int(np.argmax(totals)) * BLOCK_SAMPLES
    return start, min(n, start + WINDOW_SAMPLES)


def _run(decoder_id: str, channels: Dict[str, str], settings: Dict[str, Any],
         wf: WaveformData) -> Optional[DecoderResult]:
    """Test decode on the window; None if the decoder fell over."""
    decoder = registry.get(decoder_id)
    try:
        return decoder.decode(DecodeContext(wf, channels),
                              {**decoder.defaults(), **settings})
    except Exception:
        return None


def _prefix(wf: WaveformData, edges: np.ndarray) -> WaveformData:
    """The start of the window holding at most VERIFY_EDGES edges of a line."""
    if len(edges) <= VERIFY_EDGES:
        return wf
    stop = int(edges[VERIFY_EDGES])
    return WaveformData(
        sample_rate=wf.sample_rate,
        digital=None if wf.digital is None else wf.digital[:stop],
        analog={k: v[:stop] for k, v in wf.analog.items()})


def _suggestion(decoder_id: str, channels: Dict[str, str], settings: Dict[str, Any],
                confidence: float, reason: str) -> dict:
    return {
        "decoder_id": decoder_id,
        "name": registry.get(decoder_id).name,
        "channels": channels,
        "settings": settings,
        "confidence": round(max(0.0, min(1.0, confidence)), 2),
        "reason": reason,
    }


def _time(seconds: float) -> str:
    micro = seconds * 1e6
    if micro >= 1000:
        return f"{micro / 1000:.3g} ms"
    return f"{micro:.0f} µs" if micro >= 10 else f"{micro:.1f} µs"


def _hz(hz: float) -> str:
    if hz >= 1e6:
        return f"{hz / 1e6:.3g} MHz"
    return f"{hz / 1e3:.3g} kHz" if hz >= 1e3 else f"{hz:.3g} Hz"


def _bit_samples(widths: np.ndarray) -> float:
    """One bit time in samples: the median of the shortest pulses."""
    widths = widths[widths >= 2]
    if len(widths) == 0:
        return 0.0
    shortest = float(np.percentile(widths, 5))
    return float(np.median(widths[widths <= shortest * 1.25]))


def _snap_baud(rate: float, bit: float) -> Tuple[int, bool]:
    """Baud for a bit time, snapped to a standard rate within the tolerance."""
    estimate = rate / bit
    nearest = min(STANDARD_BAUD, key=lambda b: abs(math.log(estimate / b)))
    if abs(estimate / nearest - 1) <= BAUD_TOLERANCE:
        return nearest, True
    return int(float(f"{estimate:.3g}")), False


# --------------------------------------------------------------------------
# I2C


def _i2c(win: _Window, claimed: Set[str]) -> List[dict]:
    lines = win.refs(claimed)
    ranked = []
    for scl in lines:
        for sda in lines:
            if sda is scl or len(sda.edges) > len(scl.edges):
                continue
            e = sda.edges
            scl_high = (scl.bits[e - 1] == 1) & (scl.bits[e] == 1)
            starts = int(np.sum(scl_high & (sda.bits[e] == 0)))
            held = int(np.sum(scl_high))
            if starts < 1 or held > 0.4 * len(e):
                continue
            ranked.append((starts + held, scl, sda))
    ranked.sort(key=lambda item: -item[0])
    found = []
    for _, scl, sda in ranked[:3]:
        channels = {"scl": scl.ref, "sda": sda.ref}
        result = _run("i2c", channels, {}, _prefix(win.wf, scl.edges))
        if result is None:
            continue
        addresses = [ev for ev in result.events if ev["type"] == "i2c_address"]
        if not addresses:
            continue
        acked = sum(1 for ev in addresses if ev["fields"]["ack"])
        if acked * 2 < len(addresses):
            continue
        confidence = 0.55 + 0.4 * (acked / len(addresses)) * min(1.0, len(addresses) / 2)
        found.append(_suggestion(
            "i2c", channels, {}, confidence,
            f"Clock and data lines with START/STOP conditions; a test decode read "
            f"{len(addresses)} {'address' if len(addresses) == 1 else 'addresses'} "
            f"({acked} acknowledged), clock on {scl.ref}, data on {sda.ref}."))
    return found


# --------------------------------------------------------------------------
# SPI


def _spi_chip_select(win: _Window, claimed: Set[str], starts: np.ndarray,
                     ends: np.ndarray) -> Optional[Tuple[_Line, int]]:
    """A line that holds one level through every clock burst and changes only
    between them: (line, level while active)."""
    best = None
    for line in win.refs(claimed):
        e = line.edges
        inside = np.searchsorted(starts, e, side="right") - 1
        within = (inside >= 0) & (e <= ends[np.maximum(inside, 0)])
        if within.any():
            continue
        level = int(np.round(np.mean(line.bits[(starts + ends) // 2])))
        if line.bits[0] == level and line.bits[-1] == level:
            continue
        distance = abs(len(e) - 2 * len(starts))
        if best is None or distance < best[0]:
            best = (distance, line, level)
    return None if best is None else (best[1], best[2])


def _spi(win: _Window, claimed: Set[str]) -> List[dict]:
    found = []
    lines = win.refs(claimed)
    for clock in lines:
        e = clock.edges
        rising = find_edges(clock.bits, "rising")
        if len(rising) < 6:
            continue
        period = float(np.median(np.diff(rising)))
        if period < 2 or np.mean(np.abs(np.diff(rising) - period) <= 0.2 * period) < 0.75:
            continue                       # not a regular clock
        near = 0.25 * period / 2
        gaps = np.flatnonzero(np.diff(e) > period)
        first = np.concatenate(([0], gaps + 1))
        last = np.concatenate((gaps, [len(e) - 1]))
        starts, ends = e[first], e[last]
        idle = int(np.round(np.mean(1 - clock.bits[starts])))
        data = []
        for line in lines:
            if line is clock or len(line.edges) > len(e):
                continue
            # Data lines move while the clock runs (a chip select moves between
            # bursts) ...
            slot = np.searchsorted(starts, line.edges, side="right") - 1
            inside = (slot >= 0) & (line.edges <= ends[np.maximum(slot, 0)])
            if inside.mean() < 0.5:
                continue
            # ... and are steady at the edge the receiver samples on.
            steady = []
            for kind in ("rising", "falling"):
                clock_edges = find_edges(clock.bits, kind)
                place = np.clip(np.searchsorted(clock_edges, line.edges), 1, len(clock_edges) - 1)
                nearest = np.minimum(np.abs(line.edges - clock_edges[place]),
                                     np.abs(line.edges - clock_edges[place - 1]))
                steady.append(float(np.mean(nearest <= near)) <= 0.1)
            if not any(steady):
                continue
            leading = idle                 # 0: the clock rises first, 1: it falls
            sample_on = leading if steady[leading] else 1 - leading
            data.append((line, sample_on))
        if not data:
            continue
        data = data[:2]
        sample_on = data[0][1]
        cpha = int(sample_on != idle)
        chip_select = _spi_chip_select(
            win, claimed | {clock.ref} | {line.ref for line, _ in data}, starts, ends)
        pulses = (np.searchsorted(rising, ends, side="right")
                  - np.searchsorted(rising, starts, side="left"))
        word = int(np.bincount(pulses).argmax())
        word_size = 8 if word % 8 == 0 or not 4 <= word <= 32 else word
        channels = {"sclk": clock.ref, "mosi": data[0][0].ref}
        if len(data) > 1:
            channels["miso"] = data[1][0].ref
        settings = {"cpol": idle, "cpha": cpha, "word_size": word_size, "bit_order": "msb"}
        if chip_select is not None:
            channels["cs"] = chip_select[0].ref
            settings["cs_active"] = chip_select[1]
        result = _run("spi", channels, settings, win.wf)
        if result is None or not result.events:
            continue
        partial = sum(1 for ev in result.events if ev["severity"] == "warning")
        ok = 1 - partial / len(result.events)
        if len(result.events) > 1 and ok < 0.5:
            continue
        confidence = (0.45 + 0.15 * (chip_select is not None) + 0.1 * (len(data) > 1)
                      + 0.2 * ok * min(1.0, len(result.events) / 4))
        found.append(_suggestion(
            "spi", channels, settings, confidence,
            f"Regular {_hz(win.rate / period)} clock on {clock.ref} in "
            f"{len(starts)} {'burst' if len(starts) == 1 else 'bursts'} with data on "
            f"{data[0][0].ref} steady at the {('rising', 'falling')[sample_on]} "
            f"edge" + (f", chip select {chip_select[0].ref}" if chip_select else "")
            + f"; a test decode read {len(result.events)} words."))
    found.sort(key=lambda s: -s["confidence"])
    return found


# --------------------------------------------------------------------------
# SWD


SWD_RESET_CLOCKS = 50


def _swd(win: _Window, claimed: Set[str]) -> List[dict]:
    """A clock and one data line that holds high through a 50-clock line
    reset, confirmed by a test decode with the SWD decoder. Runs before SPI,
    which would otherwise read the same two lines as a one-wire bus."""
    found = []
    lines = win.refs(claimed)
    for clock in lines:
        rising = find_edges(clock.bits, "rising")
        falling = find_edges(clock.bits, "falling")
        if len(rising) < SWD_RESET_CLOCKS:
            continue
        period = float(np.median(np.diff(rising)))
        if period < 2 or np.mean(np.abs(np.diff(rising) - period) <= 0.2 * period) < 0.75:
            continue                       # not a regular clock
        after = np.searchsorted(falling, rising, side="right")
        paired = after < len(falling)
        middle = (rising[paired] + falling[after[paired]]) // 2
        for data in lines:
            if data is clock or len(data.edges) > len(clock.edges):
                continue
            sampled = np.concatenate(([0], data.bits[middle].astype(np.int8), [0]))
            ones = np.flatnonzero(np.diff(sampled) != 0)
            if not np.any(ones[1::2] - ones[::2] >= SWD_RESET_CLOCKS):
                continue                   # no run of ones as long as a line reset
            channels = {"swclk": clock.ref, "swdio": data.ref}
            result = _run("swd", channels, {}, _prefix(win.wf, clock.edges))
            if result is None:
                continue
            transfers = [ev for ev in result.events if ev["type"] == "swd_xfer"]
            resets = sum(1 for ev in result.events if ev["type"] == "swd_linereset")
            if resets == 0 or not transfers:
                continue
            # A counter or SPI data can parse as a header or two. Real SWD
            # selects the protocol (JTAG-to-SWD) or issues different requests.
            requests = {(ev["fields"]["apndp"], ev["fields"]["rnw"], ev["fields"]["addr"])
                        for ev in transfers if ev["fields"]["ack"] == 1}
            if not any(ev["type"] == "swd_jtag2swd" for ev in result.events) and len(requests) < 2:
                continue
            no_target = all(ev["fields"]["ack"] == 7 for ev in transfers)
            acked = sum(1 for ev in transfers if ev["fields"]["ack"] == 1)
            settings = {"expected_no_target": True} if no_target else {}
            confidence = 0.6 + 0.35 * min(1.0, len(transfers) / 3)
            found.append(_suggestion(
                "swd", channels, settings, confidence,
                f"Regular {_hz(win.rate / period)} clock on {clock.ref} and a data line "
                f"{data.ref} held high for {SWD_RESET_CLOCKS}+ clocks (a line reset); a test "
                f"decode read {len(transfers)} {'transfer' if len(transfers) == 1 else 'transfers'}"
                + (f", {acked} acknowledged." if not no_target else " from a line with no target.")))
    found.sort(key=lambda s: -s["confidence"])
    return found


# --------------------------------------------------------------------------
# Single-line asynchronous protocols


def _uart(win: _Window, claimed: Set[str]) -> List[dict]:
    found = []
    for line in win.refs(claimed):
        widths = np.diff(line.edges)
        bit = _bit_samples(widths)
        if bit < 3:
            continue
        counts = np.bincount(np.clip(np.round(widths / bit).astype(int), 0, 12))
        if np.sum(counts[1:] >= 1) < 3:
            continue                       # a clock or other two-width line
        baud, snapped = _snap_baud(win.rate, bit)
        wf = _prefix(win.wf, line.edges)
        best = None
        for idle in (1, 0):
            settings = {"baud": baud, "auto_baud": False, "idle_level": idle}
            result = _run("uart", {"rx": line.ref}, settings, wf)
            if result is None or not result.events:
                continue
            errors = sum(1 for ev in result.events if ev["severity"] == "error")
            values = {ev["fields"]["byte"] for ev in result.events}
            if errors > 0.15 * len(result.events):
                continue
            if len(result.events) < 6 and not snapped:
                continue                   # too little evidence for an odd rate
            if len(result.events) >= 3 and len(values) < 2:
                continue                   # the same byte over and over: a clock
            score = (len(result.events) - errors, -idle)
            if best is None or score > best[0]:
                best = (score, settings, len(result.events), errors)
        if best is None:
            continue
        _, settings, count, errors = best
        ok = max(0.0, 1 - 4 * errors / count)       # real serial lines have none
        confidence = 0.35 + 0.55 * ok * min(1.0, count / 12) + 0.05 * snapped
        outcome = "no framing errors" if errors == 0 else f"{errors} framing errors"
        found.append(_suggestion(
            "uart", {"rx": line.ref}, settings, confidence,
            f"Idle-{'high' if settings['idle_level'] else 'low'} line with "
            f"{_time(bit / win.rate)} bits on {line.ref} ({baud} Bd); a test decode "
            f"read {count} bytes with {outcome}."))
    return found


def _can(win: _Window, claimed: Set[str]) -> List[dict]:
    found = []
    for line in win.refs(claimed):
        bit = _bit_samples(np.diff(line.edges))
        if bit < 3:
            continue
        rate = win.rate / bit
        bit_rate = min(CAN_BIT_RATES, key=lambda b: abs(math.log(rate / b)))
        if abs(rate / bit_rate - 1) > BAUD_TOLERANCE:
            continue
        if line.longest_high() < 11 * win.rate / bit_rate * 0.95:
            continue                       # no gap between frames
        result = _run("can", {"rx": line.ref}, {"bit_rate": bit_rate},
                      _prefix(win.wf, line.edges))
        if result is None:
            continue
        frames = [ev for ev in result.events if ev["fields"]["crc_ok"]]
        if not frames:
            continue
        found.append(_suggestion(
            "can", {"rx": line.ref}, {"bit_rate": bit_rate}, 0.9,
            f"Idle-high line with {_time(1 / bit_rate)} bits on {line.ref} "
            f"({bit_rate // 1000} kbit/s); a test decode read a frame with a valid CRC."))
    return found


def _onewire(win: _Window, claimed: Set[str]) -> List[dict]:
    found = []
    reset_samples = 400e-6 * win.rate
    for line in win.refs(claimed):
        levels, runs = line.runs()
        resets = np.flatnonzero((levels == 0) & (runs >= reset_samples)
                                & (runs <= 4 * reset_samples))
        presence = 0
        for k in resets:
            if k + 3 >= len(line.edges):
                continue
            wait = (line.edges[k + 2] - line.edges[k + 1]) / win.rate
            pulse = (line.edges[k + 3] - line.edges[k + 2]) / win.rate
            if wait <= 120e-6 and 15e-6 <= pulse <= 300e-6:
                presence += 1
        if presence == 0:
            continue
        # Slots start with a short low pulse; a UART never goes low that briefly.
        short_lows = np.sum((levels == 0) & (runs <= 15e-6 * win.rate))
        result = _run("onewire", {"dq": line.ref}, {}, win.wf)
        if result is None or short_lows < 2:
            continue
        bytes_read = sum(1 for ev in result.events if ev["type"] == "ow_byte")
        if bytes_read == 0:
            continue
        confidence = 0.6 + 0.3 * min(1.0, bytes_read / 4)
        found.append(_suggestion(
            "onewire", {"dq": line.ref}, {}, confidence,
            f"Idle-high line with {presence} reset {'pulse' if presence == 1 else 'pulses'} "
            f"answered by a presence pulse on {line.ref}; a test decode read "
            f"{bytes_read} bytes."))
    return found


def _pwm(win: _Window, claimed: Set[str]) -> List[dict]:
    found = []
    for line in win.refs(claimed):
        rising = find_edges(line.bits, "rising")
        if len(rising) < 9:
            continue
        periods = np.diff(rising)
        period = float(np.median(periods))
        if period < 4 or periods.max() - periods.min() > max(0.05 * period, 2.0):
            continue
        levels, runs = line.runs()
        duty = float(np.median(runs[levels == 1])) / period
        if not 0.01 <= duty <= 0.99:
            continue
        confidence = 0.45 + 0.15 * (abs(duty - 0.5) > 0.05)
        found.append(_suggestion(
            "pwm", {"signal": line.ref}, {"edge": "rising"}, confidence,
            f"{line.ref} toggles steadily at {_hz(win.rate / period)} with a "
            f"{duty * 100:.0f}% duty cycle and no idle gaps."))
    return found


# --------------------------------------------------------------------------
# RS-485 on two analog channels


def _rs485(win: _Window, claimed: Set[str]) -> List[dict]:
    found = []
    refs = sorted(ref for ref in win.wf.analog if ref not in claimed)
    for i, first in enumerate(refs):
        for second in refs[i + 1:]:
            x, y = win.wf.analog[first], win.wf.analog[second]
            if min(len(x), len(y)) < 16:
                continue
            swing = min(np.ptp(np.percentile(x, [1, 99])), np.ptp(np.percentile(y, [1, 99])))
            if swing < RS485_MIN_SWING_V:
                continue
            with np.errstate(invalid="ignore"):
                correlation = float(np.corrcoef(x, y)[0, 1])
            if not correlation < RS485_MAX_CORRELATION:
                continue
            a, b = (first, second) if x.mean() < y.mean() else (second, first)
            diff = (win.wf.analog[b] - win.wf.analog[a]).astype(np.float32)
            threshold = min(0.2, 0.2 * float(np.ptp(np.percentile(diff, [1, 99]))) / 2)
            bits = _differential_bits(diff, threshold, True)
            edges = find_edges(bits, "any")
            if len(edges) < MIN_EDGES:
                continue
            bit = _bit_samples(np.diff(edges))
            if bit < 3:
                continue
            baud, snapped = _snap_baud(win.rate, bit)
            settings = {"baud": baud, "auto_baud": False,
                        "threshold_v": round(threshold, 3), "polarity": "auto"}
            channels = {"a": a, "b": b}
            result = _run("rs485", channels, settings, _prefix(win.wf, edges))
            if result is None or len(result.events) < 2:
                continue
            errors = sum(1 for ev in result.events if ev["severity"] == "error")
            if errors > 0.15 * len(result.events):
                continue
            count = len(result.events)
            ok = max(0.0, 1 - 4 * errors / count)
            confidence = 0.4 + 0.5 * ok * min(1.0, count / 8) + 0.05 * snapped
            found.append(_suggestion(
                "rs485", channels, settings, confidence,
                f"{a} and {b} swing in opposition by {swing:.1f} V with "
                f"{_time(bit / win.rate)} bits ({baud} Bd); a test decode read "
                f"{count} bytes with {'no framing errors' if not errors else f'{errors} errors'}."))
    found.sort(key=lambda s: -s["confidence"])
    return found


# --------------------------------------------------------------------------

_STAGES: Tuple[Callable[[_Window, Set[str]], List[dict]], ...] = (
    _i2c, _swd, _spi, _rs485, _can, _onewire, _uart, _pwm)


def _lines(suggestion: dict) -> Set[str]:
    return set(suggestion["channels"].values())


def suggest_decoders(session, wf: Optional[WaveformData]) -> List[dict]:
    """Decoders worth adding to this capture, strongest first (at most four).

    Each is {decoder_id, name, channels, settings, confidence, reason}. Lines
    a stronger protocol already explains are not offered to a weaker one, and
    a decoder the session already has on the same channels is not offered
    again. Returns [] for anything it cannot make sense of."""
    try:
        if wf is None or wf.num_samples < 2 or not wf.sample_rate:
            return []
        win = _Window(session, wf)
        claimed: Set[str] = set()
        accepted: List[dict] = []
        for stage in _STAGES:
            try:
                candidates = stage(win, claimed)
            except Exception:
                continue
            for candidate in sorted(candidates, key=lambda s: -s["confidence"]):
                if (candidate["confidence"] >= MIN_CONFIDENCE
                        and not _lines(candidate) & claimed):
                    accepted.append(candidate)
                    claimed |= _lines(candidate)
        have = {(d.decoder_id, frozenset(d.channels.values())) for d in session.decoders}
        accepted = [s for s in accepted
                    if (s["decoder_id"], frozenset(_lines(s))) not in have]
        accepted.sort(key=lambda s: -s["confidence"])
        return accepted[:MAX_SUGGESTIONS]
    except Exception:
        return []
