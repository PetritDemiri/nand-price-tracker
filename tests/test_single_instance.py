"""One running copy per data folder; the second raises the first and exits.

The two-copy tests start the real app, offscreen, on scratch data folders with
shop discovery off, and always end what they started.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication
    from nandtrack.single import SingleInstance
except ImportError:                              # pragma: no cover
    QApplication = None

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class SingleInstanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp(dir=_HOME))

    def hold(self, folder=None) -> "SingleInstance":
        one = SingleInstance(folder or self.folder)
        self.assertTrue(one.acquire())
        self.addCleanup(one.release)
        return one

    def start_app(self, *args: str) -> subprocess.Popen:
        env = {**os.environ, "NANDTRACK_HOME": str(self.folder), "QT_QPA_PLATFORM": "offscreen"}
        p = subprocess.Popen([sys.executable, "run.py", *args], cwd=ROOT, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(p.wait, 10)
        self.addCleanup(p.kill)
        return p

    def wait_until(self, ready, seconds: float = 20.0) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            if ready():
                return True
            time.sleep(0.02)
        return False

    def test_a_second_copy_shows_the_first_and_exits(self) -> None:
        shown = []
        self.hold().on_show(lambda: shown.append(1))
        second = self.start_app()
        self.assertTrue(self.wait_until(lambda: second.poll() is not None))
        self.assertEqual((second.returncode, shown), (0, [1]))
        self.assertFalse((self.folder / "prices.db").exists(), "it touched no data")

    def test_asked_while_still_starting_it_shows_once_ready(self) -> None:
        one, shown = self.hold(), []
        second = self.start_app()
        self.assertTrue(self.wait_until(lambda: second.poll() is not None))
        one.on_show(lambda: shown.append(1))
        self.assertEqual(shown, [1])

    def test_a_second_copy_started_by_windows_exits_without_raising(self) -> None:
        shown = []
        self.hold().on_show(lambda: shown.append(1))
        second = self.start_app("--minimised")
        self.assertTrue(self.wait_until(lambda: second.poll() is not None))
        self.assertEqual((second.returncode, shown), (0, []))

    def test_two_folders_do_not_meet(self) -> None:
        self.hold()
        self.hold(Path(tempfile.mkdtemp(dir=_HOME)))

    def test_one_that_does_not_answer_is_reported(self) -> None:
        self.hold().stop_answering()
        self.assertEqual(SingleInstance(self.folder).start(True, patience=0.3), "stuck")

    def test_the_lock_is_free_after_a_clean_quit_and_after_a_crash(self) -> None:
        self.hold().release()
        self.hold().release()
        app = self.start_app()
        lock, db = self.folder / "nandtrack.lock", self.folder / "prices.db"
        self.assertTrue(self.wait_until(lambda: lock.exists() and db.exists()))
        self.assertFalse(SingleInstance(self.folder).acquire())
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(app.pid)], capture_output=True) \
            if sys.platform.startswith("win") else app.kill()
        app.wait(10)
        self.assertTrue(self.wait_until(lambda: SingleInstance(self.folder).start(
            False) == "run", 5), "a dead copy's lock is taken over")


if __name__ == "__main__":
    unittest.main()
