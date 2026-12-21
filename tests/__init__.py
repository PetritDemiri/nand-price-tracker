"""One throwaway data directory for the whole test run, and registry keys of
its own for Windows start-up.

Set before any nandtrack module reads them, and inherited by every copy of the
app a test starts: always a fresh folder - never a NANDTRACK_HOME you might
have pointed at real data - and never your Run key or Task Manager's flags.
"""

import atexit
import os
import shutil
import tempfile

# Qt's offscreen platform finds no fonts by itself and measures text more than
# twice too wide; with Windows' own, widths are what they are on screen.
_FONTS = os.path.join(os.environ.get("SystemRoot", ""), "Fonts")
if os.path.isdir(_FONTS):
    os.environ.setdefault("QT_QPA_FONTDIR", _FONTS)

HOME = tempfile.mkdtemp(prefix="nandtrack-test-")
os.environ["NANDTRACK_HOME"] = HOME
atexit.register(shutil.rmtree, HOME, ignore_errors=True)

# One key per run, so two runs at once don't meet.
PARENT = r"Software\NANDTrack-tests"
REGISTRY = PARENT + rf"\run-{os.getpid()}"
RUN_KEY = os.environ["NANDTRACK_RUN_KEY"] = REGISTRY + r"\Run"
APPROVED_KEY = os.environ["NANDTRACK_APPROVED_KEY"] = REGISTRY + r"\StartupApproved"


def remove_test_keys() -> None:
    """This run's keys under HKCU\\Software\\NANDTrack-tests, and that key once
    no other run is using it."""
    try:
        import winreg
    except ImportError:
        return
    for key in (RUN_KEY, APPROVED_KEY, REGISTRY, PARENT):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except OSError:
            pass                                      # never made


atexit.register(remove_test_keys)
