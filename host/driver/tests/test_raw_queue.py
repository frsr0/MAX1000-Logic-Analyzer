"""Queued raw stream requests: exact samples, and recovery behind a bad reply."""
import struct
import threading
from unittest.mock import MagicMock

import numpy as np
import pytest

import driver.spi_protocol as proto
from driver.ols_spi import OLS
from driver.spi_protocol import ST_STREAM_ACTIVE, SYNC_RSP, SPIDevice, crc16

PER = proto.MAX_RAW_STREAM_SAMPLES
COUNT = 3 * PER + 100
MEMORY = np.random.default_rng(1).integers(0, 65536, COUNT + 50).astype("<u2")


class QueueSpi:
    """Answers queued requests from MEMORY; ``edit`` may spoil a reply."""
    speed_hz = 30_000_000

    def __init__(self, edit=None, stop=None):
        self.edit, self.stop, self.counts, self.closed = edit, stop, [], False

    def stream_commands_queued(self, commands, ack_pad, stop_evt):
        try:
            for index, (request, n_bytes) in enumerate(commands):
                address, count = struct.unpack("<II", request[6:14])
                self.counts.append(count)
                body = struct.pack("<BBH", ST_STREAM_ACTIVE, request[3], 8)
                body += struct.pack("<II", 1_000 + index, 7)
                reply = (b"\xff" * 14 + SYNC_RSP + body + struct.pack("<H", crc16(body))
                         + MEMORY[address // 2:address // 2 + count].tobytes())
                reply = reply.ljust(ack_pad + n_bytes, b"\x00")[:ack_pad + n_bytes]
                yield self.edit(index, reply) if self.edit else reply
                if self.stop and index == 0:
                    self.stop.set()
                    return
        finally:
            self.closed = True


@pytest.fixture()
def device(monkeypatch):
    monkeypatch.setattr(proto, "SDRAM_READ_LEAD_WORDS", 0)

    def build(edit=None, stop=None):
        pkt = SPIDevice(QueueSpi(edit, stop))
        pkt.singles = []

        def single(start, count, stop_evt=None, ack_pad=None):
            pkt.singles.append((start, count))
            return 5_000, 9, MEMORY[start:start + count].tobytes()

        pkt._start_raw_stream_words = single
        return pkt
    return build


def test_a_long_read_is_queued_and_exact(device):
    pkt = device()
    producer, oldest, data = pkt.start_raw_stream_read(20, COUNT)
    assert data == MEMORY[20:20 + COUNT].tobytes()
    assert (producer, oldest) == (1_003, 7)
    assert pkt.spi.counts == [PER, PER, PER, 100] and pkt.spi.closed
    assert pkt.singles == []


def test_a_read_of_one_request_is_not_queued(device):
    pkt = device()
    pkt.start_raw_stream_read(0, PER)
    assert pkt.spi.counts == [] and pkt.singles == [(0, PER)]


@pytest.mark.parametrize("spoil", [
    lambda reply: b"\xff" * len(reply),              # the ack is lost
    lambda reply: (b"\xff" * 400 + reply)[:len(reply)],   # it came too late
])
def test_a_bad_reply_and_all_behind_it_are_read_again(device, spoil):
    pkt = device(lambda index, reply: spoil(reply) if index == 1 else reply)
    producer, oldest, data = pkt.start_raw_stream_read(0, COUNT)
    assert data == MEMORY[:COUNT].tobytes()
    assert pkt.singles == [(PER, PER), (2 * PER, PER), (3 * PER, 100)]
    assert (producer, oldest) == (5_000, 9)
    assert pkt.spi.closed


def test_a_stopped_read_fails_like_a_single_one(device):
    stop = threading.Event()
    pkt = device(stop=stop)
    with pytest.raises(RuntimeError, match="stopped"):
        pkt.start_raw_stream_read(0, COUNT, stop_evt=stop)
    assert pkt.singles == []


@pytest.mark.parametrize("relaxed,naps", [(True, 1), (False, 0)])
def test_a_wait_inside_a_reply_sleeps_only_while_more_is_queued(monkeypatch, relaxed, naps):
    slept = []
    monkeypatch.setattr("driver.ols_spi.time.sleep", slept.append)
    spi = OLS.__new__(OLS)
    spi.dev = MagicMock()
    spi.dev.getQueueStatus.side_effect = [2, 0, 2]
    spi.dev.read.side_effect = [b"ab", b"cd"]
    assert spi._read_n(4, relaxed=relaxed) == b"abcd"
    assert len(slept) == naps
