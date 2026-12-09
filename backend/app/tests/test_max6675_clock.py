"""SCK choices and fast-read timing of the MAX6675 bit-banger."""
import pytest

from app.hardware import max6675_clock as clock
from app.hardware.existing_host_adapter import (
    _MAX6675_PRECHARGED_FRAME_SYMBOLS, _MAX6675_TWO_PIN_FRAME_SYMBOLS)


def test_pattern_length_constant_matches_the_longest_fast_pattern():
    assert clock.LONGEST_FAST_PATTERN_SYMBOLS == max(
        len(_MAX6675_PRECHARGED_FRAME_SYMBOLS), len(_MAX6675_TWO_PIN_FRAME_SYMBOLS))


def test_default_is_one_of_the_choices():
    assert clock.DEFAULT_SCK_HZ in clock.SCK_CHOICES_HZ


@pytest.mark.parametrize("sck_hz", clock.SCK_CHOICES_HZ)
def test_every_choice_is_accurate_and_sampled_enough(sck_hz):
    div, rate, samples = clock.fast_capture(sck_hz)
    symbol_s = clock.symbol_period_s(div)

    assert clock.actual_sck_hz(sck_hz) == pytest.approx(sck_hz, rel=0.02)
    assert clock.actual_sck_hz(sck_hz) <= clock.MAX_CHIP_SCK_HZ
    assert symbol_s >= 100e-9                        # SCK high/low time of the chip
    assert rate * symbol_s >= 4                      # at least 4 samples a symbol
    # The window covers twice the longer pattern plus the generator start.
    pattern_s = clock.LONGEST_FAST_PATTERN_SYMBOLS * symbol_s
    assert samples / rate >= 2 * pattern_s + clock.START_ALLOWANCE_S
    # The capture rate is the sample clock over a whole number of clocks.
    assert clock.SAMPLE_CLK_HZ / rate == pytest.approx(round(clock.SAMPLE_CLK_HZ / rate), abs=1e-3)


def test_divider_and_capture_of_the_default_one_megahertz():
    assert clock.fast_capture(1_000_000) == (50, 10_020_000, 754)
    assert clock.fast_clock_ms(1_000_000) == pytest.approx(55 * 50.25 / 100.2e6 * 1000)


def test_fast_clock_time_shrinks_as_sck_rises():
    times = [clock.fast_clock_ms(hz) for hz in clock.SCK_CHOICES_HZ]
    assert times == sorted(times, reverse=True)
    assert times[0] < 1.0                            # 50 kHz still clocks in under 1 ms


def test_divider_has_a_floor():
    assert clock.fast_clk_div(100_000_000) == 2
