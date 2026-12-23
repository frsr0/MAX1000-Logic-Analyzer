"""ADC rates per image (generation 7: 992 kS/s) and analog frame decimation."""
import numpy as np
import pytest

from app.capture.session import CaptureSettings
from app.hardware import adc_rates
from app.hardware import existing_host_adapter as host_adapter
from app.hardware.base import HardwareError
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.tests.test_existing_host_adapter import FakeHostDevice
from app.tests.test_live_ring_stream import _adapter

FULL = adc_rates.ADC_FAST_FRAME_RATE_HZ
MASK = adc_rates.ANALOG_DECIMATION_MASK


def _fast(dev=None):
    dev = dev or FakeHostDevice()
    dev.image_generation = 7
    return dev


def _analog(mode, rate, **kw):
    return CaptureSettings(mode=mode, sample_rate=rate,
                           num_samples=kw.pop("num_samples", 4),
                           analog_enabled=True,
                           enabled_digital=[] if "analog" in mode else list(range(16)),
                           **kw)


def test_rates_follow_the_image_generation():
    assert FULL == pytest.approx(12e6 * 167 / 202 / 10)
    old = FakeHostDevice()
    assert not adc_rates.fast_adc(old) and not adc_rates.fast_adc(None)
    assert adc_rates.adc_frame_rate_hz(old) == 99_400
    assert adc_rates.scan_frame_rate_hz(old) == 49_700
    assert adc_rates.packed_lane_rate_hz(old) == 24_850
    fast = _fast()
    assert adc_rates.fast_adc(fast)
    assert adc_rates.adc_frame_rate_hz(fast) == FULL
    assert adc_rates.scan_frame_rate_hz(fast) == FULL / 2
    assert adc_rates.packed_lane_rate_hz(fast) == FULL / 4
    odd = FakeHostDevice()
    odd.image_generation = "unknown"
    assert not adc_rates.fast_adc(odd)


def test_decimation_picks_the_nearest_whole_divisor():
    fast, old = _fast(), FakeHostDevice()
    assert adc_rates.decimation_for(fast, FULL, FULL) == 1
    assert adc_rates.decimation_for(fast, FULL, 2e6) == 1
    assert adc_rates.decimation_for(fast, FULL, 0) == 1
    assert adc_rates.decimation_for(fast, FULL, FULL / 4) == 4
    assert adc_rates.decimation_for(fast, FULL, 100e3) == 10
    assert adc_rates.decimation_for(fast, FULL, 1) == 256
    # an image without frame decimation always runs at its full rate
    assert adc_rates.decimation_for(old, 99_400, 10e3) == 1
    assert adc_rates.decimation_flags(1) == 0
    assert adc_rates.decimation_flags(4) == 3 << 24
    assert adc_rates.decimation_flags(999) == 255 << 24
    dev = FakeHostDevice()
    dev._raw_flags = 0x1 | (7 << 24)
    adc_rates.apply_decimation(dev, 2)
    assert dev._raw_flags == 0x1 | (1 << 24)


def test_single_one_channel_capture_decimates_and_stamps_the_rate():
    adapter = ExistingHostAdapter()
    dev = _fast()
    flags = []
    codes = np.array([0x0123, 0xF456, 0x0789, 0x0FFF], dtype="<u2")

    def capture(**kwargs):
        flags.append(dev._raw_flags)
        return codes.tobytes()

    dev.capture.side_effect = capture
    adapter._dev = dev
    result = adapter.capture(_analog("analog_fast", FULL / 4))
    assert flags == [3 << 24]
    assert result.sample_rate == pytest.approx(FULL / 4)
    # the low 12 bits of each word are the code
    assert np.allclose(result.analog["a1"],
                       np.array([0x123, 0x456, 0x789, 0xFFF]) * 3.3 / 4095, atol=1e-3)


def test_single_mixed_capture_uses_the_scan_rate_and_both_adcs():
    adapter = ExistingHostAdapter()
    dev = _fast()
    flags = []
    # two aligned frames: digital word, ADC1/ADC2 packed, zero pad byte
    frame = bytes([0x34, 0x12, 0xBC, 0xFA, 0x7E, 0x00])

    def capture(**kwargs):
        flags.append((dev._raw_flags, kwargs["rate_hz"]))
        return frame * 2

    dev.capture.side_effect = capture
    adapter._dev = dev
    result = adapter.capture(_analog("mixed", FULL / 4, num_samples=2))
    assert flags == [(1 << 24, pytest.approx(FULL / 4 * 3))]
    assert result.sample_rate == pytest.approx(FULL / 4)
    assert result.digital.tolist() == [0x1234, 0x1234]
    assert sorted(result.analog) == ["a1", "a2"]
    dev.capture.side_effect = lambda **kwargs: b""
    with pytest.raises(HardwareError, match="0 bytes"):
        adapter.capture(_analog("mixed", FULL / 4, num_samples=2))
    dev.capture.side_effect = lambda **kwargs: b"\x00"
    with pytest.raises(HardwareError, match="no complete frames"):
        adapter.capture(_analog("mixed", FULL / 4, num_samples=2))


def test_four_channel_lane_rate_is_a_quarter_of_the_adc_rate():
    adapter = ExistingHostAdapter()
    dev = _fast()
    words = [0x0400, 100, 200, 300, 400]
    dev.capture.return_value = np.array(words, dtype="<u2").tobytes()
    adapter._dev = dev
    result = adapter.capture(_analog("analog_all", FULL / 4))
    assert result.sample_rate == pytest.approx(FULL / 4)


def test_live_one_channel_and_mixed_decimate_on_a_fast_image():
    seen = {}
    adapter, dev = _adapter([], seen=seen)
    _fast(dev)
    list(adapter.stream_capture(_analog("analog_continuous", FULL / 2, auto_rearm=True)))
    assert seen["flags"] & MASK == 1 << 24
    assert seen["rate_hz"] == pytest.approx(FULL / 2)
    seen.clear()
    list(adapter.stream_capture(_analog("mixed_continuous", FULL / 4, auto_rearm=True)))
    assert seen["flags"] & MASK == 1 << 24          # scan rate / 2
    assert seen["rate_hz"] == pytest.approx(FULL / 4 * 3)


def test_live_mixed_runs_at_the_full_scan_rate():
    seen = {}
    adapter, dev = _adapter([], seen=seen)
    _fast(dev)
    settings = _analog("mixed_continuous", FULL / 2, auto_rearm=True)
    assert not [f for f in adapter.validate_settings(settings) if f["level"] == "error"]
    list(adapter.stream_capture(settings))
    assert seen["flags"] & MASK == 0          # every scan is kept
    assert seen["rate_hz"] == pytest.approx(FULL / 2 * 3)


def test_live_mixed_faster_than_the_link_is_refused(monkeypatch):
    monkeypatch.setattr(host_adapter, "LIVE_DIGITAL_MAX_RATE_HZ", 1_250_000.0)
    adapter, dev = _adapter([])
    _fast(dev)
    settings = _analog("mixed_continuous", FULL / 2, auto_rearm=True)
    errors = [f["message"] for f in adapter.validate_settings(settings)
              if f["level"] == "error"]
    assert len(errors) == 1 and "mixed digital + analog" in errors[0]
    assert "416.667 kHz" in errors[0]
    with pytest.raises(HardwareError, match="three words"):
        list(adapter.stream_capture(settings))
    dev.stream_ring_capture.assert_not_called()
    # one-channel at the full ADC rate fits
    ok = _analog("analog_continuous", 2e6, auto_rearm=True)
    assert not [f for f in adapter.validate_settings(ok) if f["level"] == "error"]


def test_old_images_run_analog_live_at_their_own_rate():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    for mode in ("analog_continuous", "mixed_continuous"):
        settings = _analog(mode, 1_000_000, auto_rearm=True)
        assert not [f for f in adapter.validate_settings(settings)
                    if f["level"] == "error"]
    assert adapter._live_rate(_analog("mixed_continuous", 1e6, auto_rearm=True)) == 49_700


def test_capabilities_describe_this_images_analog_rates():
    adapter = ExistingHostAdapter()
    adapter._dev = _fast()
    caps = adapter.get_capabilities()
    assert caps.image_features["fast_adc"] is True
    assert "992,080 S/s" in caps.analog_rate_note
    assert "248,020 S/s per lane" in caps.analog_rate_note
