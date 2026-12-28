"""One throwaway data directory for the whole test run, and registry keys of
its own for Windows start-up.

Set before any nandtrack module reads them, and inherited by every copy of the
app a test starts: always a fresh folder - never a NANDTRACK_HOME you might
have pointed at real data - and never your Run key or Task Manager's flags.

The folder goes at exit. A database a test left open (a set-up that failed
after opening it never reaches tearDown) is closed first: Windows won't delete
an open file, and the folder used to stay. A run that was killed can't clean
up, so each run also removes this suite's own folders over a day old.

And whatever goes wrong with all that, guard.py ends the run before anything in
your real data folder or registry is changed.
"""

import atexit
import gc
import os
import re
import shutil
import sqlite3
import tempfile
import time

from . import guard

guard.arm()                                          # before anything else is done

# Qt's offscreen platform finds no fonts by itself and measures text more than
# twice too wide; with Windows' own, widths are what they are on screen.
_FONTS = os.path.join(os.environ.get("SystemRoot", ""), "Fonts")
if os.path.isdir(_FONTS):
    os.environ.setdefault("QT_QPA_FONTDIR", _FONTS)

# And its screen is 800x800, on which no window opens at its own size. screen.json is a
# usual one without its taskbar. A relative path, as Qt stops at the colon in C:.
try:
    _SCREEN = os.path.relpath(os.path.join(os.path.dirname(__file__), "screen.json"))
except ValueError:                                   # started from another drive
    _SCREEN = ""
if os.environ.get("QT_QPA_PLATFORM", "offscreen") == "offscreen":     # build-windows.yml sets it
    os.environ["QT_QPA_PLATFORM"] = "offscreen" + (_SCREEN and f":configfile={_SCREEN}")

KOSOVO = "XK"                  # the country the made-up shops are in, unless a test says

PREFIX = "nandtrack-test-"
# Exactly what tempfile.mkdtemp(prefix=PREFIX) makes: the prefix, then 8 of its
# characters. %TEMP% is shared with every other program.
_OUR_FOLDER = re.compile(re.escape(PREFIX) + r"[a-z0-9_]{8}")
STALE_AFTER = 24 * 3600


_is_junction = getattr(os.path, "isjunction", lambda path: False)   # Python 3.12+


def sweep_stale_homes(base: str, now: float = None, stale_after: float = STALE_AFTER) -> list:
    """Remove folders this suite made in `base` and left behind, once nothing in
    them has changed for over a day: a run in progress writes all the time.
    Only names that match exactly; never a link or junction. Returns them."""
    now = time.time() if now is None else now
    gone = []
    for entry in os.scandir(base):
        if not _OUR_FOLDER.fullmatch(entry.name) or entry.is_symlink() \
                or not entry.is_dir(follow_symlinks=False) or _is_junction(entry.path):
            continue
        try:
            newest = entry.stat(follow_symlinks=False).st_mtime
            for top, dirs, files in os.walk(entry.path, followlinks=False):
                for name in dirs + files:
                    newest = max(newest, os.stat(os.path.join(top, name), follow_symlinks=False).st_mtime)
        except OSError:
            continue                                  # changing under us: in use
        if now - newest > stale_after:
            shutil.rmtree(entry.path, ignore_errors=True)
            gone.append(entry.name)
    return gone


def close_open_databases() -> int:
    """Close every SQLite connection still open in this process."""
    closed = 0
    for thing in gc.get_objects():
        if isinstance(thing, sqlite3.Connection):
            try:
                thing.close()
                closed += 1
            except Exception:                         # another thread's: it goes with it
                pass
    return closed


def remove_home() -> None:
    close_open_databases()
    shutil.rmtree(HOME, ignore_errors=True)


sweep_stale_homes(tempfile.gettempdir())
HOME = tempfile.mkdtemp(prefix=PREFIX)
os.environ["NANDTRACK_HOME"] = HOME
atexit.register(remove_home)

# One key per run, so two runs at once don't meet.
PARENT = r"Software\NANDTrack-tests"
REGISTRY = PARENT + rf"\run-{os.getpid()}"
RUN_KEY = os.environ["NANDTRACK_RUN_KEY"] = REGISTRY + r"\Run"
APPROVED_KEY = os.environ["NANDTRACK_APPROVED_KEY"] = REGISTRY + r"\StartupApproved"


# The tripwire: nothing runs unless Windows start-up resolves to this run's keys.
# A test may write there, so a wrong key would be your own. Checked by the module
# itself, here, before any test is loaded and before anything is set to be
# removed at exit.
from nandtrack import autostart as _autostart  # noqa: E402  (after the keys are set)

_OURS = "Software\\NANDTrack-tests\\run-"
for _name, _key, _expected in (("RUN_KEY", _autostart.RUN_KEY, RUN_KEY),
                               ("APPROVED_KEY", _autostart.APPROVED_KEY, APPROVED_KEY)):
    if _key != _expected or not _key.startswith(_OURS):
        raise RuntimeError(f"autostart.{_name} is {_key!r}, not this test run's own key "
                           f"under HKCU\\{_OURS}...: no test may run, or it could change "
                           "your real Windows start-up")


from nandtrack import paths as _paths  # noqa: E402

if os.path.realpath(_paths.data_dir()) != os.path.realpath(HOME) or guard.is_real(HOME):
    raise RuntimeError(f"the data folder is {_paths.data_dir()}, not this test run's own: "
                       "no test may run, or it could change your real data")


def remove_test_keys() -> None:
    """This run's keys under HKCU\\Software\\NANDTrack-tests, and that key once
    no other run is using it. Nothing outside it, whatever the names above say."""
    try:
        import winreg
    except ImportError:
        return
    for key in (RUN_KEY, APPROVED_KEY, REGISTRY, PARENT):
        if not (key.startswith(_OURS) or key == "Software\\NANDTrack-tests"):
            continue
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except OSError:
            pass                                      # never made, or not empty


atexit.register(remove_test_keys)
