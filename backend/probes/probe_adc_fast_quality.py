"""Analog accuracy at the generation 7 ADC rate (992 kS/s) on the bench wiring.

Bench (docs/wiki/mcp4725.md): MCP4725 DAC on SDA D3 / SCL D4 driving AIN4,
and a D0 -> AIN6 jumper.

1. Static: the DAC holds several levels; AIN4 is read one-channel at the
   full ADC rate and at 1/10 of it. The reading should not depend on rate.
2. Four-channel static: AIN4 is lane a3 of the packed sweep (AIN3, AIN1,
   AIN4, AIN6). a3 should match the one-channel reading.
3. DAC step: the FPGA I2C generator writes the DAC during a full-rate AIN4
   capture. The MCP4725 itself slews at about 0.55 V/us (~6 us full scale).
4. Sharp edge: the generator drives a square wave on D0 during a full-rate
   AIN6 capture. The FPGA pin switches in nanoseconds, so this shows the
   analog input's own settling.
5. Four-channel edge: the same D0 square wave during a four-channel capture
   with the DAC holding AIN4 near 0 V. a4 (AIN6) is converted right after
   a3 (AIN4) every 4 us, so a4 shows settling after a channel switch and
   a3 shows any charge carried over from AIN6. Before image generation 8 the
   packer clipped any step over 1023 codes, so these edges read wrong.
6. Two-channel sweep (generation 8): AIN4 and AIN6 alternate, each at half
   the ADC rate, with the same D0 square wave on AIN6.

Run from backend/ with the board free:  python probes/probe_adc_fast_quality.py
"""
import sys

import numpy as np

sys.path.insert(0, ".")

from app.capture.capture_manager import CaptureManager  # noqa: E402
from app.capture.session import CaptureSettings  # noqa: E402
from app.capture.session_store import SessionStore  # noqa: E402
from app.hardware import adc_rates  # noqa: E402
from app.hardware.protocol import import_host_driver  # noqa: E402
from app.hardware.stream_decode import decode_analog_fast_words  # noqa: E402
from driver import bit_bang  # noqa: E402
from driver.mso_packed import (  # noqa: E402
    REG_FLAGS_PACKED_ANALOG_ONLY_MASK,
    decode_packed_stream,
    merge_pair_lanes,
    packed_pair_flags,
)

_ols, _ = import_host_driver()
MODE_ANALOG_FAST = _ols.MODE_ANALOG_FAST
MODE_PACKED_MSO = 0x100000

SDA, SCL, AIN4_MUX, AIN6_MUX, D0 = 3, 4, 3, 4, 0
ADDR = 0x60
LSB = 3.3 / 4095
LEVELS = (200, 1024, 2048, 3072, 3900)
# D0 square wave: 16 symbols high, 16 low at 50 kS/symbol -> 320 us per half
# period, 1024 symbols (the whole generator FIFO) -> 20.5 ms.
SYMBOL_RATE = 50_000
HALF = 16
SQUARE = ([1] * HALF + [0] * HALF) * (bit_bang.MAX_SYMBOLS // (2 * HALF))
SQUARE_SECONDS = len(SQUARE) / SYMBOL_RATE


def set_dac(adapter, code):
    adapter.mcp4725_write_and_measure(ADDR, code, SDA, SCL, AIN4_MUX)
    acks = tuple(adapter.mcp4725_last_acknowledgements())
    if acks != (True,) * 3:
        raise SystemExit(f"DAC did not acknowledge code {code}: {acks}")


def ain4_capture(adapter, rate, n=4096):
    """One-channel capture through the normal strategy, steered to AIN4."""
    drv = adapter._dev
    original = drv.set_analog_config

    def steer(mode, adc_channel=None, *rest):
        return original(mode, AIN4_MUX if adc_channel is not None else None, *rest)

    drv.set_analog_config = steer
    try:
        result = adapter.capture(CaptureSettings(
            mode="analog_fast", sample_rate=rate, num_samples=n,
            analog_enabled=True, enabled_digital=[]))
    finally:
        drv.set_analog_config = original
    return np.round(np.asarray(result.analog["a1"]) / LSB), result.sample_rate


def four_channel(adapter, n=4096):
    result = adapter.capture(CaptureSettings(
        mode="analog_all", sample_rate=adc_rates.packed_lane_rate_hz(adapter._dev),
        num_samples=n, analog_enabled=True, enabled_digital=[]))
    return {k: np.round(np.asarray(v) / LSB) for k, v in result.analog.items()}


def stats(codes):
    return f"mean {codes.mean():7.1f}  sd {codes.std():4.2f}  p-p {np.ptp(codes):3.0f}"


def _prepare(drv, mode, mux):
    drv.reset()
    drv.spi.flush()
    drv.set_readback_compression("raw")
    drv.raw_mode(False)
    drv.set_analog_config(mode, adc_channel=mux)
    adc_rates.apply_decimation(drv, 1)


def dac_step_capture(adapter, start, end, n=8192):
    set_dac(adapter, start)
    drv = adapter._dev
    full = adc_rates.adc_frame_rate_hz(drv)
    _prepare(drv, MODE_ANALOG_FAST, AIN4_MUX)
    frame = bytes([(ADDR << 1) & 0xFE, (end >> 8) & 0x0F, end & 0xFF])
    wire = drv.capture_with_gen(
        rate_hz=full, nsamples=n, timeout=8, proto="I2C",
        i2c_speed=100_000, i2c_frame=frame, i2c_tx_pin=SDA,
        i2c_scl_pin=SCL, i2c_read_len=0, fast_mode=False,
        reset_board=False)
    drv.set_analog_config(0)
    return decode_analog_fast_words(wire).astype(float), full


def d0_square_one_channel(adapter):
    drv = adapter._dev
    full = adc_rates.adc_frame_rate_hz(drv)
    _prepare(drv, MODE_ANALOG_FAST, AIN6_MUX)
    n = int(full * (SQUARE_SECONDS + 0.004))
    wire = drv.capture_with_gen(
        rate_hz=full, nsamples=n, timeout=8, raw_symbols=SQUARE,
        raw_symbol_rate=SYMBOL_RATE, raw_tx_pin=D0, fast_mode=False,
        reset_board=False)
    drv.set_analog_config(0)
    return decode_analog_fast_words(wire).astype(float), full


def d0_square_four_channel(adapter, extra_flags=0):
    drv = adapter._dev
    _prepare(drv, 0, None)
    old = drv.raw_flags
    drv.raw_flags = old | MODE_PACKED_MSO | extra_flags
    window = SQUARE_SECONDS + 0.004
    try:
        raw = drv.capture_with_gen(
            rate_hz=100_000_000, nsamples=int(window * 100_000_000), timeout=10,
            raw_symbols=SQUARE, raw_symbol_rate=SYMBOL_RATE, raw_tx_pin=D0,
            fast_mode=True, reset_board=False)
    finally:
        drv.raw_flags = old
    lanes = decode_packed_stream(raw)["analog"]
    return [np.asarray(lane, dtype=float) for lane in lanes]


def d0_square_pair(adapter):
    """AIN4 (lane 2) and AIN6 (lane 3) alternating, D0 square on AIN6."""
    lanes = d0_square_four_channel(
        adapter, packed_pair_flags(2, 3) | REG_FLAGS_PACKED_ANALOG_ONLY_MASK)
    return [np.asarray(x, dtype=float) for x in merge_pair_lanes(lanes)]


def describe_step(codes, start, end, full):
    if codes.size < 64:
        return f"only {codes.size} samples"
    lo, hi = sorted((start, end))
    rising = end > start
    level = lambda frac: start + frac * (end - start)  # noqa: E731
    beyond = (lambda c, t: c >= t) if rising else (lambda c, t: c <= t)
    i10 = next((i for i, c in enumerate(codes) if beyond(c, level(0.1))), None)
    if i10 is None:
        return (f"no transition seen ({codes.size} samples, "
                f"range {codes.min():.0f}..{codes.max():.0f})")
    i90 = next((i for i in range(i10, codes.size) if beyond(codes[i], level(0.9))), i10)
    i99 = next((i for i in range(i10, codes.size)
                if abs(codes[i] - end) <= 0.01 * (hi - lo)), i10)
    before = codes[max(0, i10 - 200):max(1, i10 - 20)]
    after = codes[i10 + 100:i10 + 1000] if i10 + 100 < codes.size else codes[-50:]
    window = codes[i10:i10 + 100]
    over = (window.max() - after.mean()) if rising else (after.mean() - window.min())
    us = 1e6 / full
    edge = " ".join(f"{c:.0f}" for c in codes[max(0, i10 - 3):i10 + 12])
    return (f"10-90% {(i90 - i10) * us:5.1f} us   to 1% {(i99 - i10) * us:5.1f} us   "
            f"overshoot {max(0.0, over):4.0f} codes\n"
            f"      before {before.mean():7.1f} (sd {before.std():.2f})  "
            f"after {after.mean():7.1f} (sd {after.std():.2f})\n"
            f"      edge samples: {edge}")


def describe_square(codes, rate, label):
    """Average the edges of a square wave: levels, settling, noise."""
    if codes.size < 100:
        return f"  {label}: only {codes.size} samples"
    mid = (np.percentile(codes, 95) + np.percentile(codes, 5)) / 2
    high = codes > mid
    edges = np.flatnonzero(high[1:] != high[:-1]) + 1
    if edges.size < 4:
        return f"  {label}: {edges.size} edges (range {codes.min():.0f}..{codes.max():.0f})"
    halves = np.diff(edges)
    half = int(np.median(halves))
    settled_hi, settled_lo, profile_r, profile_f = [], [], [], []
    for idx in range(1, edges.size - 1):
        e, nxt = edges[idx], edges[idx + 1]
        (profile_r if high[e] else profile_f).append(codes[e - 2:e + 10])
        # the settled level: the second half of this level, up to its end
        steady = codes[e + (nxt - e) // 2:nxt - 2]
        (settled_hi if high[e] else settled_lo).append(steady)
    hi = np.concatenate(settled_hi)
    lo = np.concatenate(settled_lo)
    inner = halves[:-1] if halves.size > 2 else halves
    lines = [f"  {label}: {edges.size} edges, {inner.min()}..{inner.max()} samples "
             f"per half period (mean {inner.mean():.2f} = "
             f"{inner.mean() * 1e6 / rate:.1f} us)",
             f"      high {stats(hi)}",
             f"      low  {stats(lo)}"]
    us = 1e6 / rate
    for name, prof, target in (("rising ", profile_r, hi.mean()),
                               ("falling", profile_f, lo.mean())):
        if not prof:
            continue
        mean = np.mean(prof, axis=0)
        err = " ".join(f"{v - target:+.0f}" for v in mean)
        lines.append(f"      {name} edge, error vs settled per {us:.2f} us sample: {err}")
    return "\n".join(lines)


def describe_crosstalk(a3, a4, held="a3 (AIN4, DAC fixed)"):
    """a3 (AIN4, DAC held) split by whether a4 (AIN6) is high or low."""
    n = min(a3.size, a4.size)
    a3, a4 = a3[:n], a4[:n]
    mid = (a4.max() + a4.min()) / 2
    when_hi, when_lo = a3[a4 > mid], a3[a4 <= mid]
    if not when_hi.size or not when_lo.size:
        return "  a3 crosstalk: a4 never toggled"
    return (f"  {held} while AIN6 high {when_hi.mean():7.1f}, "
            f"low {when_lo.mean():7.1f}: shift {when_hi.mean() - when_lo.mean():+5.1f} codes")


def main():
    store = SessionStore()
    mgr = CaptureManager(store)
    try:
        meta = mgr.connect("hardware")
        adapter = mgr.device
        drv = adapter._dev
        full = adc_rates.adc_frame_rate_hz(drv)
        print(f"connected: mock={meta.get('mock')} generation="
              f"{getattr(drv, 'image_generation', '?')} ADC {full:,.0f} S/s")

        print("\n== 1. AIN4 one-channel: full rate vs 1/10 rate ==")
        one = {}
        for code in LEVELS:
            set_dac(adapter, code)
            fast, fast_rate = ain4_capture(adapter, full)
            slow, slow_rate = ain4_capture(adapter, full / 10)
            one[code] = fast.mean()
            print(f"  DAC {code:4d}: {fast_rate/1e3:6.1f} kS/s {stats(fast)}   "
                  f"{slow_rate/1e3:5.1f} kS/s {stats(slow)}   "
                  f"diff {fast.mean() - slow.mean():+5.1f}")

        print("\n== 2. Four-channel static (a3 = AIN4) ==")
        for code in LEVELS:
            set_dac(adapter, code)
            lanes = four_channel(adapter)
            others = "  ".join(f"{k} {lanes[k].mean():6.1f}"
                               for k in ("a1", "a2", "a4") if k in lanes)
            print(f"  DAC {code:4d}: a3 {stats(lanes['a3'])}  vs one-channel "
                  f"{lanes['a3'].mean() - one[code]:+5.1f}   |  {others}")

        print("\n== 3. DAC step on AIN4 at the full rate ==")
        for start, end in ((200, 3900), (3900, 200)):
            codes, rate = dac_step_capture(adapter, start, end)
            print(f"  {start:4d} -> {end:4d}: {describe_step(codes, start, end, rate)}")

        print("\n== 4. D0 square wave into AIN6, one channel at the full rate ==")
        codes, rate = d0_square_one_channel(adapter)
        print(describe_square(codes, rate, f"AIN6 @ {rate/1e3:.1f} kS/s"))

        print("\n== 5. D0 square wave into AIN6 during a four-channel sweep ==")
        set_dac(adapter, 200)
        lanes = d0_square_four_channel(adapter)
        lane_rate = adc_rates.packed_lane_rate_hz(drv)
        print(f"  samples per lane: {[lane.size for lane in lanes]}")
        if len(lanes) == 4 and lanes[3].size:
            print(describe_square(lanes[3], lane_rate, f"a4 AIN6 @ {lane_rate/1e3:.1f} kS/s"))
            print(describe_crosstalk(lanes[2], lanes[3]))
            for idx, name in ((0, "a1 AIN3"), (1, "a2 AIN1")):
                print(f"  {name}: {stats(lanes[idx])}")

        if adc_rates.packed_pair(drv):
            print("\n== 6. Two-channel sweep: AIN4 (DAC 200) and AIN6 (D0 square) ==")
            ain4, ain6 = d0_square_pair(adapter)
            rate = adc_rates.pair_rate_hz(drv)
            print(f"  samples: AIN4 {ain4.size}, AIN6 {ain6.size}")
            print(describe_square(ain6, rate, f"AIN6 @ {rate/1e3:.2f} kS/s"))
            print(describe_crosstalk(ain4, ain6, "AIN4 (DAC fixed)"))
        set_dac(adapter, 0)
        return 0
    finally:
        try:
            mgr.disconnect()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
