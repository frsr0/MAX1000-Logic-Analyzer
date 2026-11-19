"""Reproduce the post-overload live-RLE breakdown on the board, deterministically.

hw_validation Test 35 (test_live_rate_ceiling) streams the live ring far above
capacity.  Intermittently the live RLE path never recovers afterwards: later
windows are word-misaligned and throughput collapses.  This script runs Test
35's rle measurement case verbatim, runs a bit-exact live check after *every*
case (same arithmetic as Test 37), and stops at the first broken state.

Run from host/ (only one process may hold the FTDI):
    python debug/live_rle_overload_loop.py                # default ladder
    python debug/live_rle_overload_loop.py --passes 5     # bound the passes
    python debug/live_rle_overload_loop.py --full         # Test 35's full sweep

On the first failure it prints one JSON line with the host state at that
moment; host/debug/live_rle_forensics.py re-derives it and adds the FPGA side.
"""
import argparse
import json
import os
import sys
import threading
import time

import numpy as np

sys.path.insert(0, os.getcwd())
from driver.ols_spi_device import OLSDeviceSPI, MODE_DIGITAL  # noqa: E402
from driver.spi_protocol import CMD_ABORT_CAPTURE  # noqa: E402

FREQ_HZ = 10_000
# 12 MS/s is the first rung the 2026-11-18 experiment log records as breaking
# the live RLE stream, so the default ladder starts close to it.
LADDER = [8_000_000, 12_000_000, 16_000_000, 20_000_000, 24_000_000,
          30_000_000]
FULL_LADDER = [250_000, 500_000, 1_000_000, 2_000_000, 4_000_000, 8_000_000,
               12_000_000, 16_000_000, 20_000_000, 24_000_000, 30_000_000]
FULL_FREQS = [10_000, 100_000, 1_000_000]


def overload_case(dev, rate, freq_hz=FREQ_HZ, codec='rle'):
    """Test 35's measure_case for one rate (same arming, watchdog and stop)."""
    dev.reset()
    dev.spi.flush()
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    dev.set_debug_ch0(True, freq_hz=freq_hz)
    dev.set_readback_compression(codec)
    stop = threading.Event()
    watchdog = threading.Timer(6.0, stop.set)
    watchdog.start()
    got = over = 0
    failed = None
    windows = 0
    measure_t0 = None
    wall_t0 = time.time()
    try:
        for _data, total, _w, overrun in dev.stream_ring_capture(
                rate, 4096, stop):
            got = total
            over = overrun
            windows += 1
            if measure_t0 is None:
                measure_t0 = time.time()
            elif time.time() - measure_t0 > 1.2:
                stop.set()
    except Exception as exc:  # noqa: BLE001 - the failure is the datum
        failed = exc
    finally:
        watchdog.cancel()
    return {
        "rate_hz": rate,
        "samples": got,
        "windows": windows,
        "overruns": over,
        "seconds": round(time.time() - wall_t0, 3),
        "error": None if failed is None else f"{type(failed).__name__}: {failed}",
    }


def bit_exact(dev, rate=1_000_000, window=4096, secs=0.4):
    """Test 37's live check on its first case: 10 kHz CH0, every interior run
    must equal the half period within 1.01 samples and no other bit may
    change.  Segments are never joined across a stream gap."""
    actual = dev.sample_clk / round(dev.sample_clk / rate)
    half = actual / FREQ_HZ / 2
    dev.reset()
    dev.spi.flush()
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    dev.set_debug_ch0(True, freq_hz=FREQ_HZ)
    dev.set_readback_compression('rle')
    stop = threading.Event()
    watchdog = threading.Timer(10.0, stop.set)
    watchdog.start()
    segments = [[]]
    gaps = over = 0
    t0 = time.time()
    try:
        for data, _total, _w, overrun in dev.stream_ring_capture(
                rate, window, stop):
            over = overrun
            if dev.consume_stream_gap():
                gaps += 1
                segments.append([])
            segments[-1].append(np.frombuffer(bytes(data), dtype="<u2"))
            if time.time() - t0 > secs:
                stop.set()
    finally:
        watchdog.cancel()
    samples = runs = bad = other_changes = 0
    per_segment = []
    for seg in segments:
        if not seg:
            continue
        words = np.concatenate(seg)
        samples += words.size
        other_changes += int(np.count_nonzero(np.diff(words & 0xFFFE)))
        level = (words & 1).astype(np.int8)
        edges = np.flatnonzero(np.diff(level)) + 1
        lens = np.diff(edges)          # interior runs only
        runs += lens.size
        bad += int(np.count_nonzero(np.abs(lens - half) > 1.01))
        per_segment.append(int(words.size))
    ok = samples > 0 and bad == 0 and other_changes == 0 and gaps == 0 and over == 0
    return {
        "rate_hz": rate,
        "window": window,
        "samples": int(samples),
        "runs": int(runs),
        "expect_half": round(half, 1),
        "bad_runs": int(bad),
        "other_changes": int(other_changes),
        "gaps": int(gaps),
        "overruns": int(over),
        "segments": per_segment,
        "rle_stream_supported": dev._rle_stream_supported,
        "ok": bool(ok),
    }


def host_state(dev):
    """Host-side state that decides the live path's transport and recovery."""
    return {
        "_rle_stream_supported": dev._rle_stream_supported,
        "_compressed_block_reads_supported": dev._compressed_block_reads_supported,
        "_delta_fallback_rle": dev._delta_fallback_rle,
        "readback_compression_mode": dev.readback_compression_mode,
        "_readback_hardware_is_raw": dev._readback_hardware_is_raw,
        "compressed_slot": dev.pkt._compressed_slot,
        "block_latency": dev.pkt._block_latency,
        "rx_buf_len": len(getattr(dev.pkt, "_rx_buf", b"")),
        "spi_stream_open": getattr(dev.spi, "_stream_open", None),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--passes", type=int, default=0,
                    help="stop after this many full ladders (0 = until 3 failures)")
    ap.add_argument("--full", action="store_true",
                    help="Test 35's full ladder for all three source rates")
    ap.add_argument("--failures", type=int, default=3,
                    help="stop after this many broken states (default 3)")
    args = ap.parse_args()

    dev = OLSDeviceSPI()
    dev.open()
    dev.reset()
    time.sleep(0.5)
    dev.set_analog_config(MODE_DIGITAL)
    dev.set_schmitt(False)
    print(f"image generation={dev.image_generation} "
          f"sample_clk={dev.sample_clk/1e6:.3f} MHz", flush=True)

    plan = []
    if args.full:
        for freq in FULL_FREQS:
            for rate in FULL_LADDER:
                plan.append((freq, rate))
    else:
        for rate in LADDER:
            plan.append((FREQ_HZ, rate))

    failures = []
    cases = 0
    t_start = time.time()
    stop_now = False
    try:
        for pass_index in range(1, 10_000):
            for idx, (freq, rate) in enumerate(plan):
                cases += 1
                res = overload_case(dev, rate, freq)
                chk = bit_exact(dev)
                print(f"pass {pass_index} case {cases} "
                      f"src={freq//1000}kHz @{rate/1e6:.2f} MS/s: "
                      f"{res['samples']} samples in {res['seconds']:.2f}s, "
                      f"{res['windows']} windows, overruns={res['overruns']}"
                      + (f", EXC={res['error']}" if res['error'] else "")
                      + f" | check: {chk['samples']} samples, "
                      f"{chk['runs']} runs (expect {chk['expect_half']}), "
                      f"bad={chk['bad_runs']}, "
                      f"other-bit changes={chk['other_changes']}, "
                      f"gaps={chk['gaps']}, overruns={chk['overruns']}, "
                      f"rle_supported={chk['rle_stream_supported']} -> "
                      f"{'OK' if chk['ok'] else 'BROKEN'}",
                      flush=True)
                if not chk["ok"]:
                    rec = {
                        "pass": pass_index,
                        "case_index": cases,
                        "source_hz": freq,
                        "rate_hz": rate,
                        "elapsed_s": round(time.time() - t_start, 1),
                        "overload": res,
                        "check": chk,
                        "host": host_state(dev),
                    }
                    failures.append(rec)
                    print("FAILURE " + json.dumps(rec, default=str),
                          flush=True)
                    if len(failures) >= args.failures:
                        stop_now = True
                    # Later passes start at the rung that broke this one.
                    plan = plan[idx:] + plan[:idx]
                    break
            if stop_now:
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
    print(f"done: {cases} overload cases, {len(failures)} broken states",
          flush=True)
    for f in failures:
        print(f"  pass {f['pass']} case {f['case_index']} "
              f"src={f['source_hz']//1000}kHz @{f['rate_hz']/1e6:.2f} MS/s "
              f"at {f['elapsed_s']}s", flush=True)


if __name__ == "__main__":
    main()
