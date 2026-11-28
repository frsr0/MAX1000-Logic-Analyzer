"""Cut one held-CS stream short, then check where the next read's data starts.

A live stream the host stops reading mid-window (watchdog, stop event, decode
error or resync abandon) raises CS while the FPGA still has source samples to
deliver.  If the readout keeps running, the next stream of the same frozen ring
can return the *continuation* of the abandoned request instead of the samples
it asked for.  This probe measures that directly: it reads a wide reference
band once, cuts a stream short, then reports the sample offset at which the
next stream's data actually starts (-1 means it is not in the band, i.e. the
data is not simply shifted).

Run from host/ (only one process may hold the FTDI):
    python debug/live_rle_cut_short_probe.py [--iterations N] [--mode rle|raw|both]

Offset 0 and a matching block read mean a cut-short stream leaves nothing
behind for the next request.
"""
import argparse
import os
import sys
import threading
import time

sys.path.insert(0, os.getcwd())

import driver.spi_protocol as sp  # noqa: E402
from driver.ols_spi_device import OLSDeviceSPI, MODE_DIGITAL  # noqa: E402
from driver.spi_protocol import CMD_ABORT_CAPTURE  # noqa: E402

FREQ_HZ = 10_000
RATE_HZ = 1_000_000
WINDOW = 4096
COUNT = 16384
BAND_BACK = 8192
BAND = COUNT + 2 * BAND_BACK


def arm_and_freeze(dev):
    """Arm the live ring, consume two windows, then abort so the SDRAM
    content stops moving and can be read repeatedly."""
    dev.reset()
    dev.spi.flush()
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    dev.set_debug_ch0(True, freq_hz=FREQ_HZ)
    dev.set_readback_compression("rle")
    stop = threading.Event()
    watchdog = threading.Timer(5.0, stop.set)
    watchdog.start()
    windows = 0
    try:
        for _data, _total, _w, _over in dev.stream_ring_capture(
                RATE_HZ, WINDOW, stop):
            windows += 1
            if windows >= 2:
                stop.set()
    finally:
        watchdog.cancel()
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    st = dev.pkt.get_status()
    oldest = st.get("oldest_index")
    if oldest is None:
        raise RuntimeError("status has no ring cursor")
    dev.spi.flush()
    return (int(oldest) + 1024) & 0xFFFFFFFF, windows


def reference(dev, start, count):
    """Known-good block read of the frozen ring, in raw mode."""
    dev.set_readback_compression("raw")
    try:
        return dev.read_capture_range(start, count)
    finally:
        pass


def analyse(got, ref):
    """How ``got`` relates to the block reference ``ref`` for the same range.

    Returns (equal, first_diff_sample, byte_shift, sample_offset).  An even
    byte shift is a whole-sample phase error (the data is real samples from
    elsewhere); an odd byte shift is the pair/word misalignment.
    """
    equal = got == ref
    n = min(len(got), len(ref)) // 2
    first = -1
    for i in range(n):
        if got[i * 2:i * 2 + 2] != ref[i * 2:i * 2 + 2]:
            first = i
            break
    byte_shift = None
    for sh in range(-8, 9):
        if sh == 0:
            continue
        a, b = (got[sh:], ref) if sh > 0 else (got, ref[-sh:])
        m = min(len(a), len(b))
        if m >= 512 and a[:m] == b[:m]:
            byte_shift = sh
            break
    sample_offset = None
    probe = got[:1024]
    if len(probe) == 1024:
        for k in range(0, min(4096, len(ref) // 2 - 512)):
            if ref[k * 2:k * 2 + 1024] == probe:
                sample_offset = k
                break
    return equal, first, byte_shift, sample_offset


def _cut_after(gen, n_items):
    """Yield at most n_items from gen, then close it (which raises CS)."""
    count = 0
    try:
        for item in gen:
            count += 1
            yield item
            if count >= n_items:
                break
    finally:
        gen.close()


def run_rle(dev, start, iterations, control=False):
    print("== rle transport ==", flush=True)
    rows = []
    band_start = (start - BAND_BACK) & 0xFFFFFFFF
    for it in range(iterations):
        band = reference(dev, band_start, BAND)
        dev.set_readback_compression("rle")
        orig_chunks = dev.spi.stream_command_chunks
        orig_chunk_fn = sp.rle_stream_chunk_bytes
        if not control:
            sp.rle_stream_chunk_bytes = lambda _count: 65
            dev.spi.stream_command_chunks = (
                lambda request, _o=orig_chunks, **kw:
                _cut_after(_o(request, **kw), 2))
        cut_error = "control: no cut"
        if not control:
            cut_error = None
            try:
                dev.pkt.start_rle_stream_read(start, COUNT)
                cut_error = "no exception"
            except Exception as exc:  # noqa: BLE001 - expected
                cut_error = f"{type(exc).__name__}: {exc}"
            finally:
                dev.spi.stream_command_chunks = orig_chunks
                sp.rle_stream_chunk_bytes = orig_chunk_fn
        dev.spi.flush()
        got = b""
        try:
            got = dev.pkt.start_rle_stream_read(start, COUNT)[2]
        except Exception as exc:  # noqa: BLE001 - diagnostic
            print(f"  iter {it}: post-cut stream raised {type(exc).__name__}: "
                  f"{exc}", flush=True)
        block = dev.read_capture_range(start, COUNT)
        equal, first, shift, soff = analyse(got, block)
        rows.append({"iter": it, "cut": cut_error, "len": len(got),
                     "equal": equal, "first_diff": first,
                     "byte_shift": shift, "sample_offset": soff})
        print(f"  iter {it}: cut=[{cut_error}] got {len(got)}B "
              f"equal={equal} first_diff={first} byte_shift={shift} "
              f"sample_offset={soff}", flush=True)
        dev.set_readback_compression("rle")
    return rows


def run_raw(dev, start, iterations, control=False):
    print("== raw transport ==", flush=True)
    rows = []
    band_start = (start - BAND_BACK) & 0xFFFFFFFF
    for it in range(iterations):
        band = reference(dev, band_start, BAND)
        orig_clock = dev.spi.stream_command_clock
        state = {"calls": 0}

        def cut_clock(n_bytes, stop_evt=None, _o=orig_clock, _s=state):
            _s["calls"] += 1
            if _s["calls"] > 1:
                raise RuntimeError("raw stream cut short")
            return _o(min(n_bytes, 4096), stop_evt=stop_evt)

        if not control:
            dev.spi.stream_command_clock = cut_clock
        cut_error = "control: no cut"
        if not control:
            cut_error = None
            try:
                dev.pkt.start_raw_stream_read(start, COUNT)
                cut_error = "no exception"
            except Exception as exc:  # noqa: BLE001 - expected
                cut_error = f"{type(exc).__name__}: {exc}"
            finally:
                dev.spi.stream_command_clock = orig_clock
        dev.spi.flush()
        got = b""
        try:
            got = dev.pkt.start_raw_stream_read(start, COUNT)[2]
        except Exception as exc:  # noqa: BLE001 - diagnostic
            print(f"  iter {it}: post-cut stream raised {type(exc).__name__}: "
                  f"{exc}", flush=True)
        block = dev.read_capture_range(start, COUNT)
        equal, first, shift, soff = analyse(got, block)
        rows.append({"iter": it, "cut": cut_error, "len": len(got),
                     "equal": equal, "first_diff": first,
                     "byte_shift": shift, "sample_offset": soff})
        print(f"  iter {it}: cut=[{cut_error}] got {len(got)}B "
              f"equal={equal} first_diff={first} byte_shift={shift} "
              f"sample_offset={soff}", flush=True)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("rle", "raw", "both"), default="both")
    ap.add_argument("--iterations", type=int, default=8)
    ap.add_argument("--control", action="store_true",
                    help="skip the cut: measures the two transports against each other")
    args = ap.parse_args()

    dev = OLSDeviceSPI()
    dev.open()
    dev.reset()
    dev.set_analog_config(MODE_DIGITAL)
    dev.set_schmitt(False)
    print(f"image generation={dev.image_generation}", flush=True)
    start, windows = arm_and_freeze(dev)
    print(f"frozen ring: start={start} after {windows} live windows", flush=True)
    rows = []
    try:
        if args.mode in ("rle", "both"):
            rows += run_rle(dev, start, args.iterations, args.control)
        if args.mode in ("raw", "both"):
            rows += run_raw(dev, start, args.iterations, args.control)
    finally:
        try:
            dev.set_readback_compression("rle")
            dev.set_debug_ch0(False)
            dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
        except Exception:
            pass
        dev.close()
    bad = [r for r in rows if not r["equal"]]
    odd = [r for r in bad if r["byte_shift"] is not None
           and r["byte_shift"] % 2]
    print(f"done: {len(rows)} iterations, {len(bad)} differ from the block "
          f"reference, {len(odd)} odd-byte shifts", flush=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
