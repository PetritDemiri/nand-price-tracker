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
    from nandtrack.db import Database
    from nandtrack.single import SingleInstance
except ImportError:                              # pragma: no cover
    QApplication = None

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class FolderTest(unittest.TestCase):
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


class SingleInstanceTests(FolderTest):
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
        said = (self.folder / "nandtrack.log").read_text(encoding="utf-8")
        self.assertIn("starting", said)                  # it leaves a trace
        self.assertIn("another copy has this data folder", said)

    def test_a_copy_on_another_data_folder_leaves_windows_start_up_alone(self) -> None:
        """Its settings say "off" because it has none: it used to delete the Run
        value, and every test run took your autostart away."""
        from nandtrack import autostart
        from tests import RUN_KEY, remove_test_keys
        if not autostart.supported():
            self.skipTest("Windows only")
        import winreg
        self.addCleanup(remove_test_keys)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.SetValueEx(k, "NANDTrack", 0, winreg.REG_SZ, "yours")
        app = self.start_app()
        log = self.folder / "nandtrack.log"
        self.assertTrue(self.wait_until(lambda: log.exists() and "fetcher: started"
                                        in log.read_text(encoding="utf-8")))
        app.kill()
        app.wait(10)
        self.assertEqual(autostart.registered(RUN_KEY), "yours")
        self.assertIn("left as it is", log.read_text(encoding="utf-8"))

    def test_a_copy_it_starts_uses_the_test_keys_too(self) -> None:
        """Each copy works its keys out for itself, from what it inherits."""
        from tests import APPROVED_KEY, RUN_KEY
        code = "from nandtrack import autostart as a; print(a.RUN_KEY); print(a.APPROVED_KEY)"
        env = {**os.environ, "NANDTRACK_HOME": str(self.folder)}
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stdout.split(), [RUN_KEY, APPROVED_KEY])

    def test_a_start_that_cannot_load_the_app_says_so(self) -> None:
        """No log, no Qt: run.py writes the error itself and puts up a box."""
        code = ("import sys, ctypes, runpy; sys.modules['nandtrack.app'] = None; "
                "ctypes.windll.user32.MessageBoxW = lambda *a: print('BOX', a[1]); "
                "runpy.run_path('run.py', run_name='__main__')")
        if sys.platform != "win32":
            self.skipTest("Windows only")
        env = {**os.environ, "NANDTRACK_HOME": str(self.folder)}
        done = subprocess.run([sys.executable, "-c", code, "--minimised"], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertIn("BOX NANDTrack could not start", done.stdout)
        said = (self.folder / "nandtrack.log").read_text(encoding="utf-8")
        self.assertIn("CRITICAL run: NANDTrack could not be loaded (--minimised)", said)
        self.assertIn("ModuleNotFoundError: import of nandtrack.app halted", said)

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


class RecheckAndTheAppTests(FolderTest):
    """recheck moves products; a crawl in the app could change them under it."""

    def setUp(self) -> None:
        super().setUp()
        db = Database(str(self.folder / "prices.db"))
        self.pid = db.add_discovered({
            "shop": "gjirafa50", "shop_id": "1", "sku": "gjirafa50:1",
            "name": "Memorie RAM PNY DDR4 16GB, 3200MHz, SO DIMM", "url": "https://x/1",
            "category": "ram", "brand": "", "capacity_gb": None, "form_factor": "",
            "interface": "", "review_reason": None, "seen": "2026-12-16T00:00:00+00:00"})
        db.close()

    def recheck(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "NANDTRACK_HOME": str(self.folder)}
        return subprocess.run([sys.executable, "-m", "nandtrack.recheck", *args], cwd=ROOT,
                              env=env, capture_output=True, text=True, timeout=60)

    def category(self) -> str:
        db = Database(str(self.folder / "prices.db"))
        try:
            return db.product(self.pid)["category"]
        finally:
            db.close()

    def test_it_refuses_while_the_app_is_open_and_works_once_it_has_quit(self) -> None:
        app = self.start_app()
        self.assertTrue(self.wait_until(lambda: not self.free()))
        for args in ([], ["--apply", "ram:ram_sodimm"]):
            done = self.recheck(*args)
            self.assertEqual((done.returncode, done.stdout), (1, ""), args)
            self.assertIn("NANDTrack is open", done.stderr)
        self.assertEqual(self.category(), "ram")
        self.assertEqual(list(self.folder.glob("prices.before-recheck-*")), [])

        app.kill()
        app.wait(10)
        self.assertTrue(self.wait_until(self.free, 5))
        done = self.recheck("--apply", "ram:ram_sodimm")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.category(), "ram_sodimm")
        self.assertTrue(self.free(), "it lets go when done")

    def free(self) -> bool:
        one = SingleInstance(self.folder)
        if not one.lock():
            return False
        one.release()
        return True

    def test_the_app_waits_for_a_recheck_to_finish(self) -> None:
        job = SingleInstance(self.folder)
        self.assertTrue(job.lock())
        self.addCleanup(job.release)
        self.assertEqual(SingleInstance(self.folder).start(True, patience=0.3), "stuck")
        job.release()
        app = SingleInstance(self.folder)
        self.addCleanup(app.release)
        self.assertEqual(app.start(True), "run")



class TestFolderTests(unittest.TestCase):
    """The suite's own folders in %TEMP%: none left by a run that ends, and only
    its own, over a day old, removed by the next."""

    def test_a_database_left_open_does_not_keep_the_folder(self) -> None:
        code = ("import tests, os, sys; from nandtrack.db import Database; "
                "os.makedirs(os.path.join(tests.HOME, 'sub')); "
                "kept = Database(os.path.join(tests.HOME, 'sub', 'prices.db')); "
                "kept.add_discovered; print(tests.HOME)")
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                              text=True, timeout=60)
        home = Path(done.stdout.strip())
        self.assertTrue(home.name.startswith("nandtrack-test-"), done.stderr)
        self.assertFalse(home.exists(), "the run's folder was left behind")

    def test_only_its_own_folders_over_a_day_old_are_swept(self) -> None:
        import tests
        base = Path(tempfile.mkdtemp(dir=_HOME))
        now, day = time.time(), 24 * 3600
        names = {"nandtrack-test-ab_12xyz": "old, ours", "nandtrack-test-cd34_xyz": "fresh, ours",
                 "nandtrack-test-ef56xyz9": "old, ours, but written to an hour ago",
                 "tmpab12cd34": "old, someone else's", "nandtrack-test-short": "old, not our pattern",
                 "nandtrack-tests-ab12cd34": "old, not our prefix", "xnandtrack-test-ab12cd34": "old"}
        for name in names:
            (base / name / "sub").mkdir(parents=True)
            (base / name / "sub" / "prices.db").write_bytes(b"")
        for path in base.rglob("*"):
            os.utime(path, (now - 2 * day, now - 2 * day))
        for name in ("nandtrack-test-cd34_xyz",):
            for path in (base / name).rglob("*"):
                os.utime(path, (now - 60, now - 60))
            os.utime(base / name, (now - 60, now - 60))
        os.utime(base / "nandtrack-test-ef56xyz9" / "sub" / "prices.db", (now - 3600, now - 3600))
        self.assertEqual(tests.sweep_stale_homes(str(base), now), ["nandtrack-test-ab_12xyz"])
        self.assertEqual(sorted(p.name for p in base.iterdir()),
                         sorted(set(names) - {"nandtrack-test-ab_12xyz"}))


if __name__ == "__main__":
    unittest.main()
