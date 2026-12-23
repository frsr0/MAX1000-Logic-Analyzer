"""Live slow-down (stream_ring_capture slow_factor): no sample is lost.

A model board fills its ring in simulated time and answers reads at the speeds
measured on the real link, so a reader that falls behind really does get lapped.
"""
import struct
from unittest.mock import MagicMock

import numpy as np
import pytest

from driver import ols_spi_device as ols
from driver.ols_spi_device import OLSDeviceSPI, RING_SAMPLE_COUNT
from driver.spi_protocol import (
    CMD_WRITE_REG, REG_DIVIDER, SPIDevice, ST_OK)

CLOCK = 200_400_000
WINDOW = 250_000


class Board:
    """Ring producer, link and register model; time moves only in the link."""

    def __init__(self, bytes_per_sample, generation=14, lost_replies=0):
        self.now = 0.0
        self.div = None
        self.base = self.base_at = 0.0
        self.bytes_per_sample = bytes_per_sample    # f(sample index, rate)
        self.lost = lost_replies
        self.changed_at = None
        self.overwritten = False     # a reply was lapped while it streamed out
        self.codec = "rle"
        self.codecs = []
        dev = self.dev = OLSDeviceSPI()
        dev.sample_clk = CLOCK
        dev.image_generation = generation
        dev.spi = MagicMock(speed_hz=30_000_000)
        dev.pkt = MagicMock(FAST_REPLY_LEN={}, parse_status=dict)
        dev._ensure_open = MagicMock()
        dev.set_debug_ch0 = MagicMock()
        dev._abort_capture = MagicMock()
        dev._write_capture_config = lambda div, **_: self.set_div(div)
        dev.pkt.arm_capture.return_value = ST_OK
        dev.pkt.batch = self.batch
        dev.pkt.start_rle_stream_read = lambda *a, **k: self.read("rle", *a)
        dev.pkt.start_raw_stream_read = lambda *a, **k: self.read("raw", *a)
        dev._get_ring_status = self.status
        dev.readback_compression_mode = "rle"
        dev.compress_readback_enabled = True
        dev.set_readback_compression = self.set_codec

    @property
    def rate(self):
        return CLOCK / (self.div + 1)

    @property
    def producer(self):
        return int(self.base + (self.now - self.base_at) * self.rate)

    def set_div(self, div):
        if self.div is not None:
            self.base, self.base_at = self.producer, self.now
            self.changed_at = self.producer
        self.div = div

    def set_codec(self, codec, force_hardware=False):
        assert force_hardware
        self.codecs.append(codec)
        self.dev.readback_compression_mode = codec

    def status(self):
        self.now += 0.0008
        return {"producer_index": self.producer,
                "oldest_index": max(0, self.producer - RING_SAMPLE_COUNT)}

    def batch(self, commands):
        (cmd, payload), _status = commands
        assert cmd == CMD_WRITE_REG and payload[0] == REG_DIVIDER
        self.set_div(struct.unpack("<I", payload[1:])[0])
        self.now += 48 * 8 / 30e6
        producer = self.producer
        self.now += 0.0008
        if self.lost:
            self.lost -= 1
            return [None, None]
        return [(ST_OK, 0, b""), {"producer_index": producer}]

    def read(self, codec, start, count):
        assert codec == self.dev.readback_compression_mode
        p, o = self.producer, max(0, self.producer - RING_SAMPLE_COUNT)
        assert o <= start and start + count <= p
        per = self.bytes_per_sample(start, self.rate)
        self.now += 0.0008 + (count / 1.65e6 if codec == "raw"
                              else count * max(0.435, per) / 3.33e6)
        self.overwritten |= start < self.producer - RING_SAMPLE_COUNT
        index = np.arange(start, start + count)
        changes = max(1, round(4 / per)) if per else count
        return p, o, (index // changes).astype("<u2").tobytes()

    def run(self, monkeypatch, seconds, **kwargs):
        monkeypatch.setattr(ols.time, "time", lambda: self.now)
        stop = MagicMock()
        stop.is_set = lambda: self.now >= seconds

        def wait(timeout):
            self.now += timeout
            return False

        stop.wait = wait
        return list(self.dev.stream_ring_capture(
            5_000_000, WINDOW, stop, include_cursor=True, **kwargs))


def _spans(items):
    return [(it[4], it[4] + len(it[0]) // 2) for it in items]


def _busy_after(samples, per):
    return lambda start, rate: per if start >= samples else 0.01


@pytest.mark.parametrize("per", [0.8, 1.6, 4.0])
def test_signals_turning_busy_lose_nothing(monkeypatch, per):
    board = Board(_busy_after(5_000_000, per))
    items = board.run(monkeypatch, 12, slow_factor=4)
    spans = _spans(items)
    assert spans[0][0] == 0
    assert all(a[1] == b[0] for a, b in zip(spans, spans[1:]))
    assert not board.overwritten
    assert items[-1][3] == 0 and not board.dev.consume_stream_gap()
    assert board.div + 1 == 160
    # ...and it caught up: under a tenth of the ring is waiting at the end
    assert board.producer - spans[-1][1] < RING_SAMPLE_COUNT // 10
    # both sides agree where the rate changed
    slow_from = items[-1][5]["slow_from"]
    assert abs(slow_from - board.changed_at) <= 2
    assert items[0][5]["slow_from"] is None and items[-1][5]["slow_busy"]
    assert board.codecs == ([] if per < 2.3 else ["raw"])


def test_the_same_signals_without_the_slow_down_are_lapped(monkeypatch):
    board = Board(_busy_after(5_000_000, 4.0))
    assert board.run(monkeypatch, 12)[-1][3] > 0 or board.overwritten


def test_quiet_signals_keep_the_full_rate(monkeypatch):
    board = Board(_busy_after(10**12, 4.0))
    items = board.run(monkeypatch, 4, slow_factor=4)
    assert items[-1][5]["slow_from"] is None and board.div + 1 == 40


@pytest.mark.parametrize("pause,slows", [(0.25, False), (0.4, True)])
def test_a_paused_computer_gets_more_room_and_is_named(monkeypatch, pause, slows):
    board = Board(_busy_after(10**12, 4.0))
    read = board.dev.pkt.start_rle_stream_read
    calls = []

    def pausing(*args, **kwargs):
        calls.append(args)
        board.now += pause if len(calls) == 6 else 0
        return read(*args, **kwargs)

    board.dev.pkt.start_rle_stream_read = pausing
    items = board.run(monkeypatch, 4, slow_factor=4)
    spans = _spans(items)
    assert all(a[1] == b[0] for a, b in zip(spans, spans[1:]))
    assert items[-1][3] == 0 and not board.overwritten
    assert (items[-1][5]["slow_from"] is not None) is slows
    assert not items[-1][5]["slow_busy"]


def test_a_stop_during_a_raw_read_is_a_clean_end(monkeypatch):
    board = Board(_busy_after(5_000_000, 4.0))
    stopped = []

    def no_ack(*args, **kwargs):
        stopped.append(board.now)
        board.now = 1e9                      # Stop was pressed
        raise RuntimeError("start_raw_stream_read failed: no stream ack")

    board.dev.pkt.start_raw_stream_read = no_ack
    items = board.run(monkeypatch, 1e8, slow_factor=4)
    assert stopped and items[-1][5]["slow_from"] is not None


def test_readback_returns_to_rle_when_the_signals_calm_down(monkeypatch):
    board = Board(lambda start, rate: 4.0 if 5e6 <= start < 9e6 else 0.01)
    items = board.run(monkeypatch, 12, slow_factor=4)
    spans = _spans(items)
    assert all(a[1] == b[0] for a, b in zip(spans, spans[1:]))
    assert board.codecs == ["raw", "rle"]


def test_a_lost_reply_to_the_rate_change_is_flagged_not_guessed(monkeypatch):
    board = Board(_busy_after(5_000_000, 4.0), lost_replies=1)
    items = board.run(monkeypatch, 8, slow_factor=4)
    spans = _spans(items)
    assert all(a[1] == b[0] for a, b in zip(spans, spans[1:]))
    assert items[-1][3] == 1
    assert items[-1][5]["slow_from"] is not None


def test_an_unacknowledged_rate_change_ends_the_stream_loudly(monkeypatch):
    board = Board(_busy_after(5_000_000, 4.0), lost_replies=3)
    with pytest.raises(RuntimeError, match="did not acknowledge"):
        board.run(monkeypatch, 8, slow_factor=4)


def test_a_failed_stream_read_still_slows_down_through_block_reads(monkeypatch):
    board = Board(_busy_after(5_000_000, 4.0))
    stream = board.dev.pkt.start_rle_stream_read
    calls = []

    def fails_once(*args, **kwargs):
        calls.append(args)
        if len(calls) == 5:
            raise RuntimeError("no stream ack")
        return stream(*args, **kwargs)

    board.dev.pkt.start_rle_stream_read = fails_once
    board.dev.read_capture_range = (
        lambda start, count, probe_compression: board.read(
            board.dev.readback_compression_mode, start, count)[2])
    items = board.run(monkeypatch, 6, slow_factor=4)
    spans = _spans(items)
    assert len(calls) == 5 and items[-1][5]["slow_from"] is not None
    assert all(a[1] == b[0] for a, b in zip(spans, spans[1:]))
    assert items[-1][3] == 0 and not board.overwritten


@pytest.mark.parametrize("generation,able", [(13, False), (14, True)])
def test_only_images_from_generation_14_change_a_running_rate(generation, able):
    assert Board(None, generation).dev.running_rate_change is able


def test_reply_padding_matches_the_batch_frame():
    # change_running_rate dates the producer reading by these bytes
    assert CMD_WRITE_REG not in SPIDevice.FAST_REPLY_LEN
