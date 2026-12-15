"""PyInstaller runtime hook: fall back to the bundled FTDI D2XX DLL.

FTDI's driver installs its own D2XX DLL in System32, matched to the kernel
driver it installs with it, and that copy is used whenever it loads. Only
when it does not is the copy bundled from the build machine (in ``ftdi/``,
off the default DLL search path) offered to the ftd2xx package, through the
FTD2XX_DLL_DIR it reads. The kernel driver itself still has to be on the
machine: Windows Update installs it the first time the MAX1000 is plugged in.
"""
import ctypes
import os
import sys

_bundled = os.path.join(getattr(sys, "_MEIPASS", ""), "ftdi")
if os.path.isdir(_bundled) and not os.environ.get("FTD2XX_DLL_DIR"):
    for _name in ("ftd2xx64.dll", "ftd2xx.dll"):
        try:
            ctypes.WinDLL(_name)
            break
        except OSError:
            pass
    else:
        os.environ["FTD2XX_DLL_DIR"] = _bundled
