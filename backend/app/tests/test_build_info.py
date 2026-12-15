"""Which commit the backend reports, and that sessions record it."""
import json
import subprocess
from types import SimpleNamespace

from app import build_info
from app.build_info import build_id, load_build_info
from app.capture.session import Session, loading_saved_sessions
from app.capture.session_store import SessionStore
from app.exports.json_export import session_from_json, session_to_json

HASH = "50ea400175dcd674d8aebf4573b9bf19392dde68"


def test_a_bundle_reports_the_commit_it_was_built_from(tmp_path):
    (tmp_path / "build_info.json").write_text(json.dumps(
        {"commit": HASH, "dirty": True, "built_at": "2026-12-15T15:00:00+00:00"}))
    info = load_build_info(tmp_path)
    assert info == {"commit": HASH, "dirty": True,
                    "built_at": "2026-12-15T15:00:00+00:00", "source": "bundle"}
    assert build_id(info) == HASH + "-dirty"


def test_a_checkout_asks_git(tmp_path, monkeypatch):
    calls = []

    def run(args, **kwargs):
        calls.append(args[3:])
        out = {"rev-parse": HASH + "\n", "status": ""}[args[3]]
        return SimpleNamespace(returncode=0, stdout=out)

    monkeypatch.setattr(build_info.subprocess, "run", run)
    info = load_build_info(tmp_path)
    assert info == {"commit": HASH, "dirty": False, "built_at": "", "source": "git"}
    assert build_id(info) == HASH
    # Untracked files do not make a build dirty.
    assert ["status", "--porcelain", "--untracked-files=no"] in calls


def test_uncommitted_tracked_changes_mark_a_checkout_dirty(tmp_path, monkeypatch):
    monkeypatch.setattr(build_info.subprocess, "run", lambda args, **kw: SimpleNamespace(
        returncode=0, stdout={"rev-parse": HASH, "status": " M app/main.py\n"}[args[3]]))
    assert load_build_info(tmp_path)["dirty"] is True


def test_an_unknown_build_reports_no_commit(tmp_path, monkeypatch):
    # Not a git checkout, git missing, or git timing out: no commit.
    for run in (lambda *a, **kw: SimpleNamespace(returncode=128, stdout=""),
                lambda *a, **kw: SimpleNamespace(returncode=0, stdout="  \n"),
                lambda *a, **kw: (_ for _ in ()).throw(FileNotFoundError("git")),
                lambda *a, **kw: (_ for _ in ()).throw(
                    subprocess.TimeoutExpired("git", 10))):
        monkeypatch.setattr(build_info.subprocess, "run", run)
        info = load_build_info(tmp_path)
        assert info == {"commit": "", "dirty": False, "built_at": "",
                        "source": "unknown"}
        assert build_id(info) == ""


def test_a_damaged_build_record_falls_back_to_git(tmp_path, monkeypatch):
    monkeypatch.setattr(build_info.subprocess, "run", lambda args, **kw: SimpleNamespace(
        returncode=0, stdout={"rev-parse": HASH, "status": ""}[args[3]]))
    for text in ("not json", "[1, 2]"):
        (tmp_path / "build_info.json").write_text(text)
        assert load_build_info(tmp_path)["source"] == "git"
    (tmp_path / "build_info.json").write_text("{}")
    assert load_build_info(tmp_path) == {"commit": "", "dirty": False,
                                         "built_at": "", "source": "bundle"}


def test_a_new_session_records_the_app_that_made_it(monkeypatch):
    monkeypatch.setattr("app.capture.session.APP_COMMIT", HASH)
    monkeypatch.setattr("app.capture.session.APP_VERSION", "3.0.0")
    made = Session(name="new")
    assert (made.app_version, made.app_commit) == ("3.0.0", HASH)
    # What a caller passes wins.
    assert Session(app_version="2.9", app_commit="abc").app_commit == "abc"
    # A copy keeps the original's.
    assert made.model_copy().app_commit == HASH


def test_a_saved_session_keeps_what_it_was_saved_with(tmp_path, monkeypatch):
    monkeypatch.setattr("app.capture.session.APP_COMMIT", HASH)
    old = Session(name="old", app_version="3.0.0", app_commit="").model_dump()
    old.pop("app_commit")              # saved before the field existed
    session_dir = tmp_path / old["id"]
    session_dir.mkdir()
    (session_dir / "session.json").write_text(json.dumps(old))
    loaded = SessionStore(tmp_path).get(old["id"])
    assert loaded.app_commit == ""
    with loading_saved_sessions():
        assert Session.model_validate(old).app_commit == ""
    # Loading ends: new sessions are stamped again.
    assert Session().app_commit == HASH


def test_a_json_export_round_trip_keeps_the_recording_build(monkeypatch):
    monkeypatch.setattr("app.capture.session.APP_COMMIT", "f00d" * 10)
    original = Session(name="exported")
    monkeypatch.setattr("app.capture.session.APP_COMMIT", HASH)
    imported, _, _ = session_from_json(session_to_json(original, None))
    assert imported.app_commit == "f00d" * 10


def test_status_reports_the_build(tmp_path):
    from app.capture.capture_manager import CaptureManager
    status = CaptureManager(SessionStore(tmp_path)).status()
    assert status["app_commit"] == build_info.APP_COMMIT
    assert status["app_build"] == build_info.BUILD
