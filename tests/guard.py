"""Stops a test run before it can touch your own data or your own registry.

Python tells an audit hook of every file it is about to delete, rename or write,
every database it is about to open and every registry key it is about to change,
whichever module asks and however it got the path. This one looks where each goes.
If that is your real NANDTrack folder, or any registry key but a test run's own,
the process ends there and then, with nothing done: an error would not do, as the
code being tested may catch it, and Qt carries on after one.

A program that a test starts has no hook of its own, so it may only be started
with a NANDTRACK_HOME and registry keys that are not yours.

It imports nothing of the app or the tests, so a script can use it too:
    sys.path.insert(0, "tests"); import guard; guard.arm()
"""

from __future__ import annotations

import atexit
import os
import sys
import threading
import traceback
from urllib.parse import unquote

EXIT_CODE = 97
TEST_KEYS = "software\\nandtrack-tests"
_HKCU = 0x80000001
_WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_KEY_WRITES = 0x0002 | 0x0004 | 0x10000000 | 0x40000000 | 0x000D0000   # set, create, all, delete
# What each event says goes away or is written: the places of the paths in its arguments.
_PATHS = {"os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.rename": (0, 1),
          "os.link": (0, 1), "os.symlink": (0, 1), "os.truncate": (0,), "os.chmod": (0,),
          "os.utime": (0,), "shutil.rmtree": (0,), "shutil.move": (0, 1)}
_TAKES_ALL_INSIDE = ("os.rmdir", "os.rename", "shutil.rmtree", "shutil.move")

_real: set = set()             # folders no test may touch
_armed = False
_here = threading.local()      # looking a path up raises events of its own


def real_folders() -> set:
    """Your data folder: as Windows gives it, whatever the environment says, and as
    the environment does."""
    found = set()
    if sys.platform == "win32":
        import ctypes
        text = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x1A, None, 0, text) == 0:
            found.add(os.path.join(text.value, "NANDTrack"))
        if os.environ.get("APPDATA"):
            found.add(os.path.join(os.environ["APPDATA"], "NANDTrack"))
    else:
        home = os.path.expanduser("~")
        found |= {os.path.join(home, "Library", "Application Support", "NANDTrack"),
                  os.path.join(os.environ.get("XDG_DATA_HOME")
                               or os.path.join(home, ".local", "share"), "nandtrack")}
    return found


def _plain(path) -> str:
    """A path as it really is: absolute, through every link, in one spelling."""
    text = os.fsdecode(path)
    text = os.path.realpath(text)
    for prefix, instead in (("\\\\?\\UNC\\", "\\\\"), ("\\\\?\\", "")):
        if text.startswith(prefix):
            text = instead + text[len(prefix):]
    return os.path.normcase(text).rstrip("\\/")


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + os.sep)


def is_real(path, all_inside: bool = False) -> bool:
    """Whether this is your data folder or in it (or holds it, if all in it would go)."""
    if isinstance(path, int):                          # a file already open
        return False
    try:
        # Both as written and through links: removing a link is not removing its target.
        given = {_plain(path), os.path.normcase(os.path.abspath(os.fsdecode(path)))}
    except (TypeError, ValueError, OSError):
        return False
    return any(_inside(p, real) or (all_inside and _inside(real, p))
               for p in given for real in _real)


def _database(name) -> str:
    text = os.fsdecode(name)
    if text.startswith("file:"):
        text = unquote(text[5:].split("?")[0])
        text = text[2:] if text.startswith("///") else text
        text = text.lstrip("/") if text[2:3] == ":" or text[1:2] == ":" else text
    return text


def _key_refused(key, sub_key) -> bool:
    """Anything but this suite's own keys, named in full from HKEY_CURRENT_USER."""
    name = str(sub_key or "").lower().strip("\\")
    ours = name == TEST_KEYS or name.startswith(TEST_KEYS + "\\")
    return not (int(key) & 0xFFFFFFFF == _HKCU and ours)


def _why(event: str, args: tuple) -> str:
    """What is wrong with it, or ''."""
    if event in _PATHS:
        for i in _PATHS[event]:
            if i < len(args) and is_real(args[i], event in _TAKES_ALL_INSIDE):
                return f"{event} on {args[i]}"
    elif event == "open":
        path, mode, flags = (tuple(args) + (None, None, None))[:3]
        writes = (isinstance(mode, str) and any(c in mode for c in "wax+")) \
            or (isinstance(flags, int) and flags & _WRITES)
        if path is not None and writes and is_real(path):
            return f"writing {path}"
    elif event == "sqlite3.connect":
        if args and str(args[0]) != ":memory:" and is_real(_database(args[0])):
            return f"opening the database {args[0]}"
    elif event == "winreg.OpenKey":
        if len(args) > 2 and int(args[2] or 0) & _KEY_WRITES and _key_refused(args[0], args[1]):
            return f"opening the registry key {args[1]} to change it"
    elif event in ("winreg.CreateKey", "winreg.DeleteKey"):
        if _key_refused(args[0], args[1] if len(args) > 1 else ""):
            return f"{event} on {args[1] if len(args) > 1 else args[0]}"
    elif event == "subprocess.Popen":
        env = args[3] if len(args) > 3 and args[3] is not None else os.environ
        home = env.get("NANDTRACK_HOME")
        if not home or is_real(home):
            return f"starting a program with NANDTRACK_HOME={home!r}: {args[1]}"
        for name in ("NANDTRACK_RUN_KEY", "NANDTRACK_APPROVED_KEY"):
            if not str(env.get(name) or "").lower().startswith(TEST_KEYS + "\\"):
                return f"starting a program with {name}={env.get(name)!r}: {args[1]}"
    return ""


_WATCHED = {*_PATHS, "open", "sqlite3.connect", "winreg.OpenKey", "winreg.CreateKey",
            "winreg.DeleteKey", "subprocess.Popen"}


def _hook(event: str, args: tuple) -> None:
    if event not in _WATCHED or getattr(_here, "busy", False):
        return
    _here.busy = True
    try:
        why = _why(event, args)
        if why:
            _stop(why)
    finally:
        _here.busy = False


def _stop(why: str) -> None:
    print(f"\nTHE TEST RUN WAS STOPPED: {why}\nThat is your real NANDTrack data, or a registry "
          "key that is not the tests' own. Nothing was done to it.\n", file=sys.stderr)
    traceback.print_stack()
    sys.stderr.flush()
    _here.busy = False                      # what follows is watched too
    try:
        atexit._run_exitfuncs()             # this run's own folder and keys still go
    except BaseException:                   # noqa: BLE001
        pass
    os._exit(EXIT_CODE)


def arm(also=()) -> None:
    """From here on. `also`: more folders to treat as real, which is how the guard
    itself is tested. There is no way to take it off again."""
    global _armed
    _here.busy = True
    try:
        for folder in (*real_folders(), *also):
            _real.update({_plain(folder), os.path.normcase(os.path.abspath(folder))})
    finally:
        _here.busy = False
    if not _armed:
        _armed = True
        sys.addaudithook(_hook)
