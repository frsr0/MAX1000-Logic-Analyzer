"""ADC frame rates per FPGA image, and frame decimation.

The FPGA writes one analog frame per ADC conversion (one-channel), per two
conversions (mixed: ADC1 and ADC2) or one sample per conversion round-robin
over four lanes (packed four-channel), whatever capture rate is requested, so
the time base is the ADC's own conversion rate:

* before image generation 7 the ADC converted at 99.4 kS/s (an 11.93 MHz
  clock divided by 40, and a command issue that waited for each result);
* from generation 7 it converts back to back from a 9.92 MHz clock divided by
  10: ADC_FAST_FRAME_RATE_HZ, measured from the ring producer on the board.

Generation 7 also keeps one frame in every K (REG_FLAGS bits 31:24 = K - 1)
on the frame path (one-channel and mixed), counted in real ADC frames, so a
lower rate is exactly the full rate / K. Packed four-channel capture is not
decimated.

Generation 8 adds a two-lane packed sweep (A, B, A, B): each of the two
inputs is converted every other slot, at half the ADC rate.
"""
from __future__ import annotations

ADC_LEGACY_FRAME_RATE_HZ = 99_400.0
ADC_FAST_FRAME_RATE_HZ = 992_080.0
ADC_FAST_MIN_GENERATION = 7
PACKED_PAIR_MIN_GENERATION = 8

ANALOG_DECIMATION_SHIFT = 24
ANALOG_DECIMATION_MASK = 0xFF << ANALOG_DECIMATION_SHIFT
MAX_DECIMATION = 256


def fast_adc(dev) -> bool:
    """True for an image whose ADC converts at the generation-7 rate."""
    try:
        return int(getattr(dev, "image_generation", 0) or 0) >= ADC_FAST_MIN_GENERATION
    except (TypeError, ValueError):
        return False


def adc_frame_rate_hz(dev) -> float:
    """One-channel analog frames per second at full rate on this image."""
    return ADC_FAST_FRAME_RATE_HZ if fast_adc(dev) else ADC_LEGACY_FRAME_RATE_HZ


def scan_frame_rate_hz(dev) -> float:
    """Mixed frames per second at full rate (two conversions per frame)."""
    return adc_frame_rate_hz(dev) / 2


def packed_lane_rate_hz(dev) -> float:
    """Samples per second per lane in packed four-channel capture."""
    return adc_frame_rate_hz(dev) / 4


def packed_pair(dev) -> bool:
    """True for an image with the two-lane packed sweep (generation 8)."""
    try:
        return int(getattr(dev, "image_generation", 0) or 0) >= PACKED_PAIR_MIN_GENERATION
    except (TypeError, ValueError):
        return False


def pair_rate_hz(dev) -> float:
    """Samples per second per input in the two-lane packed sweep."""
    return adc_frame_rate_hz(dev) / 2


def decimation_for(dev, full_rate_hz: float, requested_hz: float) -> int:
    """Frames kept: one in K, the K whose rate is nearest the request.

    Always 1 on an image without frame decimation, and at or above the
    full rate.
    """
    if not fast_adc(dev) or requested_hz <= 0 or requested_hz >= full_rate_hz:
        return 1
    return max(1, min(MAX_DECIMATION, round(full_rate_hz / float(requested_hz))))


def decimation_flags(k: int) -> int:
    """REG_FLAGS bits for keeping one frame in every *k*."""
    return ((max(1, min(MAX_DECIMATION, int(k))) - 1) << ANALOG_DECIMATION_SHIFT)


def apply_decimation(dev, k: int) -> None:
    """Set the frame decimation bits of the device's REG_FLAGS shadow."""
    dev.raw_flags = (dev.raw_flags & ~ANALOG_DECIMATION_MASK) | decimation_flags(k)
