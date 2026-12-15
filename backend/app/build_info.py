"""Which commit of this repository the running backend was built from.

A desktop build carries ``build_info.json``, written by
``backend/ols_backend.spec`` when PyInstaller bundles the backend. A backend
run from a checkout asks git instead, once, at import. Either way the result
is ``BUILD``: the full commit (empty when unknown), whether tracked files had
uncommitted changes, when the bundle was built (empty from a checkout), and
where the answer came from.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from .config import REPO_ROOT

BUILD_INFO_FILE = "build_info.json"


def _from_bundle(root: Path) -> Optional[Dict[str, Any]]:
    path = root / BUILD_INFO_FILE
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    return {"commit": str(doc.get("commit") or ""),
            "dirty": bool(doc.get("dirty")),
            "built_at": str(doc.get("built_at") or ""),
            "source": "bundle"}


def _git(root: Path, *args: str) -> Optional[str]:
    try:
        done = subprocess.run(["git", "-C", str(root), *args],
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _from_git(root: Path) -> Optional[Dict[str, Any]]:
    commit = _git(root, "rev-parse", "HEAD")
    if not commit or not commit.strip():
        return None
    # Untracked files (screenshots, scratch output) do not change the code.
    changes = _git(root, "status", "--porcelain", "--untracked-files=no")
    return {"commit": commit.strip(), "dirty": bool(changes and changes.strip()),
            "built_at": "", "source": "git"}


def load_build_info(root: Path = REPO_ROOT) -> Dict[str, Any]:
    """The build record for an application rooted at *root*."""
    return (_from_bundle(root) or _from_git(root)
            or {"commit": "", "dirty": False, "built_at": "", "source": "unknown"})


def build_id(info: Dict[str, Any]) -> str:
    """The full commit, with ``-dirty`` when it had uncommitted changes."""
    if not info.get("commit"):
        return ""
    return info["commit"] + ("-dirty" if info.get("dirty") else "")


BUILD = load_build_info()
APP_COMMIT = build_id(BUILD)
