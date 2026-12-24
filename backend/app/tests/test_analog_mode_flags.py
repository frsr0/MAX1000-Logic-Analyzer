"""REG_FLAGS each single-shot analog capture arms, whatever ran before it.

Bits 12:8 are the one-channel ADC select, and the packed pair sweep keeps its
lanes in bits 11:8 (OLS_Interface.vhd). On the board a pair after a
one-channel capture swept lane 1 twice (the driver ORed the ADC select into
the lane bits), and a one-channel capture after a pair selected ADC channel 5
(the pair's lanes stayed in the flags): both read a floating input instead of
AIN3. These tests run the real host driver's flag logic with only its SPI
writes stubbed out.
"""
import itertools
from unittest.mock import Mock, patch

import numpy as np
import pytest

from driver.ols_spi_device import OLSDeviceSPI
from driver.spi_protocol import REG_FLAGS
from driver.wire_format import MODE_ANALOG_FAST
from app.capture.session import CaptureSettings
from app.hardware.base import CaptureResult
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.hardware.strategies.analog import AnalogCaptureStrategy
from app.hardware.strategies.analog_all import AnalogAllCaptureStrategy
from app.hardware.strategies.mixed import MixedCaptureStrategy
from driver.mso_packed import PackedAnalogStream

RATES = {"analog_fast": 992_080, "analog_pair": 496_040,
         "analog_all": 248_020, "mixed": 496_040}


@pytest.fixture(autouse=True)
def stub_capture(monkeypatch):
    def arm(self, dev, settings, trigger=None, progress=None, stop_evt=None):
        # What the driver's capture() writes before it arms.
        dev._write_capture_config(div=0, samples=1, delay_count=0,
                                  flags=dev._raw_flags)
        return CaptureResult(sample_rate=1.0,
                             analog={"a1": np.zeros(4, dtype=np.float32)})

    for strategy in (AnalogCaptureStrategy, AnalogAllCaptureStrategy,
                     MixedCaptureStrategy):
        monkeypatch.setattr(strategy, "_do_capture", arm)


def new_adapter(generation=11):
    """A function that captures a mode and returns the REG_FLAGS it armed."""
    dev = OLSDeviceSPI()
    dev.image_generation = generation
    dev.pkt = Mock(fast_transactions=False)
    dev._read_flags = lambda: 0
    dev._write_flags = lambda value: True
    armed = []

    def record_regs(writes, tail=()):
        armed.extend(value for reg, value in writes if reg == REG_FLAGS)

    dev._write_regs = record_regs
    adapter = ExistingHostAdapter()
    adapter._dev = dev

    def flags_for(mode, channel=1):
        armed.clear()
        adapter.capture(CaptureSettings(
            mode=mode, sample_rate=RATES[mode], num_samples=1024,
            analog_enabled=True, analog_pair=[1, 2], analog_channel=channel,
            readback_compression="raw"))
        return armed[-1]

    return flags_for


@pytest.fixture
def adapter():
    return new_adapter()


def lanes(flags):
    return (flags >> 8) & 0x3, (flags >> 10) & 0x3


@pytest.mark.parametrize("before", list(itertools.permutations(
    ["analog_fast", "analog_pair", "analog_all", "mixed"], 2)))
def test_each_mode_arms_the_same_flags_after_any_other(adapter, before):
    first, then = before
    adapter(first)
    assert adapter(then) == new_adapter()(then), f"{then} after {first}"


def test_one_channel_selects_ain3_after_a_pair(adapter):
    adapter("analog_pair")
    flags = adapter("analog_fast")
    assert (flags >> 8) & 0x1F == 1      # ADC1 = AIN3
    assert not flags & (1 << 7)          # no pair sweep
    assert not flags & (1 << 20)         # not packed


def test_pair_sweeps_ain3_and_ain1_after_one_channel(adapter):
    adapter("analog_fast")
    flags = adapter("analog_pair")
    assert flags & (1 << 7) and flags & (1 << 20)
    assert lanes(flags) == (0, 1)        # lane 0 = AIN3, lane 1 = AIN1


def select(flags):
    return (flags >> 8) & 0x1F


def test_the_select_follows_every_mode_change(adapter):
    """pair, one channel, four, one channel on another input, mixed."""
    steps = [("analog_pair", 1), ("analog_fast", 3), ("analog_all", 1),
             ("analog_fast", 4), ("mixed", 1)]
    for mode, channel in steps:
        flags = adapter(mode, channel)
        assert flags == new_adapter()(mode, channel), mode
        if mode == "analog_fast":
            assert select(flags) == channel
            assert not flags & ((1 << 7) | (1 << 20))
        elif mode == "analog_pair":
            assert lanes(flags) == (0, 1)
        else:
            assert select(flags) == 0


def live_adapter():
    """A connected adapter, its register writes and its ring stream stubbed."""
    dev = OLSDeviceSPI()
    dev.image_generation = 11
    dev.pkt = Mock(fast_transactions=False)
    dev._read_flags = lambda: 0
    writes = []
    dev._write_flags = lambda value: writes.append(value) or True
    dev._write_regs = lambda regs, tail=(): writes.extend(
        value for reg, value in regs if reg == REG_FLAGS)
    armed = []

    def stream(**_kw):
        dev._write_capture_config(div=0, samples=1, delay_count=0,
                                  flags=dev._raw_flags, continuous=True)
        armed.append(writes[-1])
        data = bytes(range(64))
        if dev.analog_mode == MODE_ANALOG_FAST or dev._raw_flags & (1 << 20):
            yield data, 32, 32, 0, 32

    dev.stream_ring_capture = stream
    adapter = ExistingHostAdapter()
    adapter._dev = dev
    return adapter, writes, armed


def test_live_selects_the_input_of_each_run_and_keys_its_data():
    adapter, writes, armed = live_adapter()

    def live(mode, channel=1):
        settings = CaptureSettings(
            mode=mode, sample_rate=RATES[
                "analog_fast" if mode == "analog_continuous"
                else mode.removesuffix("_continuous")],
            analog_enabled=True, analog_pair=[1, 2], analog_channel=channel,
            auto_rearm=True)
        with patch.object(PackedAnalogStream, "feed",
                          return_value=[[1, 2]] * 4):
            chunks = list(adapter.stream_capture(settings))
        return armed[-1], chunks

    for mode, channel in [("analog_pair_continuous", 1),
                          ("analog_continuous", 3),
                          ("analog_all_continuous", 1),
                          ("analog_continuous", 4),
                          ("mixed_continuous", 1)]:
        flags, chunks = live(mode, channel)
        if mode == "analog_continuous":
            assert select(flags) == channel
            assert not flags & ((1 << 7) | (1 << 20))
            assert [list(c.analog) for c in chunks] == [[f"a{channel}"]]
        elif mode == "analog_pair_continuous":
            assert lanes(flags) == (0, 1)
        else:
            assert select(flags) == 0


def test_single_capture_on_another_input_keys_its_data_and_retries_on_it(
        monkeypatch):
    """A failed attempt's recovery must not fall back to AIN3."""
    monkeypatch.undo()          # the real _do_capture
    dev = OLSDeviceSPI()
    dev.image_generation = 11
    dev.pkt = Mock(fast_transactions=False)
    dev._read_flags = lambda: 0
    writes = []
    dev._write_flags = lambda value: writes.append(value) or True
    dev.set_readback_compression = Mock()
    dev.set_packed_mode = Mock()
    dev.reset = Mock()
    dev.flush = Mock()
    selected = []

    def capture(**_kw):
        selected.append((dev.analog_mode, dev.analog_channel, select(writes[-1])))
        return b"" if len(selected) == 1 else bytes(range(16))

    dev.capture = capture
    adapter = ExistingHostAdapter()
    adapter._dev = dev
    result = adapter.capture(CaptureSettings(
        mode="analog", num_samples=8, sample_rate=992_080, analog_channel=2))
    assert list(result.analog) == ["a2"]
    assert selected == [(MODE_ANALOG_FAST, 2, 2)] * 2
