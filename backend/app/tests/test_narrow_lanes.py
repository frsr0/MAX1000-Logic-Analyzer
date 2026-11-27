"""Packed narrow groups of 2, 4 and 8 channels (image generation 5)."""
import numpy as np
import pytest

from app.capture.session import CaptureSettings
from app.hardware.base import HardwareError
from app.hardware.existing_host_adapter import (
    DIGITAL_SDRAM_WORDS,
    ExistingHostAdapter,
    narrow_lane_mask,
    narrow_layout,
)
from app.tests.test_existing_host_adapter import FakeHostDevice
from app.tests.test_live_ring_stream import _adapter
from driver.wire_format import MODE_NARROW_DIGITAL, narrow_digital_flags


def _narrow(channels, rate=1_000_000, **kw):
    return CaptureSettings(mode="digital_narrow", sample_rate=rate,
                           num_samples=kw.pop("num_samples", 1024),
                           enabled_digital=channels, **kw)


def _errors(adapter, settings):
    return [f["message"] for f in adapter.validate_settings(settings)
            if f["level"] == "error"]


def _lanes_device():
    dev = FakeHostDevice()
    dev.narrow_lanes = True
    return dev


def test_layout_and_mask_follow_the_enabled_channels():
    assert narrow_layout(_narrow([])) == (0, 1)
    assert narrow_layout(_narrow([6, 7])) == (6, 2)
    assert narrow_layout(_narrow([9, 10])) == (8, 4)
    assert narrow_lane_mask(_narrow([9, 10])) == 0b0110 << 8
    assert narrow_lane_mask(_narrow([])) == 1
    with pytest.raises(ValueError):
        narrow_layout(_narrow([7, 8]))


@pytest.mark.parametrize("channels, ceiling", [
    ([3], 20e6), ([2, 3], 10e6), ([4, 5, 6, 7], 5e6), (list(range(8, 16)), 2.5e6),
])
def test_live_ceiling_divides_by_the_lane_count(channels, ceiling):
    adapter = ExistingHostAdapter()
    adapter._dev = _lanes_device()
    assert not _errors(adapter, _narrow(channels, rate=ceiling))
    errors = _errors(adapter, _narrow(channels, rate=ceiling * 1.25))
    assert len(errors) == 1
    assert f"exceeds the {ceiling / 1e6:g} MHz limit" in errors[0]
    lanes = len(channels)
    if lanes > 1:
        assert f"{lanes}-channel packed digital" in errors[0]
    assert "8, 4, 2 or 1 packed channels up to 2.5, 5, 10 or 20 MHz" in errors[0]


def test_validation_rejects_groups_spanning_both_halves():
    adapter = ExistingHostAdapter()
    adapter._dev = _lanes_device()
    errors = _errors(adapter, _narrow([7, 8]))
    assert any("at most 8 channels" in e for e in errors)


def test_validation_depth_shrinks_with_the_lane_count():
    adapter = ExistingHostAdapter()
    adapter._dev = _lanes_device()
    depth = DIGITAL_SDRAM_WORDS * 4
    assert not _errors(adapter, _narrow([0, 1, 2, 3], num_samples=depth))
    errors = _errors(adapter, _narrow([0, 1, 2, 3], num_samples=depth + 1))
    assert any(f"packed capture depth {depth}" in e for e in errors)


def test_multi_lane_needs_a_generation_5_image():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()          # no narrow_lanes attribute
    assert any("generation 5" in e for e in _errors(adapter, _narrow([0, 1])))
    assert not any("generation 5" in e for e in _errors(adapter, _narrow([0])))
    adapter._dev = None                      # offline validation skips the check
    assert not any("generation 5" in e for e in _errors(adapter, _narrow([0, 1])))


def test_stream_packs_four_lanes_and_masks_unselected_channels():
    seen = {}
    # word 0x1B27 as four 4-bit samples (low nibble first): 7, 2, 0xB, 1
    adapter, dev = _adapter([(bytes([0x27, 0x1B]), 1, 1, 0)], seen=seen)
    dev._raw_flags = 0x1 | narrow_digital_flags(15, lanes=8)
    results = list(adapter.stream_capture(_narrow([9, 10, 11], rate=5_000_000)))
    # the group is D8-D11; flags carry base 8 and width code 2 (four lanes)
    assert seen["flags"] == 0x1 | narrow_digital_flags(8, lanes=4)
    assert seen["flags"] & MODE_NARROW_DIGITAL
    # 5 MS/s on four lanes is 1.25 M words/s: a 50 ms window is 62,500 words
    assert seen["window_samples"] == 62_500
    # D8 is not enabled, so lane 0 is masked off
    assert ((results[0].digital >> 8) & 0xF).tolist() == [6, 2, 0xA, 0]
    assert results[0].warnings == ["Packed 4-channel narrow digital mode on d8-d11"]
    assert dev._raw_flags == 0x1 | narrow_digital_flags(15, lanes=8)


def test_stream_rejects_a_group_spanning_both_halves():
    adapter, dev = _adapter([])
    with pytest.raises(HardwareError, match="at most 8 channels"):
        list(adapter.stream_capture(_narrow([0, 15], rate=1_000_000)))
    dev.stream_ring_capture.assert_not_called()


def test_finite_capture_packs_eight_lanes():
    adapter = ExistingHostAdapter()
    dev = _lanes_device()
    flags_seen = []

    def capture_side_effect(*args, **kwargs):
        flags_seen.append(dev._raw_flags)
        return bytes([0x5A, 0xC3]) * 3

    dev.capture.side_effect = capture_side_effect
    adapter._dev = dev
    result = adapter.capture(_narrow(list(range(8, 16)), rate=200_000_000,
                                     num_samples=5))
    # two samples per word: five samples need three words
    assert dev.capture.call_args.kwargs["nsamples"] == 3
    assert flags_seen == [narrow_digital_flags(8, lanes=8)]
    assert result.digital.tolist() == [0x5A00, 0xC300, 0x5A00, 0xC300, 0x5A00]
    assert result.warnings[0] == "Packed 8-channel narrow digital mode on d8-d15"
    assert dev._raw_flags == 0


def test_finite_capture_masks_partial_groups_and_rejects_bad_ones():
    adapter = ExistingHostAdapter()
    dev = _lanes_device()
    dev.capture.return_value = bytes([0xFF, 0xFF])
    adapter._dev = dev
    result = adapter.capture(_narrow([1, 2], rate=10_000_000, num_samples=4))
    assert np.unique(result.digital).tolist() == [0b0110]
    with pytest.raises(HardwareError, match="at most 8 channels"):
        adapter.capture(_narrow([3, 12], rate=1_000_000, num_samples=4))
    dev.capture.return_value = b""
    with pytest.raises(HardwareError, match="returned 0 bytes"):
        adapter.capture(_narrow([1, 2], rate=10_000_000, num_samples=4))


@pytest.mark.parametrize("settings", [
    CaptureSettings(mode="single", sample_rate=14_000_000, num_samples=1024,
                    enabled_digital=list(range(16))),
    _narrow([0, 1], rate=14_000_000, num_samples=16),
])
def test_single_shot_digital_reports_the_rate_the_hardware_samples_at(settings):
    adapter = ExistingHostAdapter()
    dev = _lanes_device()
    dev.sample_clk = 200_400_000
    adapter._dev = dev
    result = adapter.capture(settings)
    # 200.4 MHz / 14: the divider rate, not the 14 MHz request
    assert result.divider == 13
    assert result.sample_rate == pytest.approx(200_400_000 / 14)
