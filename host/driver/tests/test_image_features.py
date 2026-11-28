"""FPGA image identity (CMD_GET_METADATA bytes 10/11) and what follows from it.

The host compensations for the SDRAM read timing (lead words) and the RLE
stream flush (tail guard) follow the flashed image instead of constants, and
the continuous-mode dropped-sample counter is only trusted when the image says
it has one.
"""
import logging
from unittest.mock import MagicMock

import pytest

import driver.ols_spi_device as dev_mod
import driver.spi_protocol as proto
from driver.ols_spi_device import OLSDeviceSPI
from driver.spi_protocol import ST_OK

OLD_10_BYTE = bytes([0x10, 0x10, 0x00, 0xF0, 0x01, 0xD0, 0x0E, 0x03, 0x00, 0x0F])
NEW_12_BYTE = OLD_10_BYTE + bytes([0x3F, 0x04])


def _with_features(features, generation=4):
    return OLD_10_BYTE + bytes([features, generation])


@pytest.fixture()
def restore_compensations(monkeypatch):
    """set_image_compensations rebinds module globals; undo it after the test."""
    monkeypatch.setattr(proto, "SDRAM_READ_LEAD_WORDS", proto.SDRAM_READ_LEAD_WORDS)
    monkeypatch.setattr(proto, "RLE_STREAM_TAIL_GUARD", proto.RLE_STREAM_TAIL_GUARD)
    monkeypatch.setattr(proto, "MAX_RLE_STREAM_SAMPLES", proto.MAX_RLE_STREAM_SAMPLES)
    monkeypatch.setattr(dev_mod, "SDRAM_READ_LEAD_WORDS", dev_mod.SDRAM_READ_LEAD_WORDS)
    monkeypatch.delenv("OLS_SDRAM_READ_LEAD_WORDS", raising=False)
    monkeypatch.delenv("OLS_RLE_STREAM_TAIL_GUARD", raising=False)


def _device():
    dev = OLSDeviceSPI()
    dev.spi = MagicMock()
    dev.pkt = MagicMock()
    return dev


def test_defaults_are_the_known_new_image():
    assert proto.SDRAM_READ_LEAD_WORDS == 0
    assert proto.RLE_STREAM_TAIL_GUARD == 0


def test_metadata_parsing_old_and_new():
    assert proto.image_features_from_metadata(OLD_10_BYTE) == (0, 0)
    assert proto.image_features_from_metadata(b"") == (0, 0)
    assert proto.image_features_from_metadata(NEW_12_BYTE) == (4, 0x3F)
    assert proto.image_features_from_metadata(_with_features(0x05, 7)) == (7, 0x05)


@pytest.mark.parametrize("meta,expected", [
    (OLD_10_BYTE, (1, 1)),                 # predates both fixes
    (b"", (1, 1)),
    (NEW_12_BYTE, (0, 0)),                 # this image: true reads, flush fixed
    (_with_features(0x01), (0, 1)),        # read timing fixed, RLE flush not
    (_with_features(0x04), (1, 0)),        # RLE flush fixed, old read timing
    (_with_features(0x1E), (1, 0)),        # bit0 clear => old read timing
    (_with_features(0x1B), (0, 1)),        # bit2 clear => keep the tail guard
])
def test_compensations_follow_the_image(meta, expected):
    assert proto.image_compensations(meta) == expected


def test_new_image_metadata_sets_zero_compensations_and_flags(
        restore_compensations, caplog):
    dev = _device()
    # start from the opposite values to prove they are replaced
    dev_mod.set_image_compensations(1, 1)
    with caplog.at_level(logging.WARNING, logger="ols_spi_device"):
        assert dev.apply_image_metadata(NEW_12_BYTE) == (0, 0)
    assert proto.SDRAM_READ_LEAD_WORDS == 0 == dev_mod.SDRAM_READ_LEAD_WORDS
    assert proto.RLE_STREAM_TAIL_GUARD == 0
    assert dev.image_generation == 4 and dev.image_features == 0x3F
    assert dev.has_true_read_data and dev.has_drop_counter
    assert dev.rle_flush_fixed and dev.continuous_no_host_loss
    assert dev.narrow_no_loss and dev.gen_capture_unlimited
    assert not dev.narrow_lanes                   # generation 4 packs one channel
    assert not caplog.records                     # no warning on a current image


def test_generation_5_metadata_reports_multi_channel_narrow(restore_compensations):
    dev = _device()
    assert dev.apply_image_metadata(_with_features(0xBF, generation=5)) == (0, 0)
    assert dev.image_generation == 5 and dev.narrow_lanes
    # bit 6 stays the host's chained-delta flag, independent of bit 7
    assert not (dev.image_features & proto.IMAGE_FEATURE_DELTA_CHAINED)


@pytest.mark.parametrize("lanes, words", [(1, 1.25e6), (2, 2.5e6), (4, 5e6), (8, 10e6)])
def test_ring_word_rate_counts_packed_narrow_words(lanes, words):
    from driver.wire_format import narrow_digital_flags
    dev = _device()
    dev._raw_flags = 0
    assert dev.ring_words_per_second(20e6) == 20e6
    dev._raw_flags = narrow_digital_flags(0, lanes=lanes)
    assert dev.ring_words_per_second(20e6) == words


def test_old_image_metadata_sets_lead_and_guard_and_warns_once(
        restore_compensations, caplog):
    dev = _device()
    with caplog.at_level(logging.WARNING, logger="ols_spi_device"):
        assert dev.apply_image_metadata(OLD_10_BYTE) == (1, 1)
    assert proto.SDRAM_READ_LEAD_WORDS == 1 == dev_mod.SDRAM_READ_LEAD_WORDS
    assert proto.RLE_STREAM_TAIL_GUARD == 1
    assert dev.image_generation == 0 and dev.image_features == 0
    assert not dev.has_true_read_data and not dev.has_drop_counter
    assert not dev.rle_flush_fixed
    warnings = [r for r in caplog.records if "read-timing fix" in r.getMessage()]
    assert len(warnings) == 1
    # the planner and the packet layer now use the old-image lead of 1
    assert dev_mod.plan_range_block(0, 1000) == (0, 1, 511)


def test_environment_override_pins_values(restore_compensations, monkeypatch, caplog):
    monkeypatch.setenv("OLS_SDRAM_READ_LEAD_WORDS", "0")
    monkeypatch.setenv("OLS_RLE_STREAM_TAIL_GUARD", "1")
    dev = _device()
    with caplog.at_level(logging.WARNING, logger="ols_spi_device"):
        assert dev.apply_image_metadata(OLD_10_BYTE) == (0, 1)
    assert not caplog.records


def test_detect_image_features_reads_metadata(restore_compensations):
    dev = _device()
    dev.pkt.transaction.return_value = (ST_OK, 0, NEW_12_BYTE)
    dev._detect_image_features()
    assert dev.image_generation == 4 and dev.has_drop_counter
    # a failed/short metadata read leaves the previous values alone
    dev.pkt.transaction.return_value = None
    dev._detect_image_features()
    assert dev.image_generation == 4


def test_gen_capture_unlimited_needs_its_bit(restore_compensations):
    dev = _device()
    assert not dev.gen_capture_unlimited            # default: unknown image
    dev.apply_image_metadata(_with_features(0x1F, 3))   # generation 3 image
    assert not dev.gen_capture_unlimited
    dev.apply_image_metadata(_with_features(0x3F, 4))   # generation 4 image
    assert dev.gen_capture_unlimited


def test_dropped_sample_counter_unknown_without_the_feature_bit():
    dev = _device()
    dev.image_features = 0x1D                      # bit1 clear
    assert dev.read_dropped_samples() is None
    assert dev.dropped_samples is None
    assert dev._poll_dropped_samples() is None
    dev.pkt.read_register.assert_not_called()


def test_dropped_sample_counter_reads_register_0x60():
    dev = _device()
    dev.image_features = 0x02
    dev.pkt.read_register.return_value = 0
    assert dev.read_dropped_samples() == 0         # a real zero, not unknown
    dev.pkt.read_register.assert_called_with(proto.REG_DROPPED_SAMPLES)
    assert proto.REG_DROPPED_SAMPLES == 0x60
    dev.pkt.read_register.return_value = 0x1FFFF   # only bits 15:0 are the counter
    assert dev.read_dropped_samples() == 0xFFFF
    dev.pkt.read_register.return_value = -1        # failed register read
    assert dev.read_dropped_samples() is None
    assert dev.dropped_samples == 0xFFFF           # last good value is kept


def test_poll_is_rate_limited():
    dev = _device()
    dev.image_features = 0x02
    dev.pkt.read_register.return_value = 5
    assert dev._poll_dropped_samples(min_interval=60) == 5
    dev.pkt.read_register.return_value = 9
    assert dev._poll_dropped_samples(min_interval=60) == 5     # cached
    assert dev._poll_dropped_samples(min_interval=0) == 9


def test_first_poll_reads_even_just_after_boot(monkeypatch):
    """time.monotonic() counts from boot on Linux: 5 s of uptime must not
    make the first poll look as recent as the 60 s rate limit."""
    monkeypatch.setattr(dev_mod.time, "monotonic", lambda: 5.0)
    dev = _device()
    dev.image_features = 0x02
    dev.pkt.read_register.return_value = 5
    assert dev._poll_dropped_samples(min_interval=60) == 5


class _Stop:
    def __init__(self, values):
        self.values = iter(values)

    def is_set(self):
        return next(self.values, True)

    def wait(self, timeout):
        return self.is_set()


def _stream_timings(features, counter):
    dev = _device()
    dev.image_features = features
    dev._ensure_open = MagicMock()
    dev._write_capture_config = MagicMock()
    dev.set_debug_ch0 = MagicMock()
    dev.pkt.arm_capture.return_value = ST_OK
    dev.pkt.write_register.return_value = True
    dev.pkt.get_status.return_value = {
        "producer_index": 8, "oldest_index": 0, "overrun_count": 0}
    dev.pkt.read_register.return_value = counter
    dev.read_capture_range = MagicMock(return_value=b"\x34\x12" * 4)
    items = list(dev.stream_ring_capture(
        1_000_000, 4, _Stop([False, False, False]), include_cursor=True,
        fetch_multiplier=1))
    return dev, [item[5] for item in items]


def test_live_stream_reports_dropped_samples_per_chunk():
    dev, timings = _stream_timings(0x1F, 123)
    assert timings and all(t["dropped_samples"] == 123 for t in timings)
    assert dev.dropped_samples == 123


def test_live_stream_reports_unknown_when_image_has_no_counter():
    dev, timings = _stream_timings(0x00, 123)
    assert timings and all(t["dropped_samples"] is None for t in timings)
    assert dev.dropped_samples is None


def test_block_latency_hint_failure_does_not_break_metadata_adoption(
        restore_compensations):
    """note_block_latency is an optimisation hint on the packet layer; an old
    or stubbed packet object without it must not abort open()."""
    dev = _device()
    dev.pkt.note_block_latency.side_effect = RuntimeError("no latency tracker")
    assert dev.image_features == 0

    assert dev.apply_image_metadata(NEW_12_BYTE) == (0, 0)
    assert dev.continuous_no_host_loss
    dev.pkt.note_block_latency.assert_called_once_with(252)


def test_polled_dropped_samples_keeps_the_cached_value_when_the_read_fails():
    dev = _device()
    dev.image_features = proto.IMAGE_FEATURE_DROP_COUNTER
    dev._dropped_samples = None
    dev.read_dropped_samples = MagicMock(side_effect=RuntimeError("spi error"))
    assert dev._poll_dropped_samples(min_interval=0) is None

    dev._dropped_samples = 7
    assert dev._poll_dropped_samples(min_interval=0) == 7


def test_gen_capture_status_is_none_when_the_status_read_raises():
    dev = _device()
    dev.pkt.transaction.side_effect = RuntimeError("link down")
    assert dev._note_gen_capture_status() is None
    assert dev.last_gen_capture_error is None


def test_read_compensation_active_follows_the_effective_lead(
        restore_compensations, monkeypatch):
    """The Device page warns from this flag, so it must report the value the
    host is really using, not the image generation."""
    dev = _device()
    assert dev.read_compensation_active is False        # current image

    dev.apply_image_metadata(OLD_10_BYTE)               # predates the fix
    assert dev.read_compensation_active is True

    # A branch build with the fix but 10-byte metadata: the override wins.
    monkeypatch.setenv("OLS_SDRAM_READ_LEAD_WORDS", "0")
    assert dev.apply_image_metadata(OLD_10_BYTE) == (0, 1)
    assert dev.read_compensation_active is False
    assert dev.image_generation == 0                    # identity unchanged


@pytest.mark.parametrize("generation, streams", [(0, False), (5, False), (6, True), (7, True)])
def test_packed_analog_only_needs_generation_6(generation, streams):
    dev = _device()
    dev.image_generation = generation
    assert dev.packed_analog_only is streams


@pytest.mark.parametrize("generation, pair", [(0, False), (7, False), (8, True), (9, True)])
def test_packed_pair_needs_generation_8(generation, pair):
    dev = _device()
    dev.image_generation = generation
    assert dev.packed_pair is pair
