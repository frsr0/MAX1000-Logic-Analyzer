# Windows desktop package

The desktop package is a portable Windows `.exe` around the existing React
frontend and FastAPI backend. Opening the executable starts the backend on a
loopback-only port, waits for `/api/status`, opens the frontend in an Electron
window on the backend's pairing link (it reads the access token the backend
keeps in its data directory, or `MSA_TOKEN`), and stops the backend when the
window closes.

## Build

Build from the repository root on Windows PowerShell:

```powershell
.\desktop\build-windows.ps1
```

The script checks everything the build needs first, and installs what is
missing or too old:

- Python 3.10+ (winget `Python.Python.3.12`, for this user, added to PATH)
- Node.js 22.22.2+, 24.15+ or 26+ (winget `OpenJS.NodeJS.LTS`)
- the Python packages in `desktop/requirements-build.txt` (pip; nothing is
  reinstalled when they are already there)
- the frontend and desktop npm packages (`npm ci`, as before)
- the FTDI D2XX DLL to bundle (see Hardware note). This one it cannot install:
  without it the build stops and says how to get it, or pass `-SkipFtdiDll`.

The bundle records the commit it was built from (Git is checked for and
installed too): the app's status bar shows it as `v3.0.0 · <commit>`,
`-dirty` when tracked files had uncommitted changes, and every session it
records carries it as `app_commit` (see
[the session model](../docs/wiki/backend/session-model.md#which-build-made-a-session)).
A folder that is not a git checkout builds with the commit unknown.

`-NoInstall` checks only and reports what is missing. If a fresh install is
not yet the `python` or `node` on PATH, the script says so; open a new
terminal and run it again.

The default output is a single portable executable under `desktop/dist/`.
For an installer instead:

```powershell
.\desktop\build-windows.ps1 -Installer
```

`-SkipFrontend`, `-SkipBackend`, and `-SkipDesktopInstall` are
available for incremental builds after the relevant artifact already exists.

PyInstaller prints a few warnings that are expected and need no action (checked
2026-12-15 with PyInstaller 6.22 on Python 3.11; the bundle served the API and
MCP and found the board):

- `Library ftd2xx64.dll required via ctypes not found`: `ftd2xx` asks for
  `ftd2xx64.dll` first, which FTDI's current driver does not install; it then
  loads `ftd2xx.dll`, the one bundled (see Hardware note).
- `Ignoring /usr/local/lib/libftd2xx.dylib ...` and the `CoreFoundation` /
  `IOKit` lines: macOS-only code paths in `ftd2xx` and `pyserial`.
- `Hidden import "tzdata" not found!`: PyInstaller's `zoneinfo` hook asks for
  it on Windows; the app uses no named time zones.
- `Hidden import "importlib_resources.trees" not found!` (on a machine that
  has the `importlib_resources` backport installed): the hook targets an old
  backport version; on Python 3.10+ its users take `importlib.resources` from
  the standard library.
- `Skipping unreadable session ...`: the spec imports the backend to collect
  its modules, which reads the build machine's `data/sessions`; one damaged
  session there is skipped, and none are bundled.

## MCP

The app serves MCP at `http://127.0.0.1:8765/mcp/` (set `OLS_PORT` to use
another port). Every request needs `Authorization: Bearer <token>`; the token
is in the app's data folder at
`%APPDATA%\ols-logic-analyzer-desktop\data\access_token`. To register it with
Claude Code from PowerShell, reading the token without printing it:

```powershell
claude mcp add --transport http ols-analyzer http://127.0.0.1:8765/mcp/ --header "Authorization: Bearer $(Get-Content $env:APPDATA\ols-logic-analyzer-desktop\data\access_token)"
```

`show_app_page(page, app=None)` brings a page into view in the open app window;
`page="mil"` with `app` set to `accelerometer`, `mcp4725`, `gp8600`, `max6675`,
`rs485`, `i2c`, `spi` or `emulator` opens that app of the Hardware lab. Without `app` the Hardware lab
opens as the user left it.

Everything the app can do is reachable over MCP. The common jobs have their own
tools; `app_api` lists every other operation with its parameters, and
`app_request` calls one, under the same control lock as the window. What
exists only in the window (view settings, the live view, any button or field)
is listed by `app_ui` and operated by `app_ui_act`. Live
WebSocket streams are not requests and are not available, and the pairing link
(`/api/qr`, `/connect`) is deliberately withheld.

If port 8765 is busy the app falls back to a random free port (and logs a
warning), in which case the fixed URL will not work until 8765 is freed.

## Hardware note

The packaged app includes the Python FTDI wrapper (`ftd2xx`) and a copy of
FTDI's D2XX DLL, taken from the build machine's System32 once the script has
checked it is an FTDI file with a valid signature (FTDI's, or Microsoft's on
the WHQL driver Windows Update installs). FTDI's driver licence allows it to be
distributed with products that use FTDI chips, as the MAX1000 does.

At run time the machine's own DLL is used when it has one, since it matches
the FTDI kernel driver installed with it; the bundled copy (in `ftdi/`) is the
fallback (`backend/pyi_rth_ftd2xx.py`). The DLL alone cannot reach the board:
the FTDI kernel driver must also be installed. Windows Update installs it the
first time the MAX1000 is plugged in, or get it from
https://ftdichip.com/drivers/d2xx-drivers/. Mock mode works without hardware
and is useful for checking the package on a clean machine.

Session data is stored in the normal per-user Electron data directory, not
inside the read-only packaged executable.

## Validation

The packaged app uses the same production frontend and backend covered by the
repository gates (backend, host and frontend unit tests at 100% coverage; the
main README quotes the current counts). On 2026-12-01 a portable build was
smoke-checked on Windows: the bundled backend started with MCP enabled,
served the frontend, required the token, ran captures on the mock device and
a real MAX1000, and stopped when the app closed. Each new build still needs
that launch check, because source coverage does not prove a generated
installer or local FTDI driver installation.
