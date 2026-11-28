"""Unit tests for hw_validation.test_level_trigger (Test 14b2)."""
from unittest.mock import MagicMock, patch

import pytest

from app import hw_validation as hv

NS = 64


@pytest.fixture(autouse=True)
def quiet():
    old = (hv.PASS, hv.FAIL, hv.TOTAL, hv.SKIPPED)
    hv.PASS = hv.FAIL = hv.TOTAL = hv.SKIPPED = 0
    with patch.object(hv, "save_result"), patch.object(hv, "print_header"), \
         patch.object(hv, "log"), patch.object(hv.time, "sleep"), \
         patch.object(hv, "samples_to_channels",
                      side_effect=lambda rows, stride=2: (rows, len(rows[0]))):
        yield
    (hv.PASS, hv.FAIL, hv.TOTAL, hv.SKIPPED) = old


def rows(ch0_first=1, square=True, static=1, toggle_all=False):
    """16 channels: CH0 a square (or constant), the rest still or toggling."""
    out = []
    for c in range(16):
        if c == 0:
            if square:
                out.append([(i // 8) & 1 for i in range(NS)])
            else:
                out.append([ch0_first] * NS)
        elif toggle_all:
            out.append([i & 1 for i in range(NS)])
        else:
            out.append([static] * NS)
    return out


class FakeDev:
    """capture() answers like the board: a reference capture, then triggered ones."""

    def __init__(self, base=None, level=None, real=None, impossible=None):
        self.spi = MagicMock()
        self.calls = []
        self.base = rows() if base is None else base
        self.level = level            # value -> list of first CH0 samples (None = no data)
        self.real = real
        self.impossible = impossible

    def reset(self):
        pass

    def set_debug_ch0(self, *_args, **_kwargs):
        pass

    def capture(self, rate_hz, nsamples, timeout, trigger=None):
        self.calls.append((rate_hz, trigger))
        if trigger is None:
            return self.base
        mask, value = trigger
        if mask == 1:
            starts = self.level[value] if self.level else [value] * hv.LEVEL_TRIGGER_RUNS
            first = starts[sum(1 for _r, t in self.calls[:-1] if t == trigger)]
            return None if first is None else rows(ch0_first=first, square=False)
        k = (mask & ~1).bit_length() - 1
        wanted = (value >> k) & 1
        if wanted == 1:             # the still channels sit at 1
            return self.real if self.real is not False else None
        return self.impossible


def test_level_trigger_passes_when_every_capture_starts_in_the_state():
    dev = FakeDev(real=rows(ch0_first=1, square=False))
    hv.test_level_trigger(dev)
    assert hv.FAIL == 0 and hv.PASS == 5
    assert dev.calls[0] == (100_000, None)
    assert (10_000_000, (0b11, 0b11)) in dev.calls      # CH0=1, CH1=1
    assert (10_000_000, (0b11, 0b01)) in dev.calls      # CH1=0 never exists


def test_level_trigger_fails_without_a_reference_capture():
    dev = FakeDev()
    dev.base = None
    hv.test_level_trigger(dev)
    assert hv.FAIL == 1 and hv.PASS == 0


def test_level_trigger_fails_on_a_wrong_or_missing_first_sample():
    dev = FakeDev(level={1: [1, 0, 1, 1], 0: [0, None, 0, 0]},
                  real=rows(ch0_first=1, square=False))
    hv.test_level_trigger(dev)
    assert hv.FAIL == 2


def test_level_trigger_skips_the_pattern_when_no_channel_sits_still():
    dev = FakeDev(base=rows(toggle_all=True))
    hv.test_level_trigger(dev)
    assert hv.SKIPPED == 1 and hv.FAIL == 0


def test_level_trigger_fails_when_the_real_pattern_misses_or_the_impossible_fires():
    dev = FakeDev(real=False, impossible=rows(ch0_first=1, square=False))
    hv.test_level_trigger(dev)
    assert hv.FAIL == 2


def test_level_trigger_fails_when_the_real_pattern_starts_elsewhere():
    dev = FakeDev(real=rows(ch0_first=0, square=False))
    hv.test_level_trigger(dev)
    assert hv.FAIL == 1


def test_level_trigger_fails_when_ch0_is_quiet():
    dev = FakeDev(base=rows(square=False), real=rows(ch0_first=1, square=False))
    hv.test_level_trigger(dev)
    assert hv.FAIL == 1
