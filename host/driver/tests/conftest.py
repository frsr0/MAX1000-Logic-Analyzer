"""Driver tests run on a simulated clock.

The driver's timeouts here are as short as 10 ms. On the real clock one tick
of the Windows system clock (15.6 ms), or a pause of the process, uses such a
timeout up before the first look at the fake device, and the test fails.
"""
import threading
import time
from types import SimpleNamespace

import pytest

_MODULES = ("driver.ols_spi", "driver.ols_spi_device", "driver.spi_protocol")
_READ_S = 1e-4      # each look costs a little, so a busy loop still times out


class SteadyClock:
    """Moves only when it is read or slept on, never because time passed."""

    def __init__(self):
        self._now = 1000.0
        self._lock = threading.Lock()

    def _advance(self, seconds):
        with self._lock:
            self._now += seconds
            return self._now

    def read(self):
        return self._advance(_READ_S)

    def sleep(self, seconds):
        time.sleep(seconds)     # still lets other threads run
        self._advance(seconds)


@pytest.fixture(autouse=True)
def steady_clock(monkeypatch):
    clock = SteadyClock()
    for name in _MODULES:
        monkeypatch.setattr(f"{name}.time", SimpleNamespace(
            time=clock.read, monotonic=clock.read, perf_counter=clock.read,
            sleep=clock.sleep))
    return clock
