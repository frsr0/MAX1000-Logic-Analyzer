"""Live RLE lap guard (stream_ring_capture, held-CS RLE path).

A reader slower than the producer drifts back through the ring. A request
that starts just ahead of Oldest passes the acknowledge-time lap check but is
overwritten while its reply streams out, so the reader must skip ahead (and
flag the gap) once the backlog leaves less than RLE_LAP_HEADROOM_SAMPLES plus
RLE_LAP_GUARD_S of writer progress, judged on the producer reading aged by
the time since it was taken.
"""
import itertools
import struct
from unittest.mock import MagicMock

import pytest

from driver import ols_spi_device as ols
from driver import spi_protocol as proto
from driver.ols_spi_device import (
    OLSDeviceSPI, RING_SAMPLE_COUNT, RLE_LAP_GUARD_S, RLE_LAP_HEADROOM_SAMPLES)
from driver.spi_protocol import ST_OK

WINDOW = 16
RATE = 1_000_000
QUARTER = RING_SAMPLE_COUNT // 4
P0 = 2 * RING_SAMPLE_COUNT              # producer at arm: the ring is full
START = P0 - QUARTER                    # where the reader starts


def _backlog_max(rate):
    return (RING_SAMPLE_COUNT - RLE_LAP_HEADROOM_SAMPLES
            - int(rate * RLE_LAP_GUARD_S))


class _NeverStop:
    def is_set(self):
        return False

    def wait(self, timeout):
        return False


def _status(producer):
    return {"producer_index": producer,
            "oldest_index": producer - RING_SAMPLE_COUNT,
            "overrun_count": producer - RING_SAMPLE_COUNT}


def _device(monkeypatch, statuses, ack_producers, clock=lambda: 0.0):
    """A device whose status reads and RLE ACKs report the given producers."""
    monkeypatch.setattr(proto, "MAX_RLE_STREAM_SAMPLES", WINDOW)
    monkeypatch.setattr(ols.time, "time", clock)
    dev = OLSDeviceSPI()
    dev.spi = MagicMock()
    dev.pkt = MagicMock()
    dev._ensure_open = MagicMock()
    dev._write_capture_config = MagicMock()
    dev.set_debug_ch0 = MagicMock()
    dev.pkt.arm_capture.return_value = ST_OK
    dev.readback_compression_mode = "rle"
    dev.compress_readback_enabled = True
    dev._get_ring_status = MagicMock(side_effect=[_status(p) for p in statuses])
    acks = iter(ack_producers)

    def rle_read(start, count, stop_evt=None):
        producer = next(acks)
        data = b"".join(struct.pack("<H", (start + i) & 0xFFFF)
                        for i in range(count))
        return producer, producer - RING_SAMPLE_COUNT, data

    dev.pkt.start_rle_stream_read = MagicMock(side_effect=rle_read)
    return dev


def _items(dev, count, rate=RATE):
    return list(itertools.islice(dev.stream_ring_capture(
        rate, WINDOW, _NeverStop(), include_cursor=True), count))


def _requests(dev):
    return [c.args[:2] for c in dev.pkt.start_rle_stream_read.call_args_list]


@pytest.mark.parametrize("extra, skips", [(0, False), (1, True)])
def test_backlog_past_the_headroom_skips_ahead_and_flags_a_gap(
        monkeypatch, extra, skips):
    # The first ACK shows the producer far ahead: after that window the
    # backlog is exactly the limit (kept) or one sample more (skipped).
    p1 = START + WINDOW + _backlog_max(RATE) + extra
    dev = _device(monkeypatch, statuses=[P0, p1], ack_producers=[p1, p1])
    first, second = _items(dev, 2)

    assert first[3] == 0 and first[4] == START
    if skips:
        assert _requests(dev) == [(START, WINDOW), (p1 - QUARTER, WINDOW)]
        assert second[3] == 1                       # overrun field
        assert second[4] == (p1 - QUARTER) & ols.RING_INDEX_MASK
        assert dev.consume_stream_gap() is True
        # The skip refreshed the stale hints with a status read.
        assert dev._get_ring_status.call_count == 2
    else:
        assert _requests(dev) == [(START, WINDOW), (START + WINDOW, WINDOW)]
        assert second[3] == 0
        assert second[4] == START + WINDOW
        assert dev.consume_stream_gap() is False
        assert dev._get_ring_status.call_count == 1


@pytest.mark.parametrize("aged_s, skips", [(0.0, False), (1.0, True)])
def test_an_old_producer_reading_counts_the_writer_progress_since(
        monkeypatch, aged_s, skips):
    # The status read shows a quarter ring of backlog, well inside the limit.
    # At 4 MS/s, one second of age adds 4 M samples: the writer may already be
    # at the reader's cursor, so it must skip and re-read the status.
    rate = 4_000_000
    calls = []

    def clock():
        calls.append(None)
        return 0.0 if len(calls) == 1 else aged_s

    p_later = P0 + 1_000_000
    dev = _device(monkeypatch, statuses=[P0, p_later],
                  ack_producers=[p_later], clock=clock)
    (item,) = _items(dev, 1, rate=rate)

    assert _requests(dev) == [(START, WINDOW)]
    assert item[4] == START
    if skips:
        assert item[3] == 1
        assert dev._get_ring_status.call_count == 2
    else:
        assert item[3] == 0
        assert dev._get_ring_status.call_count == 1
