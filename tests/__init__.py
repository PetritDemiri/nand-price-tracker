"""One throwaway data directory for the whole test run.

Set before any nandtrack module reads it, and always a fresh folder - never a
NANDTRACK_HOME you might have pointed at real data.
"""

import atexit
import os
import shutil
import tempfile

HOME = tempfile.mkdtemp(prefix="nandtrack-test-")
os.environ["NANDTRACK_HOME"] = HOME
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
