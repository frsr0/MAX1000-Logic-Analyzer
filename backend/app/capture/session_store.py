"""On-disk session persistence: data/sessions/<id>/session.json + waveform.npz."""
from __future__ import annotations

import json
import logging
import time
import os
import re
import shutil
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from ..config import SESSION_DIR
from .lod import LodPyramid
from .sample_format import WaveformData
from .session import Session, loading_saved_sessions, new_id


# Session and decoder ids become directory and file names, and some arrive
# from clients (export options, measurement settings, imported JSON). Refuse
# anything that could step outside the session directory.
log = logging.getLogger("msa.store")
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _atomic_write(path: Path, write) -> None:
    """Write ``path`` via a temporary file in the same directory and an
    atomic rename, so a crash or a concurrent reader never sees half a file.
    Windows refuses the rename while a reader has the target open (a Live
    window fetch), so retry briefly before giving up."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "wb") as f:
            write(f)
        attempt = 0
        while True:
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                attempt += 1
                if attempt >= 20:
                    raise
                time.sleep(0.01)
    finally:
        if tmp.exists():
            tmp.unlink()


def safe_id(kind: str, value: str) -> str:
    if not isinstance(value, str) or not _SAFE_ID.match(value):
        raise ValueError(f"Invalid {kind} id: {value!r}")
    return value


# How long a Live chunk may stay in memory only (see SessionStore.save_live).
LIVE_PERSIST_S = 1.0


class SessionStore:
    """Owns session metadata persistence and an LRU cache of waveform data."""

    def __init__(self, root: Path = SESSION_DIR, cache_size: int = 4):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._sessions: Dict[str, Session] = {}
        self._wf_cache: "OrderedDict[str, WaveformData]" = OrderedDict()
        self._lod_cache: "OrderedDict[str, LodPyramid]" = OrderedDict()
        self._cache_size = cache_size
        # Live sessions: the newest window, held outside the LRU cache because
        # the file may be up to LIVE_PERSIST_S behind it.
        self._live: Dict[str, WaveformData] = {}
        self._live_dirty: set[str] = set()
        self._live_timer: Optional[threading.Timer] = None
        self._live_error: Optional[Exception] = None
        # Serialises waveform file writes and deletes. Always taken before
        # _lock, never while holding it.
        self._write_lock = threading.RLock()
        self._load_all()

    # ── metadata ─────────────────────────────────────────────────────

    def _dir(self, session_id: str) -> Path:
        return self.root / safe_id("session", session_id)

    def _load_all(self) -> None:
        for d in sorted(self.root.iterdir()) if self.root.exists() else []:
            f = d / "session.json"
            if f.exists():
                try:
                    with loading_saved_sessions():
                        self._sessions[d.name] = Session.model_validate_json(
                            f.read_text(encoding="utf-8"))
                except Exception as exc:  # noqa: BLE001 - keep loading the rest
                    log.warning("Skipping unreadable session %s: %s", d.name, exc)
                    continue

    def list_sessions(self) -> List[Session]:
        with self._lock:
            return sorted(self._sessions.values(),
                          key=lambda s: s.created_at, reverse=True)

    def count(self) -> int:
        """Number of sessions, without building and sorting the list (the
        status endpoint asks on every poll; a store can hold thousands)."""
        with self._lock:
            return len(self._sessions)

    def get(self, session_id: str) -> Optional[Session]:
        with self._lock:
            return self._sessions.get(session_id)

    def save(self, session: Session) -> None:
        with self._lock:
            session.touch()
            self._sessions[session.id] = session
            self._write_session(session)

    def _write_session(self, session: Session) -> None:
        d = self._dir(session.id)
        d.mkdir(parents=True, exist_ok=True)
        text = session.model_dump_json(indent=2).encode("utf-8")
        _atomic_write(d / "session.json", lambda f: f.write(text))

    def delete(self, session_id: str) -> bool:
        with self._write_lock, self._lock:
            if session_id not in self._sessions:
                return False
            del self._sessions[session_id]
            self._live.pop(session_id, None)
            self._live_dirty.discard(session_id)
            self._wf_cache.pop(session_id, None)
            self._lod_cache.pop(session_id, None)
            shutil.rmtree(self._dir(session_id), ignore_errors=True)
            return True

    def duplicate(self, session_id: str) -> Optional[Session]:
        with self._write_lock, self._lock:
            src = self._sessions.get(session_id)
            if src is None:
                return None
            self._persist_live(session_id)     # the copy below reads the file
            copy = src.model_copy(deep=True)
            copy.id = new_id("ses")
            copy.name = f"{src.name} (copy)"
            import time
            copy.created_at = time.time()
            copy.exports = []
            self.save(copy)
            src_npz = self._dir(session_id) / "waveform.npz"
            if src_npz.exists():
                shutil.copy(src_npz, self._dir(copy.id) / "waveform.npz")
            return copy

    # ── waveform data ────────────────────────────────────────────────

    def save_waveform(self, session_id: str, wf: WaveformData) -> None:
        with self._write_lock:
            self._write_waveform(session_id, wf)
            with self._lock:
                if session_id in self._live:
                    self._live[session_id] = wf
                    self._live_dirty.discard(session_id)
                self._cache_put(self._wf_cache, session_id, wf)
                self._lod_cache.pop(session_id, None)

    def save_live(self, session: Session, wf: WaveformData) -> None:
        """Publish the newest window of a running Live capture.

        Readers see it at once; the files follow within LIVE_PERSIST_S, so a
        long window is not rewritten for each of some 20 chunks a second. A
        crash loses at most that much. The capture ends with finish_live().
        A failed background write is raised by the next call.
        """
        with self._lock:
            error, self._live_error = self._live_error, None
            if error is not None:
                raise error
            session.touch()
            self._sessions[session.id] = session
            self._live[session.id] = wf
            self._live_dirty.add(session.id)
            if self._live_timer is None:
                self._live_timer = threading.Timer(LIVE_PERSIST_S,
                                                   self._persist_all_live)
                self._live_timer.daemon = True
                self._live_timer.start()

    def finish_live(self, session_id: str) -> None:
        """Write what save_live() still holds back and end the Live session."""
        with self._write_lock:
            self._persist_live(session_id)
            with self._lock:
                wf = self._live.pop(session_id, None)
                if wf is not None:
                    self._cache_put(self._wf_cache, session_id, wf)

    def flush_live(self) -> None:
        """Write every held-back Live window (the server is stopping)."""
        with self._lock:
            pending = list(self._live_dirty)
        for session_id in pending:
            self._persist_live(session_id)

    def _persist_all_live(self) -> None:
        with self._lock:
            self._live_timer = None
        try:
            self.flush_live()
        except Exception as exc:  # noqa: BLE001 - raised by the next save_live
            log.exception("Saving a Live session failed")
            with self._lock:
                self._live_error = exc

    def _persist_live(self, session_id: str) -> None:
        with self._write_lock:
            with self._lock:
                session = self._sessions.get(session_id)
                if session is None or session_id not in self._live_dirty:
                    return
                self._live_dirty.discard(session_id)
                wf = self._live[session_id]
            try:
                self._write_waveform(session_id, wf)
                with self._lock:
                    self._write_session(session)
            except Exception:
                with self._lock:
                    if session_id in self._live:
                        self._live_dirty.add(session_id)
                raise

    def _write_waveform(self, session_id: str, wf: WaveformData) -> None:
        d = self._dir(session_id)
        d.mkdir(parents=True, exist_ok=True)
        arrays = {"sample_rate": np.array([wf.sample_rate])}
        if wf.digital is not None:
            arrays["digital"] = wf.digital
        for name, arr in wf.analog.items():
            arrays[f"analog__{name}"] = arr
        for name, arr in wf.derived_digital.items():
            arrays[f"derived__{name}"] = arr
        # Uncompressed npz: digital samples are effectively incompressible at
        # live rates, and savez_compressed costs ~150 ms on a 2.5M-sample
        # window. Plain savez writes the same bytes in ~5% of the time.
        _atomic_write(d / "waveform.npz", lambda f: np.savez(f, **arrays))

    def load_waveform(self, session_id: str) -> Optional[WaveformData]:
        wf = self._load_waveform(session_id)
        if wf is not None:
            # From the session, so a changed threshold applies at once.
            with self._lock:
                session = self._sessions.get(session_id)
                if session is not None:
                    wf.thresholds = {c.id: c.threshold for c in session.channels
                                     if c.type == "analog" and c.derive}
        return wf

    def _load_waveform(self, session_id: str) -> Optional[WaveformData]:
        with self._lock:
            if session_id in self._live:
                return self._live[session_id]
            if session_id in self._wf_cache:
                self._wf_cache.move_to_end(session_id)
                return self._wf_cache[session_id]
        f = self._dir(session_id) / "waveform.npz"
        if not f.exists():
            return None
        with np.load(f) as z:
            wf = WaveformData(sample_rate=float(z["sample_rate"][0]))
            if "digital" in z:
                wf.digital = z["digital"]
            for key in z.files:
                if key.startswith("analog__"):
                    wf.analog[key[len("analog__"):]] = z[key]
                elif key.startswith("derived__"):
                    wf.derived_digital[key[len("derived__"):]] = z[key]
        with self._lock:
            self._cache_put(self._wf_cache, session_id, wf)
        return wf

    def get_lod(self, session_id: str) -> Optional[LodPyramid]:
        wf = self.load_waveform(session_id)
        if wf is None:
            return None
        with self._lock:
            cached = self._lod_cache.get(session_id)
            # save_waveform() drops the entry; a Live window moves on instead
            if (cached is not None and cached.origin == wf.origin
                    and cached.num_samples == wf.num_samples):
                self._lod_cache.move_to_end(session_id)
                return cached
        lod = LodPyramid(wf, previous=cached)
        with self._lock:
            # Not if the waveform was replaced while this was being built.
            current = self._live.get(session_id, self._wf_cache.get(session_id))
            if current is wf:
                self._cache_put(self._lod_cache, session_id, lod)
        return lod

    def invalidate_lod(self, session_id: str) -> None:
        with self._lock:
            self._lod_cache.pop(session_id, None)

    def _cache_put(self, cache: OrderedDict, key: str, value) -> None:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > self._cache_size:
            cache.popitem(last=False)

    # ── decoder results (kept out of session.json — can be large) ────

    def save_decoder_events(self, session_id: str, decoder_id: str,
                            events: List[dict]) -> None:
        d = self._dir(session_id) / "decoders"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{safe_id('decoder', decoder_id)}.json").write_text(
            json.dumps(events), encoding="utf-8")

    def load_decoder_events(self, session_id: str, decoder_id: str) -> List[dict]:
        f = (self._dir(session_id) / "decoders"
             / f"{safe_id('decoder', decoder_id)}.json")
        if not f.exists():
            return []
        return json.loads(f.read_text(encoding="utf-8"))

    def delete_decoder_events(self, session_id: str, decoder_id: str) -> None:
        f = (self._dir(session_id) / "decoders"
             / f"{safe_id('decoder', decoder_id)}.json")
        if f.exists():
            f.unlink()

    def export_dir(self, session_id: str) -> Path:
        d = self._dir(session_id) / "exports"
        d.mkdir(parents=True, exist_ok=True)
        return d
