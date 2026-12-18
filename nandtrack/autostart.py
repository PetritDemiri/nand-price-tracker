"""Start with Windows: one value under the per-user Run key.

HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run is what Windows reads at
logon for the signed-in user. It needs no administrator rights and no extra
files, it shows up (and can be switched off) in Task Manager's Startup tab,
and it goes away with the value - nothing is left behind if the app is
deleted. The command launches the app with --minimised, so it opens to the
notification area.

The value holds an absolute path, so it is rewritten on every launch while
the setting is on: a moved or updated .exe keeps starting.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Optional

log = logging.getLogger("nandtrack.autostart")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "NANDTrack"
MINIMISED_FLAG = "--minimised"

try:
    import winreg
except ImportError:                       # not Windows: the setting is hidden
    winreg = None


def supported() -> bool:
    return winreg is not None


def command() -> str:
    """The line Windows runs at logon."""
    if getattr(sys, "frozen", False):                 # the PyInstaller .exe
        return f'"{sys.executable}" {MINIMISED_FLAG}'
    exe = Path(sys.executable)
    windowless = exe.with_name("pythonw.exe")         # no console window at logon
    if windowless.exists():
        exe = windowless
    script = Path(__file__).resolve().parent.parent / "run.py"
    return f'"{exe}" "{script}" {MINIMISED_FLAG}'


def registered(key: str = RUN_KEY) -> Optional[str]:
    """The command stored for this app, or None."""
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            value, _ = winreg.QueryValueEx(k, VALUE)
            return str(value)
    except OSError:
        return None


def enable(key: str = RUN_KEY) -> bool:
    if winreg is None:
        return False
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
            winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, command())
        return True
    except OSError:
        log.exception("could not register NANDTrack to start with Windows")
        return False


def disable(key: str = RUN_KEY) -> bool:
    if winreg is None:
        return False
    if registered(key) is None:
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, VALUE)
        return True
    except OSError:
        log.exception("could not remove NANDTrack from starting with Windows")
        return False


def sync(on: bool, key: str = RUN_KEY) -> bool:
    """Make the Run value match the setting: written (fresh path) when on,
    removed when off."""
    return enable(key) if on else disable(key)
