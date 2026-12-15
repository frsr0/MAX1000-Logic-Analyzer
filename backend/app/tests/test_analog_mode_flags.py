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
from unittest.mock import Mock

import numpy as np
import pytest

from driver.ols_spi_device import OLSDeviceSPI
from driver.spi_protocol import REG_FLAGS
from app.capture.session import CaptureSettings
from app.hardware.base import CaptureResult
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.hardware.strategies.analog import AnalogCaptureStrategy
from app.hardware.strategies.analog_all import AnalogAllCaptureStrategy
from app.hardware.strategies.mixed import MixedCaptureStrategy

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


def new_adapter():
    """A function that captures a mode and returns the REG_FLAGS it armed."""
    dev = OLSDeviceSPI()
    dev.image_generation = 11
    dev.pkt = Mock(fast_transactions=False)
    dev._read_flags = lambda: 0
    dev._write_flags = lambda value: True
    armed = []

    def record_regs(writes, tail=()):
        armed.extend(value for reg, value in writes if reg == REG_FLAGS)

    dev._write_regs = record_regs
    adapter = ExistingHostAdapter()
    adapter._dev = dev

    def flags_for(mode):
        armed.clear()
        adapter.capture(CaptureSettings(
            mode=mode, sample_rate=RATES[mode], num_samples=1024,
            analog_enabled=True, analog_pair=[1, 2],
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
