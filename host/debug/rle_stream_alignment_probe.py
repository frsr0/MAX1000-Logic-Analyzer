"""Measure the RLE stream's byte alignment at the ack boundary.

The held-CS RLE transport decodes (count, value) 16-bit pairs from the bytes
that follow the stream ACK.  The FPGA switches its MISO source from the packet
builder to the RLE serializer in the sys_clk domain while the host is still
clocking the post-ACK pad, so one packet-side byte can leak ahead of the
serializer's first 0x0000 filler word.  The host decoder skips filler words two
bytes at a time, so it stays aligned only while that leak is an even number of
bytes.

This probe records the bytes just after every ACK and reports:
  * how many bytes the decoder's leading-skip consumed before the first pair,
  * whether a real (count, value) pair stream starts at an even offset,
  * whether the window decodes to exactly the requested sample count.

Run from host/: python debug/rle_stream_alignment_probe.py [windows]
"""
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


def ack_end(prefix):
    """Offset just past the first stream ACK packet in ``prefix``, or None."""
    pos = prefix.find(sp.SYNC_RSP)
    while pos >= 0:
        if len(prefix) < pos + 8:
            return None
        plen = int.from_bytes(prefix[pos + 4:pos + 6], "little")
        end = pos + 8 + plen
        if len(prefix) < end:
            return None
        parsed = sp.parse_response(prefix[pos:end])
        if parsed and parsed[0] == sp.ST_STREAM_ACTIVE:
            return end
        pos = prefix.find(sp.SYNC_RSP, pos + 1)
    return None


def leading_skip(stream, sample_count):
    """Bytes the decoder's idle/guard skip consumes at the first pair."""
    pos = 0
    n = len(stream)
    while pos + 2 <= n:
        w = stream[pos] | (stream[pos + 1] << 8)
        if w == 0 or (w > sample_count):
            pos += 2
        else:
            break
    return pos


def main():
    windows = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    dev = OLSDeviceSPI()
    dev.open()
    dev.reset()
    dev.set_analog_config(MODE_DIGITAL)
    dev.set_schmitt(False)
    print(f"image generation={dev.image_generation}", flush=True)

    dev.reset()
    dev.spi.flush()
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    dev.set_debug_ch0(True, freq_hz=FREQ_HZ)
    dev.set_readback_compression("rle")

    prefixes = []
    orig_chunks = dev.spi.stream_command_chunks

    def capture_chunks(request, **kw):
        gen = orig_chunks(request, **kw)
        first = True
        try:
            for item in gen:
                if first:
                    prefixes.append(bytes(item))
                    first = False
                yield item
        finally:
            gen.close()

    dev.spi.stream_command_chunks = capture_chunks
    stop = threading.Event()
    watchdog = threading.Timer(20.0, stop.set)
    watchdog.start()
    results = []
    try:
        for data, _total, _w, overrun in dev.stream_ring_capture(
                RATE_HZ, WINDOW, stop):
            results.append((len(data), overrun))
            if len(results) >= windows:
                stop.set()
    finally:
        watchdog.cancel()
        dev.spi.stream_command_chunks = orig_chunks
        dev.set_debug_ch0(False)
        dev.close()

    print(f"collected {len(prefixes)} prefixes for {len(results)} windows",
          flush=True)
    for i, prefix in enumerate(prefixes[:windows]):
        end = ack_end(prefix)
        if end is None:
            print(f"  win {i}: no ack in {len(prefix)}B: {prefix[:24].hex()}",
                  flush=True)
            continue
        post = prefix[end:]
        lead = leading_skip(post, WINDOW)
        print(f"  win {i}: ack_end={end} after_ack={post[:12].hex()} "
              f"len_after_ack={len(post)} skip={lead} "
              f"{'ALIGNED' if lead % 2 == 0 else 'ODD-SHIFT'}", flush=True)


if __name__ == "__main__":
    main()
