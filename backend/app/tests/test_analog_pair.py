"""Two-channel packed analog (image generation 8): two inputs at half the ADC rate."""
import numpy as np
import pytest
from pydantic import ValidationError

from app.capture.capture_manager import CaptureManager
from app.capture.sample_format import adc_to_volts
from app.capture.session import CaptureSettings, TriggerConfig
from app.hardware import adc_rates
from app.hardware.base import HardwareError
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.hardware.mock_device import MockDevice
from app.hardware.packed_decoder import _is_header
from app.hardware.strategies import analog_all
from app.tests.test_existing_host_adapter import FakeHostDevice
from app.tests.test_live_ring_stream import _adapter, _Streamer
from driver.mso_packed import (
    REG_FLAGS_PACKED_ANALOG_ONLY_MASK,
    REG_FLAGS_PACKED_PAIR_LANES_MASK,
    REG_FLAGS_PACKED_PAIR_MASK,
)

FULL = adc_rates.ADC_FAST_FRAME_RATE_HZ
PACKED = 0x100000
PAIR_BITS = REG_FLAGS_PACKED_PAIR_MASK | REG_FLAGS_PACKED_PAIR_LANES_MASK


def _gen(generation, dev=None):
    dev = dev or FakeHostDevice()
    dev.image_generation = generation
    return dev


def _blocks(*anchor_sets):
    """Flat v2 blocks: each lane repeats its anchor four times."""
    words = []
    for anchors in anchor_sets:
        words += [0x0400] + list(anchors)
    return np.array(words, dtype="<u2").tobytes()


def _volts(codes):
    return adc_to_volts(np.array(codes, dtype=np.uint16))


def _pair(mode="analog_pair", pair=(3, 4), **kw):
    return CaptureSettings(mode=mode, analog_enabled=True, enabled_digital=[],
                           analog_pair=list(pair), sample_rate=FULL / 2,
                           num_samples=kw.pop("num_samples", 8), **kw)


def test_rates_and_generation():
    assert adc_rates.pair_rate_hz(_gen(8)) == FULL / 2
    assert adc_rates.pair_rate_hz(_gen(6)) == 99_400 / 2
    assert adc_rates.packed_pair(_gen(8)) and not adc_rates.packed_pair(_gen(7))
    assert not adc_rates.packed_pair(None)
    assert not adc_rates.packed_pair(_gen("unknown"))


def test_settings_need_two_different_inputs_1_to_4():
    assert CaptureSettings().analog_pair == [1, 2]
    for bad in ([1, 1], [0, 2], [2, 5], [1, 2, 3], [1]):
        with pytest.raises(ValidationError):
            CaptureSettings(analog_pair=bad)


def test_single_capture_sweeps_the_pair_and_merges_its_lanes():
    adapter = ExistingHostAdapter()
    dev = _gen(8)
    dev._raw_flags = 0x1
    flags = []

    def capture(**kwargs):
        flags.append(dev._raw_flags)
        return _blocks((100, 200, 300, 400), (101, 201, 301, 401))

    dev.capture.side_effect = capture
    adapter._dev = dev
    result = adapter.capture(_pair(pair=(3, 4)))
    # lanes A = AIN4 (lane 2), B = AIN6 (lane 3); digital packets dropped
    assert flags == [0x1 | PACKED | REG_FLAGS_PACKED_PAIR_MASK | (2 << 8) | (3 << 10)
                     | REG_FLAGS_PACKED_ANALOG_ONLY_MASK]
    assert sorted(result.analog) == ["a3", "a4"]
    assert result.digital is None
    assert result.sample_rate == pytest.approx(FULL / 2)
    # slot 0 then slot 2 of each sweep: 100, 300, 100, 300 ... 101, 301
    assert np.allclose(result.analog["a3"], _volts([100, 300] * 4 + [101, 301] * 4))
    assert np.allclose(result.analog["a4"], _volts([200, 400] * 4 + [201, 401] * 4))


@pytest.mark.parametrize("trigger, find_start", [
    (TriggerConfig(), False),
    (TriggerConfig(type="rising", channels=[15]), True),
    (TriggerConfig(type="generic_pattern"), True),
])
def test_only_a_triggered_capture_looks_for_the_packers_start(
        monkeypatch, trigger, find_start):
    seen = []
    real = analog_all.decode_packed_stream

    def decode(data, **kwargs):
        seen.append(kwargs["find_start"])
        return real(data, **kwargs)

    monkeypatch.setattr(analog_all, "decode_packed_stream", decode)
    adapter = ExistingHostAdapter()
    dev = _gen(8)
    dev.capture.return_value = _blocks((100, 200, 300, 400))
    adapter._dev = dev
    adapter.capture(_pair(trigger=trigger))
    assert seen == [find_start]


def test_single_capture_needs_a_generation_8_image():
    adapter = ExistingHostAdapter()
    adapter._dev = _gen(7)
    with pytest.raises(HardwareError, match="generation 8"):
        adapter.capture(_pair())
    adapter._dev.capture.assert_not_called()


def test_four_channel_capture_clears_a_pair_sweep_left_behind():
    adapter = ExistingHostAdapter()
    dev = _gen(8)
    dev._raw_flags = 0x1 | PAIR_BITS
    flags = []

    def capture(**kwargs):
        flags.append(dev._raw_flags)
        return _blocks((100, 200, 300, 400))

    dev.capture.side_effect = capture
    adapter._dev = dev
    result = adapter.capture(CaptureSettings(mode="analog_all", analog_enabled=True,
                                             enabled_digital=[], num_samples=4))
    assert flags == [0x1 | PACKED]
    assert sorted(result.analog) == ["a1", "a2", "a3", "a4"]


def test_failed_pair_capture_recovery_clears_the_packed_bits():
    adapter = ExistingHostAdapter()
    dev = _gen(8)
    dev.capture.side_effect = RuntimeError("link lost")
    adapter._dev = dev
    with pytest.raises(HardwareError):
        adapter.capture(_pair())
    assert dev._raw_flags & (PACKED | PAIR_BITS | REG_FLAGS_PACKED_ANALOG_ONLY_MASK) == 0


def test_live_pair_streams_the_packed_ring_and_restores_flags():
    seen = {}
    chunk = _blocks((10, 20, 30, 40))
    words = len(chunk) // 2
    adapter, dev = _adapter([(chunk, words, words, 0, 0, {}),
                             (chunk, 2 * words, words, 0, words, {})], seen=seen)
    _gen(8, dev)
    dev._raw_flags = 0x1 | (7 << 24)            # decimation is cleared too
    results = list(adapter.stream_capture(_pair(
        "analog_pair_continuous", pair=(1, 3), auto_rearm=True)))
    assert seen["flags"] == (0x1 | PACKED | REG_FLAGS_PACKED_PAIR_MASK | (0 << 8)
                             | (2 << 10) | REG_FLAGS_PACKED_ANALOG_ONLY_MASK)
    dev.set_analog_config.assert_any_call(0)
    first = results[0]
    assert sorted(first.analog) == ["a1", "a3"]
    assert first.sample_rate == pytest.approx(FULL / 2)
    assert np.allclose(first.analog["a1"], _volts([10, 30] * 4))
    assert np.allclose(first.analog["a3"], _volts([20, 40] * 4))
    assert first.span_seconds == pytest.approx(8 / (FULL / 2))
    assert dev._raw_flags == 0x1 | (7 << 24)


def test_live_pair_needs_a_generation_8_image():
    adapter, dev = _adapter([])
    _gen(7, dev)
    settings = _pair("analog_pair_continuous", auto_rearm=True)
    with pytest.raises(HardwareError, match="generation 8"):
        list(adapter.stream_capture(settings))
    dev.stream_ring_capture.assert_not_called()
    errors = [f["message"] for f in adapter.validate_settings(settings)
              if f["level"] == "error"]
    assert errors == ["Two-channel analog needs FPGA image generation 8 or later"]
    _gen(8, dev)
    assert not [f for f in adapter.validate_settings(settings) if f["level"] == "error"]


def test_live_pair_routes_to_the_ring_stream():
    settings = _pair("analog_pair_continuous", auto_rearm=True)
    assert CaptureManager._use_ring_stream(_Streamer(), settings) is True
    assert CaptureManager._use_ring_stream(
        _Streamer(), _pair("analog_pair_continuous")) is False


def test_capabilities_offer_the_pair_on_generation_8_only():
    adapter = ExistingHostAdapter()
    adapter._dev = _gen(8)
    caps = adapter.get_capabilities()
    assert caps.image_features["packed_pair"] is True
    assert "two-channel analog at 496,040 S/s per channel" in caps.analog_rate_note
    adapter._dev = _gen(7)
    caps = adapter.get_capabilities()
    assert caps.image_features["packed_pair"] is False
    assert "two-channel" not in caps.analog_rate_note


@pytest.mark.parametrize("mode", ["analog_pair", "analog_pair_continuous"])
def test_mock_device_returns_analog_only(mode):
    dev = MockDevice()
    dev.connect()
    result = dev.capture(CaptureSettings(mode=mode, num_samples=64, sample_rate=1000))
    assert result.digital is None and result.analog


def test_backend_decoder_accepts_width_12_headers():
    assert _is_header(0x0400 | (12 << 11))
    assert not _is_header(0x0400 | (13 << 11))
