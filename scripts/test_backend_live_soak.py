"""backend_live_soak drives the backend only through an injected API object,
so every path is tested here with a fake HTTP layer and a fake clock."""
import io
import json
import urllib.error
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import backend_live_soak as bls


class Time:
    """Fake clock: sleeping advances it, nothing really waits."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def healthy_status(t, progress=None, **health):
    base = {"mode": "rolling", "dropped_samples": 0, "gaps": 0,
            "truncated_captures": 0, "elapsed_seconds": t.now,
            "observed_fraction": 1.0}
    base.update(health)
    # A new chunk every reading unless the test pins the progress.
    if progress is None:
        progress = {"repeat": int(t.now) + 1, "samples_read": 4096}
    return {"capture_state": "capturing", "capture_health": base,
            "capture_progress": progress,
            "device_kind": "hardware", "last_error": None}


class FakeApi:
    def __init__(self, t, status_fn=None, connected=True, acquired=True,
                 errors=None, stop_state="cancelled", session="s1",
                 metadata=None, capabilities=None):
        self.t = t
        self.capabilities = capabilities or {}
        self.status_fn = status_fn or (lambda t, n: healthy_status(t))
        self.connected = connected
        self.acquired = acquired
        self.errors = errors or {}
        self.stop_state = stop_state
        self.session = session
        self.metadata = metadata if metadata is not None else {
            "num_samples": 4096, "sample_rate": 1e6}
        self.calls = []
        self.stopped = False
        self.status_calls = 0

    def paths(self):
        return [(m, p) for m, p, _ in self.calls]

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        error = self.errors.get((method, path))
        if error is not None:
            if isinstance(error, BaseException):
                raise error
            raise bls.HttpError(f"{method} {path} -> HTTP 500: boom", status=500)
        if path == "/api/status":
            self.status_calls += 1
            status = self.status_fn(self.t, self.status_calls)
            status.setdefault("device_connected", self.connected)
            return status
        if path == "/api/control/acquire":
            return {"acquired": self.acquired}
        if path == "/api/capture/start":
            self.stopped = False
            return {"started": True}
        if path == "/api/capture/stop":
            self.stopped = True
            return {"stopping": True}
        if path == "/api/capture/state":
            return {"state": self.stop_state if self.stopped else "capturing",
                    "last_session_id": self.session}
        if path.startswith("/api/sessions/"):
            return self.metadata
        if path == "/api/device/capabilities":
            return self.capabilities
        return {}


def args_for(*extra, modes="rolling", duration="20"):
    return bls.parse_args(["--duration", duration, "--interval", "5",
                           "--modes", modes, *extra])


def old_image_args(*extra):
    """Args as main() sets them for an image without packed_analog_stream."""
    args = args_for(*extra)
    args.lossless_modes = bls.lossless_modes_for({})
    return args


def test_four_channel_analog_is_lossless_only_on_an_image_that_streams_it():
    streams = {"image_features": {"packed_analog_stream": True}}
    assert "analog_all_continuous" in bls.lossless_modes_for(streams)
    assert "analog_all_continuous" not in bls.lossless_modes_for({})
    assert "analog_all_continuous" not in bls.lossless_modes_for(None)
    assert bls.lossless_modes_for({}) == tuple(
        m for m in bls.LOSSLESS_MODES
        if m not in ("analog_all_continuous", "analog_pair_continuous"))
    pair = {"image_features": {"packed_pair": True}}
    assert "analog_pair_continuous" in bls.lossless_modes_for(pair)
    assert "analog_pair_continuous" not in bls.lossless_modes_for(streams)
    # with no main() narrowing, every ring mode is checked
    t = Time()
    api = FakeApi(t, status_fn=lambda t, n: healthy_status(t, observed_fraction=0.5))
    result = bls.soak_mode(api, "analog_all_continuous", args_for(), t.clock, t.sleep)
    assert result.failures == ["observed_fraction 0.500 below 0.999"]


def run_main(api, t, *argv, **kwargs):
    return bls.main(list(argv), api=api, clock=t.clock, sleep=t.sleep, **kwargs)


# ---------------------------------------------------------------- arguments

def test_defaults_match_the_documented_values():
    args = bls.parse_args([])
    assert args.base_url == "http://127.0.0.1:8002"
    assert args.duration == 60.0 and args.interval == 5.0
    assert args.min_observed is None and args.max_mem_growth_mb == 200.0
    assert args.max_gap_growth is None and args.stall == 20.0
    assert args.modes == ["rolling", "digital_narrow", "narrow_2", "narrow_4",
                          "narrow_8", "analog_continuous",
                          "analog_all_continuous", "mixed_continuous",
                          "analog_pair_continuous"]
    assert args.pid is None and args.force is False


def test_options_are_parsed():
    args = bls.parse_args([
        "--base-url", "http://h:9", "--duration", "7.5", "--modes",
        "rolling, mixed_continuous", "--min-observed", "0.5",
        "--max-mem-growth-mb", "50", "--pid", "42", "--force",
        "--client-id", "me"])
    assert args.base_url == "http://h:9" and args.duration == 7.5
    assert args.modes == ["rolling", "mixed_continuous"]
    assert args.min_observed == 0.5 and args.max_mem_growth_mb == 50
    assert args.pid == 42 and args.force and args.client_id == "me"


@pytest.mark.parametrize("argv", [
    ["--duration", "0"], ["--duration", "nan"], ["--duration", "inf"],
    ["--duration", "abc"], ["--interval", "-1"], ["--modes", "bogus"],
    ["--modes", " , "], ["--min-observed", "1.5"], ["--min-observed", "0"],
])
def test_bad_arguments_are_rejected(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        bls.parse_args(argv)
    assert exc.value.code == 2
    assert "error" in capsys.readouterr().err


def test_mode_settings_match_the_web_live_modes():
    assert set(bls.MODES) == {"rolling", "digital_narrow", "narrow_2",
                              "narrow_4", "narrow_8", "analog_continuous",
                              "analog_all_continuous", "mixed_continuous",
                              "analog_pair_continuous"}
    assert bls.MODES["analog_pair_continuous"]["analog_pair"] == [3, 4]
    assert bls.MODES["analog_pair_continuous"]["sample_rate"] == 496_040
    for name, settings in bls.MODES.items():
        packed = name.startswith("narrow_")
        assert settings["mode"] == ("digital_narrow" if packed else name)
    # packed groups run at 20 MHz / lanes on D0 upwards
    for lanes in (2, 4, 8):
        settings = bls.MODES[f"narrow_{lanes}"]
        assert settings["enabled_digital"] == list(range(lanes))
        assert settings["sample_rate"] == 20_000_000 // lanes
        assert f"narrow_{lanes}" in bls.LOSSLESS_MODES
    assert bls.MODES["digital_narrow"]["enabled_digital"] == [0]
    assert bls.MODES["analog_continuous"]["enabled_digital"] == []
    assert bls.MODES["mixed_continuous"]["analog_enabled"] is True


# ------------------------------------------------------------ pass and fail

def test_a_healthy_run_passes_and_cleans_up(capsys):
    t = Time()
    api = FakeApi(t)
    assert run_main(api, t, "--duration", "20", "--modes", "rolling") == 0
    paths = api.paths()
    assert paths[:4] == [("GET", "/api/status"),
                         ("POST", "/api/control/acquire"),
                         ("GET", "/api/device/capabilities"),
                         ("POST", "/api/capture/start")]
    start = next(b for m, p, b in api.calls if p == "/api/capture/start")
    assert start["settings"] == bls.MODES["rolling"]
    assert api.status_calls == 1 + 5        # preflight + t = 0, 5, 10, 15, 20
    assert ("POST", "/api/connect") not in paths
    assert ("POST", "/api/disconnect") not in paths
    assert paths[-1] == ("POST", "/api/control/release")
    assert api.stopped
    out = capsys.readouterr().out
    assert "PASS" in out and "rolling" in out and "4096" in out


def test_every_mode_runs_in_turn_with_a_pause_between():
    t = Time()
    api = FakeApi(t, capabilities={"image_features": {"packed_pair": True}})
    assert run_main(api, t, "--duration", "5", "--interval", "5") == 0
    started = [b["settings"]["mode"] for m, p, b in api.calls
               if p == "/api/capture/start"]
    assert started == [s["mode"] for s in bls.MODES.values()]
    assert t.sleeps.count(2.0) == len(bls.MODES) - 1


def test_the_pair_mode_is_skipped_on_an_image_without_the_sweep(capsys):
    t = Time()
    api = FakeApi(t)
    assert run_main(api, t, "--duration", "5", "--interval", "5") == 0
    started = [b["settings"]["mode"] for m, p, b in api.calls
               if p == "/api/capture/start"]
    assert "analog_pair_continuous" not in started
    assert len(started) == len(bls.MODES) - 1
    assert "skipping analog_pair_continuous: not on this image" in capsys.readouterr().out


def test_a_status_report_that_never_streams_fails_after_the_settle_time():
    t = Time()
    api = FakeApi(t, status_fn=lambda t, n: {
        "capture_state": "idle", "capture_health": {}, "last_error": None})
    assert run_main(api, t, "--duration", "60", "--modes", "rolling",
                    "--settle", "10") == 1
    assert api.status_calls == 1 + 3        # preflight + t = 0, 5, 10 -> fail


def test_not_yet_streaming_within_the_settle_time_is_tolerated():
    t = Time()
    api = FakeApi(t, status_fn=lambda t, n: (
        {"capture_state": "idle", "capture_health": {}, "last_error": None}
        if n == 1 else healthy_status(t)))
    assert run_main(api, t, "--duration", "10", "--modes", "rolling") == 0


def test_leaving_streaming_fails_and_stops_the_mode(capsys):
    t = Time()
    api = FakeApi(t, status_fn=lambda t, n: (
        healthy_status(t) if n < 3 else
        {"capture_state": "error", "capture_health": {},
         "last_error": "ring overrun"}))
    assert run_main(api, t, "--duration", "60", "--modes", "rolling") == 1
    assert api.status_calls == 3
    out = capsys.readouterr().out
    assert "left streaming" in out and "ring overrun" in out
    assert api.stopped


def test_dropped_samples_fail_the_mode():
    t = Time()
    api = FakeApi(t, status_fn=lambda t, n: healthy_status(
        t, dropped_samples=0 if n < 2 else 3))
    result = bls.soak_mode(api, "rolling", args_for(), t.clock, t.sleep)
    assert not result.passed and result.dropped == 3
    assert result.failures == ["dropped_samples is 3"]


def test_unknown_dropped_count_is_not_a_failure():
    t = Time()
    api = FakeApi(t, status_fn=lambda t, n: healthy_status(
        t, dropped_samples=None))
    result = bls.soak_mode(api, "rolling", args_for(), t.clock, t.sleep)
    assert result.passed and result.dropped is None


def test_growing_gaps_fail_but_a_steady_nonzero_count_does_not():
    t = Time()
    steady = FakeApi(t, status_fn=lambda t, n: healthy_status(t, gaps=4))
    assert bls.soak_mode(steady, "rolling", args_for(), t.clock,
                         t.sleep).passed
    growing = FakeApi(t, status_fn=lambda t, n: healthy_status(
        t, gaps=4 if n < 3 else 6))
    # Four-channel analog on an older image repeats finite captures and gaps
    # by design: growth is reported by default ...
    result = bls.soak_mode(growing, "analog_all_continuous", old_image_args(),
                           t.clock, t.sleep)
    assert result.passed and result.gaps == 6
    # ... and is a failure only beyond --max-gap-growth.
    growing = FakeApi(t, status_fn=lambda t, n: healthy_status(
        t, gaps=4 if n < 3 else 6))
    result = bls.soak_mode(growing, "analog_all_continuous",
                           old_image_args("--max-gap-growth", "1"), t.clock, t.sleep)
    assert result.failures == ["gaps grew from 4 to 6"]
    # A ring-streamed mode keeps every sample: any growth fails, once.
    growing = FakeApi(t, status_fn=lambda t, n: healthy_status(
        t, gaps=4 if n < 3 else 6 + n))
    result = bls.soak_mode(growing, "rolling", args_for(), t.clock, t.sleep)
    assert result.failures == ["gaps grew from 4 to 9"]


def test_low_observed_fraction_fails_only_after_the_warmup():
    t = Time()
    api = FakeApi(t, status_fn=lambda t, n: healthy_status(
        t, observed_fraction=0.5 if t.now < 10 else 0.95))
    assert bls.soak_mode(api, "rolling", args_for("--min-observed", "0.9"),
                         t.clock, t.sleep).passed
    t2 = Time()
    api = FakeApi(t2, status_fn=lambda t, n: healthy_status(
        t, observed_fraction=0.5 if t.now >= 10 else 1.0))
    result = bls.soak_mode(api, "rolling", args_for("--min-observed", "0.9"),
                           t2.clock, t2.sleep)
    assert result.min_fraction == 0.5
    assert result.failures == ["observed_fraction 0.500 below 0.9"]
    # Without --min-observed a low fraction is only reported for four-channel
    # analog on an older image (repeated captures) ...
    t3 = Time()
    api = FakeApi(t3, status_fn=lambda t, n: healthy_status(
        t, observed_fraction=0.001))
    result = bls.soak_mode(api, "analog_all_continuous", old_image_args(),
                           t3.clock, t3.sleep)
    assert result.passed and result.min_fraction == 0.001
    # ... while a ring-streamed mode must observe nearly all of real time.
    t4 = Time()
    api = FakeApi(t4, status_fn=lambda t, n: healthy_status(
        t, observed_fraction=0.998))
    result = bls.soak_mode(api, "rolling", args_for(), t4.clock, t4.sleep)
    assert result.failures == ["observed_fraction 0.998 below 0.999"]


def test_a_stalled_live_stream_fails_and_chunks_are_counted():
    t = Time()
    api = FakeApi(t)
    result = bls.soak_mode(api, "rolling", args_for(), t.clock, t.sleep)
    assert result.passed and result.chunks == 4 and result.max_stall == 0.0
    t = Time()
    frozen = {"repeat": 3, "samples_read": 4096}
    api = FakeApi(t, status_fn=lambda t, n: healthy_status(t, progress=frozen))
    result = bls.soak_mode(api, "rolling", args_for(duration="40"),
                           t.clock, t.sleep)
    assert result.chunks == 0 and result.max_stall == 40.0
    assert result.failures == ["no new chunk for 25 s (limit 20 s)"]


def test_min_observed_threshold_and_missing_fraction():
    t = Time()
    api = FakeApi(t, status_fn=lambda t, n: healthy_status(
        t, observed_fraction=0.95))
    result = bls.soak_mode(api, "rolling", args_for("--min-observed", "0.99"),
                           t.clock, t.sleep)
    assert not result.passed
    t = Time()
    api = FakeApi(t, status_fn=lambda t, n: healthy_status(
        t, observed_fraction=None))
    result = bls.soak_mode(api, "rolling", args_for(), t.clock, t.sleep)
    assert result.passed and result.min_fraction is None


def test_truncated_captures_are_reported_not_failed():
    t = Time()
    api = FakeApi(t, status_fn=lambda t, n: healthy_status(
        t, truncated_captures=2))
    result = bls.soak_mode(api, "rolling", args_for(), t.clock, t.sleep)
    assert result.passed and result.truncated == 2


def test_a_status_poll_failure_fails_the_mode():
    t = Time()
    api = FakeApi(t, errors={("GET", "/api/status"): bls.HttpError("down")})
    result = bls.soak_mode(api, "rolling", args_for(), t.clock, t.sleep)
    assert result.failures == ["status poll failed: down"]
    assert api.stopped


def test_a_rejected_start_fails_without_watching():
    t = Time()
    api = FakeApi(t, errors={("POST", "/api/capture/start"): True})
    result = bls.soak_mode(api, "rolling", args_for(), t.clock, t.sleep)
    assert result.failures[0].startswith("start rejected")
    assert api.status_calls == 0


def test_a_capture_that_will_not_stop_is_a_failure():
    t = Time()
    api = FakeApi(t, stop_state="capturing")
    result = bls.soak_mode(api, "rolling", args_for(), t.clock, t.sleep)
    assert result.failures == ["capture still capturing 30 s after stop"]


def test_stop_errors_are_tolerated_and_state_read_failure_gives_none():
    t = Time()
    api = FakeApi(t, errors={("POST", "/api/capture/stop"): True,
                             ("GET", "/api/capture/state"): True})
    assert bls.stop_capture(api, t.clock, t.sleep) is None


def test_session_metadata_is_read_and_its_failure_ignored():
    t = Time()
    api = FakeApi(t)
    result = bls.soak_mode(api, "rolling", args_for(), t.clock, t.sleep)
    assert result.samples == 4096 and result.sample_rate == 1e6
    no_session = FakeApi(t, session=None)
    assert bls.soak_mode(no_session, "rolling", args_for(), t.clock,
                         t.sleep).samples is None
    broken = FakeApi(t, errors={("GET", "/api/sessions/s1/metadata"): True})
    assert bls.soak_mode(broken, "rolling", args_for(), t.clock,
                         t.sleep).passed


# ------------------------------------------------------------------- memory

def test_memory_growth_over_the_limit_fails():
    t = Time()
    rss = iter([100.0, 150.0, 400.0, 400.0, 400.0])
    api = FakeApi(t)
    result = bls.soak_mode(api, "rolling", args_for(), t.clock, t.sleep,
                           rss_reader=lambda: next(rss))
    assert result.mem_growth_mb == 300.0
    assert result.failures == ["memory grew 300 MB (limit 200 MB)"]


def test_memory_growth_within_the_limit_passes():
    t = Time()
    rss = iter([100.0, 120.0, 90.0, 130.0, 150.0])
    api = FakeApi(t)
    result = bls.soak_mode(api, "rolling", args_for(), t.clock, t.sleep,
                           rss_reader=lambda: next(rss))
    assert result.passed and result.mem_growth_mb == 50.0


def test_a_failing_memory_reader_fails_once_and_is_dropped():
    t = Time()
    calls = []

    def reader():
        calls.append(1)
        raise RuntimeError("process gone")

    result = bls.soak_mode(FakeApi(t), "rolling", args_for(), t.clock, t.sleep,
                           rss_reader=reader)
    assert result.failures == ["backend memory read failed: process gone"]
    assert len(calls) == 1


def test_make_rss_reader_variants(capsys):
    assert bls.make_rss_reader(None) is None

    def missing(_name):
        raise ImportError

    assert bls.make_rss_reader(7, missing) is None
    assert "psutil is not installed" in capsys.readouterr().out

    class Proc:
        def __init__(self, pid):
            self.pid = pid

        def memory_info(self):
            return SimpleNamespace(rss=3 * bls.MIB)

    reader = bls.make_rss_reader(7, lambda _n: SimpleNamespace(Process=Proc))
    assert reader() == 3.0


def test_main_passes_the_pid_through_to_the_reader():
    t = Time()
    seen = []

    def importer(name):
        seen.append(name)
        raise ImportError

    assert run_main(FakeApi(t), t, "--duration", "5", "--modes", "rolling",
                    "--pid", "99", importer=importer) == 0
    assert seen == ["psutil"]


# ------------------------------------------------------------ main / cleanup

def test_a_failing_mode_makes_the_exit_status_nonzero(capsys):
    t = Time()
    api = FakeApi(t, status_fn=lambda t, n: healthy_status(t, dropped_samples=1))
    assert run_main(api, t, "--duration", "5", "--modes", "rolling") == 1
    out = capsys.readouterr().out
    assert "FAIL: dropped_samples is 1" in out and "FAIL" in out


def test_connects_and_disconnects_only_when_it_connected_the_device():
    t = Time()
    api = FakeApi(t, connected=False)
    api.status_fn = lambda t, n: dict(healthy_status(t), device_connected=n > 1)
    assert run_main(api, t, "--duration", "5", "--modes", "rolling") == 0
    paths = api.paths()
    assert ("POST", "/api/connect") in paths
    assert paths.index(("POST", "/api/disconnect")) < paths.index(
        ("POST", "/api/control/release"))


def test_control_held_elsewhere_stops_before_any_capture(capsys):
    t = Time()
    api = FakeApi(t, acquired=False)
    assert run_main(api, t, "--duration", "5", "--modes", "rolling") == 1
    paths = api.paths()
    assert ("POST", "/api/capture/start") not in paths
    assert ("POST", "/api/control/release") not in paths     # never acquired
    assert "could not acquire" in capsys.readouterr().out


def test_force_is_sent_with_the_acquire_request():
    t = Time()
    api = FakeApi(t)
    run_main(api, t, "--duration", "5", "--modes", "rolling", "--force")
    body = next(b for m, p, b in api.calls if p == "/api/control/acquire")
    assert body == {"name": "backend-live-soak", "force": True}


def test_a_setup_http_error_is_reported_and_still_cleans_up(capsys):
    t = Time()
    api = FakeApi(t, connected=False,
                  errors={("POST", "/api/connect"): True})
    assert run_main(api, t, "--duration", "5", "--modes", "rolling") == 1
    paths = api.paths()
    assert ("POST", "/api/control/release") in paths
    assert ("POST", "/api/capture/stop") in paths
    assert "ERROR" in capsys.readouterr().out


def test_unreachable_backend_returns_one(capsys):
    t = Time()
    api = FakeApi(t, errors={("GET", "/api/status"): bls.HttpError("refused")})
    assert run_main(api, t, "--duration", "5") == 1
    assert "refused" in capsys.readouterr().out


def test_ctrl_c_stops_the_capture_releases_control_and_exits_130(capsys):
    t = Time()

    def status(t, n):
        if n == 3:
            raise KeyboardInterrupt
        return healthy_status(t)

    api = FakeApi(t, status_fn=status)
    assert run_main(api, t, "--duration", "60", "--modes", "rolling") == 130
    paths = api.paths()
    assert api.stopped
    assert paths[-1] == ("POST", "/api/control/release")
    assert "interrupted" in capsys.readouterr().out


def test_an_unexpected_exception_still_runs_cleanup():
    t = Time()

    def status(t, n):
        if n == 2:
            raise RuntimeError("bug")
        return healthy_status(t)

    api = FakeApi(t, status_fn=status)
    with pytest.raises(RuntimeError, match="bug"):
        run_main(api, t, "--duration", "60", "--modes", "rolling")
    assert api.stopped
    assert api.paths()[-1] == ("POST", "/api/control/release")


def test_cleanup_failures_only_warn(capsys):
    t = Time()
    api = FakeApi(t, errors={("POST", "/api/control/release"): True})
    assert run_main(api, t, "--duration", "5", "--modes", "rolling") == 0
    assert "cleanup warning" in capsys.readouterr().out


def test_main_builds_a_client_from_the_base_url():
    t = Time()
    fake = FakeApi(t)
    with patch.object(bls, "Api", return_value=fake) as api_cls, \
            patch.object(bls, "default_token", return_value="file-token"):
        assert bls.main(["--base-url", "http://h:1", "--duration", "5",
                         "--modes", "rolling", "--timeout", "3"],
                        clock=t.clock, sleep=t.sleep) == 0
    args, kwargs = api_cls.call_args
    assert args[0] == "http://h:1" and args[1].startswith("backend-live-soak-")
    assert kwargs == {"timeout": 3.0, "token": "file-token"}
    with patch.object(bls, "Api", return_value=fake) as api_cls:
        bls.main(["--client-id", "mine", "--duration", "5", "--modes",
                  "rolling", "--token", "given"], clock=t.clock, sleep=t.sleep)
    assert api_cls.call_args.args[1] == "mine"
    assert api_cls.call_args.kwargs["token"] == "given"


def test_summary_table_lists_every_mode():
    ok = bls.ModeResult("rolling")
    ok.elapsed = 60
    ok.readings = 13
    ok.dropped = 0
    ok.min_fraction = 0.987
    ok.mem_growth_mb = 12.4
    ok.samples = 4096
    bad = bls.ModeResult("mixed_continuous")
    bad.fail("gaps grew from 0 to 2")
    table = bls.format_table([ok, bad])
    lines = table.splitlines()
    assert len(lines) == 3
    assert lines[0].split()[:2] == ["mode", "result"]
    assert "PASS" in lines[1] and "0.987" in lines[1] and "+12" in lines[1]
    assert "FAIL" in lines[2] and "gaps grew from 0 to 2" in lines[2]
    assert "n/a" in lines[2]


# --------------------------------------------------------------- HTTP client

class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_api_sends_json_with_the_client_id_header():
    seen = {}

    def opener(request, timeout):
        seen["request"], seen["timeout"] = request, timeout
        return FakeResponse(b'{"state": "idle"}')

    api = bls.Api("http://h:1/", "cid", timeout=4.0, opener=opener)
    assert api.call("POST", "/api/x", {"a": 1}) == {"state": "idle"}
    req = seen["request"]
    assert req.full_url == "http://h:1/api/x" and req.get_method() == "POST"
    assert json.loads(req.data) == {"a": 1}
    assert req.get_header("X-client-id") == "cid"
    assert req.get_header("Content-type") == "application/json"
    assert req.get_header("Authorization") is None
    assert seen["timeout"] == 4.0


def test_api_sends_the_access_token_as_a_bearer_header():
    seen = {}

    def opener(request, timeout):
        seen["request"] = request
        return FakeResponse(b"{}")

    bls.Api("http://h", "cid", opener=opener, token="tok").call("GET", "/p")
    assert seen["request"].get_header("Authorization") == "Bearer tok"


def test_default_token_prefers_the_environment_then_the_file(tmp_path):
    token_file = tmp_path / "access_token"
    assert bls.default_token({"MSA_TOKEN": " env "}, token_file) == "env"
    assert bls.default_token({}, token_file) is None          # no file yet
    token_file.write_text("  \n")
    assert bls.default_token({}, token_file) is None          # empty file
    token_file.write_text("file-token\n")
    assert bls.default_token({"MSA_TOKEN": " "}, token_file) == "file-token"


def test_api_get_without_body_and_empty_response():
    def opener(request, timeout):
        assert request.data is None
        return FakeResponse(b"")

    assert bls.Api("http://h", "c", opener=opener).call("GET", "/p") == {}


def test_api_maps_http_errors_url_errors_and_bad_json():
    def http_error(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 409, "Conflict", {}, io.BytesIO(b'{"detail":"busy"}'))

    with pytest.raises(bls.HttpError, match="HTTP 409") as exc:
        bls.Api("http://h", "c", opener=http_error).call("POST", "/p")
    assert exc.value.status == 409 and "busy" in str(exc.value)

    def refused(request, timeout):
        raise urllib.error.URLError("refused")

    with pytest.raises(bls.HttpError, match="failed") as exc:
        bls.Api("http://h", "c", opener=refused).call("GET", "/p")
    assert exc.value.status is None

    def not_json(request, timeout):
        return FakeResponse(b"<html>")

    with pytest.raises(bls.HttpError, match="not JSON"):
        bls.Api("http://h", "c", opener=not_json).call("GET", "/p")
