"""Queued RLE stream requests: decoding, budgets, recovery and the USB layer."""
import struct
import threading
from unittest.mock import MagicMock

import numpy as np
import pytest

import driver.spi_protocol as proto
from driver.ols_spi import (
    GPIO_CS_HI, GPIO_CS_LO, LinkReadError, OLS, PIN_DIR, QUEUED_CS_HIGH_REPEATS)
from driver.spi_protocol import (
    RLE_QUEUE_MAX_BYTES, RLE_QUEUE_START_BYTES, ST_STREAM_ACTIVE, SYNC_RSP,
    SPIDevice, crc16, decode_rle_reply)

PER = proto.MAX_RLE_STREAM_SAMPLES


def _wire(pairs, filler=0):
    return b"".join(b"\x00\x00" * filler + struct.pack("<HH", c, v) for c, v in pairs)


@pytest.mark.parametrize("filler", [0, 1, 2, 5])
def test_decode_matches_the_word_by_word_decoder(filler):
    rng = np.random.default_rng(filler)
    # values of zero, 0xFFFF and with a zero byte are the ambiguous ones
    values = rng.choice([0, 0xFFFF, 0x0100, 0x0001, 0x1234], size=300)
    pairs = [(int(c), int(v)) for c, v in zip(rng.integers(1, 40, 300), values)]
    total = sum(c for c, _ in pairs)
    wire = b"\xff\xff" + _wire(pairs, filler)
    reference = bytearray()
    SPIDevice._decode_rle_into(bytearray(wire), reference, 0, total)
    for tail in (b"", b"\x00" * 501, b"\xff" * 64, b"\x00\x00" + b"\xff" * 9):
        data, used = decode_rle_reply(wire + tail, total)
        assert data == bytes(reference)
        assert used <= len(wire) + 4


def test_decode_returns_only_whole_pairs_of_a_cut_reply():
    wire = _wire([(3, 7), (4, 0), (5, 9)], filler=2)
    for cut in range(len(wire)):
        data, _ = decode_rle_reply(wire[:cut], 12)
        words = np.frombuffer(data, "<u2").tolist()
        assert words == ([7] * 3 + [0] * 4 + [9] * 5)[:len(words)]
        assert len(words) in (0, 3, 7)
    assert decode_rle_reply(b"", 12) == (b"", 0)
    assert decode_rle_reply(b"\x00" * 40, 12)[0] == b""


class QueueSpi:
    """Answers queued requests from ``memory``; ``edit`` may spoil a reply."""
    speed_hz = 30_000_000

    def __init__(self, memory, edit=None):
        self.memory, self.edit = memory, edit
        self.budgets, self.closed = [], False

    def stream_commands_queued(self, commands, ack_pad, stop_evt):
        try:
            for index, (request, n_bytes) in enumerate(commands):
                self.budgets.append(n_bytes)
                address, count = struct.unpack("<II", request[6:14])
                words = self.memory[address // 2:address // 2 + count]
                cuts = np.flatnonzero(np.diff(words)) + 1
                starts = np.concatenate(([0], cuts)).astype(int)
                lengths = np.diff(np.concatenate((starts, [count])))
                body = struct.pack("<BBH", ST_STREAM_ACTIVE, request[3], 8)
                body += struct.pack("<II", 1_000_000 + index, 0)
                ack = SYNC_RSP + body + struct.pack("<H", crc16(body))
                wire = _wire(zip(lengths.tolist(), words[starts].tolist()))
                reply = (ack + wire).ljust(ack_pad + n_bytes, b"\x00")[:ack_pad + n_bytes]
                yield self.edit(index, reply) if self.edit else reply
                if stop_evt is not None and stop_evt.is_set():
                    return
        finally:
            self.closed = True


@pytest.fixture()
def current_image(monkeypatch):
    monkeypatch.setattr(proto, "SDRAM_READ_LEAD_WORDS", 0)
    monkeypatch.setattr(proto, "RLE_STREAM_TAIL_GUARD", 0)


def _memory(run, size=3 * PER):
    return (np.arange(size) // run % 7).astype(np.uint16)


def test_long_reads_are_queued_and_the_budget_follows_the_signal(current_image):
    memory = _memory(run=5)
    spi = QueueSpi(memory)
    device = SPIDevice(spi)
    count = 2 * PER + 100
    # Too small a first budget is completed by ordinary requests.
    rest = MagicMock(side_effect=lambda start, n, stop_evt=None: (
        5, 1, memory[start:start + n].tobytes()))
    device._start_rle_stream_words = rest
    producer, oldest, data = device.start_rle_stream_read(0, count)
    assert data == memory[:count].tobytes() and (producer, oldest) == (5, 1)
    assert spi.budgets[0] == RLE_QUEUE_START_BYTES + 64
    assert spi.budgets[2] < 200                      # the short last request
    assert device._rle_queue_bytes == 2 * RLE_QUEUE_START_BYTES
    rest.reset_mock()
    producer, _, data = device.start_rle_stream_read(0, count)
    assert data == memory[:count].tobytes() and producer == 1_000_002
    rest.assert_not_called()
    # 4 bytes per 5 samples, plus the margin
    assert 13_107 < device._rle_queue_bytes < 14_000
    assert spi.closed


def test_a_reply_without_an_ack_is_read_again(current_image):
    memory = _memory(run=100)
    spi = QueueSpi(memory, edit=lambda i, reply: b"\x00" * len(reply) if i == 1 else reply)
    device = SPIDevice(spi)
    device._start_rle_stream_words = MagicMock(
        side_effect=lambda start, n, stop_evt=None: (9, 8, memory[start:start + n].tobytes()))
    _, _, data = device.start_rle_stream_read(0, 3 * PER)
    assert data == memory.tobytes()
    # the reply behind the bad one is not trusted either
    assert [c.args for c in device._start_rle_stream_words.call_args_list] == [
        (PER, PER), (2 * PER, PER)]


def test_replies_behind_a_cut_one_are_read_again(current_image):
    """The FPGA is still clearing a cut stream when the next queued request
    arrives; that reply has the right length and wrong first samples (seen on
    the board with 0.5 to 2.4 MHz signals)."""
    memory = _memory(run=5)

    def leftovers(index, reply):
        if index == 0:
            return reply
        bad = bytearray(reply)
        first = reply.index(SYNC_RSP) + 16       # the first (count, value) pair
        bad[first + 2] ^= 0x01
        return bytes(bad)

    spi = QueueSpi(memory, edit=leftovers)
    device = SPIDevice(spi)
    device._rle_queue_bytes = 12_500             # just short of what one takes
    device._start_rle_stream_words = MagicMock(
        side_effect=lambda start, n, stop_evt=None: (9, 8, memory[start:start + n].tobytes()))
    assert device.start_rle_stream_read(0, 3 * PER)[2] == memory.tobytes()
    # the next guess comes from the cut reply, so it is large enough
    assert device._rle_queue_bytes >= 4 * PER // 5


def test_a_stop_keeps_only_contiguous_samples(current_image):
    memory = _memory(run=100)
    stop = threading.Event()

    def stop_after_first(index, reply):
        stop.set()
        return reply

    device = SPIDevice(QueueSpi(memory, edit=stop_after_first))
    assert device.start_rle_stream_read(0, 3 * PER, stop_evt=stop)[2] == memory[:PER].tobytes()
    # a hole that cannot be filled ends the data there
    device = SPIDevice(QueueSpi(
        memory, edit=lambda i, reply: b"\x00" * len(reply) if i == 1 else reply))
    device._start_rle_stream_words = MagicMock(return_value=(0, 0, b""))
    assert device.start_rle_stream_read(0, 3 * PER)[2] == memory[:PER].tobytes()


def test_a_long_run_never_exceeds_the_largest_budget(current_image):
    memory = np.arange(2 * PER, dtype=np.uint16)
    device = SPIDevice(QueueSpi(memory))
    device._start_rle_stream_words = MagicMock(
        side_effect=lambda start, n, stop_evt=None: (0, 0, memory[start:start + n].tobytes()))
    for _ in range(6):
        assert device.start_rle_stream_read(0, 2 * PER)[2] == memory.tobytes()
    assert device._rle_queue_bytes == RLE_QUEUE_MAX_BYTES


# ── USB layer ─────────────────────────────────────────────────────────

def _ols(replies):
    spi = OLS(speed_hz=30_000_000)
    spi.dev = MagicMock()
    spi._drain = MagicMock()
    spi._read_n = MagicMock(side_effect=replies)
    return spi


def test_requests_queue_ahead_of_the_replies():
    spi = _ols([b"a" * 14, b"b" * 14, b"c" * 14])
    stream = spi.stream_commands_queued(
        [(b"\x01\x02", 10)] * 3, ack_pad=2, depth=2)
    assert next(stream) == b"a" * 14
    assert spi.dev.write.call_count == 3             # third queued before the yield
    frame = spi.dev.write.call_args_list[0].args[0]
    assert frame == (bytes([0x80, GPIO_CS_LO, PIN_DIR])
                     + bytes([0x31, 3, 0]) + b"\x01\x02\xff\xff"
                     + bytes([0x20, 9, 0])
                     + bytes([0x80, GPIO_CS_HI, PIN_DIR]) * QUEUED_CS_HIGH_REPEATS
                     + b"\x87")
    assert list(stream) == [b"b" * 14, b"c" * 14]


def test_stopping_early_reads_what_is_already_queued():
    spi = _ols([b"a" * 14] * 4)
    stream = spi.stream_commands_queued([(b"\x01\x02", 10)] * 9, ack_pad=2)
    next(stream)
    stream.close()
    assert spi._read_n.call_count == spi.dev.write.call_count == 4
    stop = threading.Event()
    stop.set()
    spi = _ols([])
    assert list(spi.stream_commands_queued([(b"\x01", 1)], stop_evt=stop)) == []
    spi.dev.write.assert_not_called()


def test_a_cut_reply_is_a_link_error():
    spi = _ols([b"a" * 3, LinkReadError("gone")])
    with pytest.raises(LinkReadError, match="cut short"):
        list(spi.stream_commands_queued([(b"\x01\x02", 10)] * 5, ack_pad=2))


def test_the_body_fits_one_clock_command():
    spi = _ols([b"a" * (65_536 + 3)])
    assert len(next(spi.stream_commands_queued([(b"\x01", 99_999)], ack_pad=2))) == 65_539
    assert bytes([0x20, 0xFF, 0xFF]) in spi.dev.write.call_args.args[0]
