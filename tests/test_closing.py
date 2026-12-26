"""What the X does: hide in the tray, or end the app - and nothing in between.

Closed for real, the window went and the app stayed: unseen, collecting nothing, and
holding the data folder so that a new start only woke the dead window. These start the
whole app, offscreen, on scratch data folders. Qt has no tray there, so a test says
whether there is one."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

try:
    import PySide6                               # noqa: F401
    from nandtrack.db import Database
except ImportError:                              # pragma: no cover
    PySide6 = None

ROOT = Path(__file__).resolve().parent.parent

DRIVE = r"""
import json, os, sys, time
sys.path[:0] = [{tests!r}, {root!r}]
import guard; guard.arm()
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QSystemTrayIcon
from nandtrack import app, discovery, fetcher
from nandtrack.ui.main_window import MainWindow
out = {{"states": []}}
QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: {tray})
fetcher.build_sources = lambda *a: []
ready = lambda: True
{before}
begin = MainWindow._start_fetching
def start(window):
    begin(window)
    def state():
        out["states"].append([window.isVisible(), window.tray.isVisible()])
    def close():
        if not ready():
            return QTimer.singleShot(50, close)
        state(); {act}; state()
        QTimer.singleShot(1500, late)            # only if the app is still there
    def late():
        out["late"] = True
        window.tray.contextMenu().actions()[-1].trigger()
    QTimer.singleShot(300, close)
MainWindow._start_fetching = start
sys.argv = ["run.py"]
the_end, app.end_if_a_page_is_still_awaited = app.end_if_a_page_is_still_awaited, lambda: None
out["code"] = app.main()
print("RESULT" + json.dumps(out), flush=True)
the_end()
"""


@unittest.skipIf(PySide6 is None, "PySide6 not installed")
class ClosingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp(dir=_HOME))

    def run_app(self, to_tray: bool, tray: bool, before: str = "", act: str = "window.close()",
                discovery: bool = False) -> dict:
        settings = {"minimise_to_tray": to_tray, "discovery": discovery,
                    "shops": {"gjirafa50": discovery}}
        (self.folder / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        code = DRIVE.format(tests=str(ROOT / "tests"), root=str(ROOT), tray=tray, before=before,
                            act=act)
        env = {**os.environ, "NANDTRACK_HOME": str(self.folder), "QT_QPA_PLATFORM": "offscreen",
               "PYTHONUTF8": "1"}
        try:
            ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=40, cwd=str(ROOT),
                                 env=env)
        except subprocess.TimeoutExpired:
            self.fail("the app was still running 40 s after its window was closed")
        line = next((x for x in ran.stdout.splitlines() if x.startswith("RESULT")), None)
        self.assertIsNotNone(line, (ran.returncode, ran.stdout[-500:], ran.stderr[-3000:]))
        self.assertEqual(ran.returncode, 0, ran.stderr[-2000:])
        self.stderr = ran.stderr
        return json.loads(line[6:])

    def log(self) -> str:
        return (self.folder / "nandtrack.log").read_text(encoding="utf-8")

    def assert_ended(self, out: dict) -> None:
        self.assertNotIn("late", out, "it ran on without a window")
        self.assertEqual((out["code"], out["states"][-1]), (0, [False, False]),
                         "the window and the tray icon are gone")
        self.assertTrue(self.log().rstrip().endswith("NANDTrack closed"))

    def test_with_the_setting_off_the_x_ends_it(self) -> None:
        out = self.run_app(to_tray=False, tray=True)
        self.assertEqual(out["states"][0], [True, True])
        self.assert_ended(out)
        self.assertNotIn("Traceback", self.stderr)

    def test_with_no_tray_icon_to_go_to_the_x_ends_it(self) -> None:
        out = self.run_app(to_tray=True, tray=False)
        self.assertEqual(out["states"][0], [True, False])
        self.assert_ended(out)

    def test_with_a_tray_icon_the_x_only_hides_and_quit_ends_it(self) -> None:
        out = self.run_app(to_tray=True, tray=True)
        self.assertEqual(out["states"], [[True, True], [False, True]])
        self.assertTrue(out.get("late"), "still there, until Quit in the tray menu")
        self.assertTrue(self.log().rstrip().endswith("NANDTrack closed"))

    def test_quit_in_the_tray_menu_ends_it_while_the_window_is_up(self) -> None:
        self.assert_ended(self.run_app(
            to_tray=True, tray=True, act="window.tray.contextMenu().actions()[-1].trigger()"))

    def test_an_error_on_the_way_out_does_not_keep_it_running(self) -> None:
        self.assert_ended(self.run_app(to_tray=False, tray=True, before=(
            "from nandtrack.ui.pages import Pages\n"
            "def broken(self): raise OSError('disk full')\n"
            "Pages.stop = broken")))
        self.assertIn("disk full", self.log())

    def test_closed_during_a_crawl_it_pauses_and_the_next_start_carries_on(self) -> None:
        crawl = ("asked = []\n"
                 "def page(url):\n"
                 "    asked.append(url); time.sleep(0.05)\n"
                 "    return (\"<html><script>var totalPages = '40';</script>\" + ''.join(\n"
                 "        f'<div class=\"product-item\" data-productid=\"{len(asked)}{i}\">'\n"
                 "        f'<h3 class=\"product-title\"><a href=\"/p{len(asked)}{i}\">Memorie RAM Kingston '\n"
                 "        f'DDR5 DIMM 16GB nr {len(asked)}{i}</a></h3><section class=\"prices\">'\n"
                 "        '<span class=\"price main\">80.00 €</span></section></div>'\n"
                 "        for i in range(10)) + '</html>').encode()\n"
                 "discovery._default_get = lambda *a, **k: page\n"
                 "ready = lambda: len(asked) >= 2")
        self.assert_ended(self.run_app(False, True, crawl, discovery=True))
        first = Database(str(self.folder / "prices.db"))
        paused = [tuple(r) for r in first.conn.execute("SELECT id, state FROM crawls")]
        prices = first.tally()["prices"]
        first.close()
        self.assertEqual(paused, [(1, "running")])
        self.assertGreater(prices, 0)
        self.assertIn("paused at", self.log())

        self.assert_ended(self.run_app(False, True, crawl, discovery=True))   # and at once
        self.assertIn("weekly crawl 1 carried on at", self.log())
        again = Database(str(self.folder / "prices.db"))
        self.addCleanup(again.close)
        self.assertEqual(again.conn.execute("SELECT COUNT(*) FROM crawls").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
