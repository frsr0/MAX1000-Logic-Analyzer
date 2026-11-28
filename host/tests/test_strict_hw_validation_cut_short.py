"""Cut-short stream regression check and the --allow-skips exit policy."""
import os
import random
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import pytest

from app import hw_validation as hv
from tests.test_strict_hw_validation_orchestration import _device, _patched_hardware_tests

BACK = hv.CUT_SHORT_BAND_BACK
COUNT = hv.CUT_SHORT_COUNT
BAND = random.Random(7).randbytes((COUNT + 2 * BACK) * 2)
REF = BAND[BACK * 2:(BACK + COUNT) * 2]


@pytest.fixture(autouse=True)
def clean_state(tmp_path):
    old = (hv.PASS, hv.FAIL, hv.TOTAL, hv.SKIPPED, hv.RESULTS_DIR,
           hv._ALLOW_SKIPS_ARGV)
    hv.PASS = hv.FAIL = hv.TOTAL = hv.SKIPPED = 0
    hv.RESULTS_DIR = str(tmp_path)
    hv._ALLOW_SKIPS_ARGV = False
    failures = list(hv.RUN_FAILURES)
    artifacts = list(hv.RUN_ARTIFACTS)
    with patch.object(hv, "log"), patch.dict(os.environ, {}, clear=False):
        os.environ.pop(hv.ALLOW_SKIPS_ENV, None)
        yield
    (hv.PASS, hv.FAIL, hv.TOTAL, hv.SKIPPED, hv.RESULTS_DIR,
     hv._ALLOW_SKIPS_ARGV) = old
    hv.RUN_FAILURES[:] = failures
    hv.RUN_ARTIFACTS[:] = artifacts


class Pkt:
    def __init__(self, dev):
        self.dev = dev
        self.transaction = MagicMock()

    def get_status(self):
        return self.dev.status

    def start_rle_stream_read(self, start, count):
        return self.dev.stream("rle")

    def start_raw_stream_read(self, start, count):
        return self.dev.stream("raw")


class CutDevice:
    """Fake device whose spi hooks are really replaced by the check."""

    def __init__(self, shift=0, cut=True, post_error=False, status=None):
        self.shift = shift
        self.cut = cut
        self.post_error = post_error
        self.status = {"oldest_index": 100} if status is None else status
        self.reads = {"rle": 0, "raw": 0}
        self.codecs = []
        self.debug = []
        self.spi = MagicMock()
        self.orig_chunks = lambda request, **kw: (i for i in range(5))
        self.orig_clock = lambda n, stop_evt=None: n
        self.spi.stream_command_chunks = self.orig_chunks
        self.spi.stream_command_clock = self.orig_clock
        self.pkt = Pkt(self)
        self.consumed = []

    def reset(self):
        pass

    def set_analog_config(self, _mode):
        pass

    def set_debug_ch0(self, on, **_kw):
        self.debug.append(on)

    def set_readback_compression(self, codec):
        self.codecs.append(codec)

    def stream_ring_capture(self, _rate, _window, _stop):
        for _ in range(3):
            yield b"", 0, 0, 0

    def read_capture_range(self, start, count):
        assert count == len(BAND) // 2
        return BAND

    def stream(self, kind):
        self.reads[kind] += 1
        n = self.reads[kind]
        if kind == "rle":
            cut = self.spi.stream_command_chunks is not self.orig_chunks
            if cut and self.cut:
                self.consumed = list(self.spi.stream_command_chunks("req"))
                raise RuntimeError("rle cut")
        else:
            cut = self.spi.stream_command_clock is not self.orig_clock
            if cut and self.cut:
                assert self.spi.stream_command_clock(8192) == 4096
                self.spi.stream_command_clock(8192)
        if n == 2 and self.post_error:
            raise OSError("boom")
        if n == 2 and self.shift:
            return 0, 0, BAND[(BACK + self.shift) * 2:][:COUNT * 2]
        return 0, 0, REF


def test_cut_short_passes_when_next_read_matches_reference():
    dev = CutDevice()
    hv.test_cut_short_stream_offset(dev)
    assert (hv.PASS, hv.FAIL, hv.SKIPPED) == (4, 0, 0)
    assert dev.consumed == [0, 1]
    assert dev.codecs[-1] == "rle" and dev.debug == [True, False]
    dev.pkt.transaction.assert_called()
    # the monkeypatched transport hooks are restored
    assert dev.spi.stream_command_chunks is dev.orig_chunks
    assert dev.spi.stream_command_clock is dev.orig_clock


def test_cut_short_failure_reports_the_measured_offset():
    dev = CutDevice(shift=250)
    hv.test_cut_short_stream_offset(dev)
    assert hv.FAIL == 2 and hv.PASS == 2
    assert any("sample offset=250" in m for m in hv.RUN_FAILURES)


def test_cut_short_failure_reports_early_offset_and_not_found():
    dev = CutDevice(shift=-100)
    hv.test_cut_short_stream_offset(dev)
    assert any("sample offset=-100" in m for m in hv.RUN_FAILURES)
    hv.RUN_FAILURES.clear()
    short = CutDevice()
    short.stream_orig = short.stream

    def stream(kind):
        short.stream_orig(kind)
        if short.reads[kind] == 2:
            return 0, 0, b"short"
        return 0, 0, REF

    short.stream = stream
    hv.test_cut_short_stream_offset(short)
    assert any("not found in band" in m for m in hv.RUN_FAILURES)


def test_cut_short_fails_when_the_cut_did_not_happen():
    dev = CutDevice(cut=False)
    hv.test_cut_short_stream_offset(dev)
    assert hv.FAIL == 2 and hv.PASS == 2
    assert any("actually cut" in m for m in hv.RUN_FAILURES)


def test_cut_short_fails_when_next_read_raises():
    dev = CutDevice(post_error=True)
    hv.test_cut_short_stream_offset(dev)
    assert hv.FAIL == 2
    assert any("next read raised OSError: boom" in m for m in hv.RUN_FAILURES)


def test_cut_short_skips_without_stream_reads_or_ring_cursor():
    dev = CutDevice()
    Pkt.start_rle_stream_read_saved = Pkt.start_rle_stream_read
    del Pkt.start_rle_stream_read
    try:
        hv.test_cut_short_stream_offset(dev)
    finally:
        Pkt.start_rle_stream_read = Pkt.start_rle_stream_read_saved
        del Pkt.start_rle_stream_read_saved
    assert hv.SKIPPED == 1 and hv.TOTAL == 0

    dev = CutDevice(status={"other": 1})
    hv.test_cut_short_stream_offset(dev)
    assert hv.SKIPPED == 2 and hv.TOTAL == 0
    assert dev.debug[-1] is False


def test_cut_short_missing_raw_read_also_skips():
    dev = CutDevice()
    saved = Pkt.start_raw_stream_read
    del Pkt.start_raw_stream_read
    try:
        hv.test_cut_short_stream_offset(dev)
    finally:
        Pkt.start_raw_stream_read = saved
    assert hv.SKIPPED == 1


def test_cut_short_timeout_is_a_failure():
    with patch.object(hv, "run_with_timeout", side_effect=TimeoutError("slow")):
        hv.test_cut_short_stream_offset(CutDevice())
    assert hv.FAIL == 1 and "timed out" in hv.RUN_FAILURES[-1]


def test_cut_after_closes_the_source_early_and_handles_short_sources():
    closed = []

    class Gen:
        def __iter__(self):
            return iter(range(5))

        def close(self):
            closed.append(1)

    assert list(hv._cut_after(Gen(), 2)) == [0, 1]
    assert list(hv._cut_after(Gen(), 99)) == [0, 1, 2, 3, 4]
    assert closed == [1, 1]


def test_cut_short_offset_alignment_and_bounds():
    probe = bytes(range(256)) * 4
    assert hv._cut_short_offset(b"tiny", BAND) is None
    band = b"\x00" + probe + b"\x00" * 64
    assert hv._cut_short_offset(probe, band) is None      # odd byte alignment only
    band = bytes(2 * BACK + 6) + probe
    assert hv._cut_short_offset(probe, band) == 3
    band = bytes(8) + probe
    assert hv._cut_short_offset(probe, band) == 4 - BACK
    # odd-aligned hit followed by an even-aligned one
    band = b"\x00" + probe + bytes(3) + probe
    assert hv._cut_short_offset(probe, band) == (len(probe) + 4) // 2 - BACK


@pytest.mark.parametrize("entry", ["main", "main_codec_only"])
def test_cut_short_check_is_called_from_codec_and_full_entrypoints(entry):
    dev = _device()
    with ExitStack() as stack:
        tests = _patched_hardware_tests(stack)
        stack.enter_context(patch.dict(os.environ, {hv.JUMPER_PRESENT_ENV: "0"}))
        stack.enter_context(patch.object(hv, "OLSDeviceSPI", return_value=dev))
        assert getattr(hv, entry)() == 0
    tests["test_cut_short_stream_offset"].assert_called_once_with(dev)


# ------------------------------------------------------------ --allow-skips

@pytest.mark.parametrize("fail,skipped,flag,env,code", [
    (0, 0, False, None, 0),
    (0, 3, False, None, 1),
    (0, 3, True, None, 0),
    (0, 3, False, "1", 0),
    (0, 3, False, "0", 1),
    (1, 3, True, "1", 1),
    (1, 0, False, None, 1),
])
def test_exit_code_policy(fail, skipped, flag, env, code, capsys):
    hv.FAIL, hv.SKIPPED, hv._ALLOW_SKIPS_ARGV = fail, skipped, flag
    with patch.dict(os.environ, {hv.ALLOW_SKIPS_ENV: env} if env else {}):
        assert hv._exit_code() == code
    out = capsys.readouterr().out
    if fail == 0 and skipped:
        assert f"{skipped} check(s) skipped" in out
        assert ("allowed by --allow-skips" in out) == (code == 0)
        assert ("pass --allow-skips" in out) == (code == 1)
    else:
        assert "SKIPPED:" not in out


def test_run_summary_exit_ok_honours_allow_skips(tmp_path):
    import json
    hv.RUN_STARTED_AT = "t"
    hv.SKIPPED = 2
    hv._ALLOW_SKIPS_ARGV = True
    hv.write_run_summary("full")
    assert json.loads((tmp_path / "run-summary-full.json").read_text())["exit_ok"]


@pytest.mark.parametrize("argv,mode", [
    (["p", "--allow-skips"], "full"),
    (["p", "--allow-skips", "codec"], "codec"),
    (["p", "codec", "--allow-skips"], "codec"),
])
def test_suite_mode_ignores_option_flags(argv, mode):
    assert hv._suite_mode(argv) == mode


@pytest.mark.parametrize("argv,target,flag", [
    (["p", "codec", "--allow-skips"], "main_codec_only", True),
    (["p", "--allow-skips", "new"], "main_new_only", True),
    (["p", "--allow-skips"], "main", True),
    (["p"], "main", False),
])
def test_cli_parses_allow_skips_with_any_mode(argv, target, flag):
    with patch.object(hv, "_run_under_watchdog", return_value=None), \
         patch.object(hv, target, return_value=0) as selected:
        assert hv.cli(argv) == 0
    selected.assert_called_once_with()
    assert hv._ALLOW_SKIPS_ARGV is flag
