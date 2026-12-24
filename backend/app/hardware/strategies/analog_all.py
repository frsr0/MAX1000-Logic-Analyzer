"""Maximum-analog capture strategy (packed MSO path: 4 real ADC lanes).

The RTL converts all 4 ADC controller channels (AIN3/ADC1, AIN1/ADC2,
AIN4/ADC3, AIN6/ADC4) only in packed mode (REG_FLAGS bit 20, mso_capture
pipeline). The legacy MODE_ANALOG_ALL frame path is a 2-channel dual frame
that the host misreads as 8 lanes, so this strategy captures the packed
16-bit word stream and decodes it with the host driver's
decode_packed_stream, yielding 4 genuinely distinct analog lanes.

The lane rate is the ADC rate split 4 ways (adc_rates.packed_lane_rate_hz):
248,020 S/s per lane from image generation 7 (992,080 conversions/s), about
24.85 kS/s before. The packed stream compresses, so
requested capture words != analog sample count; window duration is
num_samples / lane_rate, and the capture word budget is derived from it.
"""
from __future__ import annotations

import math
import threading
from typing import Optional

import numpy as np

from ...capture.session import CaptureSettings
from ...capture.sample_format import adc_to_volts
from ..base import CaptureResult, HardwareError, ProgressCb
from .base import CaptureDevice, CaptureStrategy
from driver.mso_packed import (
    REG_FLAGS_PACKED_ANALOG_ONLY_MASK,
    REG_FLAGS_PACKED_PAIR_LANES_MASK,
    REG_FLAGS_PACKED_PAIR_MASK,
    decode_packed_stream,
)
from ..adc_rates import ADC_LEGACY_FRAME_RATE_HZ, packed_lane_rate_hz

# Per-lane rate in packed 4-channel mode: the 4 ADC controller channels
# round-robin the one-channel conversion rate (99.4 kS/s, measured from the
# ring producer), so each lane gets a quarter. Streamed on the board
# (2026-11-27, 20 s against host time) every lane gave 24,852 samples/s; the
# 24 kS/s used before (from a 5 ms window) put the time axis 3.5% off.
# The rate on a pre-generation-7 image; adc_rates.packed_lane_rate_hz gives
# the rate for the connected image (a quarter of its ADC rate).
PACKED_LANE_RATE_HZ = ADC_LEGACY_FRAME_RATE_HZ / 4
# Packed words per analog sample with the digital packets dropped (REG_FLAGS
# bit 23): 60,925 words/s for 4 x 24,852 samples/s measured on the board. It
# only paces the Live window and the ring reader; the stream is compressed,
# so time comes from the decoded samples.
PACKED_WORDS_PER_SAMPLE = 60_925 / (4 * 24_852)
# SDRAM word budget ceiling for a single packed capture.
PACKED_MAX_WORDS = 4_194_304
# Packed analog lanes map to mux channels 1..4 (AIN3, AIN1, AIN4, AIN6).
PACKED_ADC_CHANNELS = (1, 2, 3, 4)
# Time from the first digital sample to the first analog one: edges on a pin and
# on an analog input differed by 84-85 us over eight captures (image 10).
PACKED_ANALOG_START_S = 84.5e-6


class AnalogAllCaptureStrategy(CaptureStrategy):
    """Maximum-analog capture — 4 real ADC lanes via the packed MSO path."""

    modes = {"analog_all", "analog_all_continuous"}

    def _pre_capture(self, dev: CaptureDevice, settings: CaptureSettings) -> None:
        dev.set_readback_compression("raw")
        # No one-channel mode: the driver would OR its ADC select into
        # REG_FLAGS bits 12:8, where a pair sweep keeps its lanes.
        dev.set_analog_config(0)
        # Enable the mso_capture packed pipeline (REG_FLAGS bit 20). This is
        # the only RTL path that converts all 4 ADC controller channels. A
        # two-lane sweep left by an earlier capture is cleared.
        dev.raw_flags = ((dev.raw_flags | 0x100000)  # MODE_PACKED_MSO
                         & ~REG_FLAGS_PACKED_PAIR_MASK
                         & ~REG_FLAGS_PACKED_PAIR_LANES_MASK)

    def _sample_rate(self, dev: CaptureDevice) -> float:
        """Samples per second per output channel."""
        return packed_lane_rate_hz(dev)

    def _analog_from_lanes(self, lanes, settings: CaptureSettings) -> dict:
        analog = {}
        for idx, adc_ch in enumerate(PACKED_ADC_CHANNELS):
            codes = np.asarray(lanes[idx], dtype=np.uint16)
            if codes.size:
                analog[f"a{adc_ch}"] = adc_to_volts(codes)
        return analog

    def _window_s(self, dev: CaptureDevice, settings: CaptureSettings) -> float:
        """Capture time that yields the requested samples per channel."""
        return max(int(settings.num_samples), 1) / self._sample_rate(dev)

    def finite_limit(self, dev: CaptureDevice) -> int:
        """Most samples per input one capture can hold (about 21 ms)."""
        rate = self._sample_rate(dev)
        overhead = (self._window_s(dev, CaptureSettings(num_samples=1))
                    - 1 / rate)
        return int((PACKED_MAX_WORDS / float(dev.sample_clk) - overhead) * rate)

    def normal_shortfall(self, dev: CaptureDevice) -> int:
        """Samples a complete capture lacks: the ADC starts late inside the
        window, and each lane's last unfinished block of 4 is lost (the board
        returns 1000 of 1024)."""
        return math.ceil(PACKED_ANALOG_START_S * self._sample_rate(dev)) + 4

    def _with_digital(self, dev: CaptureDevice, settings: CaptureSettings,
                      data: bytes, analog: dict):
        """The analog channels, and the digital words to go with them."""
        return analog, None

    def _do_capture(
        self,
        dev: CaptureDevice,
        settings: CaptureSettings,
        trigger: Optional[int | tuple[int, int]] = None,
        progress: Optional[ProgressCb] = None,
        stop_evt: Optional[threading.Event] = None,
    ) -> CaptureResult:
        nsamp = int(settings.num_samples)
        # Window needed to gather nsamp analog samples per lane at the
        # measured packed per-lane rate. The packed word stream is compressed
        # and written at the fast clock, and the sample counter that ends the
        # capture runs at sample_clk whatever rate is asked (measured on the
        # board: a lower rate cut the window short in proportion), so the
        # budget is the window at that clock. It caps a window at about 21 ms.
        window_s = self._window_s(dev, settings)
        rate = float(dev.sample_clk)
        word_budget = max(1024, min(PACKED_MAX_WORDS,
                                    int(window_s * rate)))

        data = dev.capture(
            rate_hz=rate,
            nsamples=word_budget,
            timeout=max(3, word_budget // 100_000 + 2),
            trigger=trigger,
            stop_evt=stop_evt,
            progress_cb=progress,
        )
        if not data:
            raise HardwareError("Analog capture returned 0 bytes — FPGA not responding")

        # A trigger starts the packer at any point of the ADC sweep.
        dec = decode_packed_stream(
            data, find_start=settings.trigger.type != "none")
        lanes = dec["analog"]
        if len(lanes) < 4:
            raise HardwareError(
                f"Packed analog capture decoded {len(lanes)} lanes "
                "(expected 4) — packed path not active on this image")
        if not any(len(ch) for ch in lanes):
            raise HardwareError(
                "Packed analog capture returned no complete frames")

        analog = self._analog_from_lanes(lanes, settings)
        analog, digital = self._with_digital(dev, settings, data, analog)

        return CaptureResult(
            sample_rate=self._sample_rate(dev),
            digital=digital,
            analog=analog,
            divider=max(0, round(dev.sample_clk / rate) - 1),
        )

    def _recover(self, dev: CaptureDevice) -> None:
        super()._recover(dev)
        try:
            dev.raw_flags &= ~(0x100000  # MODE_PACKED_MSO
                               | REG_FLAGS_PACKED_PAIR_MASK
                               | REG_FLAGS_PACKED_PAIR_LANES_MASK
                               | REG_FLAGS_PACKED_ANALOG_ONLY_MASK)
        except Exception:
            pass
