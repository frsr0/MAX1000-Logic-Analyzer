"""Mirror hw_validation's ordering to reproduce the suite failure.

Test 35 runs the full rate ladder per source frequency; Tests 37-39 then use
the live RLE path at healthy rates.  debug/live_rle_overload_loop.py checks
after *every* overload case, which re-arms the ring and can hide a state that
only survives when the ladder runs uninterrupted.  This script runs the ladder
the way the suite does (rle codec, 10 kHz then 100 kHz then 1 MHz, 11 rungs
each), then runs Test 37's two cases and Test 38's sustained stream.

Run from host/:
    python debug/live_rle_suite_repro.py              # until 3 broken ladders
    python debug/live_rle_suite_repro.py --passes 2
"""
import argparse
import json
import os
import statistics
import sys
import threading
import time

sys.path.insert(0, os.getcwd())
sys.path.insert(0, os.path.join(os.getcwd(), "debug"))

import live_rle_overload_loop as loop  # noqa: E402
from driver.ols_spi_device import OLSDeviceSPI, MODE_DIGITAL  # noqa: E402
from driver.spi_protocol import CMD_ABORT_CAPTURE  # noqa: E402

PLAN = [(freq, rate) for freq in loop.FULL_FREQS for rate in loop.FULL_LADDER]


def sustained(dev, rate=3_340_000, window=16384, n_windows=200,
              watchdog_s=30.0):
    """hw_validation Test 38's measurement and gate."""
    actual = dev.sample_clk / round(dev.sample_clk / rate)
    dev.set_analog_config(MODE_DIGITAL)
    dev.reset()
    dev.spi.flush()
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    dev.set_debug_ch0(True, freq_hz=loop.FREQ_HZ)
    dev.set_readback_compression("rle")
    stop = threading.Event()
    watchdog = threading.Timer(watchdog_s, stop.set)
    watchdog.start()
    stamps, totals, overruns = [], [], []
    try:
        for _data, total, _w, overrun in dev.stream_ring_capture(
                rate, window, stop):
            stamps.append(time.perf_counter())
            totals.append(total)
            overruns.append(overrun)
            if len(stamps) >= n_windows:
                stop.set()
    finally:
        watchdog.cancel()
        dev.set_debug_ch0(False)
    over = overruns[-1] if overruns else 0
    if len(stamps) < 2:
        return {"windows": len(stamps), "ok": False,
                "reason": f"only {len(stamps)} window(s) arrived",
                "rle_supported": dev._rle_stream_supported}
    steady = (totals[-1] - totals[0]) / (stamps[-1] - stamps[0])
    gaps_ms = sorted((b - a) * 1e3 for a, b in zip(stamps, stamps[1:]))
    # The reported breakdown is a collapse (about 0.017 MS/s) with overruns, not
    # a few percent under Test 38's 97% gate: keep the gate result for the
    # record but break on the collapse so a busy machine cannot stop the loop.
    return {
        "nominal_ms": round(actual / 1e6, 3),
        "steady_ms": round(steady / 1e6, 3),
        "windows": len(stamps),
        "median_ms": round(statistics.median(gaps_ms), 2),
        "p95_ms": round(gaps_ms[min(len(gaps_ms) - 1, int(0.95 * len(gaps_ms)))], 2),
        "overruns": over,
        "gate_ok": steady >= 0.97 * actual and over == 0,
        "rle_supported": dev._rle_stream_supported,
        "ok": steady >= 0.5 * actual and over == 0,
    }


def post_checks(dev):
    """Test 37 (both cases) and Test 38, in the suite's order."""
    checks = {}
    for rate, window in ((1_000_000, 4096), (2_000_000, 16384)):
        chk = loop.bit_exact(dev, rate=rate, window=window, secs=1.5)
        checks[f"bit_exact_{rate}"] = chk
        print(f"  Test 37 @{rate/1e6:.1f} MS/s win={window}: "
              f"{chk['samples']} samples, {chk['runs']} runs "
              f"(expect {chk['expect_half']}), bad={chk['bad_runs']}, "
              f"other-bit changes={chk['other_changes']}, gaps={chk['gaps']}, "
              f"overruns={chk['overruns']}, rle_supported="
              f"{chk['rle_stream_supported']} -> "
              f"{'OK' if chk['ok'] else 'BROKEN'}", flush=True)
    chk = sustained(dev)
    checks["sustained"] = chk
    print(f"  Test 38: {chk.get('steady_ms')} of nominal "
          f"{chk.get('nominal_ms')} MS/s, {chk.get('windows')} windows, "
          f"median {chk.get('median_ms')} ms p95 {chk.get('p95_ms')} ms, "
          f"overruns={chk.get('overruns')}, rle_supported="
          f"{chk.get('rle_supported')} -> {'OK' if chk['ok'] else 'BROKEN'}",
          flush=True)
    return checks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--passes", type=int, default=0)
    ap.add_argument("--failures", type=int, default=3)
    ap.add_argument("--stall-s", type=float, default=2.0)
    args = ap.parse_args()

    dev = OLSDeviceSPI()
    dev.open()
    dev.reset()
    dev.set_analog_config(MODE_DIGITAL)
    dev.set_schmitt(False)
    print(f"image generation={dev.image_generation}", flush=True)

    failures = []
    cases = 0
    stalls = 0
    t_start = time.time()
    try:
        for pass_index in range(1, 10_000):
            for freq, rate in PLAN:
                cases += 1
                res = loop.overload_case(dev, rate, freq)
                stalled = res["seconds"] > args.stall_s
                if stalled:
                    stalls += 1
                print(f"pass {pass_index} case {cases} "
                      f"src={freq//1000}kHz @{rate/1e6:.2f} MS/s: "
                      f"{res['samples']} samples in {res['seconds']:.2f}s, "
                      f"{res['windows']} windows, overruns={res['overruns']}"
                      + (f", EXC={res['error']}" if res["error"] else "")
                      + (", STALL" if stalled else "")
                      + f", rle_supported={dev._rle_stream_supported}",
                      flush=True)
                if stalled:
                    print("STALL " + json.dumps({
                        "pass": pass_index, "case": cases, "freq": freq,
                        "rate": rate, "overload": res,
                        "host": loop.host_state(dev)}, default=str),
                        flush=True)
            checks = post_checks(dev)
            if not all(c["ok"] for c in checks.values()):
                failures.append({
                    "pass": pass_index,
                    "elapsed_s": round(time.time() - t_start, 1),
                    "checks": checks,
                    "host": loop.host_state(dev),
                })
                print("FAILURE " + json.dumps(failures[-1], default=str),
                      flush=True)
                if len(failures) >= args.failures:
                    break
            if args.passes and pass_index >= args.passes:
                break
    finally:
        try:
            dev.set_debug_ch0(False)
        except Exception:
            pass
        try:
            dev.close()
        except Exception:
            pass
    print(f"done: {cases} ladder cases, {stalls} stalls, "
          f"{len(failures)} broken ladders", flush=True)


if __name__ == "__main__":
    main()
