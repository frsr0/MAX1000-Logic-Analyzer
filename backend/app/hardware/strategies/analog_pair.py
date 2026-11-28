"""Two-channel packed analog (image generation 8): two inputs at half the ADC rate.

REG_FLAGS bit 7 makes the packed sweep convert lanes A, B, A, B instead of
the four inputs, so each of the two is sampled every other ADC slot, evenly:
496.04 kS/s each on a generation-8 image. The packer still emits four lanes;
lanes 0 and 2 are A and lanes 1 and 3 are B (driver merge_pair_lanes).
Digital packets are dropped (REG_FLAGS bit 23), as for four-channel Live.

Inputs are named as in four-channel mode: a1..a4 = AIN3, AIN1, AIN4, AIN6.
"""
from __future__ import annotations

from typing import Tuple

import numpy as np

from ...capture.session import CaptureSettings
from ...capture.sample_format import adc_to_volts
from ..adc_rates import packed_pair, pair_rate_hz
from ..base import HardwareError
from .analog_all import AnalogAllCaptureStrategy
from .base import CaptureDevice
from driver.mso_packed import (
    REG_FLAGS_PACKED_ANALOG_ONLY_MASK,
    merge_pair_lanes,
    packed_pair_flags,
)

PAIR_NEEDS_IMAGE = "Two-channel analog needs FPGA image generation 8 or later"


def pair_lanes(settings: CaptureSettings) -> Tuple[int, int]:
    """Packed lanes (0..3) of the settings' two analog channels (1..4)."""
    first, second = settings.analog_pair
    return first - 1, second - 1


def pair_flags(settings: CaptureSettings) -> int:
    """REG_FLAGS bits for this two-lane sweep, with digital packets dropped."""
    return packed_pair_flags(*pair_lanes(settings)) | REG_FLAGS_PACKED_ANALOG_ONLY_MASK


def pair_analog(lanes, settings: CaptureSettings) -> dict:
    """The two inputs' volts, keyed a<n>, from a pair sweep's four lanes."""
    merged = merge_pair_lanes(lanes)
    return {f"a{channel}": adc_to_volts(np.asarray(codes, dtype=np.uint16))
            for channel, codes in zip(settings.analog_pair, merged)}


class AnalogPairCaptureStrategy(AnalogAllCaptureStrategy):
    """Two analog inputs at half the ADC rate each, via the packed path."""

    modes = {"analog_pair", "analog_pair_continuous"}

    def _pre_capture(self, dev: CaptureDevice, settings: CaptureSettings) -> None:
        if not packed_pair(dev):
            raise HardwareError(PAIR_NEEDS_IMAGE)
        super()._pre_capture(dev, settings)
        dev.raw_flags = dev.raw_flags | pair_flags(settings)

    def _sample_rate(self, dev: CaptureDevice) -> float:
        return pair_rate_hz(dev)

    def _analog_from_lanes(self, lanes, settings: CaptureSettings) -> dict:
        return pair_analog(lanes, settings)
