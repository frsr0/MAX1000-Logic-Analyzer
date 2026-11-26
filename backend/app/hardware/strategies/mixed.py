"""Mixed digital+analog capture strategy — time-correlated frames."""
from __future__ import annotations

import threading
from typing import Optional

import numpy as np

from ...capture.session import CaptureSettings
from ...capture.sample_format import adc_to_volts
from ..base import CaptureResult, HardwareError, ProgressCb
from .base import CaptureDevice, CaptureStrategy
# Import wire-format functions (pure) from the host driver package.
# The host path is already on sys.path via hardware/protocol.py.
from driver.wire_format import (
    MODE_MIXED,
    analog_frame_stride,
    analog_wire_stride,
    align_mixed_wire,
    decode_analog_frames,
    wire_to_payload,
)

# Measured from the ring producer: the FPGA writes one frame per ADC conversion
# (11.93 MHz / 120 for one channel, half of that for the three-word mixed
# frame). The rate is ADC-paced and independent of the requested capture rate.
ADC_SCAN_FRAME_RATE_HZ = 49_700.0


class MixedCaptureStrategy(CaptureStrategy):
    """Time-correlated mixed capture (16 digital + two packed ADC results)."""

    modes = {"mixed", "mixed_continuous"}

    def _pre_capture(self, dev: CaptureDevice, settings: CaptureSettings) -> None:
        dev.set_readback_compression("raw")
        dev.set_analog_config(MODE_MIXED)

    def _do_capture(
        self,
        dev: CaptureDevice,
        settings: CaptureSettings,
        trigger: Optional[int | tuple[int, int]] = None,
        progress: Optional[ProgressCb] = None,
        stop_evt: Optional[threading.Event] = None,
    ) -> CaptureResult:
        nsamp = int(settings.num_samples)
        fstride = analog_frame_stride(MODE_MIXED)
        wstride = analog_wire_stride(MODE_MIXED)
        # SDRAM words per frame must match the HDL burst length, which is
        # (Analog_Frame_Len + 1) / 2.  For mixed mode Analog_Frame_Len=5
        # this gives 3 words per frame.
        words_per_frame = wstride // 2
        # Read two guard words: a stale leading SDRAM word has been observed
        # rotating mixed frames by one word.  The wire-format seam uses the
        # guaranteed zero high byte of each third word to recover alignment.
        sdram_words = nsamp * words_per_frame + 2
        # The ADC scan rate is fixed (49.7 kHz); words_per_frame scales it
        # up to the SDRAM word request rate the capture hardware expects.
        request_rate_hz = ADC_SCAN_FRAME_RATE_HZ * words_per_frame

        wire = dev.capture(
            rate_hz=request_rate_hz,
            nsamples=sdram_words,
            timeout=max(3, sdram_words // 10000 + 2),
            trigger=trigger,
            stop_evt=stop_evt,
            progress_cb=progress,
        )
        if not wire:
            raise HardwareError("Mixed capture returned 0 bytes — FPGA not responding")

        wire, _, _ = align_mixed_wire(wire, frame_count=nsamp)
        payload = wire_to_payload(wire, MODE_MIXED)[: nsamp * fstride]
        frames = decode_analog_frames(payload, MODE_MIXED)
        if not frames:
            raise HardwareError("Mixed capture returned no complete frames")

        digital = np.array([fr["digital"] for fr in frames], dtype=np.uint16)
        analog = {}
        adc = np.array([fr["adc"] for fr in frames], dtype=np.uint16)
        # Keep the ADC number in the channel id.  Mixed mode's two packed
        # lanes are the physical MAX1000 ADC1/ADC2 inputs (AIN3/AIN1), so
        # shifting them to a0/a1 would silently associate the wrong board
        # input with every waveform and downstream measurement.
        for ch in range(adc.shape[1]):
            analog[f"a{ch + 1}"] = adc_to_volts(adc[:, ch])

        # One frame per ADC scan: the time base is the measured frame rate,
        # not the divider's word rate.
        return CaptureResult(
            digital=digital,
            analog=analog,
            sample_rate=ADC_SCAN_FRAME_RATE_HZ,
        )
    def _recover(self, dev: CaptureDevice) -> None:
        super()._recover(dev)
        try:
            dev.set_analog_config(MODE_MIXED)
        except Exception:
            pass
