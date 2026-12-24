"""Narrow digital capture strategy (1, 2, 4 or 8 packed channels)."""
from __future__ import annotations

import threading
from typing import Optional

import numpy as np

from ...capture.session import CaptureSettings
from ..base import CaptureResult, HardwareError, NoTriggerError, ProgressCb
from .base import CaptureDevice, CaptureStrategy
from .digital import NO_PRE_TRIGGER

from driver.wire_format import (
    NARROW_FLAGS_MASK,
    narrow_digital_flags,
    narrow_group,
    unpack_narrow_digital_words,
)


def narrow_mode_note(base: int, lanes: int) -> str:
    """Diagnostic note naming the packed narrow group."""
    if lanes == 1:
        return f"Packed 1-channel narrow digital mode on d{base}"
    return (f"Packed {lanes}-channel narrow digital mode on "
            f"d{base}-d{base + lanes - 1}")


class NarrowDigitalCaptureStrategy(CaptureStrategy):
    """Packed high-speed digital capture of 1, 2, 4 or 8 adjacent channels.

    Each FPGA word holds 16 / lanes consecutive samples of the smallest
    aligned channel group that contains every enabled channel.
    """

    modes = {"digital_narrow", "digital_narrow_single"}

    def _pre_capture(self, dev: CaptureDevice, settings: CaptureSettings) -> None:
        dev.set_analog_config(0)

    def _do_capture(
        self,
        dev: CaptureDevice,
        settings: CaptureSettings,
        trigger: Optional[int | tuple[int, int]] = None,
        progress: Optional[ProgressCb] = None,
        stop_evt: Optional[threading.Event] = None,
    ) -> CaptureResult:
        nsamp = int(settings.num_samples)
        enabled = settings.enabled_digital or [0]
        try:
            base, lanes = narrow_group(enabled)
        except ValueError as exc:
            raise HardwareError(str(exc)) from exc
        per_word = 16 // lanes
        word_count = max(1, (nsamp + per_word - 1) // per_word)

        rate = float(settings.sample_rate)
        trig = settings.trigger
        # The single-shot mode triggers as the 16-channel one does.
        single = settings.mode == "digital_narrow_single"
        timeout = max(3, word_count // 10000 + 2)
        report = progress
        if single:
            # Each word holds per_word samples, so a slow capture lasts longer
            # than its word count suggests.
            floor_s = 3 if trig.type == "none" else 10
            timeout = max(floor_s, word_count // 10000 + 2,
                          int(nsamp / rate) + floor_s)
            if progress is not None:
                # the driver counts words; progress is shown in samples
                def report(data, read, _total):
                    progress(data, min(read * per_word, nsamp), nsamp)

        old_flags = dev.raw_flags
        dev.raw_flags = ((old_flags & ~NARROW_FLAGS_MASK)
                         | narrow_digital_flags(base, lanes))
        try:
            data = dev.capture(
                rate_hz=rate,
                nsamples=word_count,
                timeout=timeout,
                trigger=trigger,
                stop_evt=stop_evt,
                progress_cb=report,
                pre_trigger=0,
            )
        finally:
            dev.raw_flags = old_flags

        if not data:
            if (single and trig.type != "none"
                    and getattr(dev, "last_capture_untriggered", False) is True):
                raise NoTriggerError(
                    f"No trigger within {timeout} s. Check the signal on the trigger "
                    "channel, or change the trigger.")
            raise HardwareError("Narrow capture returned 0 bytes — FPGA not responding")

        digital = unpack_narrow_digital_words(
            data, channel=base, sample_count=nsamp, lanes=lanes)
        if lanes > 1:
            mask = 0
            for ch in enabled:
                mask |= 1 << int(ch)
            digital &= np.uint16(mask)
        capture_divider = max(0, round(dev.sample_clk / float(settings.sample_rate)) - 1)

        return CaptureResult(
            # The rate the hardware samples at, as in the digital strategy.
            sample_rate=float(dev.sample_clk) / (capture_divider + 1),
            digital=digital,
            # A register trigger starts the capture (the packer starts on
            # the run edge), so the trigger is the first sample.
            trigger_sample=(0 if single and trigger is not None
                            and trig.execution == "hardware" else None),
            warnings=[narrow_mode_note(base, lanes)] + (
                [NO_PRE_TRIGGER] if single and trig.type != "none"
                and trig.pre_trigger_samples else []),
            divider=capture_divider,
        )
