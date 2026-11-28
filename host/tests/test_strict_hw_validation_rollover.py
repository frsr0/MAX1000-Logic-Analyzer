"""Mocked tests for the soak-mode additions: the HW_VALIDATION_SOAK_S /
HW_VALIDATION_ROLLOVER_S knobs, the watchdog growth, and the 2**32 producer
rollover soak (``soak_live_rollover``).

The fake device yields 6-tuples exactly as ``stream_ring_capture(...,
include_cursor=True)`` does. The wrap point is shrunk by patching
``ROLLOVER_WRAP_SAMPLES`` so a few dozen small windows stand in for ~86 s.
"""
import os
import sys
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from app import hw_validation as hv
from tests.test_strict_hw_validation_live_regressions import SAMPLE_CLK, Clock

WINDOW = 2048
ACTUAL = SAMPLE_CLK / round(SAMPLE_CLK / hv.ROLLOVER_RATE_HZ)
STEP = WINDOW / ACTUAL
MASK = (1 << 32) - 1
WRAP_PRODUCER0 = (1 << 32) - 5 * WINDOW
WRAP_CURSOR0 = (1 << 32) - 7 * WINDOW
SMALL_WRAP = 20_000          # samples; ~4e-4 s at 50.1 MS/s
DURATION = 6e-4              # seconds; > 1.05 * SMALL_WRAP / ACTUAL


@pytest.fixture(autouse=True)
def quiet_rollover(tmp_path):
    old = (hv.PASS, hv.FAIL, hv.TOTAL, hv.SKIPPED, hv.RESULTS_DIR)
    old_artifacts = list(hv.RUN_ARTIFACTS)
    old_failures = list(hv.RUN_FAILURES)
    hv.PASS = hv.FAIL = hv.TOTAL = hv.SKIPPED = 0
    hv.RESULTS_DIR = str(tmp_path)
    env = {k: v for k, v in os.environ.items()
           if k not in (hv.SOAK_DURATION_ENV, hv.ROLLOVER_DURATION_ENV,
                        hv.ROLLOVER_RATE_ENV,
                        hv.WATCHDOG_TIMEOUT_ENV, hv.WATCHDOG_CHILD_ENV)}
    with patch.dict(os.environ, env, clear=True), \
         patch.object(hv, "save_result"), patch.object(hv, "print_header"), \
         patch.object(hv, "log"), patch.object(hv.time, "sleep"):
        yield
    hv.RUN_ARTIFACTS[:] = old_artifacts
    hv.RUN_FAILURES[:] = old_failures
    (hv.PASS, hv.FAIL, hv.TOTAL, hv.SKIPPED, hv.RESULTS_DIR) = old


class RolloverDevice:
    sample_clk = SAMPLE_CLK

    def __init__(self, script=(), dropped=0, raises=None):
        self.pkt = MagicMock()
        self.spi = MagicMock()
        self.script = script
        self.dropped = dropped
        self.raises = raises
        self.debug_calls = []
        self.codecs = []
        self.stream_call = None
        self._gap = False
        self._rle_stream_supported = True

    def reset(self):
        pass

    def set_analog_config(self, _mode):
        pass

    def set_debug_ch0(self, enable, **kwargs):
        self.debug_calls.append((enable, kwargs))

    def set_readback_compression(self, codec):
        self.codecs.append(codec)

    def read_dropped_samples(self):
        return self.dropped

    def consume_stream_gap(self):
        gap, self._gap = self._gap, False
        return gap

    def stream_ring_capture(self, rate, window, stop, include_cursor=False):
        self.stream_call = (rate, window, include_cursor)
        for gap, item in self.script:
            self._gap = gap
            yield item
            if stop.is_set():
                return
        if self.raises is not None:
            raise self.raises


def make_script(n=20, producer0=WRAP_PRODUCER0, cursor0=WRAP_CURSOR0,
                gap_at=(), overrun_from=None, other=False, no_producer=False,
                backward_at=None, total_regress_at=None, cursor_break_at=None,
                half_scale=1.0):
    half = ACTUAL / hv.ROLLOVER_SOURCE_HZ / 2 * half_scale
    items = []
    start = total = 0
    cursor, producer = cursor0, producer0
    for k in range(n):
        gap = k in gap_at
        if gap:
            start += 777
            cursor = (cursor + 100) & MASK
        if k == cursor_break_at:
            cursor = (cursor + 5) & MASK
        idx = np.arange(start, start + WINDOW)
        words = (np.floor(idx / half).astype(np.int64) & 1).astype("<u2")
        if other:
            words = words | ((idx & 1) << 1).astype("<u2")
        if k != total_regress_at:
            total += WINDOW
        prod = producer
        if k == backward_at:
            prod = (producer - WINDOW - 5) & MASK
        timing = {} if no_producer else {"producer_index": prod}
        overrun = 1 if overrun_from is not None and k >= overrun_from else 0
        items.append((gap, (words.tobytes(), total, WINDOW, overrun, cursor,
                            timing)))
        start += WINDOW
        cursor = (cursor + WINDOW) & MASK
        producer = (producer + WINDOW) & MASK
    return items


def run_rollover(dev, duration_s=DURATION, clock=None, small_wrap=True,
                 windowed=False, **patches):
    """Run the rollover soak on ``dev``. By default the 50.1 MS/s fake stream
    is judged as lossless (all checks); ``windowed=True`` keeps the real
    3.34 MS/s lossless ceiling, so the rate and gap checks become reports."""
    clock = clock or Clock(STEP)
    ctx = [patch.object(hv.time, "perf_counter", clock),
           patch.object(hv.threading, "Timer")]
    if not windowed:
        ctx.append(patch.object(hv, "ROLLOVER_LOSSLESS_MAX_HZ", 1e12))
    if small_wrap:
        ctx.append(patch.object(hv, "ROLLOVER_WRAP_SAMPLES", SMALL_WRAP))
    for name, value in patches.items():
        ctx.append(patch.object(hv, name, value))
    from contextlib import ExitStack
    with ExitStack() as stack:
        mocks = [stack.enter_context(c) for c in ctx]
        hv.soak_live_rollover(dev, duration_s=duration_s)
    return mocks[1]


def failures():
    return list(hv.RUN_FAILURES)


# ------------------------------------------------------------ rollover body

def test_rollover_passes_for_a_clean_run_that_crosses_the_wrap():
    dev = RolloverDevice(make_script())
    timer = run_rollover(dev, ROLLOVER_LOG_EVERY_S=STEP * 3)
    assert hv.FAIL == 0 and hv.SKIPPED == 0, failures()
    assert hv.PASS == 14
    assert dev.stream_call == (hv.ROLLOVER_RATE_HZ, hv.ROLLOVER_WINDOW, True)
    assert dev.debug_calls[0] == (True, {"freq_hz": hv.ROLLOVER_SOURCE_HZ})
    assert dev.debug_calls[-1][0] is False
    assert dev.codecs == ["rle"]
    assert timer.call_args.args[0] == pytest.approx(DURATION + 30.0)
    assert timer.return_value.cancel.call_count == 1


def test_rollover_short_run_skips_the_wrap_checks_with_an_info_line():
    dev = RolloverDevice(make_script(producer0=1000, cursor0=500))
    run_rollover(dev, small_wrap=False)
    assert hv.FAIL == 0 and hv.SKIPPED == 0, failures()
    assert hv.PASS == 11


def test_rollover_duration_defaults_to_the_env_override():
    dev = RolloverDevice(make_script())
    with patch.dict(os.environ, {hv.ROLLOVER_DURATION_ENV: str(DURATION)}), \
         patch.object(hv.time, "perf_counter", Clock(STEP)), \
         patch.object(hv.threading, "Timer") as timer, \
         patch.object(hv, "ROLLOVER_LOSSLESS_MAX_HZ", 1e12), \
         patch.object(hv, "ROLLOVER_WRAP_SAMPLES", SMALL_WRAP):
        hv.soak_live_rollover(dev)
    assert hv.FAIL == 0 and hv.PASS == 14, failures()
    assert timer.call_args.args[0] == pytest.approx(DURATION + 30.0)


def test_rollover_needed_time_covers_the_wrap_plus_margin():
    needed = hv._rollover_needed_s(ACTUAL)
    assert needed == pytest.approx((1 << 32) / ACTUAL * 1.10 + 10.0)
    assert needed > (1 << 32) / ACTUAL
    assert 95 < needed < 115      # ~104.5 s at 50.1 MS/s
    assert hv._rollover_duration_s(ACTUAL) == pytest.approx(needed)
    with patch.dict(os.environ, {hv.ROLLOVER_DURATION_ENV: "7.5"}):
        assert hv._rollover_duration_s(ACTUAL) == 7.5


def test_rollover_without_producer_readings_skips_and_checks_the_cursor_only():
    dev = RolloverDevice(make_script(no_producer=True))
    run_rollover(dev)
    assert hv.FAIL == 0, failures()
    assert hv.SKIPPED == 1


def test_rollover_fails_when_the_producer_never_wraps():
    dev = RolloverDevice(make_script(producer0=1000))
    run_rollover(dev)
    assert hv.FAIL == 1
    assert any("producer index crossed 2**32" in m for m in failures())


def test_rollover_fails_when_the_cursor_never_wraps():
    dev = RolloverDevice(make_script(cursor0=1000))
    run_rollover(dev)
    assert any("logical cursor crossed 2**32" in m for m in failures())
    assert not any("producer index crossed" in m for m in failures())


def test_rollover_fails_when_nothing_wraps_and_no_data_is_validated_after_it():
    dev = RolloverDevice(make_script(producer0=1000, cursor0=1000))
    run_rollover(dev)
    assert hv.FAIL == 3
    assert any("CH0 data validated after the wrap (0 runs)" in m
               for m in failures())


def test_rollover_flags_a_backward_producer_reading():
    dev = RolloverDevice(make_script(backward_at=10))
    run_rollover(dev)
    assert any("producer index never moved backward" in m for m in failures())


def test_rollover_flags_a_total_regression():
    dev = RolloverDevice(make_script(total_regress_at=10))
    run_rollover(dev)
    assert any("monotonic" in m for m in failures())


def test_rollover_flags_a_cursor_discontinuity():
    dev = RolloverDevice(make_script(cursor_break_at=10))
    run_rollover(dev)
    assert any("cursor continuous" in m for m in failures())


def test_rollover_gap_is_counted_and_resets_the_data_check():
    dev = RolloverDevice(make_script(gap_at=(9,)))
    run_rollover(dev)
    # The phase jump across the gap must not read as a bad CH0 run, and the
    # cursor jump is not a continuity break: only the gap check fails.
    assert hv.FAIL == 1, failures()
    assert any("no overruns or resyncs" in m for m in failures())


def test_rollover_overrun_fails_without_a_data_complaint():
    dev = RolloverDevice(make_script(overrun_from=9))
    run_rollover(dev)
    assert hv.FAIL == 1, failures()
    assert any("no overruns or resyncs" in m for m in failures())


def test_rollover_fails_on_distorted_ch0_runs():
    dev = RolloverDevice(make_script(half_scale=1.5))
    run_rollover(dev)
    assert any("CH0 runs within" in m for m in failures())


def test_rollover_fails_on_other_bit_changes():
    dev = RolloverDevice(make_script(other=True))
    run_rollover(dev)
    assert any("CH0 runs within" in m for m in failures())


def test_rollover_fails_when_the_reader_fell_back_to_block_reads():
    dev = RolloverDevice(make_script())
    dev._rle_stream_supported = False
    run_rollover(dev)
    assert hv.FAIL == 1
    assert any("no fallback" in m for m in failures())


def test_rollover_fails_on_a_stall_between_windows():
    times = [k * STEP for k in range(20)]
    times = times[:6] + [t + 5.0 for t in times[6:]]
    it = iter(times)
    dev = RolloverDevice(make_script())
    run_rollover(dev, clock=lambda: next(it), duration_s=5.0)
    assert any("longest gap" in m for m in failures())


def test_rollover_fails_when_the_stream_ends_before_the_duration():
    dev = RolloverDevice(make_script(n=4))
    run_rollover(dev, small_wrap=False, duration_s=1.0)
    assert any("ran the full" in m for m in failures())


def test_rollover_fails_when_the_rate_is_too_low():
    dev = RolloverDevice(make_script())
    run_rollover(dev, clock=Clock(STEP * 2))
    assert any("steady rate" in m for m in failures())
    assert any("producer advances at the sample rate" in m for m in failures())


def test_rollover_windowed_rate_reports_gaps_and_rate_without_failing():
    # Above the 3.34 MS/s lossless ceiling the reader skips between newest
    # windows: gaps, overruns and a low steady rate are reported, not failed,
    # while the wrap, continuity and CH0 checks still apply.
    dev = RolloverDevice(make_script(gap_at=(9,), overrun_from=12))
    run_rollover(dev, clock=Clock(STEP * 2), windowed=True)
    assert hv.FAIL == 1, failures()        # only the producer-rate check
    assert any("producer advances at the sample rate" in m for m in failures())
    assert not any("steady rate" in m or "no overruns" in m for m in failures())


def test_rollover_windowed_clean_run_has_two_fewer_checks():
    dev = RolloverDevice(make_script())
    run_rollover(dev, windowed=True)
    assert hv.FAIL == 0 and hv.SKIPPED == 0, failures()
    assert hv.PASS == 12


def test_rollover_windowed_still_fails_on_bad_ch0_runs():
    dev = RolloverDevice(make_script(half_scale=1.5))
    run_rollover(dev, windowed=True)
    assert any("CH0 runs within" in m for m in failures())


def test_rollover_rate_env_selects_the_stream_rate_and_lossless_checks():
    dev = RolloverDevice(make_script())
    with patch.dict(os.environ, {hv.ROLLOVER_RATE_ENV: "3340000"}):
        assert hv._rollover_rate_hz() == 3_340_000
        run_rollover(dev, windowed=True, small_wrap=False,
                     clock=Clock(STEP * 100))
    assert dev.stream_call[0] == 3_340_000
    # Lossless at 3.34 MS/s: the steady-rate check runs, and fails against a
    # fake stream that delivers only ~0.5 MS/s.
    assert any("steady rate" in m for m in failures())


def test_rollover_rate_env_rejects_bad_values_in_hz():
    with patch.dict(os.environ, {hv.ROLLOVER_RATE_ENV: "fast"}):
        with pytest.raises(ValueError, match="number of Hz"):
            hv._rollover_rate_hz()


def test_rollover_reports_a_nonzero_dropped_counter():
    dev = RolloverDevice(make_script(), dropped=7)
    run_rollover(dev)
    assert hv.FAIL == 1
    assert any("dropped-sample counter is 0" in m for m in failures())


def test_rollover_skips_when_the_dropped_counter_is_unknown():
    dev = RolloverDevice(make_script(), dropped=None)
    run_rollover(dev)
    assert hv.FAIL == 0 and hv.SKIPPED == 1


def test_rollover_stream_error_is_reported_and_cleaned_up():
    dev = RolloverDevice(make_script(n=16), raises=RuntimeError("no progress"))
    timer = run_rollover(dev, duration_s=1e9, small_wrap=False)
    assert any("without raising (no progress)" in m for m in failures())
    assert dev.debug_calls[-1][0] is False
    assert timer.return_value.cancel.call_count == 1


def test_rollover_with_fewer_than_two_windows_fails_early():
    dev = RolloverDevice(make_script(n=1))
    run_rollover(dev)
    assert hv.FAIL == 1 and hv.PASS == 0 and hv.TOTAL == 1
    assert any("only 1 window" in m for m in failures())


def test_rollover_with_no_windows_includes_the_stream_error():
    dev = RolloverDevice([], raises=OSError("usb"))
    run_rollover(dev)
    assert any("only 0 window(s) arrived (usb)" in m for m in failures())


# --------------------------------------------------------- square-wave checker

def _wave(n, half=10, start=0):
    idx = np.arange(start, start + n)
    return ((idx // half) & 1).astype("<u2")


def test_checker_ignores_empty_and_odd_length_data():
    chk = hv._SquareWaveChecker(10)
    chk.feed(b"")
    chk.feed(b"\x01")
    assert chk.samples == 0 and chk.runs == 0


def test_checker_joins_windows_and_counts_runs_across_the_boundary():
    chk = hv._SquareWaveChecker(10)
    chk.feed(_wave(25).tobytes())
    chk.feed(_wave(25, start=25).tobytes())
    assert chk.samples == 50
    assert chk.runs == 3 and chk.bad == 0 and chk.other == 0


def test_checker_handles_a_window_without_edges_and_reset():
    chk = hv._SquareWaveChecker(10)
    chk.feed(np.zeros(5, dtype="<u2").tobytes())
    chk.feed(_wave(40, start=5).tobytes())
    runs = chk.runs
    chk.reset()
    chk.feed(np.zeros(3, dtype="<u2").tobytes())
    assert chk.runs == runs
    chk.feed((np.ones(40, dtype="<u2") * 2).tobytes())
    assert chk.runs == runs and chk.bad == 0


def test_checker_flags_bad_runs_and_other_bits():
    chk = hv._SquareWaveChecker(10)
    words = _wave(60)
    words[30:34] = 0           # shortens/lengthens neighbouring runs
    words[5] |= 2              # a stray bit-1 toggle
    chk.feed(words.tobytes())
    assert chk.bad >= 1 and chk.other >= 2


# --------------------------------------------------- env knobs and watchdog

@pytest.mark.parametrize("raw", ["abc", "0", "-3", "nan", "inf", ""])
def test_positive_seconds_env_rejects_bad_values(raw):
    with patch.dict(os.environ, {"X_SECONDS": raw}):
        with pytest.raises(ValueError, match="X_SECONDS must be a finite number"):
            hv._positive_seconds_env("X_SECONDS", 5.0)


def test_positive_seconds_env_accepts_floats_and_defaults():
    assert hv._positive_seconds_env("X_SECONDS_UNSET", 5.0) == 5.0
    with patch.dict(os.environ, {"X_SECONDS": "0.25"}):
        assert hv._positive_seconds_env("X_SECONDS", 5.0) == 0.25


def test_soak_duration_follows_the_env_var():
    assert hv._soak_duration_s() == 60.0
    with patch.dict(os.environ, {hv.SOAK_DURATION_ENV: "12.5"}):
        assert hv._soak_duration_s() == 12.5


def test_rle_soak_uses_the_env_duration_and_a_matching_watchdog():
    from tests.test_strict_hw_validation_soak import NOMINAL_STEP, StopAwareDevice, _windows
    dev = StopAwareDevice(script=_windows(1000), dropped=0)
    with patch.dict(os.environ, {hv.SOAK_DURATION_ENV: "3"}), \
         patch.object(hv.time, "perf_counter", Clock(NOMINAL_STEP)), \
         patch.object(hv.threading, "Timer") as timer:
        hv.soak_live_rle_sustained(dev)
    assert hv.FAIL == 0
    assert timer.call_args.args[0] == pytest.approx(3.0 + 30.0)


def test_soak_watchdog_default_and_growth():
    rollover = hv._rollover_duration_s(hv.ROLLOVER_RATE_HZ)
    assert hv._mode_default_timeout("soak") == 300       # 60 + ~104 + 120 < 300
    assert hv._mode_default_timeout("analog") == hv.WATCHDOG_DEFAULTS["analog"]
    with patch.dict(os.environ, {hv.SOAK_DURATION_ENV: "600"}):
        want = int(np.ceil(600 + rollover + hv.SOAK_WATCHDOG_SETUP_S))
        assert hv._mode_default_timeout("soak") == want
        assert hv._watchdog_timeout("soak") == want
    with patch.dict(os.environ, {hv.ROLLOVER_DURATION_ENV: "1000"}):
        assert hv._mode_default_timeout("soak") == int(
            np.ceil(60 + 1000 + hv.SOAK_WATCHDOG_SETUP_S))


def test_explicit_watchdog_timeout_still_wins_over_soak_growth():
    with patch.dict(os.environ, {hv.SOAK_DURATION_ENV: "600",
                                 hv.WATCHDOG_TIMEOUT_ENV: "123"}):
        assert hv._watchdog_timeout("soak") == 123


def test_bad_watchdog_timeout_value_falls_back_to_the_grown_default(capsys):
    with patch.dict(os.environ, {hv.SOAK_DURATION_ENV: "600",
                                 hv.WATCHDOG_TIMEOUT_ENV: "soon"}):
        assert hv._watchdog_timeout("soak") > 300
    assert "must be seconds" in capsys.readouterr().out


def test_watchdog_rejects_a_bad_soak_env_before_spawning(capsys):
    with patch.object(sys, "argv", ["hw_validation.py", "soak"]), \
         patch.dict(os.environ, {hv.SOAK_DURATION_ENV: "-1"}), \
         patch.object(hv.subprocess, "run") as run:
        assert hv._run_under_watchdog() == 2
    run.assert_not_called()
    assert hv.SOAK_DURATION_ENV in capsys.readouterr().out


@pytest.mark.parametrize("env", [hv.SOAK_DURATION_ENV, hv.ROLLOVER_DURATION_ENV,
                                 hv.ROLLOVER_RATE_ENV])
def test_main_soak_only_rejects_bad_env_without_touching_the_device(env, capsys):
    with patch.dict(os.environ, {env: "0"}), \
         patch.object(hv, "OLSDeviceSPI") as dev_cls:
        assert hv.main_soak_only() == 2
    dev_cls.assert_not_called()
    assert env in capsys.readouterr().out


def test_main_soak_only_runs_the_rollover_after_the_rle_soak():
    dev = RolloverDevice()
    dev.open = MagicMock()
    dev.close = MagicMock()
    dev.sys_clk = SAMPLE_CLK
    order = []
    with patch.object(hv, "OLSDeviceSPI", return_value=dev), \
         patch.object(hv, "soak_live_rle_sustained",
                      side_effect=lambda d: order.append(("rle", d))), \
         patch.object(hv, "soak_live_rollover",
                      side_effect=lambda d: order.append(("rollover", d))), \
         patch.object(hv, "write_run_summary"):
        assert hv.main_soak_only() == 0
    assert order == [("rle", dev), ("rollover", dev)]
