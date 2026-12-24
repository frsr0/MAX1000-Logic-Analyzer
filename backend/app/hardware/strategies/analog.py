"""Analog-fast capture strategy (1 ADC lane)."""
from __future__ import annotations

import threading
from typing import Optional

from ...capture.session import CaptureSettings
from ...capture.sample_format import adc_to_volts
from ..base import CaptureResult, HardwareError, ProgressCb
from .base import CaptureDevice, CaptureStrategy
from ..adc_rates import adc_frame_rate_hz, apply_decimation, decimation_for
from ..stream_decode import decode_analog_fast_words
from driver.wire_format import (
    MODE_ANALOG_FAST,
    analog_frame_stride,
)


class AnalogCaptureStrategy(CaptureStrategy):
    """High-speed single-channel analog capture of settings.analog_channel."""

    modes = {"analog", "analog_fast", "analog_continuous"}
    # kept for _recover, which gets no settings
    _channel = 1

    def _pre_capture(self, dev: CaptureDevice, settings: CaptureSettings) -> None:
        dev.set_readback_compression("raw")
        self._channel = int(settings.analog_channel)
        dev.set_analog_config(MODE_ANALOG_FAST, adc_channel=self._channel)
        full = adc_frame_rate_hz(dev)
        apply_decimation(dev, decimation_for(dev, full, float(settings.sample_rate)))

    def _do_capture(
        self,
        dev: CaptureDevice,
        settings: CaptureSettings,
        trigger: Optional[int | tuple[int, int]] = None,
        progress: Optional[ProgressCb] = None,
        stop_evt: Optional[threading.Event] = None,
    ) -> CaptureResult:
        nsamp = int(settings.num_samples)
        stride = analog_frame_stride(MODE_ANALOG_FAST)
        words_per_frame = max(1, stride // 2)
        sdram_words = nsamp * words_per_frame
        # Frames are ADC-paced: the full ADC rate on this image divided by
        # the frame decimation set in _pre_capture. The capture divider is
        # requested at no more than that; it does not set the time base.
        full = adc_frame_rate_hz(dev)
        frame_rate_hz = full / decimation_for(dev, full, float(settings.sample_rate))
        request_rate_hz = min(frame_rate_hz, max(1.0, float(settings.sample_rate)))

        wire = dev.capture(
            rate_hz=request_rate_hz,
            nsamples=sdram_words,
            timeout=max(3, sdram_words // 10000 + 2),
            trigger=trigger,
            stop_evt=stop_evt,
            progress_cb=progress,
        )
        if not wire:
            raise HardwareError("Analog capture returned 0 bytes — FPGA not responding")

        codes = decode_analog_fast_words(wire[: nsamp * stride])
        if codes.size == 0:
            raise HardwareError("Analog capture returned no complete frames")

        analog = {f"a{settings.analog_channel}": adc_to_volts(codes)}

        capture_divider = max(0, round(dev.sample_clk / request_rate_hz) - 1)

        # Frames are written once per kept ADC conversion, so the time base is
        # the ADC frame rate, not the capture divider's rate.
        return CaptureResult(
            sample_rate=frame_rate_hz,
            digital=None,
            analog=analog,
            divider=capture_divider,
        )

    def _recover(self, dev: CaptureDevice) -> None:
        super()._recover(dev)
        try:
            dev.set_analog_config(MODE_ANALOG_FAST, adc_channel=self._channel)
        except Exception:
            pass
