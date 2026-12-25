"""Capture orchestration: owns the hardware device, the single-control lock,
capture worker threads and decoder runs. All WebSocket notifications originate
here so REST handlers stay thin."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, List, Optional

import numpy as np

from .modes import LIVE_MODES, MODES
from ..build_info import APP_COMMIT, BUILD
from ..config import APP_VERSION
from ..decoders import registry as decoder_registry
from ..decoders.base import DecodeCancelled, DecodeContext
from ..hardware.base import CaptureResult, HardwareDevice, HardwareError
from ..hardware.existing_host_adapter import (ExistingHostAdapter,
                                              hardware_available)
from ..hardware.mock_device import MockDevice
from ..triggers.software_trigger import (PROTOCOL_TRIGGER_TYPES,
                                         find_software_trigger,
                                         trigger_decoder_events)
from ..waveform.derived import MATH_KINDS, create_derived_channel
from ..websocket.manager import MAX_WS_CLIENTS, manager
from .sample_format import WaveformData
from .session import (CaptureSettings, ChannelInfo, DecoderInstance, Session,
                      default_analog_channels, default_digital_channels,
                      new_id)
from .session_store import SessionStore

log = logging.getLogger("msa.capture")

# How long a stacked decoder waits for its upstream decoder to finish before
# reporting a missing-upstream error.  Stacked decoders are launched right
# after their upstream, so a short wait closes the launch race without
# blocking indefinitely if the upstream thread died.
_UPSTREAM_WAIT_S = 300.0


# Finished capture jobs kept for job_status() polling.
MAX_FINISHED_JOBS = 200
# How long disconnect waits for an RS-485 run, bridge or monitor to let go.
OWNER_STOP_S = 5.0

# Repeat counts apply to one-shot captures (a triggered one never repeats).
SINGLE_MODES = frozenset(MODES) - LIVE_MODES - {"triggered"}


class ControlLock:
    """One client controls the hardware at a time; others are read-only
    viewers until the lock is released or force-taken."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.holder: Optional[str] = None
        self.holder_name: str = ""
        self.acquired_at: float = 0.0

    def acquire(self, client_id: str, name: str = "", force: bool = False) -> bool:
        with self._lock:
            if self.holder is None or self.holder == client_id or force:
                self.holder = client_id
                self.holder_name = name or client_id[:8]
                self.acquired_at = time.time()
                return True
            return False

    def release(self, client_id: str) -> bool:
        with self._lock:
            if self.holder == client_id:
                self.holder = None
                self.holder_name = ""
                return True
            return False

    def check(self, client_id: Optional[str]) -> bool:
        """True if this client may issue control commands. An unheld lock is
        auto-acquired by the first controller."""
        with self._lock:
            if self.holder is None:
                if client_id:
                    self.holder = client_id
                    self.holder_name = client_id[:8]
                    self.acquired_at = time.time()
                return True
            return self.holder == client_id

    def info(self) -> dict:
        return {"held": self.holder is not None,
                "holder": self.holder, "holder_name": self.holder_name,
                "acquired_at": self.acquired_at}


class CaptureManager:
    def __init__(self, store: SessionStore):
        self.store = store
        self.device: Optional[HardwareDevice] = None
        self.device_kind: Optional[str] = None     # 'mock' | 'hardware'
        self.control = ControlLock()
        self.started_at = time.time()

        self._cap_lock = threading.Lock()
        self._device_lock = threading.RLock()
        self._accelerometer_reserved = False
        self._owner: Optional[str] = None
        self._owner_stop = None
        self._owner_is_capture = False
        # True while disconnect() is stopping the hardware's user.
        self.disconnecting = False
        self._cap_thread: Optional[threading.Thread] = None
        self._stop_evt = threading.Event()
        self._mil_live_active = False
        self.capture_state = "idle"
        self.capture_progress = {"samples_read": 0, "samples_total": 0,
                                 "message": "", "repeat": 0}
        self.capture_health = {
            "mode": "", "dropped_samples": None, "gaps": 0,
            "truncated_captures": 0,
            "observed_seconds": 0.0, "elapsed_seconds": 0.0,
            "observed_fraction": None,
        }
        self.last_session_id: Optional[str] = None
        self.last_error: Optional[str] = None

        self._decoder_cancels: Dict[str, threading.Event] = {}
        # Coalesce rolling notifications while one decoder pass is running.
        self._live_decode_lock = threading.Lock()
        self._live_decode_active: set[str] = set()
        self._live_decode_pending: set[str] = set()
        self._jobs: Dict[str, dict] = {}
        self._job_queue: List[str] = []
        self._job_lock = threading.Lock()
        self._queue_thread: Optional[threading.Thread] = None

    # ── device lifecycle ─────────────────────────────────────────────

    def list_devices(self) -> List[dict]:
        hw_ok = hardware_available()
        devices = [{
            "id": "hardware", "name": "MAX1000 OLS Logic Analyzer",
            "driver": "ols_spi", "connection": "FTDI FT2232H MPSSE SPI",
            "available": hw_ok, "mock": False,
            "detail": "" if hw_ok else "No FTDI SPI device found "
                                       "(ftd2xx driver + hardware required)",
        }, {
            "id": "mock", "name": "Mock MAX1000 Analyser", "driver": "mock",
            "connection": "mock", "available": True, "mock": True,
            "detail": "Synthetic device for explicit UI/backend testing only",
        }]
        return devices

    def connect(self, device_id: str) -> dict:
        with self._device_lock:
            if self.device is not None:
                # Replacing the device is not losing it: whoever holds control
                # asked for this connect (the API requires control), so keep
                # the lock. Releasing it here let a second connect racing the
                # app's startup auto-connect drop the caller's control.
                self.disconnect(release_control=False)
            if device_id == "mock":
                self.device = MockDevice()
            elif device_id == "hardware":
                self.device = ExistingHostAdapter()
            else:
                raise HardwareError(f"Unknown device id: {device_id}")
            try:
                meta = self.device.connect()
            except Exception:
                # Leave the manager in a known disconnected state. The retry
                # endpoint can then create a fresh adapter instead of trying
                # to reuse a partially opened FTDI handle.
                try:
                    self.device.disconnect()
                except Exception:
                    log.exception("failed to unwind connect error")
                self.device = None
                self.device_kind = None
                raise
            self.device_kind = device_id
            self.last_error = None
            log.info("Connected to %s", meta.device_name)
            manager.publish_threadsafe("status", "device_connected",
                                       meta.model_dump())
            return meta.model_dump()

    def disconnect(self, wait_timeout: float = 0.5,
                   release_control: bool = True) -> None:
        # The LIS3DH worker shares the same FTDI/Bit_Engine device.  Signal it
        # before closing the driver so a background poll cannot use a stale
        # handle during device teardown.  Keep this import local to avoid a
        # state -> capture_manager -> accelerometer import cycle at startup.
        with self._device_lock:
            accel = self._live_accelerometer()
            try:
                if accel is not None:
                    accel.stop(wait_timeout=wait_timeout)
            except Exception:
                log.exception("accelerometer stop during disconnect failed")
            self.disconnecting = True
            self.stop_capture()
            # An RS-485 bridge, monitor or run must not outlive its device.
            if self._owner_stop is not None:
                try:
                    self._owner_stop()
                    # A run only notices at its next chunk: closing the device
                    # under it would turn "stopped" into a crash.
                    deadline = time.monotonic() + OWNER_STOP_S
                    while (self._accelerometer_reserved
                           and time.monotonic() < deadline):
                        time.sleep(0.01)
                except Exception:
                    log.exception("stopping the hardware's user failed")
            self.disconnecting = False
            if self.device is not None:
                try:
                    self.device.disconnect()
                except Exception:
                    log.exception("disconnect failed")
                self.device = None
                self.device_kind = None
                log.info("Device disconnected")
                manager.publish_threadsafe("status", "device_disconnected", {})
            # A disconnected device cannot remain exclusively controlled by a
            # stale client; the next connection must be able to acquire
            # control.
            if release_control and self.control.holder is not None:
                self.control.release(self.control.holder)

    def reconnect_hardware(self, client_id: str, device_id: str = "hardware",
                           wait_timeout: float = 2.0,
                           health_timeout: float = 5.0) -> dict:
        """Reclaim a failed hardware transport and restart accelerometer IO.

        The operation is intentionally idempotent: it always tears down the
        old capture/ring owner first, then opens a new adapter, reapplies the
        pending sensor configuration, and waits for the first decoded point.
        A failed attempt leaves no device or control owner behind, so the
        visible Retry action can be pressed again after the board is replugged.
        """
        with self._device_lock:
            holder = self.control.holder
            if holder not in (None, client_id):
                raise HardwareError("Hardware control is held by another client")
            accel = self._live_accelerometer()
            saved_config = accel.config() if accel is not None else None
            try:
                self.disconnect(wait_timeout=wait_timeout)
                if not self.control.acquire(client_id, name=client_id[:8]):
                    raise HardwareError("Hardware control was taken by another client")
                self.connect(device_id)
                if accel is None:
                    raise HardwareError("Accelerometer service is unavailable")
                if saved_config is not None:
                    accel.update_config(saved_config)
                started = accel.start()
                if not started.get("running"):
                    raise HardwareError(
                        started.get("last_error")
                        or "Accelerometer tracking did not start")
                deadline = time.monotonic() + max(0.1, health_timeout)
                status = started
                while True:
                    status = accel.status()
                    if not status.get("running"):
                        raise HardwareError(
                            status.get("last_error")
                            or "Accelerometer tracking stopped during reconnect")
                    # Availability/effective_config prove setup completed.
                    # Direct waveform mode deliberately leaves per-sample
                    # decoding to the browser worker, so its backend sample
                    # field remains empty even while the direct transport is
                    # streaming correctly.
                    transport = (status.get("live_timing") or {}).get(
                        "transport") or {}
                    direct_streaming = (
                        transport.get("mode") == "direct"
                        and transport.get("state") == "streaming"
                        and not transport.get("fallback"))
                    if (status.get("available")
                            and status.get("effective_config") is not None
                            and (status.get("sample") is not None
                                 or direct_streaming)):
                        self.last_error = None
                        return status
                    if time.monotonic() >= deadline:
                        raise HardwareError(
                            status.get("last_error")
                            or "Accelerometer did not produce a sample after reconnect")
                    time.sleep(0.05)
            except Exception as exc:
                self.last_error = str(exc)
                try:
                    if accel is not None:
                        with getattr(accel, "_lock", threading.RLock()):
                            status_obj = getattr(accel, "_status", None)
                            if status_obj is not None:
                                status_obj.last_error = str(exc)
                    if accel is not None:
                        accel.stop(wait_timeout=wait_timeout)
                except Exception:
                    log.exception("accelerometer stop during reconnect failure failed")
                try:
                    self.disconnect(wait_timeout=wait_timeout)
                except Exception:
                    log.exception("transport cleanup after reconnect failure failed")
                if isinstance(exc, HardwareError):
                    raise
                raise HardwareError(f"Reconnect failed: {exc}") from exc

    def require_device(self) -> HardwareDevice:
        if self.device is None or not self.device.is_connected():
            raise HardwareError("No device connected")
        return self.device

    def status(self) -> dict:
        dev = self.device
        return {
            "app_version": APP_VERSION,
            # The commit this backend was built from (build_info).
            "app_commit": APP_COMMIT,
            "app_build": BUILD,
            "uptime_s": time.time() - self.started_at,
            "device_connected": dev is not None and dev.is_connected(),
            "device_kind": self.device_kind,
            "device": dev.get_metadata().model_dump()
            if dev is not None and dev.is_connected() else None,
            "capture_state": self.capture_state,
            # A run outside the capture engine (RS-485) that Stop can end.
            "run_active": self._owner_is_capture,
            "capture_progress": self.capture_progress,
            "capture_health": {
                **self.capture_health,
                "active": self.capture_state in ("capturing", "armed"),
            },
            "last_session_id": self.last_session_id,
            "last_error": self.last_error,
            "control": self.control.info(),
            # ws_clients counts sockets (an open page holds several); kept
            # for scripts and MCP. ws_windows counts pages, ws_limit is the
            # socket cap.
            "ws_clients": manager.client_count,
            "ws_windows": manager.window_count,
            "ws_limit": MAX_WS_CLIENTS,
            "session_count": self.store.count(),
        }

    # ── capture ──────────────────────────────────────────────────────

    def _live_accelerometer(self):
        """Return the process accelerometer service for this manager.

        The service normally registers itself during module import.  That
        registration is deliberately best-effort, though, because importing
        ``mil.accelerometer`` also imports the process state and can cross the
        state/capture-manager import boundary.  A server started through a
        different API import order can therefore have a running global sensor
        service without the back-reference being present here.  Resolve the
        singleton lazily as a fallback so Live capture cannot fall through to
        the stale reservation error in that case.
        """
        service = getattr(self, "_accelerometer_service", None)
        if service is not None and (
                getattr(service, "manager", self) is self):
            return service
        try:
            from ..mil.accelerometer import accelerometer
        except (ImportError, AttributeError):
            return None
        if getattr(accelerometer, "manager", None) is self:
            return accelerometer
        return None

    def _reset_capture_health(self, mode: str) -> None:
        self.capture_health = {
            "mode": mode, "dropped_samples": None, "gaps": 0,
            "truncated_captures": 0,
            "observed_seconds": 0.0, "elapsed_seconds": 0.0,
            "observed_fraction": None,
        }

    def _record_live_result(self, live: dict, result: CaptureResult) -> None:
        """Accumulate one live chunk into ``live`` and publish capture health."""
        sample_rate = float(result.sample_rate or 0.0)
        duration = (self._result_num_samples(result) / sample_rate
                    if sample_rate > 0 else 0.0)
        live["observed_seconds"] += duration
        now = time.monotonic()
        if live.get("first_sample_at") is None:
            # Real time starts at the first captured sample, not when the
            # worker started: device setup and the first window's fill are
            # not missing time. The first chunk arrives one chunk duration
            # (plus a read latency that every later chunk also carries)
            # after its first sample, so counting from here makes a gap-free
            # stream read 100%, while a reader that falls behind, or repeated
            # captures with dead time between them, still read below 100%.
            live["first_sample_at"] = now - duration
        if result.dropped_samples is not None:
            if live["dropped_samples"] is None:
                live["dropped_samples"] = int(result.dropped_samples)
            else:
                live["dropped_samples"] = min(
                    0xFFFF, live["dropped_samples"] + int(result.dropped_samples))
        live["gaps"] += int(result.gaps or 0)
        if result.truncated:
            live["truncated_captures"] = int(
                live.get("truncated_captures") or 0) + 1
        if result.span_seconds is not None:
            # Ring streams report the real time each chunk covered (from the
            # ring cursor, skipped samples included), which needs no clock:
            # kept / covered is exactly 1.0 until a sample is lost.
            live["span_seconds"] = (float(live.get("span_seconds") or 0.0)
                                    + float(result.span_seconds))
        if live.get("span_seconds") is not None:
            elapsed = float(live["span_seconds"])
        else:
            elapsed = max(0.0, now - live["first_sample_at"])
        # Read-latency jitter can put a chunk a few ms ahead of the clock,
        # and a stream decoder may still hold part of a frame.
        fraction = (min(1.0, live["observed_seconds"] / elapsed)
                    if elapsed > 0 else None)
        self.capture_health = {
            "mode": live["mode"],
            "dropped_samples": live["dropped_samples"],
            "gaps": live["gaps"],
            "truncated_captures": int(live.get("truncated_captures") or 0),
            "observed_seconds": live["observed_seconds"],
            "elapsed_seconds": elapsed,
            "observed_fraction": fraction,
        }
        if result.held_from_rate is not None:
            self.capture_health["held_from_rate"] = result.held_from_rate

    def start_capture(self, settings: CaptureSettings,
                      name: str = "",
                      copy_decoders_from: Optional[str] = None,
                      copy_channels_from: Optional[str] = None) -> None:
        with self._cap_lock:
            # A running LIS3DH worker owns the shared FTDI/Bit_Engine link.
            # Route Live requests to its real bus-dialogue rolling session
            # before considering MIL's synthetic fallback or reporting the
            # reservation as a generic hardware-busy error.
            accel = self._live_accelerometer()
            if accel is not None:
                try:
                    accel_running = bool(accel.status().get("running"))
                except Exception:
                    accel_running = False
                if accel_running and settings.mode in (
                        "continuous", "rolling", "digital_narrow"):
                    if getattr(accel, "live_capture_active", False):
                        raise HardwareError(
                            "An accelerometer live capture is already running")
                    self._reset_capture_health(settings.mode)
                    self._stop_evt.clear()
                    session = accel.start_live_capture(settings, name, self.store)
                    self.capture_state = "capturing"
                    self.last_session_id = session.id
                    self.last_error = None
                    self.capture_progress = {
                        "samples_read": session.num_samples,
                        "samples_total": settings.num_samples,
                        "message": "Accelerometer live",
                        "repeat": 0,
                    }
                    manager.publish_threadsafe("capture", "capture_armed", {
                        "settings": settings.model_dump(),
                        "accelerometer": True,
                    })
                    return
            # MIL's current bridge is control-plane only.  When its emulator
            # is listening, a digital Live request is served by the emulator's
            # rolling synthetic session instead of competing for the FPGA/FTDI
            # capture engine (and the accelerometer can continue polling).
            from ..mil.service import emulator
            if (emulator.status().running
                    and settings.mode in ("continuous", "rolling", "digital_narrow")):
                if self._mil_live_active:
                    raise HardwareError("A capture is already running")
                self._reset_capture_health(settings.mode)
                self._stop_evt.clear()
                session = emulator.start_live_capture(settings, name, self.store)
                self._mil_live_active = True
                self.capture_state = "capturing"
                self.last_session_id = session.id
                self.last_error = None
                self.capture_progress = {
                    "samples_read": session.num_samples,
                    "samples_total": settings.num_samples,
                    "message": "MIL live",
                    "repeat": 0,
                }
                manager.publish_threadsafe("capture", "capture_armed", {
                    "settings": settings.model_dump(), "mil": True,
                })
                return
            if self._accelerometer_reserved:
                raise HardwareError(f"{self.hardware_owner} is using the hardware")
            if self.capture_state in ("capturing", "armed"):
                raise HardwareError("A capture is already running")
            dev = self.require_device()
            findings = dev.validate_settings(settings)
            errors = [f for f in findings if f["level"] == "error"]
            if errors:
                raise HardwareError("; ".join(f["message"] for f in errors))
            self._reset_capture_health(settings.mode)
            self._stop_evt.clear()
            self.capture_state = "armed"
            self.last_error = None
            self.capture_progress = {"samples_read": 0,
                                     "samples_total": settings.num_samples,
                                     "message": "armed", "repeat": 0}
            manager.publish_threadsafe("capture", "capture_armed",
                                       {"settings": settings.model_dump()})
            self._cap_thread = threading.Thread(
                target=self._capture_worker,
                args=(settings, name, copy_decoders_from, copy_channels_from),
                daemon=True)
            self._cap_thread.start()

    @property
    def hardware_owner(self) -> Optional[str]:
        """Who holds the hardware outside a capture, for messages."""
        if not self._accelerometer_reserved:
            return None
        return self._owner or "Accelerometer stream"

    def check_generator_free(self) -> None:
        """The RS-485 app holds DE and RE with the generator: nothing else may
        reprogram or stop it meanwhile."""
        if self._accelerometer_reserved and self._owner_stop is not None:
            raise HardwareError(
                f"{self._owner} is using the signal generator: stop it first")

    def reserve_accelerometer(self, owner: Optional[str] = None, stop=None,
                              capture: bool = False,
                              wait: bool = True) -> bool:
        """Reserve the hardware for the live sensor worker.

        This check and the reservation share ``_cap_lock`` with
        ``start_capture`` so a capture cannot begin in the gap between the
        accelerometer start request and its worker's first bus transaction.
        With ``wait=False`` a run that holds that lock (a DAC test or waveform)
        is a refusal instead of a wait for it to end.
        """
        if not self._cap_lock.acquire(blocking=wait):
            return False
        try:
            if self._accelerometer_reserved or self.capture_state in ("capturing", "armed"):
                return False
            self._accelerometer_reserved = True
            # *stop* ends the user early; with *capture*, so does Stop.
            self._owner, self._owner_stop = owner, stop
            self._owner_is_capture = capture
        finally:
            self._cap_lock.release()
        if capture:
            manager.publish_threadsafe("status", "run_changed", {})
        return True

    def release_accelerometer(self) -> None:
        with self._cap_lock:
            was_run = self._owner_is_capture
            self._accelerometer_reserved = False
            self._owner = self._owner_stop = None
            self._owner_is_capture = False
        if was_run:
            manager.publish_threadsafe("status", "run_changed", {})

    def stop_capture(self) -> bool:
        if self._mil_live_active:
            return self.stop_mil_live_capture()
        if self._owner_is_capture and self._owner_stop is not None:
            self._owner_stop()
            return True
        accel = self._live_accelerometer()
        if accel is not None and getattr(accel, "live_capture_active", False):
            stopped = bool(accel.stop_live_capture())
            if stopped:
                self.capture_state = "cancelled"
            return stopped
        # Check and set under the lock start_capture clears the event with:
        # a stop that read a stale "capturing" could otherwise land just
        # after the next capture started and stop that one instead.
        with self._cap_lock:
            if self.capture_state in ("capturing", "armed"):
                self._stop_evt.set()
                return True
        return False

    def stop_mil_live_capture(self) -> bool:
        """Stop the synthetic MIL rolling session, if one is active."""
        if not self._mil_live_active:
            return False
        from ..mil.service import emulator
        emulator.stop_live_capture()
        self._mil_live_active = False
        self._stop_evt.set()
        self.capture_state = "cancelled"
        manager.publish_threadsafe("capture", "capture_cancelled",
                                   {"message": "MIL live stopped", "mil": True})
        return True

    def submit_capture_job(self, settings: CaptureSettings, name: str = "",
                           copy_decoders_from: Optional[str] = None,
                           copy_channels_from: Optional[str] = None) -> dict:
        """Queue a capture for unattended clients and return immediately.

        ``copy_decoders_from`` is a session id whose decoders are re-created
        on the new session once the capture completes; ``copy_channels_from``
        is a session whose channel names, colours and so on are copied first.
        """
        from .session import new_id
        job = {"id": new_id("job"), "state": "queued", "name": name,
               "settings": settings.model_dump(), "submitted_at": time.time(),
               "copy_decoders_from": copy_decoders_from,
               "copy_channels_from": copy_channels_from,
               "started_at": None, "finished_at": None,
               "session_id": None, "error": None}
        with self._job_lock:
            self._jobs[job["id"]] = job
            self._job_queue.append(job["id"])
            # keep the newest MAX_FINISHED_JOBS finished jobs; queued and
            # running ones always stay (the store used to grow forever)
            finished = [jid for jid, j in self._jobs.items()
                        if j["state"] in ("done", "error", "cancelled")]
            for jid in finished[:max(0, len(finished) - MAX_FINISHED_JOBS)]:
                del self._jobs[jid]
            if self._queue_thread is None or not self._queue_thread.is_alive():
                self._queue_thread = threading.Thread(target=self._run_job_queue,
                                                       daemon=True, name="capture-job-queue")
                self._queue_thread.start()
        return {k: v for k, v in job.items() if k != "settings"}

    def job_status(self, job_id: str) -> Optional[dict]:
        with self._job_lock:
            job = self._jobs.get(job_id)
            return {k: v for k, v in job.items() if k != "settings"} if job else None

    def _run_job_queue(self) -> None:
        while True:
            with self._job_lock:
                if not self._job_queue:
                    return
                job_id = self._job_queue.pop(0)
                job = self._jobs[job_id]
                job["state"] = "starting"
                job["started_at"] = time.time()
            try:
                self.start_capture(CaptureSettings(**job["settings"]), job["name"],
                                   copy_decoders_from=job["copy_decoders_from"],
                                   copy_channels_from=job["copy_channels_from"])
                with self._job_lock:
                    job["state"] = "running"
                while self.capture_state in ("armed", "capturing"):
                    time.sleep(0.05)
                with self._job_lock:
                    job["state"] = "done" if self.capture_state == "done" else self.capture_state
                    job["session_id"] = self.last_session_id
                    job["error"] = self.last_error
            except Exception as exc:
                with self._job_lock:
                    job["state"] = "error"
                    job["error"] = str(exc)
            finally:
                with self._job_lock:
                    job["finished_at"] = time.time()

    def _capture_worker(self, settings: CaptureSettings, name: str,
                        copy_decoders_from: Optional[str] = None,
                        copy_channels_from: Optional[str] = None) -> None:
        dev = self.device
        live_session: Optional[Session] = None
        repeat = max(1, settings.repeat_count) if settings.mode in SINGLE_MODES else \
            (10**9 if settings.mode in LIVE_MODES else 1)
        run = 0
        self._reset_capture_health(settings.mode)
        live = {"first_sample_at": None, "mode": settings.mode,
                "observed_seconds": 0.0, "dropped_samples": None, "gaps": 0,
                "truncated_captures": 0}
        try:
            if self._use_ring_stream(dev, settings):
                streamed_samples = 0
                last_progress_event = 0.0
                for result in dev.stream_capture(settings, stop_evt=self._stop_evt):
                    if self._stop_evt.is_set():
                        break
                    run += 1
                    self._record_live_result(live, result)
                    session = self._result_to_live_session(
                        settings, result, name, run, live_session,
                        copy_channels_from)
                    live_session = session
                    self.last_session_id = session.id
                    # A running stream is "capturing" with a real count, not
                    # "armed" with nothing read: samples_read is the number of
                    # samples delivered since the stream started, repeat the
                    # number of chunks.
                    streamed_samples += self._result_num_samples(result)
                    self.capture_state = "capturing"
                    self.capture_progress = {
                        "samples_read": streamed_samples,
                        "samples_total": settings.num_samples,
                        "message": "streaming", "repeat": run}
                    now = time.monotonic()
                    if now - last_progress_event >= 0.25:
                        last_progress_event = now
                        manager.publish_threadsafe(
                            "capture", "capture_progress",
                            {"samples_read": streamed_samples,
                             "samples_total": settings.num_samples,
                             "phase": "streaming", "repeat": run,
                             "health": self.capture_health})
                    manager.publish_threadsafe("capture", "capture_complete", {
                        "session_id": session.id,
                        "num_samples": session.num_samples,
                        "repeat": run,
                    })
                    if run == 1:
                        manager.publish_threadsafe("status", "session_created",
                                                   session.summary())
                    manager.publish_threadsafe(f"session:{session.id}",
                                               "waveform_ready",
                                               {"session_id": session.id,
                                                "num_samples": session.num_samples,
                                                "chunk_samples": self._result_num_samples(result),
                                                "sample_rate": result.sample_rate,
                                                "repeat": run,
                                                "rolling": True})
                    self.schedule_live_decode(session.id)
                self._end_run(live_session)
                return
            while run < repeat and not self._stop_evt.is_set():
                run += 1
                self.capture_state = "capturing"
                self.capture_progress["repeat"] = run
                manager.publish_threadsafe("capture", "capture_started",
                                           {"repeat": run})

                def progress(read: int, total: int, phase: str) -> None:
                    self.capture_progress.update(
                        samples_read=read, samples_total=total, message=phase)
                    manager.publish_threadsafe(
                        "capture", "capture_progress",
                        {"samples_read": read, "samples_total": total,
                         "phase": phase, "repeat": run,
                         "health": self.capture_health})

                capture_settings = settings
                if settings.mode in LIVE_MODES and settings.auto_rearm:
                    is_streaming = (
                        settings.mode not in ("analog_continuous", "mixed_continuous")
                        and settings.readback_compression == "raw"
                    )
                    capture_settings = settings.model_copy(update={
                        "num_samples": self._rolling_chunk_samples(settings, streaming=is_streaming)
                    })
                result = dev.capture(capture_settings, progress=progress,
                                     stop_evt=self._stop_evt)
                if settings.mode in LIVE_MODES:
                    self._record_live_result(live, result)
                    session = self._result_to_live_session(
                        settings, result, name, run, live_session,
                        copy_channels_from)
                    live_session = session
                else:
                    session = self._result_to_session(settings, result, name, run)
                    self._carry_over_channels(session, copy_channels_from)
                    self._carry_over_decoders(session, copy_decoders_from)
                    # a long analog capture comes from the ring stream
                    self.capture_health["gaps"] += int(result.gaps or 0)
                    if result.dropped_samples is not None:
                        self.capture_health["dropped_samples"] = min(
                            0xFFFF, int(result.dropped_samples))
                    if result.truncated:
                        # capture_health is reset per run, so a single-shot
                        # truncation is reported by the result warning and
                        # counted here for the status snapshot.
                        self.capture_health["truncated_captures"] = int(
                            self.capture_health.get("truncated_captures") or 0
                        ) + 1
                self.last_session_id = session.id
                manager.publish_threadsafe("capture", "capture_complete", {
                    "session_id": session.id,
                    "num_samples": session.num_samples,
                    "repeat": run,
                })
                if run == 1 or settings.mode in SINGLE_MODES:
                    manager.publish_threadsafe("status", "session_created",
                                               session.summary())
                manager.publish_threadsafe(f"session:{session.id}",
                                           "waveform_ready",
                                           {"session_id": session.id,
                                            "num_samples": session.num_samples,
                                            "chunk_samples": self._result_num_samples(result),
                                            "sample_rate": result.sample_rate,
                                            "repeat": run,
                                            "rolling": settings.mode in LIVE_MODES})
                if settings.mode in LIVE_MODES:
                    self.schedule_live_decode(session.id)
                # Without auto-rearm, continuous modes are a single bounded
                # capture using the configured window. With auto-rearm, the
                # smaller chunks above are appended into that same window.
                if settings.mode in LIVE_MODES and not settings.auto_rearm:
                    break
                if settings.mode in SINGLE_MODES and run >= repeat:
                    break
                if not settings.auto_rearm and settings.mode in SINGLE_MODES:
                    break
            self._end_run(live_session)
        except HardwareError as e:
            # A live capture is intentionally stopped while the worker is
            # between chunks.  The underlying driver reports the interrupted
            # read as an empty capture, which the strategy wraps in a
            # HardwareError.  Treat that expected stop as cancellation rather
            # than poisoning the run with a misleading "FPGA not responding"
            # error (and losing the valid session just published for the prior
            # chunk).
            cancelled = self._stop_evt.is_set() or "cancel" in str(e).lower()
            self.capture_state = "cancelled" if cancelled else "error"
            self.last_error = None if cancelled else str(e)
            if cancelled:
                log.info("Capture cancelled")
                manager.publish_threadsafe("capture", "capture_cancelled",
                                           {"message": str(e)})
            else:
                log.error("Capture failed: %s", e)
                manager.publish_threadsafe("capture", "capture_error",
                                           {"message": str(e)})
        except Exception as e:
            self.capture_state = "error"
            self.last_error = str(e)
            log.exception("Capture crashed")
            manager.publish_threadsafe("capture", "capture_error",
                                       {"message": str(e)})
        finally:
            if live_session is not None:
                self._finish_live_session(live_session)

    def _finish_live_session(self, session: Session) -> None:
        """Write the last Live window to disk (see SessionStore.save_live)."""
        try:
            self.store.finish_live(session.id)
        except Exception as e:  # noqa: BLE001 - reported like a crashed capture
            self.capture_state = "error"
            self.last_error = f"Saving the Live session failed: {e}"
            log.exception("Saving the Live session failed")
            manager.publish_threadsafe("capture", "capture_error",
                                       {"message": self.last_error})

    def _end_run(self, live_session: Optional[Session] = None) -> None:
        """Settle the state when a capture loop exits without raising. A
        stopped run has to be announced, or every open screen stays on
        "capturing". A Live window is on disk before the run counts as over."""
        if live_session is not None:
            self.store.finish_live(live_session.id)
        if not self._stop_evt.is_set():
            self.capture_state = "done"
            return
        self.capture_state = "cancelled"
        manager.publish_threadsafe("capture", "capture_cancelled",
                                   {"message": "stopped"})

    @staticmethod
    def _use_ring_stream(dev, settings: CaptureSettings) -> bool:
        """Live captures that stream the SDRAM ring without gaps.

        Narrow digital always streams; the other Live modes stream when they
        auto-rearm. Four-channel analog (packed MSO) streams on images that
        can drop the packed digital packets (generation 6). Packed digital,
        bounded (non-auto-rearm) captures, four-channel analog on older images
        and devices without a ring stream (the mock) keep the repeated
        finite-capture loop.
        """
        if not hasattr(dev, "stream_capture"):
            return False
        if settings.mode == "digital_narrow":
            return True
        if not settings.auto_rearm:
            return False
        if settings.mode in ("analog_continuous", "mixed_continuous"):
            return True
        if settings.mode == "analog_all_continuous":
            return bool(getattr(dev, "supports_packed_analog_stream", False))
        if settings.mode == "analog_pair_continuous":
            # Images without the pair sweep fail in the stream with a clear
            # message rather than falling back to repeated captures.
            return True
        return settings.mode in ("rolling", "continuous") and not settings.packed_mode

    def _rolling_chunk_samples(self, settings: CaptureSettings, *, streaming=False) -> int:
        """Small-ish chunks make rolling mode feel alive while the configured
        num_samples remains the on-screen retention window. When streaming=True
        (the CS-held raw-stream path), larger chunks amortize the request overhead.
        The raw-stream sweet spot (16384-65536 samples) is empirically determined."""
        window = max(1, int(settings.num_samples))
        if streaming:
            target = int(max(16384, settings.sample_rate * 0.005))
            target = min(target, 65536)
        else:
            target = int(max(1024, settings.sample_rate * 0.02))
            target = min(target, 100_000)
        if window >= 10:
            target = min(target, max(1, window // 10))
        return max(1, min(window, target))

    def _result_num_samples(self, result: CaptureResult) -> int:
        if result.digital is not None:
            return int(len(result.digital))
        if result.analog:
            return int(len(next(iter(result.analog.values()))))
        return 0

    def _append_waveform(self, current: Optional[WaveformData],
                         result: CaptureResult, max_samples: int) -> WaveformData:
        wf = WaveformData(sample_rate=result.sample_rate)
        max_samples = max(1, int(max_samples))
        if current is not None and current.sample_rate != result.sample_rate:
            # One window has one time base. Samples taken at another rate go,
            # but the stream position goes on, so no cached zoom data fits.
            current = WaveformData(
                sample_rate=result.sample_rate,
                digital=(None if current.digital is None else current.digital[:0]),
                analog={key: old[:0] for key, old in current.analog.items()},
                origin=(None if current.origin is None
                        else current.origin + current.num_samples))
        if result.digital is not None:
            prev = current.digital if current and current.digital is not None else None
            wf.digital = (result.digital if prev is None
                          else np.concatenate((prev, result.digital)))[-max_samples:]
        keys = set(result.analog)
        if current is not None:
            keys.update(current.analog)
        for key in sorted(keys):
            new = result.analog.get(key)
            old = current.analog.get(key) if current is not None else None
            if new is None:
                # ``key`` came from ``current.analog`` when absent in result.
                wf.analog[key] = old[-max_samples:]
            elif old is None:
                wf.analog[key] = new[-max_samples:]
            else:
                wf.analog[key] = np.concatenate((old, new))[-max_samples:]
        # Where this window starts in the stream. Unknown (None) once a chunk
        # did not extend every channel alike: the shift is then not one number.
        added = self._result_num_samples(result)
        before = current.num_samples if current is not None else 0
        start = current.origin if current is not None else 0
        lengths = {len(a) for a in result.analog.values()}
        if result.digital is not None:
            lengths.add(len(result.digital))
        same_channels = current is None or (
            set(current.analog) == set(result.analog)
            and (current.digital is None) == (result.digital is None)
            and all(len(a) == before for a in current.analog.values()))
        if start is not None and same_channels and len(lengths) == 1:
            wf.origin = start + before + added - wf.num_samples
        return wf

    def _result_to_live_session(self, settings: CaptureSettings,
                                result: CaptureResult, name: str, run: int,
                                session: Optional[Session],
                                copy_channels_from: Optional[str] = None
                                ) -> Session:
        if session is None:
            session = self._result_to_session(settings, result, name, 1)
            # No derived channels: a Live window is appended to, they are not.
            self._carry_over_channels(session, copy_channels_from, derive=False)
            session.name = name or f"Rolling {time.strftime('%Y-%m-%d %H:%M:%S')}"
            wf = None
        else:
            wf = self.store.load_waveform(session.id)
        keep = settings.num_samples
        if settings.fast_live and result.sample_rate < 0.99 * settings.sample_rate:
            # Fast Live moved to the lower rate: same window duration.
            keep = round(keep * result.sample_rate / settings.sample_rate)
        wf = self._append_waveform(wf, result, keep)
        session.settings = settings
        session.sample_rate = result.sample_rate
        session.divider = result.divider
        session.num_samples = wf.num_samples
        session.trigger_sample = result.trigger_sample
        for w in result.warnings:
            session.diagnostics.append({"level": "warning", "message": w,
                                        "ts": time.time()})
            manager.publish_threadsafe("capture", "warning", {"message": w})
        self.store.save_live(session, wf)
        return session

    def _result_to_session(self, settings: CaptureSettings,
                           result: CaptureResult, name: str,
                           run: int) -> Session:
        dev = self.device
        wf = WaveformData(sample_rate=result.sample_rate,
                          digital=result.digital, analog=result.analog)
        session = Session(
            name=name or f"Capture {time.strftime('%Y-%m-%d %H:%M:%S')}"
            + (f" #{run}" if run > 1 else ""),
            app_version=APP_VERSION,
            device=dev.get_metadata(),
            settings=settings,
            sample_rate=result.sample_rate,
            divider=result.divider,
            sample_clk_hz=dev.get_metadata().sample_clk_hz,
            num_samples=wf.num_samples,
            trigger_sample=result.trigger_sample,
        )
        session.channels = []
        if result.digital is not None:
            enabled_digital = settings.enabled_digital
            if settings.mode in ("mixed", "mixed_continuous") and not enabled_digital:
                enabled_digital = list(range(16))
            session.channels = default_digital_channels(16)
            for i, ch in enumerate(session.channels):
                ch.enabled = i in enabled_digital
        if result.analog:
            analog_keys = list(result.analog.keys())
            adc_channels = []
            for key in analog_keys:
                try:
                    adc_channels.append(int(key[1:]) if key.startswith("a") else len(adc_channels))
                except ValueError:
                    adc_channels.append(len(adc_channels))
            ana = default_analog_channels(len(result.analog), adc_channels=adc_channels)
            for ch, key in zip(ana, analog_keys):
                ch.id = key
            session.channels.extend(ana)
        for w in result.warnings:
            session.diagnostics.append({"level": "warning", "message": w,
                                        "ts": time.time()})
            manager.publish_threadsafe("capture", "warning", {"message": w})
        # software trigger search if the device didn't resolve one
        trig = settings.trigger
        needs_pattern_refinement = (trig.type == "generic_pattern"
                                    and len(trig.channels) > 1)
        if needs_pattern_refinement:
            session.trigger_sample = find_software_trigger(wf, trig)
        elif session.trigger_sample is None and trig.type in PROTOCOL_TRIGGER_TYPES:
            # No FPGA protocol-trigger block exists, whatever ``execution``
            # says: these always resolve from decoded events. Without events
            # find_software_trigger() can only return None.
            session.trigger_sample = find_software_trigger(
                wf, trig, trigger_decoder_events(wf, trig))
        elif (session.trigger_sample is None and trig.type != "none"
              and trig.execution != "hardware"):
            session.trigger_sample = find_software_trigger(wf, trig)
        self.store.save(session)
        self.store.save_waveform(session.id, wf)
        return session

    # ── channel setup ────────────────────────────────────────────────

    _CARRIED_FIELDS = ("name", "color")
    _CARRIED_ANALOG_FIELDS = ("units", "volts_per_div", "offset",
                              "probe_attenuation", "cal_gain", "cal_offset",
                              "threshold")

    @staticmethod
    def _captured_channel_ids(session: Session) -> set:
        """Ids of the channels *session*'s capture actually recorded.

        Mirrors _result_to_session: digital lines outside the effective
        enabled_digital list are created switched off. Every non-digital
        channel counts as recorded.
        """
        settings = session.settings
        enabled = list(settings.enabled_digital)
        if settings.mode in ("mixed", "mixed_continuous") and not enabled:
            enabled = list(range(16))
        lines = {f"d{i}" for i in enabled}
        return {c.id for c in session.channels
                if c.type != "digital" or c.id in lines}

    def _carry_over_channels(self, session: Session,
                             source_id: Optional[str],
                             derive: bool = True) -> None:
        """Copy the channel setup of session *source_id* onto a new capture.

        Channels with the same id take the source's name, colour and analog
        display/calibration settings; a line the source hid stays hidden (a
        line the source showed keeps what this capture's settings made of it).
        Derived channels (filters, thresholds, math) are computed again from
        this capture when their inputs exist here, unless *derive* is off.
        Then buses are re-created when all their members exist here. A custom
        channel order is followed: the carried channels are put into the
        source's order within the slots they occupy. An unknown source is not
        an error, and nothing here may fail the capture.
        """
        source = self.store.get(source_id) if source_id else None
        if source is None or not source.channels:
            return
        try:
            by_id = {c.id: c for c in session.channels}
            rank = {c.id: i for i, c in enumerate(source.channels)}
            source_captured = self._captured_channel_ids(source)
            carried: set = set()
            for src in source.channels:
                ch = by_id.get(src.id)
                if ch is None or src.type != ch.type:
                    continue
                for field in self._CARRIED_FIELDS:
                    setattr(ch, field, getattr(src, field))
                if src.type == "analog":
                    for field in self._CARRIED_ANALOG_FIELDS:
                        setattr(ch, field, getattr(src, field))
                # A source line that is off was hidden by the user only if the
                # source capture recorded it; a line it never captured (a
                # narrow capture's other lines) is off for that reason alone
                # and must not hide the line in this capture.
                if src.id in source_captured:
                    ch.enabled = ch.enabled and src.enabled
                carried.add(ch.id)
            # Derived channels first (a bus may use one), then buses.
            if derive:
                for ch in self._recompute_derived(session, source):
                    by_id[ch.id] = ch
                    carried.add(ch.id)
            for src in source.channels:
                if (src.type != "bus" or src.id in by_id or not src.members
                        or any(m not in by_id for m in src.members)):
                    continue
                ch = src.model_copy(deep=True)
                session.channels.append(ch)
                by_id[ch.id] = ch
                carried.add(ch.id)
            current = [c for c in session.channels if c.id in carried]
            wanted = sorted(current, key=lambda c: rank[c.id])
            if wanted != current:
                slots = iter(wanted)
                session.channels = [next(slots) if c.id in carried else c
                                    for c in session.channels]
            self.store.save(session)
        except Exception:
            log.exception("Carrying channels over to %s failed", session.id)

    def _recompute_derived(self, session: Session,
                           source: Session) -> List[ChannelInfo]:
        """Compute the source's derived channels on this capture, keeping their
        ids, names and display settings. One whose inputs are missing here is
        left out; one that fails is left out with a warning. Returns the
        channels added."""
        pending = [c for c in source.channels
                   if c.type in ("derived", "analog") and c.derive and c.source]
        if not pending:
            return []
        wf = self.store.load_waveform(session.id)
        # A line this capture did not record is no input.
        have = self._captured_channel_ids(session)
        added: List[ChannelInfo] = []
        while pending:
            # Wait for inputs that are derived too, whatever the channel order.
            ready = []
            for src in pending:
                uses = [src.source]
                if src.derive.get("kind") in MATH_KINDS:
                    uses.append(src.derive.get("source2"))
                if all(str(u) in have for u in uses):
                    ready.append(src)
            if not ready:
                break
            for src in ready:
                pending.remove(src)
                try:
                    ch = create_derived_channel(session, wf, src.source,
                                                src.derive, src.name)
                    fields = [*self._CARRIED_FIELDS, "enabled"]
                    if ch.type == "analog":
                        fields += self._CARRIED_ANALOG_FIELDS
                    for field in fields:
                        setattr(ch, field, getattr(src, field))
                    if ch.type == "analog":
                        wf.analog[src.id] = wf.analog.pop(ch.id)
                        # Channels computed from this one read it at its level.
                        del wf.thresholds[ch.id]
                        wf.thresholds[src.id] = ch.threshold
                    else:
                        wf.derived_digital[src.id] = wf.derived_digital.pop(ch.id)
                    ch.id = src.id
                except Exception as exc:  # noqa: BLE001 - keep the others
                    message = (f"Derived channel {src.name} not carried over: "
                               f"{exc}")
                    session.diagnostics.append({"level": "warning",
                                                "message": message,
                                                "ts": time.time()})
                    manager.publish_threadsafe("capture", "warning",
                                               {"message": message})
                    continue
                have.add(ch.id)
                added.append(ch)
        if added:
            self.store.save_waveform(session.id, wf)
        return added

    # ── decoders ─────────────────────────────────────────────────────

    def _carry_over_decoders(self, session: Session,
                             source_id: Optional[str]) -> None:
        """Re-create the decoders of session *source_id* on a new capture.

        A decoder is copied only when every channel it maps exists in the new
        session; the others are skipped and noted in the session diagnostics.
        A stacked decoder (``consumes``) is copied only together with its
        upstream decoder (it finds that upstream by type when it runs). A
        missing source session is not an error, and nothing here may fail the
        capture itself.
        """
        source = self.store.get(source_id) if source_id else None
        if source is None or not source.decoders:
            return
        try:
            have = {c.id for c in session.channels}
            copied: List[DecoderInstance] = []
            skipped: List[str] = []
            # Upstream decoders first, so a stacked one can see its source.
            ordered = sorted(
                source.decoders,
                key=lambda d: bool(getattr(decoder_registry.get(d.decoder_id),
                                           "consumes", None)))
            for inst in ordered:
                decoder = decoder_registry.get(inst.decoder_id)
                label = inst.name or inst.decoder_id
                if decoder is None:
                    skipped.append(f"{label} (unknown decoder type)")
                    continue
                missing = sorted({c for c in inst.channels.values()
                                  if c and c not in have})
                if missing:
                    skipped.append(f"{label} (no channel {', '.join(missing)})")
                    continue
                if decoder.consumes and not any(
                        c.decoder_id == decoder.consumes for c in copied):
                    skipped.append(
                        f"{label} (its '{decoder.consumes}' decoder was not carried over)")
                    continue
                copied.append(inst.model_copy(deep=True, update={
                    "id": new_id("dec"), "region": None, "status": "idle",
                    "error": None, "event_count": 0, "warning_count": 0,
                    "quality_score": None}))
            session.decoders.extend(copied)
            for text in skipped:
                message = f"Decoder not carried over: {text}"
                session.diagnostics.append({"level": "warning",
                                            "message": message,
                                            "ts": time.time()})
                manager.publish_threadsafe("capture", "warning",
                                           {"message": message})
            self.store.save(session)
            for inst in copied:
                if inst.enabled:
                    self.run_decoder(session, inst)
        except Exception:
            log.exception("Carrying decoders over to %s failed", session.id)

    def schedule_live_decode(self, session_id: str) -> None:
        """Refresh configured raw decoders against the newest live window."""
        with self._live_decode_lock:
            if session_id in self._live_decode_active:
                self._live_decode_pending.add(session_id)
                return
            self._live_decode_active.add(session_id)
        threading.Thread(target=self._live_decode_worker, args=(session_id,),
                         daemon=True, name=f"live-decoder-{session_id}").start()

    def _live_decode_worker(self, session_id: str) -> None:
        try:
            session = self.store.get(session_id)
            wf = self.store.load_waveform(session_id)
            if session is None or wf is None:
                return
            for inst in session.decoders:
                if not inst.enabled:
                    continue
                decoder = decoder_registry.get(inst.decoder_id)
                if decoder is None or decoder.consumes:
                    continue
                if any(role.required and not inst.channels.get(role.role)
                       for role in decoder.channel_roles()):
                    continue
                try:
                    settings = {**decoder.defaults(), **inst.settings}
                    live_window = getattr(decoder, "live_window_samples", None)
                    region = inst.region
                    if callable(live_window):
                        try:
                            lookback = max(1, int(live_window(
                                wf.sample_rate, settings)))
                        except (TypeError, ValueError):
                            lookback = 65_536
                        region_start = max(
                            0, int(region[0])) if region else 0
                        region_end = min(
                            wf.num_samples, int(region[1])) if region else wf.num_samples
                        region = [
                            max(region_start, region_end - lookback),
                            region_end,
                        ]
                    result = decoder.decode(
                        DecodeContext(wf, inst.channels, region), settings)
                    for event in result.events:
                        event["decoder_id"] = inst.id
                    self.store.save_decoder_events(session_id, inst.id,
                                                   result.events)
                    inst.status = "done"
                    inst.error = None
                    inst.event_count = len(result.events)
                    inst.warning_count = len(result.warnings) + sum(
                        1 for e in result.events if e.get("severity") == "warning")
                    errors = sum(1 for e in result.events
                                 if e.get("severity") == "error")
                    denom = max(1, inst.event_count + inst.warning_count)
                    inst.quality_score = max(0.0, min(1.0,
                        1.0 - (inst.warning_count + errors) / denom))
                    manager.publish_threadsafe(
                        f"decoder:{session_id}", "decoder_progress", {
                            "decoder_id": inst.id,
                            "event_count": inst.event_count, "live": True,
                        })
                except Exception as exc:
                    inst.status = "error"
                    inst.error = str(exc)
            self.store.save(session)
        finally:
            with self._live_decode_lock:
                if session_id in self._live_decode_pending:
                    self._live_decode_pending.remove(session_id)
                    threading.Thread(target=self._live_decode_worker,
                                     args=(session_id,), daemon=True,
                                     name=f"live-decoder-{session_id}").start()
                else:
                    self._live_decode_active.discard(session_id)

    def run_decoder(self, session: Session, inst: DecoderInstance) -> None:
        """Run one decoder asynchronously, publishing progress and results."""
        decoder = decoder_registry.get(inst.decoder_id)
        if decoder is None:
            raise ValueError(f"Unknown decoder: {inst.decoder_id}")
        wf = self.store.load_waveform(session.id)
        if wf is None:
            raise ValueError("Session has no waveform data")
        cancel = threading.Event()
        self._decoder_cancels[inst.id] = cancel
        topic = f"decoder:{session.id}"
        inst.status = "running"
        inst.error = None
        self.store.save(session)
        manager.publish_threadsafe(topic, "decoder_started",
                                   {"decoder_id": inst.id})

        def worker() -> None:
            try:
                upstream = None
                if decoder.consumes:
                    def find_src(*statuses: str):
                        return next((d for d in session.decoders
                                     if d.decoder_id == decoder.consumes
                                     and d.id != inst.id
                                     and d.status in statuses), None)

                    # Prefer an already-finished upstream; a stacked decoder is
                    # usually dispatched immediately after its upstream though,
                    # so it is often still running and must be waited for
                    # instead of racing it (which would spuriously report a
                    # missing-upstream error).
                    src = find_src("done") or find_src("running")
                    if src is None:
                        raise ValueError(
                            f"Stacked decoder '{decoder.id}' needs a completed "
                            f"'{decoder.consumes}' decoder on this session")
                    deadline = time.time() + _UPSTREAM_WAIT_S
                    while src.status == "running" and time.time() < deadline:
                        if cancel.is_set():
                            raise DecodeCancelled()
                        time.sleep(0.02)
                    if src.status != "done":
                        raise ValueError(
                            f"Stacked decoder '{decoder.id}' needs a completed "
                            f"'{decoder.consumes}' decoder on this session")
                    upstream = self.store.load_decoder_events(session.id, src.id)

                last_pub = [0.0]

                def on_progress(frac: float) -> None:
                    now = time.time()
                    if now - last_pub[0] > 0.15:
                        last_pub[0] = now
                        manager.publish_threadsafe(
                            topic, "decoder_progress",
                            {"decoder_id": inst.id, "progress": frac})

                ctx = DecodeContext(wf, inst.channels, inst.region,
                                    progress=on_progress, cancel=cancel,
                                    upstream_events=upstream)
                settings = {**decoder.defaults(), **inst.settings}
                t0 = time.time()
                result = decoder.decode(ctx, settings)
                for ev in result.events:
                    ev["decoder_id"] = inst.id
                self.store.save_decoder_events(session.id, inst.id,
                                               result.events)
                inst.status = "done"
                inst.event_count = len(result.events)
                event_warnings = sum(
                    1 for ev in result.events if ev.get("severity") == "warning")
                inst.warning_count = len(result.warnings) + event_warnings
                errors = sum(1 for ev in result.events if ev.get("severity") == "error")
                denominator = max(1, inst.event_count + inst.warning_count)
                inst.quality_score = max(0.0, min(1.0,
                    1.0 - (inst.warning_count + errors) / denominator))
                self._resolve_protocol_trigger(session, wf)
                self.store.save(session)
                manager.publish_threadsafe(topic, "decoder_complete", {
                    "decoder_id": inst.id,
                    "event_count": len(result.events),
                    "warnings": result.warnings,
                    "quality_score": inst.quality_score,
                    "elapsed_s": time.time() - t0,
                })
            except DecodeCancelled:
                inst.status = "cancelled"
                self.store.save(session)
                manager.publish_threadsafe(topic, "decoder_complete",
                                           {"decoder_id": inst.id,
                                            "cancelled": True})
            except Exception as e:
                inst.status = "error"
                inst.error = str(e)
                self.store.save(session)
                log.exception("Decoder %s failed", inst.id)
                manager.publish_threadsafe(topic, "decoder_complete",
                                           {"decoder_id": inst.id,
                                            "error": str(e)})
            finally:
                self._decoder_cancels.pop(inst.id, None)

        threading.Thread(target=worker, daemon=True).start()

    def _resolve_protocol_trigger(self, session: Session, wf: WaveformData) -> None:
        """Place a still-unresolved protocol trigger once decoder events exist."""
        trig = session.settings.trigger
        if session.trigger_sample is not None or trig.type not in PROTOCOL_TRIGGER_TYPES:
            return
        events: list[dict] = []
        for d in session.decoders:
            if d.status == "done":
                events.extend(self.store.load_decoder_events(session.id, d.id) or [])
        try:
            sample = find_software_trigger(wf, trig, events)
        except Exception:
            log.exception("protocol trigger resolution failed")
            return
        if sample is not None:
            session.trigger_sample = sample
            manager.publish_threadsafe(f"session:{session.id}", "trigger_resolved",
                                       {"session_id": session.id,
                                        "trigger_sample": sample})

    def cancel_decoder(self, instance_id: str) -> bool:
        evt = self._decoder_cancels.get(instance_id)
        if evt is not None:
            evt.set()
            return True
        return False
