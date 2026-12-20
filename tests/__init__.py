"""One throwaway data directory for the whole test run.

Set before any nandtrack module reads it, and always a fresh folder - never a
NANDTRACK_HOME you might have pointed at real data.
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
