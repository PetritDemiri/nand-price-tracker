"""Start with Windows: one value under the per-user Run key.

HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run is what Windows reads at
logon for the signed-in user. It needs no administrator rights and no extra
files, it shows up (and can be switched off) in Task Manager's Startup tab,
and it goes away with the value - nothing is left behind if the app is
deleted. The command launches the app with --minimised, so it opens to the
notification area.

The value holds an absolute path, so it is rewritten on every launch while
the setting is on: a moved or updated .exe keeps starting. One found missing
is put back and the log says so - unless Task Manager's Startup tab has
NANDTrack switched off, which is your choice and left alone.

Only the real data folder decides. A copy on another one (NANDTRACK_HOME: a
scratch copy, the tests) leaves Windows start-up alone: its settings say "off"
because it has none, and it would take your autostart away.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Optional

from .paths import is_shut

log = logging.getLogger("nandtrack.autostart")

# The tests point these at keys of their own, for every process they start.
RUN_KEY = os.environ.get("NANDTRACK_RUN_KEY") or r"Software\Microsoft\Windows\CurrentVersion\Run"
# Task Manager's Startup tab: one flag per Run value, kept apart from the value.
APPROVED_KEY = (os.environ.get("NANDTRACK_APPROVED_KEY")
                or r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run")
VALUE = "NANDTrack"
MINIMISED_FLAG = "--minimised"

try:
    import winreg
except ImportError:                       # not Windows: the setting is hidden
    winreg = None


def supported() -> bool:
    return winreg is not None


def scratch_folder() -> bool:
    """Running on a data folder other than the real one."""
    return bool(os.environ.get("NANDTRACK_HOME"))


def applies() -> bool:
    """Whether this copy may change Windows start-up."""
    return supported() and not scratch_folder()


def switched_off_in_task_manager(key: str = None) -> bool:
    """Task Manager's Startup tab has NANDTrack disabled. Its flag's first byte
    is even when enabled (2) and odd when disabled (3)."""
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key or APPROVED_KEY) as k:
            value, _ = winreg.QueryValueEx(k, VALUE)
    except OSError:
        return False                              # never touched there: enabled
    return isinstance(value, bytes) and len(value) > 0 and bool(value[0] & 1)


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


def registered(key: str = None) -> Optional[str]:
    """The command stored for this app, or None."""
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key or RUN_KEY) as k:
            value, _ = winreg.QueryValueEx(k, VALUE)
            return str(value)
    except OSError:
        return None


def enable(key: str = None) -> bool:
    if winreg is None or is_shut():          # shut: all data was deleted, and this with it
        return False
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key or RUN_KEY) as k:
            winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, command())
        return True
    except OSError:
        log.exception("could not register NANDTrack to start with Windows")
        return False


def disable(key: str = None) -> bool:
    if winreg is None:
        return False
    if registered(key) is None:
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key or RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, VALUE)
        return True
    except OSError:
        log.exception("could not remove NANDTrack from starting with Windows")
        return False


def sync(on: bool, key: str = None) -> bool:
    """Make the Run value match the setting: written (fresh path) when on,
    removed when off. For when you change the setting."""
    return enable(key) if on else disable(key)


def at_launch(on: bool, key: str = None, approved: str = None) -> str:
    """Bring the Run value in line with the setting as the app starts, and say
    what was done: 'left alone' (another data folder), 'off', 'kept', 'restored',
    'switched off in Task Manager' (missing, and not put back) or 'failed'."""
    if scratch_folder():
        log.info("running on another data folder (NANDTRACK_HOME): "
                 "Windows start-up is left as it is")
        return "left alone"
    if not on:
        return "off" if disable(key) else "failed"
    if registered(key) is not None:
        return "kept" if enable(key) else "failed"          # refresh the path
    if switched_off_in_task_manager(approved):
        log.info("Start with Windows is on, but Task Manager has NANDTrack switched "
                 "off under Startup, so its entry was not put back")
        return "switched off in Task Manager"
    if not enable(key):
        return "failed"
    log.warning("Start with Windows is on but its entry was missing from the Run "
                "key, so Windows would not have started NANDTrack at sign-in; put back")
    return "restored"
