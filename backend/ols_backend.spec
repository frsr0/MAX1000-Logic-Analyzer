"""PyInstaller spec for the backend bundled into the Windows desktop app."""
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path
import json
import os
import struct
import subprocess
import sys

from PyInstaller.utils.hooks import collect_submodules


ROOT = Path(SPECPATH).resolve().parent
BACKEND = ROOT / "backend"
HOST = ROOT / "host"
FRONTEND_DIST = ROOT / "frontend" / "dist"

# collect_submodules runs in an isolated interpreter, so make the source
# packages visible there as well as in Analysis.pathex below. host/ has its
# own `app` package (the desktop GUI tools), so backend/ must come first or
# "app" below collects the host's modules instead of the backend's.
sys.path.insert(0, str(HOST))
sys.path.insert(0, str(BACKEND))


def _not_a_test(name):
    """Leave test packages and modules out of the bundle (and pytest with them)."""
    leaf = name.rsplit(".", 1)[-1]
    return leaf not in ("tests", "conftest") and not leaf.startswith("test_")


hiddenimports = []
for package in ("app", "driver", "uvicorn"):
    try:
        hiddenimports.extend(collect_submodules(package, filter=_not_a_test))
    except (ImportError, ModuleNotFoundError):
        pass

# ftd2xx is optional for mock mode. Include it when the build environment has
# it installed so the same executable can use real hardware after the FTDI
# D2XX driver is installed on Windows.
if find_spec("ftd2xx"):
    hiddenimports.extend(["ftd2xx", "ftd2xx._ftd2xx"])


def _is_x64_dll(path):
    """True for a 64-bit (x86-64) PE file, the only kind this backend loads."""
    with open(path, "rb") as f:
        head = f.read(4096)
    if head[:2] != b"MZ" or len(head) < 0x40:
        return False
    pe = struct.unpack_from("<I", head, 0x3C)[0]
    return (head[pe:pe + 4] == b"PE\0\0"
            and struct.unpack_from("<H", head, pe + 4)[0] == 0x8664)


def _ftdi_dll():
    """The FTDI D2XX DLL to bundle as a fallback, or None.

    desktop/build-windows.ps1 passes the one it checked is signed by FTDI in
    OLS_FTD2XX_DLL; a direct PyInstaller run looks in System32 instead.
    """
    chosen = os.environ.get("OLS_FTD2XX_DLL")
    if chosen is not None:
        candidates = [Path(chosen)] if chosen else []
    else:
        system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        candidates = [system32 / "ftd2xx64.dll", system32 / "ftd2xx.dll"]
    for path in candidates:
        if path.is_file() and _is_x64_dll(path):
            return path
    return None


# Bundled in ftdi/, off the DLL search path: pyi_rth_ftd2xx.py uses it only
# when the machine has no FTDI copy of its own.
binaries = []
FTDI_DLL = _ftdi_dll() if find_spec("ftd2xx") else None
if FTDI_DLL:
    binaries.append((str(FTDI_DLL), "ftdi"))
    print(f"Bundling the FTDI D2XX DLL from {FTDI_DLL}")
else:
    print("No FTDI D2XX DLL bundled: the app will need FTDI's driver installed")

def _host_data():
    """host/ as data files (the backend loads it at run time), without its
    tests or bytecode caches."""
    files = []
    for path in sorted(HOST.rglob("*")):
        rel = path.relative_to(HOST)
        if not path.is_file():
            continue
        if any(part in ("tests", "__pycache__", ".pytest_cache")
               for part in rel.parts[:-1]):
            continue
        if path.suffix == ".py" and not _not_a_test(path.stem):
            continue
        files.append((str(path), str(Path("host") / rel.parent)))
    return files


def _build_info():
    """build_info.json for app/build_info.py: the commit this bundle is built
    from, whether tracked files had uncommitted changes, and when."""
    def git(*args):
        try:
            done = subprocess.run(["git", "-C", str(ROOT), *args],
                                  capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    commit = git("rev-parse", "HEAD") or ""
    changes = git("status", "--porcelain", "--untracked-files=no")
    info = {"commit": commit, "dirty": bool(changes),
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if not commit:
        print("WARNING: git could not name the commit: the app will report it as unknown")
    else:
        print(f"Building from commit {commit}{' with uncommitted changes' if changes else ''}")
    path = Path(workpath) / "build_info.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(info, indent=2), encoding="utf-8")
    return str(path)


datas = _host_data()
datas.append((_build_info(), "."))
if FRONTEND_DIST.exists():
    datas.append((str(FRONTEND_DIST), "frontend/dist"))
if (ROOT / "data" / "mil").exists():
    datas.append((str(ROOT / "data" / "mil"), "data/mil"))

a = Analysis(
    [str(BACKEND / "run.py")],
    pathex=[str(BACKEND), str(ROOT), str(HOST)],
    binaries=binaries,
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(BACKEND / "pyi_rth_ftd2xx.py")] if FTDI_DLL else [],
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ols-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
)
