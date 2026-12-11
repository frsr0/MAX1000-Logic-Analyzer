"""Two-channel packed analog (image generation 8): two inputs at half the ADC rate.

REG_FLAGS bit 7 makes the packed sweep convert lanes A, B, A, B instead of
the four inputs, so each of the two is sampled every other ADC slot, evenly:
496.04 kS/s each on a generation-8 image. The packer still emits four lanes;
lanes 0 and 2 are A and lanes 1 and 3 are B (driver merge_pair_lanes).
Digital packets are dropped (REG_FLAGS bit 23), as for four-channel Live,
unless the settings ask for them (analog_pair_digital). The two streams have
no shared timestamp: the first analog sample is PACKED_ANALOG_START_S after
the first digital one, measured on the board.

Inputs are named as in four-channel mode: a1..a4 = AIN3, AIN1, AIN4, AIN6.
"""
from __future__ import annotations

from typing import Tuple

import numpy as np

from ...capture.session import CaptureSettings
from ...capture.sample_format import adc_to_volts
from ..packed_decoder import decode_digital, demux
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
# Time from the first digital sample to the first analog one: edges on a pin and
# on an analog input differed by 84-85 us over eight captures (image 10).
PACKED_ANALOG_START_S = 84.5e-6
# Extra window so the last, unfinished analog block does not shorten a capture.
PACKED_ANALOG_TAIL_S = 20e-6


def digital_on_analog_time(data: bytes, sample_clk: float, rate: float,
                           samples: int) -> np.ndarray:
    """The packed stream's digital pins as one uint16 per analog sample."""
    packets, _ = demux(np.frombuffer(data[:len(data) // 2 * 2], dtype="<u2"))
    if not packets:
        raise HardwareError("The packed capture returned no digital data")
    index = np.round((PACKED_ANALOG_START_S + np.arange(samples) / rate)
                     * sample_clk).astype(np.int64)
    planes = decode_digital(packets, int(index[-1]) + 1)[:, index]
    words = np.zeros(samples, dtype=np.uint16)
    for channel, plane in enumerate(planes):
        words |= plane.astype(np.uint16) << channel
    return words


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
        flags = dev.raw_flags | pair_flags(settings)
        if settings.analog_pair_digital:
            flags &= ~REG_FLAGS_PACKED_ANALOG_ONLY_MASK
        dev.raw_flags = flags

    def _window_s(self, dev: CaptureDevice, settings: CaptureSettings) -> float:
        return (super()._window_s(dev, settings)
                + PACKED_ANALOG_START_S + PACKED_ANALOG_TAIL_S)

    def _with_digital(self, dev: CaptureDevice, settings: CaptureSettings,
                      data: bytes, analog: dict):
        if not settings.analog_pair_digital:
            return analog, None
        samples = min(int(settings.num_samples),
                      *(len(values) for values in analog.values()))
        analog = {key: values[:samples] for key, values in analog.items()}
        return analog, digital_on_analog_time(
            data, float(dev.sample_clk), self._sample_rate(dev), samples)

    def _sample_rate(self, dev: CaptureDevice) -> float:
        return pair_rate_hz(dev)

    def _analog_from_lanes(self, lanes, settings: CaptureSettings) -> dict:
        return pair_analog(lanes, settings)
