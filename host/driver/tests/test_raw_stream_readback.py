"""Raw capture readback through held-CS raw streams (read_capture_range).

With the raw codec and raw readback hardware, a range of at least
RAW_STREAM_READBACK_MIN_SAMPLES is read with start_raw_stream_read, which pays
the response latency once per 16384 samples instead of once per block. Any
failure or an unexpected reply falls back to block reads for that call only.
"""
import struct
from unittest.mock import MagicMock

import pytest

from driver.ols_spi_device import (
    MODE_DIGITAL,
    OLSDeviceSPI,
    RAW_STREAM_READBACK_MIN_SAMPLES as MIN_SAMPLES,
)


def _samples(start, count):
    return b"".join(struct.pack("<H", (start + i) & 0xFFFF)
                    for i in range(count))


def _device():
    dev = OLSDeviceSPI()
    dev.pkt = MagicMock()
    dev.analog_mode = MODE_DIGITAL
    dev.readback_compression_mode = "raw"
    dev.compress_readback_enabled = False
    dev._readback_hardware_is_raw = True

    def stream(start, count):
        return 11, 22, _samples(start, count)

    def blocks(addrs, compressed=False):
        # block at byte address a holds mem[a/2 .. a/2+511]; the first word of
        # every block is the duplicated lead word the reader drops
        out = []
        for addr in addrs:
            first = addr // 2
            out.append(_samples(first, 1) + _samples(first, 511))
        return out

    dev.pkt.start_raw_stream_read.side_effect = stream
    dev.pkt.read_capture_blocks.side_effect = blocks
    return dev


def test_large_raw_range_uses_one_raw_stream_call():
    dev = _device()
    data = dev.read_capture_range(100, MIN_SAMPLES)
    dev.pkt.start_raw_stream_read.assert_called_once_with(100, MIN_SAMPLES)
    dev.pkt.read_capture_blocks.assert_not_called()
    assert data == _samples(100, MIN_SAMPLES)
    assert dev._timings["last_readback_total_s_raw"] >= 0


@pytest.mark.parametrize("failure", [
    RuntimeError("no stream ack"),
    OSError("usb gone"),
])
def test_stream_error_falls_back_to_block_reads(failure):
    dev = _device()
    dev.pkt.start_raw_stream_read.side_effect = failure
    data = dev.read_capture_range(0, MIN_SAMPLES)
    dev.pkt.read_capture_blocks.assert_called()
    assert len(data) == MIN_SAMPLES * 2


@pytest.mark.parametrize("reply", [
    (1, 2, b"\x00\x00"),          # short
    (1, 2),                        # wrong shape
    (1, 2, "not bytes"),           # wrong type
    None,
])
def test_unexpected_reply_falls_back_to_block_reads(reply):
    dev = _device()
    dev.pkt.start_raw_stream_read.side_effect = None
    dev.pkt.start_raw_stream_read.return_value = reply
    data = dev.read_capture_range(0, MIN_SAMPLES)
    dev.pkt.read_capture_blocks.assert_called()
    assert len(data) == MIN_SAMPLES * 2


@pytest.mark.parametrize("setup", [
    lambda d: setattr(d, "raw_stream_readback", False),
    lambda d: setattr(d, "_readback_hardware_is_raw", False),
    lambda d: setattr(d, "pkt", MagicMock(spec=["read_capture_blocks"])),
])
def test_stream_path_not_taken(setup):
    dev = _device()
    blocks = dev.pkt.read_capture_blocks.side_effect
    setup(dev)
    dev.pkt.read_capture_blocks.side_effect = blocks
    dev.read_capture_range(0, MIN_SAMPLES)
    dev.pkt.read_capture_blocks.assert_called()


def test_small_range_keeps_block_reads():
    dev = _device()
    dev.read_capture_range(0, MIN_SAMPLES - 1)
    dev.pkt.start_raw_stream_read.assert_not_called()
    dev.pkt.read_capture_blocks.assert_called()


def test_compressed_codec_keeps_block_reads():
    dev = _device()
    dev.readback_compression_mode = "rle"
    dev.compress_readback_enabled = True
    dev._compressed_block_reads_supported = {"rle": False, "delta_rle": False}
    dev._readback_hardware_is_raw = False
    dev.pkt.read_register.return_value = 0
    dev.read_capture_range(0, MIN_SAMPLES)
    dev.pkt.start_raw_stream_read.assert_not_called()


@pytest.mark.parametrize("count, chunk", [
    (448, 1024),      # accelerometer window: small chunk, little filler
    (2048, 1024),
    (4096, 2048),
    (16384, 8192),    # read-ahead request: capped
    (100000, 8192),
])
def test_rle_stream_chunk_scales_with_the_request(count, chunk):
    from driver.spi_protocol import rle_stream_chunk_bytes
    assert rle_stream_chunk_bytes(count) == chunk
