#!/usr/bin/env python3
"""Soak the web Live modes of an already-running backend over HTTP.

For each selected Live mode the script starts a capture through the same API
the web UI uses, polls ``/api/status`` every few seconds for ``--duration``
seconds, and fails the mode if

* the capture state leaves streaming (or the backend errors),
* no new chunk arrives for ``--stall`` seconds (``capture_progress`` stops
  advancing),
* ``capture_health.dropped_samples`` is above 0, or
* the backend's resident memory grows by more than ``--max-mem-growth-mb``
  (only measured with ``--pid`` and an installed ``psutil``; the backend
  exposes no memory endpoint, so otherwise memory is skipped).

The modes the backend streams through the SDRAM ring (rolling,
digital_narrow and its packed 2/4/8-channel variants narrow_2, narrow_4 and
narrow_8, analog_continuous, mixed_continuous, analog_all_continuous on
an image that reports ``packed_analog_stream`` and analog_pair_continuous on
one that reports ``packed_pair``) must be gap-free, so for
them ``capture_health.gaps`` may not grow and ``observed_fraction`` must stay
at or above 0.999 (only after ``--warmup`` seconds) by default. The backend
measures streamed coverage from the ring cursor (samples kept / samples the
stream spanned), so a gap-free stream reads 1.000.
On an older image analog_all_continuous repeats finite captures and is gapped
by design, so its gaps and observed_fraction are only reported. ``--max-gap-growth`` and
``--min-observed`` override the defaults and apply to every selected mode.

The capture is always stopped, and control released (and the device
disconnected, if this script connected it), on exit, including Ctrl-C.
Standard library only. Exit status: 0 all modes passed, 1 a mode failed or
setup failed, 130 interrupted.

    python scripts/backend_live_soak.py --duration 300
    python scripts/backend_live_soak.py --modes rolling,digital_narrow --pid 1234
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

DEFAULT_BASE_URL = "http://127.0.0.1:8002"
STREAMING_STATES = ("capturing", "armed")
MIB = 1024 * 1024

# Settings the web Live view sends for each mode (see the hardware e2e matrix
# in frontend/tests/e2e/hardware-features.spec.ts). Readback compression is
# left at the backend default, which is what the UI uses for live digital.
# auto_rearm is what makes Live keep streaming: without it a continuous mode
# is one bounded capture that ends as 'done'.
MODES = {
    "rolling": {
        "sample_rate": 1_250_000, "num_samples": 4096, "mode": "rolling",
        "analog_enabled": False, "enabled_digital": list(range(16)),
        "auto_rearm": True, "readback_compression": "raw",
    },
    "digital_narrow": {
        "sample_rate": 20_000_000, "num_samples": 4096,
        "mode": "digital_narrow", "analog_enabled": False,
        "enabled_digital": [0], "auto_rearm": True,
        "readback_compression": "raw",
    },
    # Packed narrow groups at their gap-free ceilings (image generation 5).
    "narrow_2": {
        "sample_rate": 10_000_000, "num_samples": 4096,
        "mode": "digital_narrow", "analog_enabled": False,
        "enabled_digital": [0, 1], "auto_rearm": True,
        "readback_compression": "raw",
    },
    "narrow_4": {
        "sample_rate": 5_000_000, "num_samples": 4096,
        "mode": "digital_narrow", "analog_enabled": False,
        "enabled_digital": [0, 1, 2, 3], "auto_rearm": True,
        "readback_compression": "raw",
    },
    "narrow_8": {
        "sample_rate": 2_500_000, "num_samples": 4096,
        "mode": "digital_narrow", "analog_enabled": False,
        "enabled_digital": list(range(8)), "auto_rearm": True,
        "readback_compression": "raw",
    },
    # Analog rates are the generation 7 maxima (992.08 kS/s one channel, the
    # 248.02 kHz Live maximum for three-word mixed frames, 248.02 kHz per
    # packed lane); an older image runs at its own ADC rate instead.
    "analog_continuous": {
        "sample_rate": 992_080, "num_samples": 1024,
        "mode": "analog_continuous", "analog_enabled": True,
        "enabled_digital": [], "auto_rearm": True,
        "readback_compression": "raw",
    },
    "analog_all_continuous": {
        "sample_rate": 248_020, "num_samples": 1024,
        "mode": "analog_all_continuous", "analog_enabled": True,
        "enabled_digital": [], "auto_rearm": True,
        "readback_compression": "raw",
    },
    "mixed_continuous": {
        "sample_rate": 248_020, "num_samples": 1024,
        "mode": "mixed_continuous", "analog_enabled": True,
        "enabled_digital": list(range(16)), "auto_rearm": True,
        "readback_compression": "raw",
    },
    # Two inputs at half the ADC rate each (generation 8): AIN4 and AIN6,
    # the bench's DAC and D0 jumper inputs.
    "analog_pair_continuous": {
        "sample_rate": 496_040, "num_samples": 1024,
        "mode": "analog_pair_continuous", "analog_enabled": True,
        "enabled_digital": [], "auto_rearm": True, "analog_pair": [3, 4],
        "readback_compression": "raw",
    },
}
# Ring modes that need an image feature; main() skips them, and drops them
# from LOSSLESS_MODES, on an image without it.
MODE_FEATURES = {
    "analog_all_continuous": "packed_analog_stream",
    "analog_pair_continuous": "packed_pair",
}
# Modes the backend streams through the SDRAM ring: they must keep every
# sample, so gaps may not grow and observed_fraction is checked by default.
# Four-channel analog streams only on an image that reports
# packed_analog_stream (generation 6); main() drops it otherwise.
LOSSLESS_MODES = ("rolling", "digital_narrow", "narrow_2", "narrow_4",
                  "narrow_8", "analog_continuous", "mixed_continuous",
                  "analog_all_continuous", "analog_pair_continuous")
LOSSLESS_MIN_OBSERVED = 0.999


class HttpError(Exception):
    """A request failed: HTTP error status, or the backend was unreachable."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


REPO_TOKEN_FILE = Path(__file__).resolve().parents[1] / "data" / "access_token"


def default_token(env=os.environ, token_file=REPO_TOKEN_FILE):
    """The backend's access token: MSA_TOKEN, else the repo's token file
    (the backend creates it on first start), else None."""
    token = (env.get("MSA_TOKEN") or "").strip()
    if token:
        return token
    try:
        return token_file.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


class Api:
    """Minimal JSON-over-HTTP client for the backend (urllib only)."""

    def __init__(self, base_url, client_id, timeout=15.0, opener=None,
                 token=None):
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self.timeout = timeout
        self.token = token
        self._open = opener or urllib.request.urlopen

    def call(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path, data=data, method=method,
            headers={"Content-Type": "application/json",
                     "X-Client-Id": self.client_id,
                     **({"Authorization": f"Bearer {self.token}"}
                        if self.token else {})})
        try:
            with self._open(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise HttpError(f"{method} {path} -> HTTP {exc.code}: {detail}",
                            status=exc.code) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise HttpError(f"{method} {path} failed: {exc}") from exc
        try:
            return json.loads(raw) if raw else {}
        except ValueError as exc:
            raise HttpError(f"{method} {path}: response is not JSON") from exc


class ModeResult:
    """Outcome of one mode's soak."""

    def __init__(self, mode):
        self.mode = mode
        self.failures = []
        self.readings = 0
        self.elapsed = 0.0
        self.dropped = None
        self.gaps = 0
        self.truncated = 0
        self.min_fraction = None
        self.mem_growth_mb = None
        self.samples = None
        self.sample_rate = None
        self.chunks = 0
        self.max_stall = 0.0

    def fail(self, message):
        if message not in self.failures:
            self.failures.append(message)

    @property
    def passed(self):
        return not self.failures


def make_rss_reader(pid, importer=importlib.import_module):
    """Return a callable giving the backend's RSS in MiB, or None to skip.

    Needs ``--pid`` and an installed ``psutil``; this script never installs it.
    """
    if pid is None:
        return None
    try:
        psutil = importer("psutil")
    except ImportError:
        print("note: psutil is not installed; backend memory is not measured")
        return None
    process = psutil.Process(pid)
    return lambda: process.memory_info().rss / MIB


def stop_capture(api, clock, sleep, timeout=30.0):
    """Stop the running capture and wait until it leaves streaming.

    Returns the final capture state, or None when it could not be read.
    """
    try:
        api.call("POST", "/api/capture/stop")
    except HttpError:
        pass
    deadline = clock() + timeout
    state = None
    while True:
        try:
            state = api.call("GET", "/api/capture/state").get("state")
        except HttpError:
            return None
        if state not in STREAMING_STATES or clock() >= deadline:
            return state
        sleep(0.5)


def _lossless(args):
    """Modes checked gap-free for this run (main() narrows it per image)."""
    return getattr(args, "lossless_modes", LOSSLESS_MODES)


def lossless_modes_for(capabilities):
    """LOSSLESS_MODES for a device: four-channel analog only when it streams,
    two-channel analog only when the image has the pair sweep."""
    features = (capabilities or {}).get("image_features") or {}
    return tuple(m for m in LOSSLESS_MODES
                 if m not in MODE_FEATURES or features.get(MODE_FEATURES[m]))


def runnable_modes(modes, capabilities):
    """*modes* without the pair mode on an image that lacks the pair sweep
    (it would only fail); four-channel analog still runs, gapped, on an
    image that cannot stream it."""
    features = (capabilities or {}).get("image_features") or {}
    return [m for m in modes
            if m != "analog_pair_continuous" or features.get("packed_pair")]


def soak_mode(api, name, args, clock=time.monotonic, sleep=time.sleep,
              rss_reader=None):
    """Run one Live mode for ``args.duration`` seconds and judge its health."""
    result = ModeResult(name)
    settings = MODES[name]
    try:
        api.call("POST", "/api/capture/start",
                 {"settings": settings, "name": f"live soak {name}"})
    except HttpError as exc:
        result.fail(f"start rejected: {exc}")
        return result
    try:
        _watch(api, result, args, clock, sleep, rss_reader)
    finally:
        state = stop_capture(api, clock, sleep)
        if state in STREAMING_STATES:
            result.fail(f"capture still {state} 30 s after stop")
        _read_session(api, result)
    return result


def _watch(api, result, args, clock, sleep, rss_reader):
    start = clock()
    streaming_seen = False
    gaps_base = None
    mem_base = None
    progress_key = None
    progress_at = None
    while True:
        now = clock()
        result.elapsed = now - start
        try:
            status = api.call("GET", "/api/status")
        except HttpError as exc:
            result.fail(f"status poll failed: {exc}")
            return
        result.readings += 1
        state = status.get("capture_state")
        health = status.get("capture_health") or {}
        if state in STREAMING_STATES:
            streaming_seen = True
        elif state == "error" or streaming_seen or result.elapsed >= args.settle:
            result.fail(f"left streaming (state={state!r}, "
                        f"last_error={status.get('last_error')!r})")
            return
        if streaming_seen:
            _judge_health(result, args, health)
            progress = status.get("capture_progress") or {}
            key = (progress.get("repeat"), progress.get("samples_read"))
            if key != progress_key:
                if progress_key is not None:
                    result.chunks += 1
                progress_key, progress_at = key, now
            else:
                result.max_stall = max(result.max_stall, now - progress_at)
                if now - progress_at > args.stall and not any(
                        f.startswith("no new chunk") for f in result.failures):
                    result.fail(f"no new chunk for {now - progress_at:.0f} s "
                                f"(limit {args.stall:g} s)")
            max_growth = args.max_gap_growth
            if max_growth is None and result.mode in _lossless(args):
                max_growth = 0
            if gaps_base is None:
                gaps_base = result.gaps
            elif (max_growth is not None
                  and result.gaps - gaps_base > max_growth
                  and not any(f.startswith("gaps grew")
                              for f in result.failures)):
                result.fail(f"gaps grew from {gaps_base} to {result.gaps}")
            if rss_reader is not None:
                try:
                    rss = rss_reader()
                except Exception as exc:
                    result.fail(f"backend memory read failed: {exc}")
                    rss_reader = None
                else:
                    mem_base = rss if mem_base is None else mem_base
                    result.mem_growth_mb = rss - mem_base
                    if result.mem_growth_mb > args.max_mem_growth_mb:
                        result.fail(
                            f"memory grew {result.mem_growth_mb:.0f} MB "
                            f"(limit {args.max_mem_growth_mb:g} MB)")
        if result.elapsed >= args.duration:
            return
        sleep(min(args.interval, max(0.0, args.duration - result.elapsed)))


def _judge_health(result, args, health):
    dropped = health.get("dropped_samples")
    if dropped is not None:
        result.dropped = int(dropped)
        if result.dropped > 0:
            result.fail(f"dropped_samples is {result.dropped}")
    result.gaps = int(health.get("gaps") or 0)
    result.truncated = int(health.get("truncated_captures") or 0)
    fraction = health.get("observed_fraction")
    elapsed = health.get("elapsed_seconds") or 0.0
    if fraction is not None and elapsed >= args.warmup:
        fraction = float(fraction)
        if result.min_fraction is None or fraction < result.min_fraction:
            result.min_fraction = fraction
        min_observed = args.min_observed
        if min_observed is None and result.mode in _lossless(args):
            min_observed = LOSSLESS_MIN_OBSERVED
        if (min_observed is not None and fraction < min_observed
                and not any(f.startswith("observed_fraction")
                            for f in result.failures)):
            result.fail(f"observed_fraction {fraction:.3f} below "
                        f"{min_observed:g}")


def _read_session(api, result):
    """Best-effort: attach the stored session's size to the summary."""
    try:
        session_id = api.call("GET", "/api/capture/state").get("last_session_id")
        if session_id:
            meta = api.call("GET", f"/api/sessions/{session_id}/metadata")
            result.samples = meta.get("num_samples")
            result.sample_rate = meta.get("sample_rate")
    except HttpError:
        pass


def format_table(results):
    header = ("mode", "result", "secs", "reads", "chunks", "stall s",
              "dropped", "gaps", "trunc", "min obs", "mem MB", "samples",
              "first failure")
    rows = [header]
    for r in results:
        rows.append((
            r.mode, "PASS" if r.passed else "FAIL", f"{r.elapsed:.0f}",
            str(r.readings), str(r.chunks), f"{r.max_stall:.0f}",
            "n/a" if r.dropped is None else str(r.dropped),
            str(r.gaps), str(r.truncated),
            "n/a" if r.min_fraction is None else f"{r.min_fraction:.3f}",
            "n/a" if r.mem_growth_mb is None else f"{r.mem_growth_mb:+.0f}",
            "n/a" if r.samples is None else str(r.samples),
            r.failures[0] if r.failures else ""))
    widths = [max(len(row[i]) for row in rows) for i in range(len(header))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip()
        for row in rows)


def _positive_float(text):
    try:
        value = float(text)
    except ValueError:
        value = float("nan")
    if not value > 0 or value == float("inf"):
        raise argparse.ArgumentTypeError(f"must be a number > 0, got {text!r}")
    return value


def _fraction(text):
    value = _positive_float(text)
    if value > 1:
        raise argparse.ArgumentTypeError(f"must be in (0, 1], got {text!r}")
    return value


def _mode_list(text):
    names = [n.strip() for n in text.split(",") if n.strip()]
    unknown = [n for n in names if n not in MODES]
    if not names or unknown:
        raise argparse.ArgumentTypeError(
            f"unknown mode(s) {unknown or text!r}; choose from "
            f"{', '.join(MODES)}")
    return names


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Soak the web Live modes of a running backend.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--token", default=None,
                        help="backend access token (default: MSA_TOKEN, "
                             "then data/access_token)")
    parser.add_argument("--duration", type=_positive_float, default=60.0,
                        help="seconds per mode (default 60)")
    parser.add_argument("--interval", type=_positive_float, default=5.0,
                        help="seconds between health readings (default 5)")
    parser.add_argument("--modes", type=_mode_list, default=list(MODES),
                        help="comma-separated subset of: " + ", ".join(MODES))
    parser.add_argument("--min-observed", type=_fraction, default=None,
                        help="fail below this observed_fraction (default: "
                             "report only)")
    parser.add_argument("--max-gap-growth", type=int, default=None,
                        help="fail when gaps grow by more than this (default: "
                             "report only)")
    parser.add_argument("--stall", type=_positive_float, default=20.0,
                        help="fail when no new chunk arrives for this many "
                             "seconds (default 20)")
    parser.add_argument("--max-mem-growth-mb", type=_positive_float,
                        default=200.0)
    parser.add_argument("--pid", type=int, default=None,
                        help="backend process id, to measure RSS with psutil")
    parser.add_argument("--warmup", type=_positive_float, default=10.0,
                        help="capture seconds before observed_fraction counts")
    parser.add_argument("--settle", type=_positive_float, default=15.0,
                        help="seconds a capture may take to start streaming")
    parser.add_argument("--pause", type=_positive_float, default=2.0,
                        help="seconds between modes")
    parser.add_argument("--timeout", type=_positive_float, default=15.0,
                        help="HTTP timeout in seconds")
    parser.add_argument("--client-id", default=None)
    parser.add_argument("--force", action="store_true",
                        help="take the control lock from another client")
    return parser.parse_args(argv)


def _cleanup(api, acquired, connected, clock, sleep):
    """Stop any capture, disconnect if we connected, release control."""
    steps = [lambda: stop_capture(api, clock, sleep)]
    if connected:
        steps.append(lambda: api.call("POST", "/api/disconnect"))
    if acquired:
        steps.append(lambda: api.call("POST", "/api/control/release"))
    for step in steps:
        try:
            step()
        except (HttpError, OSError) as exc:
            print(f"cleanup warning: {exc}")


def main(argv=None, api=None, clock=time.monotonic, sleep=time.sleep,
         importer=importlib.import_module):
    args = parse_args(argv)
    if api is None:
        api = Api(args.base_url,
                  args.client_id or f"backend-live-soak-{uuid.uuid4().hex[:8]}",
                  timeout=args.timeout, token=args.token or default_token())
    rss_reader = make_rss_reader(args.pid, importer)
    results = []
    acquired = connected = interrupted = False
    try:
        status = api.call("GET", "/api/status")
        print(f"backend {args.base_url}: device_kind={status.get('device_kind')} "
              f"connected={status.get('device_connected')} "
              f"state={status.get('capture_state')}")
        grant = api.call("POST", "/api/control/acquire",
                         {"name": "backend-live-soak", "force": args.force})
        if not grant.get("acquired"):
            print("ERROR: could not acquire hardware control "
                  "(held by another client; use --force)")
            return 1
        acquired = True
        if not status.get("device_connected"):
            api.call("POST", "/api/connect", {"device_id": "hardware"})
            connected = True
        capabilities = api.call("GET", "/api/device/capabilities")
        args.lossless_modes = lossless_modes_for(capabilities)
        skipped = [m for m in args.modes if m not in runnable_modes(args.modes, capabilities)]
        if skipped:
            print(f"skipping {', '.join(skipped)}: not on this image")
        for index, name in enumerate(runnable_modes(args.modes, capabilities)):
            if index:
                sleep(args.pause)
            print(f"== {name}: {args.duration:g} s")
            results.append(soak_mode(api, name, args, clock, sleep, rss_reader))
            for message in results[-1].failures:
                print(f"   FAIL: {message}")
    except HttpError as exc:
        print(f"ERROR: {exc}")
        return 1
    except KeyboardInterrupt:
        interrupted = True
        print("interrupted; cleaning up")
    finally:
        _cleanup(api, acquired, connected, clock, sleep)
    if results:
        print()
        print(format_table(results))
    if interrupted:
        return 130
    return 0 if results and all(r.passed for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
