"""SCK clock choices and fast-read timing for the MAX6675 bit-banger.

The generator runs one symbol per clock half period: a symbol lasts
``(div - 1 + 1.25) / sys_clk`` with ``div`` the ``spi_clk_div`` argument of the
host driver, so SCK is ``sys_clk / (2 * (div + 0.25))``. The capture samples at
``sample_clk / k`` for an integer ``k`` (the driver rounds
``sample_clk / rate_hz``). This module turns a wanted SCK into the divider, the
capture rate and the capture length, and says how long the clocking takes.

The MAX6675 allows SCK up to 4.3 MHz, high and low times of at least 100 ns,
and holds data valid 100 ns after SCK falls. Every choice below has at least
five samples per symbol and gave no bad frame in 200 fast reads of each kind on
the bench (2026-12-09, jumper wires). 4 MHz (real 4.09 MHz, 122 ns half
period) returned a wrong frame every time, so it is not offered; the chip
limit, ``MAX_CHIP_SCK_HZ``, is only an upper bound for ``max6675_read``.
"""
from __future__ import annotations

import math

SYS_CLK_HZ = 100_200_000        # generator clock of the FAST_SPEED image
SAMPLE_CLK_HZ = 200_400_000     # capture sample clock (twice the generator clock)
SCK_CHOICES_HZ = (50_000, 100_000, 250_000, 500_000, 1_000_000, 2_000_000)
DEFAULT_SCK_HZ = 1_000_000
MAX_CHIP_SCK_HZ = 4_300_000
SAMPLES_PER_SYMBOL = 5          # the capture takes at least this many samples a symbol
# The longest fast pattern (the precharged PMOD read) has this many symbols; the
# D-pin two-pin pattern has 44. The capture window is twice the longer one plus
# the time the generator needs to start after the capture is armed.
LONGEST_FAST_PATTERN_SYMBOLS = 55
START_ALLOWANCE_S = 20e-6


def fast_clk_div(sck_hz: int) -> int:
    """The ``spi_clk_div`` that gives about *sck_hz* (symbol = div + 0.25 clocks)."""
    return max(2, round(SYS_CLK_HZ / (2 * sck_hz) - 0.25))


def symbol_period_s(clk_div: int) -> float:
    """Length of one generator symbol for a divider."""
    return (clk_div - 1 + 1.25) / SYS_CLK_HZ


def actual_sck_hz(sck_hz: int) -> float:
    """The SCK the generator really produces for a wanted *sck_hz*."""
    return 1.0 / (2 * symbol_period_s(fast_clk_div(sck_hz)))


def fast_capture(sck_hz: int) -> tuple:
    """(clk_div, capture rate in Hz, sample count) of a fast read at *sck_hz*."""
    clk_div = fast_clk_div(sck_hz)
    symbol_s = symbol_period_s(clk_div)
    step = max(1, math.floor(symbol_s * SAMPLE_CLK_HZ / SAMPLES_PER_SYMBOL))
    rate_hz = round(SAMPLE_CLK_HZ / step)
    window_s = 2 * LONGEST_FAST_PATTERN_SYMBOLS * symbol_s + START_ALLOWANCE_S
    return clk_div, rate_hz, math.ceil(window_s * rate_hz)


def fast_clock_ms(sck_hz: int) -> float:
    """Milliseconds the longest fast pattern spends clocking at *sck_hz*."""
    return LONGEST_FAST_PATTERN_SYMBOLS * symbol_period_s(fast_clk_div(sck_hz)) * 1000
