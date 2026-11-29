"""Backend robustness: atomic session files, slow WebSocket clients."""
import asyncio
import logging

import numpy as np
import pytest

from app.capture import session_store as store_mod
from app.capture.sample_format import WaveformData
from app.capture.session import Session
from app.capture.session_store import SessionStore


# -- atomic session files ---------------------------------------------------

def test_session_files_are_replaced_atomically(tmp_path):
    store = SessionStore(tmp_path)
    s = Session(id="ses_a", name="a")
    store.save(s)
    store.save_waveform("ses_a", WaveformData(
        sample_rate=1.0, digital=np.arange(4, dtype=np.uint16)))
    files = sorted(p.name for p in (tmp_path / "ses_a").iterdir())
    assert files == ["session.json", "waveform.npz"]      # no temp leftovers
    fresh = SessionStore(tmp_path)
    assert fresh.get("ses_a").name == "a"
    assert fresh.load_waveform("ses_a").digital.tolist() == [0, 1, 2, 3]


def test_atomic_write_retries_a_rename_a_reader_blocks(tmp_path, monkeypatch):
    real = store_mod.os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("in use")      # Windows: reader has it open
        real(src, dst)

    monkeypatch.setattr(store_mod.os, "replace", flaky)
    monkeypatch.setattr(store_mod.time, "sleep", lambda _s: None)
    target = tmp_path / "f.bin"
    store_mod._atomic_write(target, lambda f: f.write(b"ok"))
    assert target.read_bytes() == b"ok" and calls["n"] == 3
    assert [p.name for p in tmp_path.iterdir()] == ["f.bin"]


def test_atomic_write_gives_up_and_cleans_up(tmp_path, monkeypatch):
    monkeypatch.setattr(store_mod.os, "replace",
                        lambda *_a: (_ for _ in ()).throw(PermissionError("busy")))
    monkeypatch.setattr(store_mod.time, "sleep", lambda _s: None)
    with pytest.raises(PermissionError):
        store_mod._atomic_write(tmp_path / "f.bin", lambda f: f.write(b"x"))
    assert list(tmp_path.iterdir()) == []

    def broken(_f):
        raise ValueError("writer failed")
    monkeypatch.undo()
    with pytest.raises(ValueError):
        store_mod._atomic_write(tmp_path / "g.bin", broken)
    assert list(tmp_path.iterdir()) == []      # temp file removed, no target


def test_unreadable_sessions_are_logged_not_silently_dropped(tmp_path, caplog):
    bad = tmp_path / "ses_bad"
    bad.mkdir()
    (bad / "session.json").write_text("{not json", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="msa.store"):
        store = SessionStore(tmp_path)
    assert store.get("ses_bad") is None
    assert "Skipping unreadable session ses_bad" in caplog.text


# -- WebSocket broadcast ----------------------------------------------------

def test_broadcast_evicts_a_stalled_client_and_serves_the_rest(monkeypatch):
    from app.websocket import manager as ws_mod

    class Fast:
        def __init__(self):
            self.got = []

        async def send_text(self, msg):
            self.got.append(msg)

    class Stalled:
        closed = False

        async def send_text(self, msg):
            await asyncio.sleep(10)        # TCP window full: never completes

        async def close(self, code=1000, reason=""):
            Stalled.closed = True

    monkeypatch.setattr(ws_mod, "BROADCAST_SEND_TIMEOUT_S", 0.02)

    async def run():
        m = ws_mod.ConnectionManager()
        m.set_loop(asyncio.get_running_loop())
        stalled, fast = Stalled(), Fast()
        m._topics["status"] = {stalled, fast}
        await m.broadcast("status", "status", {"x": 1})
        await asyncio.sleep(0.05)          # let the scheduled close run
        return m, stalled, fast

    m, stalled, fast = asyncio.run(run())
    assert len(fast.got) == 1
    assert stalled not in m._topics["status"] and fast in m._topics["status"]
    assert Stalled.closed


def test_finished_capture_jobs_are_capped(tmp_path, monkeypatch):
    from app.capture import capture_manager as cm_mod
    from app.capture.capture_manager import CaptureManager
    from app.capture.session import CaptureSettings
    mgr = CaptureManager(SessionStore(tmp_path))
    monkeypatch.setattr(cm_mod, "MAX_FINISHED_JOBS", 3)
    monkeypatch.setattr(mgr, "_run_job_queue", lambda: None)   # do not run them
    for i in range(5):
        mgr._jobs[f"job_old{i}"] = {"id": f"job_old{i}", "state": "done"}
    mgr._jobs["job_running"] = {"id": "job_running", "state": "running"}
    new = mgr.submit_capture_job(CaptureSettings(), "n")
    finished = [j for j in mgr._jobs.values() if j["state"] == "done"]
    assert len(finished) == 3                       # oldest two evicted
    assert "job_old0" not in mgr._jobs and "job_old4" in mgr._jobs
    assert "job_running" in mgr._jobs and new["id"] in mgr._jobs


def test_channel_patch_is_validated_before_anything_changes(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from app.api import sessions as sessions_api
    from app.capture.session import default_digital_channels
    store = SessionStore(tmp_path)
    from app.api import deps
    monkeypatch.setattr(sessions_api, "store", store)
    monkeypatch.setattr(deps, "store", store)
    s = Session(id="ses_p", name="p")
    s.channels = default_digital_channels(2)
    store.save(s)
    ok = sessions_api.patch_session("ses_p", sessions_api.SessionPatch(
        channels=[{"id": s.channels[0].id, "name": "clk", "volts_per_div": 0.5}]))
    assert ok["channels"][0]["name"] == "clk"
    with pytest.raises(HTTPException) as err:
        sessions_api.patch_session("ses_p", sessions_api.SessionPatch(channels=[
            {"id": s.channels[1].id, "name": "data"},
            {"id": s.channels[0].id, "volts_per_div": "lots"}]))
    assert err.value.status_code == 422
    # nothing applied, and the stored session still loads
    reloaded = SessionStore(tmp_path).get("ses_p")
    assert [c.name for c in reloaded.channels][:2] == ["clk", s.channels[1].name]
