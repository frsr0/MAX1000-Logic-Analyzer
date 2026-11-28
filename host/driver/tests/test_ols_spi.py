import struct
from unittest.mock import MagicMock
import pytest

from driver.ols_spi_device import (
    _decode_packed_live_frames, _decode_sparse_packed_live_frames,
    _decode_sparse_rle_live_frames, _decode_tagged_packed_live_frames,
)
from driver.spi_protocol import (
    CMD_START_RAW_STREAM, LEGACY_RLE_STREAM_SAMPLES, ST_OK, ST_STREAM_ACTIVE,
    SYNC_REQ, SYNC_RSP, SPIDevice, crc16, parse_response,
)


def test_decode_packed_live_frames_batches_and_reassembles_usb_chunks():
    def frame(samples):
        packed = sum((sample & 0x07) << (idx * 3)
                     for idx, sample in enumerate(samples))
        return b"\xA5" + packed.to_bytes(3, "little")

    pending = bytearray()
    first = frame(range(8))
    second = frame(reversed(range(8)))
    decoded, started = _decode_packed_live_frames(
        b"\x00\x00" + first[:2], pending)
    assert decoded == b""
    assert started is True
    decoded, started = _decode_packed_live_frames(first[2:] + second, pending,
                                                  started=started)
    expected = bytes().join(
        struct.pack("<H", (sample & 0x07) << 13)
        for sample in list(range(8)) + list(reversed(range(8)))
    )
    assert decoded == expected
    assert pending == bytearray()


def test_decode_packed_live_frames_rejects_overflow_marker_outside_frame():
    pending = bytearray()
    decoded, started = _decode_packed_live_frames(b"\xC3", pending)
    assert decoded == b""
    assert started is False
    with pytest.raises(RuntimeError, match="FIFO overflow"):
        _decode_packed_live_frames(b"\xA5\x00\x00\x00\xC3", pending,
                                   started=started)


def test_decode_packed_live_frames_keeps_marker_like_payload_bytes_in_frame():
    decoded, _started = _decode_packed_live_frames(
        b"\xA5\x55\xA5", bytearray(), sample_bits=2)
    expected = b"".join(struct.pack("<H", sample << 13)
                         for sample in [1, 1, 1, 1, 1, 1, 2, 2])
    assert decoded == expected


def test_decode_packed_live_frames_skips_idle_runs_without_rescanning_frames():
    pending = bytearray()
    wire = b"\xA5\x55\xA5" + b"\x00" * 19 + b"\xA5\xC3\x00"
    decoded, _started = _decode_packed_live_frames(
        wire, pending, sample_bits=2)
    expected = b"".join(struct.pack("<H", sample << 13) for sample in (
        [1] * 6 + [2] * 2 + [3, 0, 0, 3, 0, 0, 0, 0]))
    assert decoded == expected
    assert pending == bytearray()


def test_decode_sparse_packed_live_frames_uses_one_sync_and_reassembles_chunks():
    def group(samples):
        packed = sum((sample & 0x07) << (idx * 3)
                     for idx, sample in enumerate(samples))
        return packed.to_bytes(3, "little")

    pending = bytearray()
    started = False
    first = group(range(8))
    second = group(reversed(range(8)))
    decoded, started, escaped = _decode_sparse_packed_live_frames(
        b"\x00\x00\xA5" + first[:1], pending, started)
    assert decoded == b""
    assert started is True
    assert escaped is False
    decoded, started, escaped = _decode_sparse_packed_live_frames(
        first[1:] + second, pending, started, escaped)
    expected = bytes().join(
        struct.pack("<H", (sample & 0x07) << 13)
        for sample in list(range(8)) + list(reversed(range(8)))
    )
    assert decoded == expected
    assert pending == bytearray()


def test_decode_sparse_packed_live_frames_discards_idle_and_unescapes_payload():
    pending = bytearray()
    decoded, started, escaped = _decode_sparse_packed_live_frames(
        b"\xA5\xFE\x00\xFE", pending, False)
    assert decoded == b""
    assert (started, escaped) == (True, True)
    decoded, started, escaped = _decode_sparse_packed_live_frames(
        b"\xFE\x01\x02\x00", pending, started, escaped)
    packed = int.from_bytes(b"\x00\xFE\x01", "little")
    expected = b"".join(
        struct.pack("<H", ((packed >> (idx * 3)) & 0x07) << 13)
        for idx in range(8)
    )
    assert decoded == expected
    assert (started, escaped, pending) == (True, False, bytearray(b"\x02"))


def test_decode_sparse_packed_live_frames_supports_two_bit_i2c_samples():
    samples = [0, 1, 2, 3, 3, 2, 1, 0]
    packed = sum((sample & 0x03) << (idx * 2)
                 for idx, sample in enumerate(samples))
    decoded, started, escaped = _decode_sparse_packed_live_frames(
        b"\xA5" + packed.to_bytes(2, "little"), bytearray(), False,
        sample_bits=2)
    expected = b"".join(
        struct.pack("<H", sample << 13) for sample in samples)
    assert decoded == expected
    assert (started, escaped) == (True, False)


def test_decode_sparse_packed_live_frames_rejects_overflow_marker():
    with pytest.raises(RuntimeError, match="FIFO overflow"):
        _decode_sparse_packed_live_frames(
            b"\xA5\xFE\x07", bytearray(), False)


def test_decode_sparse_rle_live_frames_expands_records_and_idle_pairs():
    pending = bytearray()
    records = b"\xA5\x00\x03\x82\xC1"
    decoded, started = _decode_sparse_rle_live_frames(
        records[:1], pending, False)
    assert decoded == b""
    assert started is True
    decoded, started = _decode_sparse_rle_live_frames(
        records[1:], pending, started)
    expected_levels = [0] * 3 + [2] * 2 + [3]
    expected = b"".join(struct.pack("<H", level << 13)
                         for level in expected_levels)
    assert decoded == expected
    assert pending == bytearray()


def test_decode_sparse_rle_live_frames_rejects_reserved_overflow_record():
    with pytest.raises(RuntimeError, match="FIFO overflow"):
        _decode_sparse_rle_live_frames(b"\xA5\xC3", bytearray(), False)


def test_decode_tagged_packed_live_frames_reassembles_split_records_and_reserved_payload():
    samples = [0, 1, 2, 3, 3, 2, 1, 0]
    packed = sum((sample & 0x03) << (idx * 2)
                 for idx, sample in enumerate(samples))
    # The encoded payload is made from nonzero tagged nibbles; arbitrary raw
    # values therefore cannot collide with the idle/control bytes.
    payload = packed.to_bytes(2, "little")
    # Keep the expected wire construction explicit: idle bytes may occur
    # between any record bytes, while the nibble tags remain unambiguous.
    encoded = bytes((0xA0 | (payload[0] >> 4), 0xB0 | (payload[0] & 0x0F),
                     0xA0 | (payload[1] >> 4), 0xB0 | (payload[1] & 0x0F)))
    wire = b"\xA5\x00" + encoded[:2] + b"\x00" + encoded[2:]
    pending = bytearray()
    decoded, started = _decode_tagged_packed_live_frames(
        wire[:2], pending, False)
    assert decoded == b""
    assert started is True
    decoded, started = _decode_tagged_packed_live_frames(
        wire[2:], pending, started)
    expected = b"".join(struct.pack("<H", sample << 13)
                         for sample in samples)
    assert decoded == expected
    assert (started, pending) == (True, bytearray())


def test_decode_tagged_packed_live_frames_ignores_idle_and_reports_overflow():
    pending = bytearray()
    decoded, started = _decode_tagged_packed_live_frames(
        b"\xA5\x00", pending, False)
    assert decoded == b""
    assert started is True
    with pytest.raises(RuntimeError, match="FIFO overflow"):
        _decode_tagged_packed_live_frames(b"\x00\xC3", pending, started)


class TestOLSInit:
    def test_defaults(self, ols):
        assert ols.channel == 1
        assert ols.speed_hz == 12000000
        assert ols.dev is not None

    def test_device_none(self, ols_no_dev):
        assert ols_no_dev.dev is None


class TestOLSLowLevel:
    def test_drain_no_dev(self, ols_no_dev):
        ols_no_dev._drain()

    def test_drain_with_data(self, ols, mock_dev):
        # Deadline-based drain: poll the queue and read what is available,
        # stopping once it empties (a constantly-full queue would loop until
        # the 0.2s deadline — that is the point of the non-blocking drain).
        mock_dev.getQueueStatus.side_effect = [5, 0]
        mock_dev.read.return_value = b'\x00\x00\x00\x00\x00'
        ols._drain()
        mock_dev.read.assert_called_once_with(5)

    def test_drain_loop_until_empty(self, ols, mock_dev):
        mock_dev.getQueueStatus.side_effect = [5, 5, 0]
        mock_dev.read.return_value = b'\x00\x00\x00\x00\x00'
        ols._drain()
        assert mock_dev.read.call_count == 2

    def test_drain_empty(self, ols, mock_dev):
        mock_dev.getQueueStatus.side_effect = lambda: 0
        ols._drain()
        mock_dev.read.assert_not_called()

    def test_read_n_exact(self, ols, mock_dev):
        mock_dev.getQueueStatus.side_effect = [5, 0]
        mock_dev.read.side_effect = [b'\x01\x02\x03\x04\x05']
        result = ols._read_n(5)
        assert result == b'\x01\x02\x03\x04\x05'

    def test_read_n_partial(self, ols, mock_dev):
        mock_dev.getQueueStatus.side_effect = [3, 2, 0]
        mock_dev.read.side_effect = [b'\x01\x02\x03', b'\x04\x05']
        result = ols._read_n(5)
        assert result == b'\x01\x02\x03\x04\x05'

    def test_read_n_timeout(self, ols, mock_dev):
        mock_dev.getQueueStatus.side_effect = lambda: 0
        mock_dev.read.side_effect = lambda q: b''  # new _read_n tries dev.read first
        result = ols._read_n(10, timeout=0.01)
        assert result == b''

    def test_read_all(self, ols, mock_dev):
        mock_dev.getQueueStatus.side_effect = [65536, 0]
        mock_dev.read.side_effect = [b'\x01\x02\x03\x04\x05' + b'\x00' * 65531]
        result = ols._read_all(timeout=0.01)
        assert result[:5] == b'\x01\x02\x03\x04\x05'

    def test_read_all_empty(self, ols, mock_dev):
        mock_dev.getQueueStatus.side_effect = lambda: 0
        result = ols._read_all(timeout=0.01)
        assert result == b''


class TestOLSXfer:
    def test_xfer_simple(self, ols, mock_dev):
        result = ols._xfer(bytes([0x11, 0x02, 0x00, 0x00, 0x00, 0x00]))
        # Response length == request length (6), and the smart mock echoes
        # zeros for every clocked byte.
        assert len(result) == 6
        assert result == b'\x00' * 6
        buf = mock_dev.write.call_args[0][0]
        assert 0x87 in buf

    def test_xfer_with_longer_read(self, ols, mock_dev):
        result = ols._xfer(bytes([0x11, 0x02]), read_len=10)
        assert len(result) == 10
        assert result == b'\x00' * 10

    def test_xfer_builds_correct_sequence(self, ols, mock_dev):
        ols._xfer(bytes([0x11, 0x02, 0x00, 0x00, 0x00, 0x00]))
        buf = mock_dev.write.call_args[0][0]
        assert buf[:3] == bytes([0x80, 0x00, 0x0B])
        assert 0x87 in buf

    def test_xfer_cmd_with_good_response(self, ols, mock_dev):
        mock_dev.getQueueStatus.side_effect = [0, 65536, 0]
        mock_dev.read.side_effect = [b'\x00' * 65531 + b'\x11\x02\x00\x00\x00']
        result = ols._xfer_cmd(0x01, b'\x11\x11\x11\x11')
        assert result == b'\x11\x02\x00\x00\x00'

    def test_xfer_cmd_retries_on_all_ff(self, ols, mock_dev):
        vals = [0, 65536, 0, 0] * 3 + [0]
        mock_dev.getQueueStatus.side_effect = vals
        mock_dev.read.side_effect = [b'\xff' * 65536] * 3
        result = ols._xfer_cmd(0x01)
        assert result == b''
        assert mock_dev.write.call_count == 3

    def test_xfer_cmd_retry_then_success(self, ols, mock_dev):
        vals = [0, 65536, 0, 0] * 2 + [0]
        mock_dev.getQueueStatus.side_effect = vals
        mock_dev.read.side_effect = [
            b'\xff' * 65536,
            b'\x00' * 65531 + b'\x11\x02\x00\x00\x00',
        ]
        result = ols._xfer_cmd(0x01)
        assert result == b'\x11\x02\x00\x00\x00'

    def test_xfer_write_bulk(self, ols, mock_dev):
        ols._xfer_write_bulk(bytes(range(100)))
        buf = mock_dev.write.call_args[0][0]
        assert buf[:3] == bytes([0x80, 0x00, 0x0B])

    def test_xfer_write_bulk_empty(self, ols, mock_dev):
        result = ols._xfer_write_bulk(b'')
        assert result == b''

    def test_xfer_read_only(self, ols, mock_dev):
        result = ols._xfer_read_only(4)
        assert len(result) >= 4

    def test_xfer_read_only_zero(self, ols, mock_dev):
        result = ols._xfer_read_only(0)
        assert result == b''

    def test_xfer_read_only_chunked(self, ols, mock_dev):
        result = ols._xfer_read_only(32768)
        assert len(result) >= 32768

    def test_stream_command_holds_cs_across_request_and_stream(self, ols, mock_dev):
        mock_dev.getQueueStatus.side_effect = [0, 120, 0]
        mock_dev.read.side_effect = [b'\x00' * 120]
        result = ols.stream_command(b'\x55\xaa\x13\x00', 16, ack_pad=100)
        assert len(result) == 120
        buf = mock_dev.write.call_args[0][0]
        assert buf[:3] == bytes([0x80, 0x00, 0x0B])
        assert buf[-5:] == bytes([0x87, 0x80, 0x08, 0x0B, 0x87])
        assert buf.count(bytes([0x80, 0x00, 0x0B])) == 1
        assert buf.count(bytes([0x80, 0x08, 0x0B])) == 1
        payload_start = buf.index(0x31) + 3
        assert buf[payload_start:payload_start + 4] == b'\x55\xaa\x13\x00'


class TestOLSStreamPrimitives:
    """Held-CS stream transactions: write-buffer framing and CS lifecycle."""

    def test_stream_read_frames_single_0x31_command(self, ols, mock_dev):
        result = ols.stream_read(8)
        assert result == b'\x00' * 8
        buf = mock_dev.write.call_args[0][0]
        assert buf == (bytes([0x80, 0x00, 0x0B, 0x31, 0x07, 0x00])
                       + bytes([0x11]) * 8
                       + bytes([0x87, 0x80, 0x08, 0x0B, 0x87]))

    def test_stream_read_zero_returns_empty(self, ols, mock_dev):
        assert ols.stream_read(0) == b''
        mock_dev.write.assert_not_called()

    def test_stream_read_chunks_above_65536(self, ols, mock_dev):
        # > 65536 bytes must be split across multiple 0x31 commands, all under
        # one CS-low frame.
        ols.stream_read(65536 + 4)
        buf = mock_dev.write.call_args[0][0]
        assert buf[:6] == bytes([0x80, 0x00, 0x0B, 0x31, 0xFF, 0xFF])
        # Second header starts after CS-low + hdr1 + 65536 NOP bytes.
        assert buf[65542:65545] == bytes([0x31, 0x03, 0x00])
        assert buf[-5:] == bytes([0x87, 0x80, 0x08, 0x0B, 0x87])
        assert len(buf) == 3 + 3 + 65536 + 3 + 4 + 5

    def test_stream_command_begin_holds_cs_and_opens_stream(self, ols, mock_dev):
        result = ols.stream_command_begin(b'\x55\xaa\x13\x00')
        assert result == b'\x00' * 4
        assert ols._stream_open is True
        buf = mock_dev.write.call_args[0][0]
        assert buf == (bytes([0x80, 0x00, 0x0B, 0x31, 0x03, 0x00])
                       + b'\x55\xaa\x13\x00' + bytes([0x87]))

    def test_stream_command_clock_writes_0x31_nop_chunk(self, ols, mock_dev):
        result = ols.stream_command_clock(4)
        assert result == b'\x00' * 4
        buf = mock_dev.write.call_args[0][0]
        assert buf == bytes([0x31, 0x03, 0x00]) + bytes([0x11]) * 4 + bytes([0x87])

    def test_stream_command_clock_zero_writes_nothing(self, ols, mock_dev):
        assert ols.stream_command_clock(0) == b''
        mock_dev.write.assert_not_called()

    def test_stream_command_end_raises_cs(self, ols, mock_dev):
        ols._stream_open = True
        ols.stream_command_end()
        buf = mock_dev.write.call_args[0][0]
        assert buf == bytes([0x87, 0x80, 0x08, 0x0B, 0x87])
        assert ols._stream_open is False

    def test_stream_command_end_noop_when_closed(self, ols, mock_dev):
        ols._stream_open = False
        ols.stream_command_end()
        mock_dev.write.assert_not_called()

    def test_stream_command_chunks_yields_prefix_then_chunks_and_closes(
            self, ols, mock_dev):
        gen = ols.stream_command_chunks(b'\x55\xaa\x13\x00', ack_pad=4,
                                        chunk_bytes=8)
        first = next(gen)
        second = next(gen)
        assert first == b'\x00' * 8
        assert second == b'\x00' * 8
        gen.close()  # early stop -> finally raises CS
        writes = [call.args[0] for call in mock_dev.write.call_args_list]
        assert writes == [
            bytes([0x80, 0x00, 0x0B, 0x31, 0x07, 0x00])
            + b'\x55\xaa\x13\x00' + b'\xff' * 4 + bytes([0x87]),
            bytes([0x31, 0x07, 0x00]) + bytes([0x11]) * 8 + bytes([0x87]),
            bytes([0x87, 0x80, 0x08, 0x0B, 0x87]),
        ]
        assert ols._stream_open is False

    def test_stream_payload_writes_0x31_frame_and_reads_response(self, ols, mock_dev):
        payload = b'\x55\xaa\x13\x00' + b'\xff' * 20
        result = ols.stream_payload(payload)
        assert result == b'\x00' * len(payload)
        buf = mock_dev.write.call_args[0][0]
        assert buf == (bytes([0x80, 0x00, 0x0B, 0x31, 0x17, 0x00])
                       + payload + bytes([0x87, 0x80, 0x08, 0x0B, 0x87]))

    def test_stream_payload_empty_returns_empty(self, ols, mock_dev):
        assert ols.stream_payload(b'') == b''
        mock_dev.write.assert_not_called()


class TestOLSPublicAPI:
    def test_open_prefers_serial_b_endpoint(self):
        from driver import ols_spi
        mock_ft = ols_spi.ft
        mock_dev = MagicMock()
        mock_ft.createDeviceInfoList.return_value = 2
        mock_ft.listDevices.return_value = [b'AR2I5VP2A', b'AR2I5VP2B']
        mock_ft.openEx.return_value = mock_dev
        mock_dev.getDeviceInfo.return_value = {
            'description': b'Arrow USB Blaster B',
            'serial': b'AR2I5VP2B',
        }

        inst = ols_spi.OLS(speed_hz=12000000)
        inst.open()

        mock_ft.openEx.assert_called_once_with(b'AR2I5VP2B', update=False)

    def test_open_rejects_jtag_channel_a(self):
        from driver import ols_spi
        mock_ft = ols_spi.ft
        mock_dev = MagicMock()
        mock_ft.createDeviceInfoList.return_value = 2
        # The only enumerated serial is channel A (JTAG).
        mock_ft.listDevices.return_value = [b'AR2I5VP2A']
        mock_ft.open.return_value = mock_dev
        mock_ft.openEx.return_value = mock_dev
        mock_dev.getDeviceInfo.return_value = {
            'description': b'USB Blaster A',
            'serial': b'AR2I5VP2A',
        }

        inst = ols_spi.OLS(speed_hz=12000000)
        with pytest.raises(RuntimeError, match="channel B"):
            inst.open()

        # The serial candidate was skipped outright (no openEx attempt) and
        # every index-probed handle that turned out to be channel A was
        # closed again.
        mock_ft.openEx.assert_not_called()
        assert mock_dev.close.called
        assert inst.dev is None

    def test_open_raises_when_no_device_available(self):
        from driver import ols_spi
        mock_ft = ols_spi.ft
        mock_ft.createDeviceInfoList.return_value = 0
        mock_ft.listDevices.return_value = 0
        mock_ft.open.side_effect = Exception("DEVICE_NOT_OPENED")
        mock_ft.openEx.side_effect = Exception("DEVICE_NOT_OPENED")

        inst = ols_spi.OLS(speed_hz=12000000)
        with pytest.raises(RuntimeError, match="could not be opened"):
            inst.open()
        assert inst.dev is None

    def test_tx(self, ols, mock_dev):
        result = ols.tx(0x01)
        assert len(result) >= 5
        assert mock_dev.write.called

    def test_tx_returns_empty_on_failure(self, ols, mock_dev):
        vals = [0, 65536, 0, 0] * 3 + [0]
        mock_dev.getQueueStatus.side_effect = vals
        mock_dev.read.side_effect = [b'\xff' * 65536] * 3
        result = ols.tx(0x01)
        assert result == b''

    def test_bulk_write(self, ols, mock_dev):
        ols.bulk_write(bytes([0x01, 0x02]))
        assert mock_dev.write.called

    def test_tx_bytes_keeps_packet_bytes_msb_first(self, ols, mock_dev):
        ols.tx_bytes(bytes([0x55, 0xAA, 0x03, 0x42]))
        buf = mock_dev.write.call_args[0][0]
        payload_start = buf.index(0x31) + 3
        assert buf[payload_start:payload_start + 4] == bytes([0x55, 0xAA, 0x03, 0x42])

    def test_flush(self, ols, mock_dev):
        ols.flush()
        assert mock_dev.getQueueStatus.called

    def test_reset(self, ols, mock_dev):
        ols.reset()
        assert mock_dev.write.called

    def test_arm(self, ols, mock_dev):
        ols.arm()
        assert mock_dev.write.called

    def test_set_sample_count(self, ols, mock_dev):
        ols.set_sample_count(1024)
        assert mock_dev.write.called

    def test_set_sample_count_encodes_correctly(self, ols, mock_dev):
        ols.set_sample_count(0x1234)
        buf = mock_dev.write.call_args[0][0]
        assert 0x34 in buf
        assert 0x12 in buf

    def _xfer_cmd_buf(self, cmd, d0, d1, d2, d3):
        """Exact MPSSE buffer _xfer_cmd() writes for a 6-byte command."""
        return bytes([0x80, 0x00, 0x0B, 0x31, 0x05, 0x00,
                      0x11, cmd, d0, d1, d2, d3,
                      0x87, 0x80, 0x08, 0x0B, 0x87])

    def test_set_divider_encodes_le_bytes(self, ols, mock_dev):
        ols.set_divider(0x123456)
        buf = mock_dev.write.call_args[0][0]
        assert buf == self._xfer_cmd_buf(0x80, 0x56, 0x34, 0x12, 0x00)

    def test_set_trigger_mask_encodes_le_bytes(self, ols, mock_dev):
        ols.set_trigger_mask(0x1234)
        buf = mock_dev.write.call_args[0][0]
        assert buf == self._xfer_cmd_buf(0xC0, 0x34, 0x12, 0x00, 0x00)

    def test_set_trigger_value_encodes_le_bytes(self, ols, mock_dev):
        ols.set_trigger_value(0x5678)
        buf = mock_dev.write.call_args[0][0]
        assert buf == self._xfer_cmd_buf(0xC1, 0x78, 0x56, 0x00, 0x00)

    def test_set_fast_mode_encodes_flag_byte(self, ols, mock_dev):
        ols.set_fast_mode(True)
        buf = mock_dev.write.call_args[0][0]
        assert buf == self._xfer_cmd_buf(0xA8, 0x01, 0x00, 0x00, 0x00)
        ols.set_fast_mode(False)
        buf = mock_dev.write.call_args[0][0]
        assert buf == self._xfer_cmd_buf(0xA8, 0x00, 0x00, 0x00, 0x00)

    def test_set_continuous_encodes_flag_byte(self, ols, mock_dev):
        ols.set_continuous(True)
        buf = mock_dev.write.call_args[0][0]
        assert buf == self._xfer_cmd_buf(0xAA, 0x01, 0x00, 0x00, 0x00)
        ols.set_continuous(False)
        buf = mock_dev.write.call_args[0][0]
        assert buf == self._xfer_cmd_buf(0xAA, 0x00, 0x00, 0x00, 0x00)

    def test_set_ch_mode_encodes_flag_byte(self, ols, mock_dev):
        ols.set_ch_mode(True)
        buf = mock_dev.write.call_args[0][0]
        assert buf == self._xfer_cmd_buf(0xAE, 0x01, 0x00, 0x00, 0x00)
        ols.set_ch_mode(False)
        buf = mock_dev.write.call_args[0][0]
        assert buf == self._xfer_cmd_buf(0xAE, 0x00, 0x00, 0x00, 0x00)


class TestOLSChainedRead:
    def test_chained_read_nominal(self, ols, mock_dev):
        result = ols.chained_read(10)
        assert len(result) == 10

    def test_chained_read_no_dev(self, ols_no_dev):
        result = ols_no_dev.chained_read(10)
        assert result == b''

    def test_chained_read_zero(self, ols, mock_dev):
        result = ols.chained_read(0)
        assert result == b''


class TestOLSConvenience:
    def test_capture_single_no_exception(self, ols, mock_dev):
        result = ols.capture_single(nsamples=16, divider=1)
        assert len(result) > 0

    def test_capture_rolling_no_exception(self, ols, mock_dev):
        result = ols.capture_rolling(nsamples=16, divider=1)
        assert len(result) > 0


class TestSPIPacketProtocol:
    def test_parse_response_round_trip(self):
        payload = b'abc'
        frame = SYNC_RSP + bytes([0x12, 0x34]) + struct.pack('<H', len(payload))
        frame += payload + struct.pack('<H', crc16(frame[2:] + payload))
        parsed = parse_response(frame)
        assert parsed == (0x12, 0x34, payload)

    def test_parse_response_rejects_short_frame(self):
        assert parse_response(b'\xAA\x55\x00') is None

    def test_parse_response_consumes_exact_packet_length(self):
        resp1 = SYNC_RSP + bytes([0x00, 0x01]) + struct.pack('<H', 2) + b'xy'
        resp1 += struct.pack('<H', crc16(resp1[2:]))
        resp2 = SYNC_RSP + bytes([ST_OK, 0x02]) + struct.pack('<H', 0)
        resp2 += struct.pack('<H', crc16(resp2[2:]))
        buf = resp1 + resp2
        parsed1 = parse_response(buf)
        assert parsed1 == (0x00, 0x01, b'xy')
        assert parse_response(buf[len(resp1):]) == (ST_OK, 0x02, b'')

    def test_parse_response_rejects_corrupted_crc(self):
        frame = SYNC_RSP + bytes([0x12, 0x34]) + struct.pack('<H', 2) + b'xy'
        frame += struct.pack('<H', crc16(frame[2:]) ^ 0xFFFF)
        assert parse_response(frame) is None

    def test_parse_response_rejects_corrupted_payload(self):
        frame = SYNC_RSP + bytes([0x12, 0x34]) + struct.pack('<H', 2) + b'xy'
        frame += struct.pack('<H', crc16(frame[2:]))
        corrupted = frame[:6] + bytes([frame[6] ^ 0x01]) + frame[7:]
        assert parse_response(corrupted) is None

    def test_crc16_known_check_vector(self):
        # Standard CRC-16/MODBUS (reflected poly 0xA001, init 0xFFFF) check
        # value for the ASCII string '123456789'.
        assert crc16(b'123456789') == 0x4B37

    def test_transaction_returns_parsed_response_and_increments_seq(self):
        class FakeSPI:
            def __init__(self):
                self.speed_hz = 30_000_000
                self.request = None

            def tx_bytes(self, request):
                self.request = bytes(request)
                seq = request[3]
                payload = b'ok'
                resp = (SYNC_RSP + bytes([ST_OK, seq])
                        + struct.pack('<H', len(payload)) + payload)
                resp += struct.pack('<H', crc16(resp[2:]))
                return b'\xff' + resp

            def tx_read(self, _):
                return b''

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        result = pkt.transaction(0x01, b'')
        assert result == (ST_OK, 0x00, b'ok')
        assert fake.request.startswith(SYNC_REQ + bytes([0x01]))
        # The next transaction carries the next seq byte.
        result2 = pkt.transaction(0x01, b'')
        assert result2 == (ST_OK, 0x01, b'ok')

    def test_transaction_poll_loop_skips_wrong_seq_and_finds_response(self):
        class FakeSPI:
            def __init__(self):
                self.tx_read_calls = 0

            def tx_bytes(self, _):
                return b''

            def tx_read(self, n):
                self.tx_read_calls += 1

                def frame(seq):
                    resp = (SYNC_RSP + bytes([ST_OK, seq])
                            + struct.pack('<H', 2) + b'ok')
                    resp += struct.pack('<H', crc16(resp[2:]))
                    return resp

                # Stale response for a different seq, then the live one.
                return b'\x00' + frame(0xAB) + frame(0x00)

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        result = pkt.transaction(0x01, b'', timeout=0.01)
        assert result == (ST_OK, 0x00, b'ok')
        assert fake.tx_read_calls == 1

    def test_transaction_returns_none_without_response(self):
        class FakeSPI:
            def __init__(self):
                self.tx_read_calls = 0

            def tx_bytes(self, _):
                return b''

            def tx_read(self, _):
                self.tx_read_calls += 1
                return b''

        pkt = SPIDevice(FakeSPI())
        assert pkt.transaction(0x01, b'', timeout=0.01) is None

    def test_start_stream_read_parses_ack_and_returns_stream_data(self):
        class FakeSPI:
            def __init__(self):
                self.speed_hz = 30_000_000
                self.request = None
                self.tx_read_calls = 0
                self.n_bytes = 0

            def stream_command(self, request, n_bytes, ack_pad=96, stop_evt=None):
                self.request = request
                self.n_bytes = n_bytes
                seq = request[3]
                payload = struct.pack('<II', 0x12345678, 0x00000100)
                resp = (SYNC_RSP + bytes([ST_STREAM_ACTIVE, seq])
                        + struct.pack('<H', len(payload)) + payload)
                resp += struct.pack('<H', crc16(resp[2:]))
                guard = bytearray(b'\xff' * 2)
                stream = bytearray(range(n_bytes))
                return bytes(guard) + resp + bytes(stream)

            def tx_read(self, n):
                self.tx_read_calls += 1
                return b''

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        producer, oldest, data = pkt.start_stream_read(0x80, 16)
        assert producer == 0x12345678
        assert oldest == 0x100
        assert data == bytes(range(16))
        assert fake.n_bytes == 16
        assert fake.request.startswith(SYNC_REQ + bytes([CMD_START_RAW_STREAM]))
        assert fake.tx_read_calls == 0

    def test_start_stream_read_keeps_sample_boundary_after_shifted_ack(self):
        class FakeSPI:
            speed_hz = 30_000_000
            def stream_command(self, request, n_bytes, ack_pad=96, stop_evt=None):
                seq = request[3]
                payload = struct.pack('<II', 0x12345678, 0x00000100)
                resp = (SYNC_RSP + bytes([ST_STREAM_ACTIVE, seq])
                        + struct.pack('<H', len(payload)) + payload)
                resp += struct.pack('<H', crc16(resp[2:]))
                guard = bytearray(b'\xff' * 3)
                stream = bytearray(range(n_bytes))
                return bytes(guard) + resp + bytes(stream)

        pkt = SPIDevice(FakeSPI())
        producer, oldest, data = pkt.start_stream_read(0x80, 16)
        assert producer == 0x12345678
        assert oldest == 0x100
        assert data == bytes(range(16))

    def test_start_raw_stream_read_parses_ack_and_returns_samples(self):
        class FakeSPI:
            def __init__(self):
                self.speed_hz = 30_000_000
                self.request = None
                self.n_bytes = 0

            def stream_command(self, request, n_bytes, ack_pad=96, stop_evt=None):
                self.request = request
                self.n_bytes = n_bytes
                seq = request[3]
                payload = struct.pack('<II', 0x12345678, 0x00000100)
                resp = (SYNC_RSP + bytes([ST_STREAM_ACTIVE, seq])
                        + struct.pack('<H', len(payload)) + payload)
                resp += struct.pack('<H', crc16(resp[2:]))
                guard = bytearray(b'\xff' * 2)
                stream = bytearray(range(n_bytes))
                return bytes(guard) + resp + bytes(stream)

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        producer, oldest, data = pkt.start_raw_stream_read(0x80, 8)
        assert producer == 0x12345678
        assert oldest == 0x100
        assert data == bytes(range(16))
        assert fake.n_bytes == 16
        assert fake.request.startswith(SYNC_REQ + bytes([CMD_START_RAW_STREAM]))

    def test_start_raw_stream_read_late_ack_and_capped_transfers(
            self, monkeypatch):
        """An ACK past the request transfer is hunted in 16-byte steps (and
        may arrive split across them); the samples are then clocked in
        transfers of at most RAW_STREAM_CLOCK_BYTES."""
        import driver.spi_protocol as sp
        monkeypatch.setattr(sp, "RAW_STREAM_CLOCK_BYTES", 8)

        class LateAckSPI:
            def __init__(self):
                self.clock_calls = []
                self.body = b""
                self.pos = 0

            def stream_command_begin(self, request, stop_evt=None):
                seq = request[3]
                payload = struct.pack('<II', 7, 3)
                resp = (SYNC_RSP + bytes([ST_STREAM_ACTIVE, seq])
                        + struct.pack('<H', len(payload)) + payload)
                resp += struct.pack('<H', crc16(resp[2:]))
                # The ACK starts 10 bytes before the end of the request
                # transfer, so its 8-byte header is there but not all of its
                # payload.
                lead = len(request) - 10
                self.body = b'\xff' * lead + resp + bytes(range(20))
                self.pos = len(request)
                return self.body[:len(request)]

            def stream_command_clock(self, n_bytes, stop_evt=None):
                self.clock_calls.append(n_bytes)
                out = self.body[self.pos:self.pos + n_bytes]
                self.pos += n_bytes
                return out + b'\x00' * (n_bytes - len(out))

            def stream_command_end(self):
                pass

        fake = LateAckSPI()
        producer, oldest, data = SPIDevice(fake).start_raw_stream_read(0, 10)
        assert (producer, oldest) == (7, 3)
        assert data == bytes(range(20))
        # one 16-byte hunt step completes the 16-byte ACK (and brings 10 data
        # bytes), then the other 10 data bytes in transfers capped at 8
        assert fake.clock_calls == [16, 8, 2]

    def test_start_raw_stream_read_precise_path_starts_data_at_ack_end(self):
        class FakeSPI:
            def __init__(self):
                self.speed_hz = 30_000_000
                self.request = None
                self.pos = 0
                self.closed = False
                self.clock_calls = []
                self.body = None

            def stream_command_begin(self, request, stop_evt=None):
                self.request = bytes(request)
                seq = request[3]
                payload = struct.pack('<II', 0x12345678, 0x00000100)
                resp = (SYNC_RSP + bytes([ST_STREAM_ACTIVE, seq])
                        + struct.pack('<H', len(payload)) + payload)
                resp += struct.pack('<H', crc16(resp[2:]))
                # Stream bytes start immediately after the ack, not at any
                # fixed request+ack_pad boundary.
                self.body = b'\xff\xff' + resp + bytes(range(16))
                out = self.body[:len(request)]
                self.pos = len(request)
                return out

            def stream_command_clock(self, n_bytes, stop_evt=None):
                self.clock_calls.append(n_bytes)
                out = self.body[self.pos:self.pos + n_bytes]
                self.pos += len(out)
                if len(out) < n_bytes:
                    out += b'\x00' * (n_bytes - len(out))
                    self.pos += n_bytes - len(out)
                return out

            def stream_command_end(self):
                self.closed = True

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        producer, oldest, data = pkt.start_raw_stream_read(0x80, 8)
        assert producer == 0x12345678
        assert oldest == 0x100
        assert data == bytes(range(16))
        assert fake.request.startswith(SYNC_REQ + bytes([CMD_START_RAW_STREAM]))
        assert fake.closed is True
        # The first ACK-hunt bytes ride in the request transfer as 0x11 idle
        # bytes; this ACK and its data all fit there, so nothing more is
        # clocked.
        from driver.spi_protocol import RAW_STREAM_FIRST_HUNT_BYTES
        assert fake.request.endswith(b"\x11" * RAW_STREAM_FIRST_HUNT_BYTES)
        assert fake.clock_calls == []

    class FakeChunkSPI:
        """Fake transport implementing the chunked RLE stream primitive.

        Mirrors the hardware wire layout: a few leading guard bytes, the packet
        ack, then the RLE stream data IMMEDIATELY after the ack (``pre_data`` can
        inject guard/idle words between the ack and the first run to exercise the
        decoder's leading-skip). The whole byte sequence is yielded as a first
        ``len(request)+ack_pad`` prefix (so data straddles the prefix boundary,
        as it does on real hardware) then ``chunk_size`` slices, followed by
        0x0000 idle filler (what the FPGA sends while starved / after it stops).
        """

        def __init__(self, stream_bytes, chunk_size=4, idle_after=True,
                     pre_data=b''):
            self.speed_hz = 30_000_000
            self.stream_bytes = bytes(stream_bytes)
            self.chunk_size = chunk_size
            self.idle_after = idle_after
            self.pre_data = bytes(pre_data)
            self.request = None
            self.data_chunks = 0
            self.closed = False

        def stream_command_chunks(self, request, ack_pad=96, chunk_bytes=4096,
                                  stop_evt=None, merge_first_chunk=False):
            self.request = bytes(request)
            seq = request[3]
            payload = struct.pack('<II', 0x12345678, 0x00000100)
            resp = (SYNC_RSP + bytes([ST_STREAM_ACTIVE, seq])
                    + struct.pack('<H', len(payload)) + payload)
            resp += struct.pack('<H', crc16(resp[2:]))
            # Contiguous body: 2 leading guard bytes, ack, optional pre-data,
            # then the RLE stream. Idle 0x0000 filler pads the tail.
            body = (b'\xff\xff' + resp + self.pre_data + self.stream_bytes)
            prefix_len = len(request) + ack_pad
            tail = (b'\x00\x00' * 2048) if self.idle_after else b''
            full = body + tail
            if len(full) < prefix_len:
                full = full + b'\x00\x00' * ((prefix_len - len(full) + 1) // 2)
            try:
                yield full[:prefix_len]
                pos = prefix_len
                while pos < len(full):
                    if stop_evt is not None and stop_evt.is_set():
                        return
                    self.data_chunks += 1
                    yield full[pos:pos + self.chunk_size]
                    pos += self.chunk_size
            finally:
                self.closed = True

    def test_start_rle_stream_read_parses_ack_and_decodes_samples(self):
        fake = self.FakeChunkSPI(struct.pack('<4H', 3, 0x1234, 5, 0x5678),
                                 chunk_size=4)
        pkt = SPIDevice(fake)
        producer, oldest, data = pkt.start_rle_stream_read(0x80, 8)
        assert producer == 0x12345678
        assert oldest == 0x100
        assert data == (b'\x34\x12' * 3) + (b'\x78\x56' * 5)
        assert fake.request.startswith(SYNC_REQ + bytes([CMD_START_RAW_STREAM]))
        # Data may already straddle the prefix buffer, so the decoder can stop
        # without needing all post-prefix chunks; it must still close the
        # transaction before draining the idle filler tail.
        assert fake.data_chunks <= 2
        assert fake.closed is True

    def test_start_rle_stream_read_handles_pairs_split_across_chunks(self):
        # 3-byte chunks split every (count, value) pair across a boundary.
        fake = self.FakeChunkSPI(struct.pack('<4H', 3, 0x1234, 5, 0x5678),
                                 chunk_size=3)
        pkt = SPIDevice(fake)
        producer, oldest, data = pkt.start_rle_stream_read(0x80, 8)
        assert data == (b'\x34\x12' * 3) + (b'\x78\x56' * 5)
        assert fake.closed is True

    def test_start_rle_stream_read_skips_idle_filler_words(self):
        # 0x0000 idle-filler words (inserted by the FPGA when it starves the
        # wire between runs) appear before and between real pairs and must be
        # skipped. Use a 2-byte chunk so idles also straddle chunk boundaries.
        stream = (struct.pack('<H', 0)          # leading idle
                  + struct.pack('<2H', 3, 0x1234)
                  + struct.pack('<H', 0) * 2    # two idles between pairs
                  + struct.pack('<2H', 5, 0x5678))
        fake = self.FakeChunkSPI(stream, chunk_size=2)
        pkt = SPIDevice(fake)
        producer, oldest, data = pkt.start_rle_stream_read(0x80, 8)
        assert data == (b'\x34\x12' * 3) + (b'\x78\x56' * 5)
        assert fake.closed is True

    def test_start_rle_stream_read_rejects_decode_overrun(self):
        # Leading impossible counts (> sample_count) are treated as boundary
        # guard noise, so use a valid first run followed by an oversized second
        # run to exercise a real decode overrun.
        fake = self.FakeChunkSPI(
            struct.pack('<4H', 3, 0x1234, 6, 0x5678),
            chunk_size=4,
        )
        pkt = SPIDevice(fake)
        with pytest.raises(RuntimeError, match="decoded past requested sample count"):
            pkt.start_rle_stream_read(0x80, 8)

    def test_start_rle_stream_read_raises_on_truncated_stream(self):
        # Stream ends (no idle tail) before the requested 8 samples decode.
        fake = self.FakeChunkSPI(struct.pack('<2H', 3, 0x1234), chunk_size=4,
                                 idle_after=False)
        pkt = SPIDevice(fake)
        with pytest.raises(RuntimeError, match="truncated"):
            pkt.start_rle_stream_read(0x80, 8)

    def test_start_rle_stream_read_returns_partial_when_stop_is_set(self):
        # A short read is acceptable if the caller has already requested stop.
        fake = self.FakeChunkSPI(struct.pack('<2H', 3, 0x1234), chunk_size=4,
                                 idle_after=False)
        pkt = SPIDevice(fake)
        stop_evt = type("StopEvt", (), {"is_set": lambda self: True})()
        producer, oldest, data = pkt.start_rle_stream_read(0x80, 8, stop_evt=stop_evt)
        assert producer == 0x12345678
        assert oldest == 0x100
        assert data == b'\x34\x12' * 3
        assert fake.closed is True

    def test_start_rle_stream_read_fixed_fallback_without_chunks(self):
        class FakeSPI:
            def __init__(self):
                self.speed_hz = 30_000_000
                self.request = None
                self.n_bytes = 0

            def stream_command(self, request, n_bytes, ack_pad=96, stop_evt=None):
                self.request = request
                self.n_bytes = n_bytes
                seq = request[3]
                payload = struct.pack('<II', 0x12345678, 0x00000100)
                resp = (SYNC_RSP + bytes([ST_STREAM_ACTIVE, seq])
                        + struct.pack('<H', len(payload)) + payload)
                resp += struct.pack('<H', crc16(resp[2:]))
                guard = bytearray(b'\xff' * (len(request) + ack_pad))
                guard[2:2 + len(resp)] = resp
                rle_words = struct.pack('<4H', 3, 0x1234, 5, 0x5678)
                return bytes(guard) + rle_words

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        producer, oldest, data = pkt.start_rle_stream_read(0x80, 8)
        assert producer == 0x12345678
        assert oldest == 0x100
        assert data == (b'\x34\x12' * 3) + (b'\x78\x56' * 5)
        # Fixed path budgets worst-case 4 bytes/sample plus ack/guard margin.
        assert fake.n_bytes >= 8 * 4
        assert fake.request.startswith(SYNC_REQ + bytes([CMD_START_RAW_STREAM]))

    def test_start_rle_stream_read_fixed_fallback_returns_partial_on_stop(self):
        class FakeSPI:
            def __init__(self):
                self.speed_hz = 30_000_000

            def stream_command(self, request, n_bytes, ack_pad=96, stop_evt=None):
                seq = request[3]
                payload = struct.pack('<II', 0x12345678, 0x00000100)
                resp = (SYNC_RSP + bytes([ST_STREAM_ACTIVE, seq])
                        + struct.pack('<H', len(payload)) + payload)
                resp += struct.pack('<H', crc16(resp[2:]))
                guard = bytearray(b'\xff' * (len(request) + ack_pad))
                guard[2:2 + len(resp)] = resp
                return bytes(guard) + struct.pack('<2H', 3, 0x1234)

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        stop_evt = type("StopEvt", (), {"is_set": lambda self: True})()
        producer, oldest, data = pkt.start_rle_stream_read(0x80, 8, stop_evt=stop_evt)
        assert producer == 0x12345678
        assert oldest == 0x100
        assert data == b'\x34\x12' * 3

    def test_start_rle_stream_read_splits_large_requests_below_rle_counter_limit(
            self, monkeypatch):
        monkeypatch.setattr("driver.spi_protocol.MAX_RLE_STREAM_SAMPLES",
                            LEGACY_RLE_STREAM_SAMPLES)
        class FakeSPI:
            def __init__(self):
                self.speed_hz = 30_000_000
                self.requests = []

            def stream_command_chunks(self, request, ack_pad=96, stop_evt=None,
                                      chunk_bytes=4096, merge_first_chunk=False):
                self.requests.append(request)
                sample_count = struct.unpack('<I', request[10:14])[0]
                seq = request[3]
                payload = struct.pack('<II', 0x12345678, 0x00000100)
                resp = (SYNC_RSP + bytes([ST_STREAM_ACTIVE, seq])
                        + struct.pack('<H', len(payload)) + payload)
                resp += struct.pack('<H', crc16(resp[2:]))
                body = struct.pack('<H', sample_count) + struct.pack('<H', 0x1234)
                yield (b'\xff' * (len(request) + ack_pad)) + resp + body

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        sample_count = LEGACY_RLE_STREAM_SAMPLES + 177
        producer, oldest, data = pkt.start_rle_stream_read(0x80, sample_count)
        assert producer == 0x12345678
        assert oldest == 0x100
        assert data == b'\x34\x12' * sample_count
        assert len(fake.requests) == 2
        assert [struct.unpack('<I', req[10:14])[0] for req in fake.requests] == [
            LEGACY_RLE_STREAM_SAMPLES, 177
        ]

    def test_transaction_raw_uses_stream_command_when_available(self):
        class FakeSPI:
            def __init__(self):
                self.speed_hz = 30_000_000
                self.request = None
                self.read_n = None
                self.ack_pad = None
                self.tx_bytes_called = False
                self.tx_read_called = False

            def stream_command(self, request, n_bytes, ack_pad=96, stop_evt=None):
                self.request = request
                self.read_n = n_bytes
                self.ack_pad = ack_pad
                seq = request[3]
                payload = bytes(range(16))
                resp = (SYNC_RSP + bytes([ST_OK, seq])
                        + struct.pack('<H', len(payload)) + payload)
                resp += struct.pack('<H', crc16(resp[2:]))
                return (b'\xff' * (len(request) + ack_pad)) + resp + (b'\xff' * 8)

            def tx_bytes(self, _):
                self.tx_bytes_called = True
                return b''

            def tx_read(self, _):
                self.tx_read_called = True
                return b''

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        result = pkt._transaction_raw(0x12, b'\x01\x02\x03\x04', read_extra=40)
        assert result == (ST_OK, 0x00, bytes(range(16)))
        assert fake.request.startswith(SYNC_REQ + b'\x12')
        assert fake.read_n == 168
        assert fake.ack_pad == 64
        assert fake.tx_bytes_called is False
        assert fake.tx_read_called is False

    def test_transaction_raw_falls_back_to_polled_read_path(self):
        class FakeSPI:
            def __init__(self):
                self.tx_read_calls = 0

            def tx_bytes(self, request):
                seq = request[3]
                payload = b'xyz'
                resp = (SYNC_RSP + bytes([ST_OK, seq])
                        + struct.pack('<H', len(payload)) + payload)
                resp += struct.pack('<H', crc16(resp[2:]))
                self.response = b'\xff' + resp
                return b''

            def tx_read(self, _):
                self.tx_read_calls += 1
                return self.response if self.tx_read_calls == 1 else b''

        pkt = SPIDevice(FakeSPI())
        result = pkt._transaction_raw(0x12, b'', read_extra=8, timeout=0.01)
        assert result == (ST_OK, 0x00, b'xyz')

    def test_start_stream_read_compressed_raises(self):
        pkt = SPIDevice(object())
        with pytest.raises(RuntimeError, match="no longer supported"):
            pkt.start_stream_read_compressed(0x80, 1024)

    def test_read_capture_blocks_batches_requests_under_one_transaction(self):
        class FakeSPI:
            def __init__(self):
                self.payloads = []
                self.single_reads = []

            def stream_payload(self, payload, stop_evt=None):
                self.payloads.append(bytes(payload))
                out = bytearray()
                # Answer each embedded CMD_READ_CAPTURE request with a
                # 1024-byte block derived from the request address.
                idx = payload.find(SYNC_REQ)
                while idx >= 0:
                    seq = payload[idx + 3]
                    addr = struct.unpack('<I', payload[idx + 6:idx + 10])[0]
                    block = bytes([(addr // 1024) & 0xFF]) * 1024
                    resp = (SYNC_RSP + bytes([ST_OK, seq])
                            + struct.pack('<H', 1024) + block)
                    resp += struct.pack('<H', crc16(resp[2:]))
                    out += b'\xff' * 166 + resp
                    idx = payload.find(SYNC_REQ, idx + 12)
                return bytes(out)

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        addrs = [0, 1024, 2048, 3072]
        blocks = pkt.read_capture_blocks(addrs)

        assert len(fake.payloads) == 1          # one CS-held transaction
        assert len(blocks) == 4
        for i, blk in enumerate(blocks):
            assert len(blk) == 1024
            assert blk == bytes([i]) * 1024

    def test_read_capture_blocks_batches_variable_length_compressed_packets(self):
        class FakeSPI:
            def __init__(self):
                self.payloads = []

            def stream_payload(self, payload, stop_evt=None):
                self.payloads.append(bytes(payload))
                out = bytearray()
                idx = payload.find(SYNC_REQ)
                block_num = 0
                while idx >= 0:
                    seq = payload[idx + 3]
                    pl = bytes([0x40 + block_num]) * (12 + block_num * 4)
                    resp = (SYNC_RSP + bytes([ST_OK, seq])
                            + struct.pack('<H', len(pl)) + pl)
                    resp += struct.pack('<H', crc16(resp[2:]))
                    out += b'\xff' * 166 + resp
                    idx = payload.find(SYNC_REQ, idx + 12)
                    block_num += 1
                return bytes(out)

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        blocks = pkt.read_capture_blocks([0, 1024], compressed=True)

        assert len(fake.payloads) == 1
        assert blocks == [bytes([0x40]) * 12, bytes([0x41]) * 16]

    def test_read_capture_blocks_retries_missing_block_individually(self):
        class FakeSPI:
            def __init__(self):
                self.stream_command_calls = 0

            def stream_payload(self, payload, stop_evt=None):
                out = bytearray()
                first = True
                idx = payload.find(SYNC_REQ)
                while idx >= 0:
                    seq = payload[idx + 3]
                    if first:
                        # Drop the first block's response (simulated CRC hit).
                        first = False
                    else:
                        resp = (SYNC_RSP + bytes([ST_OK, seq])
                                + struct.pack('<H', 1024) + b'\x22' * 1024)
                        resp += struct.pack('<H', crc16(resp[2:]))
                        out += b'\xff' * 166 + resp
                    idx = payload.find(SYNC_REQ, idx + 12)
                return bytes(out)

            def stream_command(self, request, n_bytes, ack_pad=96, stop_evt=None):
                # Single-block retry path (read_capture_block).
                self.stream_command_calls += 1
                seq = request[3]
                resp = (SYNC_RSP + bytes([ST_OK, seq])
                        + struct.pack('<H', 1024) + b'\x11' * 1024)
                resp += struct.pack('<H', crc16(resp[2:]))
                return b'\xff' * len(request) + resp + b'\xff' * 32

        fake = FakeSPI()
        pkt = SPIDevice(fake)
        blocks = pkt.read_capture_blocks([0, 1024])

        assert fake.stream_command_calls == 1
        assert blocks[0] == b'\x11' * 1024      # recovered via retry
        assert blocks[1] == b'\x22' * 1024

@pytest.fixture(autouse=True)
def _stream_mechanics_without_read_lead(monkeypatch):
    """These tests exercise stream framing/decoding, not the FPGA's duplicated
    first SDRAM word; run them with the read lead switched off (the lead rule
    itself is covered by test_sdram_read_lead.py)."""
    import driver.spi_protocol as _proto
    monkeypatch.setattr(_proto, "SDRAM_READ_LEAD_WORDS", 0)
    monkeypatch.setattr(_proto, "RLE_STREAM_TAIL_GUARD", 0)
