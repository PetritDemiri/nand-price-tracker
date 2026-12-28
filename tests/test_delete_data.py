"""Delete all data: what is lost is said truly, only the app's own files go, and
nothing comes back.

Everything here happens in throwaway folders and under this run's own registry keys;
tests/guard.py ends the run if anything ever pointed elsewhere.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests import HOME, RUN_KEY, guard

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton
except ImportError:                              # pragma: no cover
    QApplication = None

from nandtrack import autostart, logsetup, paths, recheck, scrape, wipe
from nandtrack.config import Settings
from nandtrack.db import Database, iso

WINDOWS = os.name == "nt"
ROOT = Path(__file__).resolve().parent.parent
START = datetime(2026, 12, 15, 11, tzinfo=timezone.utc)


def junction(link: Path, target: Path) -> None:
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


class WipeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp(dir=HOME)) / "NANDTrack"
        self.folder.mkdir()
        home = mock.patch.dict(os.environ, {"NANDTRACK_HOME": str(self.folder)})
        home.start()
        self.addCleanup(home.stop)
        self.addCleanup(setattr, paths, "_shut", False)
        self.addCleanup(logsetup.stop_logging_to_file)

    def file(self, name: str, text: str = "x") -> Path:
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def database(self, prices: int = 3) -> Database:
        db = Database()
        self.addCleanup(db.close)
        self.ids = [db.add_discovered({
            "shop": "gjirafa50", "shop_id": str(i), "sku": f"gjirafa50:{i}", "name": f"RAM {i}",
            "url": "https://gjirafa50.com/x", "category": "ram", "brand": "", "capacity_gb": 16,
            "form_factor": "DIMM", "interface": "", "review_reason": None,
            "seen": iso(START)}) for i in range(4)]
        db.insert_prices([(self.ids[0], iso(START + timedelta(days=i)), 100.0 + i, "gjirafa50",
                           True) for i in range(prices)])
        return db

    def names(self) -> set:
        return {str(p.relative_to(self.folder)).replace("\\", "/")
                for p in self.folder.rglob("*")} if self.folder.exists() else set()

    def wipe(self) -> list:
        return wipe.delete(self.folder) + wipe.tidy_up(self.folder)


class OwnFilesTests(WipeTest):
    def test_every_file_the_app_makes_is_known(self) -> None:
        """Made by the code that makes them, not by names repeated here."""
        from nandtrack.single import SingleInstance
        from nandtrack.sources import write_rule
        db = self.database()
        self.assertTrue(db._backup_once(wipe.SPLIT_BACKUP_SUFFIX, "a test"))
        self.assertTrue(db._backup_once(wipe.DISCOVERY_BACKUP_SUFFIX, "a test"))
        self.assertTrue(db._backup_once(wipe.COUNTRIES_BACKUP_SUFFIX, "a test"))
        recheck.backup(db)
        Settings().save()
        write_rule("my-ram", "https://shop.example/x", "span.price")
        one = SingleInstance(self.folder)
        self.assertTrue(one.lock())
        self.addCleanup(one.release)
        logger = logging.getLogger("nandtrack")
        with mock.patch.object(logger, "_nandtrack_configured", False, create=True):
            logsetup.setup_logging()
        for handler in logger.handlers:
            if isinstance(handler, logging.FileHandler):
                for _ in range(5):
                    logger.warning("a line")
                    handler.doRollover()
        for shop in scrape.bundled_rules_dir().glob("*.json"):
            self.file(f"rules/{shop.name}", "{}")
        made = self.names()
        self.assertGreaterEqual(made, {
            "prices.db", "prices.db-wal", "prices.db-shm", "prices.db.pre-split.bak",
            "prices.db.pre-discovery.bak", "prices.db.pre-countries.bak", "settings.json",
            "sources.json", "nandtrack.lock", "nandtrack.log", "nandtrack.log.3", "rules/classify.json", "rules/foleja.json"})
        found = wipe.look(self.folder)
        self.assertEqual(found.left, [])
        self.assertEqual({str(p.relative_to(self.folder)).replace("\\", "/")
                          for p, _ in found.own}, made - {"rules"})
        self.assertEqual((found.count(wipe.BACKUP), found.count(wipe.DATABASE)), (4, 1))
        db.close()
        one.release()
        logsetup.stop_logging_to_file()
        self.assertEqual(self.wipe(), [])
        self.assertFalse(self.folder.exists(), "empty afterwards, so it goes too")

    def test_what_is_not_known_stays(self) -> None:
        for name in ("prices.db", "settings.json", "rules/foleja.json"):
            self.file(name)
        mine = {"notes.txt", "prices-before-ecc-2026-12-20.db", "prices-before-ecc-2026-12-20.db-wal",
                "prices.db.old", "prices.db2", "my prices.db", "xprices.db", "settings.json.bak",
                "settings.json-wal", "nandtrack.log.4", "nandtrack.log.10", "nandtrack.lock2",
                "prices.before-recheck-20261218.db", "prices.before-recheck-20261218-043540.db.txt",
                "prices.db.pre-split.bak.bak", "rules/my-shop.json", "rules/foleja.json.old",
                "exports/nandtrack-ram.csv", "exports/prices.db", "exports/deep/settings.json",
                "backup/prices.db", "backup/rules/foleja.json"}
        for name in mine:
            self.file(name, name)
        (self.folder / "sources.json").mkdir()               # a folder of that name is none
        self.assertEqual(self.wipe(), [])
        kept = {n for n in self.names() if (self.folder / n).is_file()}
        self.assertEqual(kept, mine)
        for name in mine:
            self.assertEqual((self.folder / name).read_text(encoding="utf-8"), name)
        self.assertTrue((self.folder / "sources.json").is_dir())

    def test_empty_folders_of_its_own_go(self) -> None:
        self.file("prices.db")
        paths.exports_dir()
        (self.folder / "rules").mkdir()
        self.assertEqual(self.wipe(), [])
        self.assertFalse(self.folder.exists())

    def test_a_folder_of_yours_keeps_the_data_folder(self) -> None:
        self.file("prices.db")
        (self.folder / "mine").mkdir()
        self.assertEqual(self.wipe(), [])
        self.assertEqual(self.names(), {"mine"})

    def test_no_whole_folder_is_ever_deleted(self) -> None:
        source = Path(wipe.__file__).read_text(encoding="utf-8")
        self.assertNotIn("rmtree", source)
        self.assertNotIn("shutil", source)

    @unittest.skipUnless(WINDOWS, "junctions are Windows'")
    def test_junctions_are_neither_followed_nor_removed(self) -> None:
        away = self.folder.parent / "away"
        for name in ("foleja.json", "classify.json", "prices.db"):
            (away / name).parent.mkdir(exist_ok=True)
            (away / name).write_text("precious")
        for name in ("rules", "exports", "settings.json"):
            junction(self.folder / name, away)
        self.file("prices.db")
        self.assertEqual({p.name for p in wipe.look(self.folder).left},
                         {"rules", "exports", "settings.json"})
        self.assertEqual(self.wipe(), [])
        self.assertEqual({p.name for p in away.iterdir()},
                         {"foleja.json", "classify.json", "prices.db"})
        self.assertEqual({p.name for p in self.folder.iterdir()},
                         {"rules", "exports", "settings.json"})
        for name in ("rules", "exports", "settings.json"):
            os.rmdir(self.folder / name)

    @unittest.skipUnless(WINDOWS, "junctions are Windows'")
    def test_a_data_folder_that_is_a_link_is_left_alone(self) -> None:
        self.file("prices.db", "precious")
        link = self.folder.parent / "link"
        junction(link, self.folder)
        self.addCleanup(os.rmdir, link)
        self.assertTrue(wipe.is_link(link))
        self.assertFalse(wipe.is_link(self.folder))
        self.assertEqual(wipe.look(link).own, [])
        self.assertEqual(wipe.delete(link) + wipe.tidy_up(link), [])
        self.assertEqual(self.names(), {"prices.db"})

    def test_a_symbolic_link_is_left_alone(self) -> None:
        target = self.folder.parent / "target.txt"
        target.write_text("precious")
        link = self.folder / "settings.json"
        try:
            os.symlink(target, link)
        except OSError:
            self.skipTest("Windows allows no symbolic links here")
        self.assertEqual(self.wipe(), [])
        self.assertEqual((target.read_text(), link.is_symlink()), ("precious", True))

    @unittest.skipUnless(WINDOWS, "an open file can be deleted elsewhere")
    def test_a_file_in_use_is_named_and_the_rest_goes(self) -> None:
        db = self.database()
        self.file("settings.json")
        other = self.file("sources.json")
        with mock.patch.object(wipe, "BETWEEN_TRIES_S", 0), open(other, encoding="utf-8"):
            failed = wipe.delete(self.folder)                # the database is open too
        self.assertEqual({p.name for p, _ in failed},
                         {"prices.db", "prices.db-wal", "prices.db-shm", "sources.json"})
        self.assertIn("another program is using it", dict(failed)[self.folder / "prices.db"])
        self.assertFalse((self.folder / "settings.json").exists())
        db.close()                                           # and the -wal it kept was needed:
        self.assertEqual(Database().tally()["prices"], 3)

    @unittest.skipUnless(WINDOWS, "an open file can be deleted elsewhere")
    def test_a_database_that_stays_keeps_its_latest_prices(self) -> None:
        """They are in its -wal, which nothing may be holding."""
        for name in ("prices.db", "prices.db-wal", "prices.db-shm"):
            self.file(name)
        with mock.patch.object(wipe, "BETWEEN_TRIES_S", 0), \
                open(self.folder / "prices.db", encoding="utf-8"):
            self.assertEqual(len(wipe.delete(self.folder)), 3)
        self.assertEqual(self.names(), {"prices.db", "prices.db-wal", "prices.db-shm"})

    def test_a_file_held_for_a_moment_is_tried_again(self) -> None:
        self.file("settings.json")
        real, calls = os.remove, []

        def busy(path):
            calls.append(path)
            if len(calls) < 3:
                raise PermissionError(13, "busy")
            real(path)
        with mock.patch.object(wipe, "BETWEEN_TRIES_S", 0), mock.patch("os.remove", busy):
            self.assertEqual(wipe.delete(self.folder), [])
        self.assertEqual(self.names(), set())


class NothingComesBackTests(WipeTest):
    def test_once_shut_nothing_can_write(self) -> None:
        db = self.database()
        db.close()
        settings = Settings.load()
        self.assertEqual(self.wipe(), [])
        paths.shut_for_good()
        settings.save()
        for write in (db.tally, lambda: Database(str(self.folder / "prices.db")), paths.data_dir,
                      paths.exports_dir, lambda: Database()):
            with self.assertRaises((OSError, sqlite3.Error)):
                write()
        with mock.patch.object(logging.getLogger("nandtrack"), "_nandtrack_configured", False,
                               create=True):
            self.assertIsNone(logsetup.setup_logging())
        logging.getLogger("nandtrack").info("a line")
        self.assertFalse(self.folder.exists())

    def test_a_database_closed_for_good_stays_closed(self) -> None:
        db = self.database()
        db.close()
        self.assertEqual(db.tally()["prices"], 3)            # an ordinary close opens again
        db.close(for_good=True)
        with self.assertRaises(sqlite3.ProgrammingError):
            db.tally()

    def test_the_log_lets_go_of_its_file(self) -> None:
        self.file("notes.txt")                               # so the folder stays
        logger = logging.getLogger("nandtrack")
        with mock.patch.object(logger, "_nandtrack_configured", False, create=True):
            logsetup.setup_logging()
        logger.warning("a line")
        self.assertTrue((self.folder / "nandtrack.log").exists())
        logsetup.stop_logging_to_file()
        self.assertEqual(self.wipe(), [])
        logger.warning("another")
        self.assertEqual(self.names(), {"notes.txt"})

    @unittest.skipUnless(autostart.supported(), "Windows only")
    def test_the_startup_entry(self) -> None:
        self.assertTrue(autostart.RUN_KEY == RUN_KEY and autostart.enable())
        self.addCleanup(autostart.disable)
        self.assertIsNone(wipe.remove_startup_entry())       # NANDTRACK_HOME is set:
        self.assertIsNotNone(autostart.registered())         # not this copy's to remove
        with mock.patch.object(autostart, "scratch_folder", return_value=False):
            with mock.patch.object(autostart, "disable", return_value=False):
                self.assertIn("HKEY_CURRENT_USER", wipe.remove_startup_entry())
            self.assertIsNone(wipe.remove_startup_entry())
            self.assertIsNone(autostart.registered())
            paths.shut_for_good()
            self.assertFalse(autostart.enable())
            autostart.at_launch(True)
        self.assertIsNone(autostart.registered())


class BackupTests(WipeTest):
    def setUp(self) -> None:
        super().setUp()
        self.db = self.database()
        self.away = self.folder.parent / "elsewhere"
        self.away.mkdir()

    def test_it_holds_everything_in_one_file(self) -> None:
        target = self.away / "NANDTrack prices.db"
        self.assertGreater((self.folder / "prices.db-wal").stat().st_size, 0)
        self.assertEqual(wipe.save_backup(self.db, target, self.folder), 3)
        self.assertEqual([p.name for p in self.away.iterdir()], [target.name])
        copy = sqlite3.connect(target)
        self.addCleanup(copy.close)
        for table in ("prices", "products", "alerts", "crawls"):
            self.assertEqual(copy.execute(f"SELECT * FROM {table}").fetchall(),
                             [tuple(r) for r in self.db.conn.execute(f"SELECT * FROM {table}")])

    def test_it_can_be_put_back(self) -> None:
        target = self.away / "b.db"
        wipe.save_backup(self.db, target, self.folder)
        self.db.close()
        self.assertEqual(self.wipe(), [])
        shutil.copy(target, paths.db_path())                 # as the README says
        again = Database()
        self.addCleanup(again.close)
        self.assertEqual(again.tally()["prices"], 3)

    def test_never_inside_the_data_folder(self) -> None:
        inside = [self.folder / "b.db", self.folder / "exports" / "b.db", self.folder / "prices.db",
                  Path(str(self.folder).upper()) / "b.db" if WINDOWS else self.folder / "c.db",
                  self.away / ".." / "NANDTrack" / "b.db", paths.default_dir() / "guard-b.db"]
        if WINDOWS:
            junction(self.away / "link", self.folder)
            self.addCleanup(os.rmdir, self.away / "link")
            inside.append(self.away / "link" / "b.db")
        for target in inside:
            with self.subTest(target), self.assertRaises(wipe.BackupRefused):
                wipe.save_backup(self.db, target, self.folder)
        self.assertEqual({n for n in self.names() if "b.db" in n}, set())
        wipe.save_backup(self.db, self.folder.parent / "NANDTrack backup.db", self.folder)

    def test_one_that_fails_leaves_the_last_one(self) -> None:
        target = self.away / "b.db"
        target.write_text("the last one")
        with mock.patch.object(self.db, "tally", return_value={"prices": 99, "products": 4}), \
                self.assertRaises(wipe.BackupRefused):
            wipe.save_backup(self.db, target, self.folder)
        with self.assertRaises(wipe.BackupRefused):
            wipe.save_backup(self.db, self.away / "no such folder" / "b.db", self.folder)
        self.assertEqual([p.name for p in self.away.iterdir()], ["b.db"])
        self.assertEqual(target.read_text(), "the last one")


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class DialogTests(WipeTest):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, theme: str = "dark"):
        from nandtrack.ui.delete_data import DeleteDataDialog
        from nandtrack.ui.theme import stylesheet
        dialog = DeleteDataDialog(self.db, self.folder)
        dialog.setStyleSheet(stylesheet(theme))
        dialog.fit()
        dialog.show()
        self.addCleanup(dialog.deleteLater)
        self.app.processEvents()
        return dialog

    def fill(self) -> None:
        self.db = self.database(prices=1234)
        for pid in self.ids[:3]:
            self.db.set_watched(pid, True)
        self.db.add_alert(self.ids[0], "both", 2.0, 100.0)
        self.db.add_alert(self.ids[1], "both", 2.0, 100.0)
        self.db.assign_category(self.ids[2], "gpu", {})
        crawl = self.db.start_crawl("gjirafa50", "daily", iso(START), "{}")
        self.db.end_crawl(crawl, "done", True, iso(START), "{}")
        recheck.backup(self.db)
        self.file("rules/foleja.json", "{}")
        self.file("exports/a.csv")
        self.file("exports/b.png")
        self.file("prices-by-hand.db")

    def test_it_says_what_is_lost_in_real_numbers(self) -> None:
        self.fill()
        dialog = self.dialog()
        said = dict(dialog.lines)
        self.assertEqual(said["Price history"],
                         "1,234 prices of 1 product, recorded since 15 December 2026 in "
                         "1 finished crawl")
        self.assertEqual((said["Watchlist"], said["Alerts"], said["Review decisions"]),
                         ("3 starred products", "2 alerts", "1 decision"))
        self.assertIn("1 rule override", said["Files"])
        self.assertIn("1 backup the app made itself", said["Files"])
        self.assertNotIn("Start with Windows", said)
        shown = "\n".join(w.text() for w in dialog.findChildren(QLabel))
        for text in (*said.values(), "can never be collected again", "Type DELETE to confirm",
                     "2 exported files and prices"):
            self.assertIn(text, shown)

    def test_retired_products_are_not_counted(self) -> None:
        self.fill()
        self.db.conn.execute("UPDATE products SET active=0, custom=1 WHERE id=?", (self.ids[0],))
        self.db.conn.commit()
        said = dict(self.dialog().lines)
        self.assertEqual(said["Watchlist"], "2 starred products")
        self.assertNotIn("Added by you", said)

    def test_with_nothing_recorded(self) -> None:
        self.db = Database()
        self.addCleanup(self.db.close)
        dialog = self.dialog()
        self.assertEqual(dict(dialog.lines)["Price history"], "no prices recorded yet")
        self.assertIn("data folder goes as well", dialog.stays.text())

    def test_only_the_word_itself_unlocks_it(self) -> None:
        self.db = self.database()
        dialog = self.dialog()
        self.assertFalse(dialog.delete_btn.isEnabled())
        for text in ("delete", "Delete", "DELET", "DELETE ", " DELETE", "DELETED", ""):
            dialog.word.setText(text)
            self.assertFalse(dialog.delete_btn.isEnabled(), repr(text))
            dialog.delete_btn.click()
        dialog.word.clear()
        QTest.keyClicks(dialog.word, "DELETE")
        self.assertTrue(dialog.delete_btn.isEnabled())
        QTest.keyClick(dialog.word, Qt.Key_Return)
        self.assertTrue(dialog.isVisible(), "Enter in the text presses nothing")
        dialog.word.setText("DELETE no")
        self.assertFalse(dialog.delete_btn.isEnabled())
        dialog.word.setText("DELETE")
        dialog.delete_btn.click()
        self.assertEqual(dialog.result(), 1)

    def test_escape_and_cancel_delete_nothing(self) -> None:
        self.db = self.database()
        for leave in (lambda d: d.cancel_btn.click(), lambda d: QTest.keyClick(d, Qt.Key_Escape)):
            dialog = self.dialog()
            dialog.word.setText("DELETE")
            leave(dialog)
            self.assertFalse(dialog.isVisible())
            self.assertEqual(dialog.result(), 0)

    def test_the_backup_is_offered_outside_the_data_folder(self) -> None:
        self.db = self.database()
        dialog = self.dialog()
        target = str(self.folder.parent / "b.db")
        ask = "nandtrack.ui.delete_data.QFileDialog.getSaveFileName"
        with mock.patch(ask, return_value=(target, "")) as asked:
            dialog.backup_btn.click()
        self.assertFalse(wipe._within(Path(asked.call_args[0][2]), self.folder))
        self.assertTrue(Path(target).exists())
        self.assertIn("3 prices", dialog.backup_note.text())
        with mock.patch(ask, return_value=(str(self.folder / "b.db"), "")):
            dialog.backup_btn.click()
        self.assertIn("Choose another place", dialog.backup_note.text())
        self.assertEqual(dialog.backup_note.objectName(), "Warning")
        with mock.patch(ask, return_value=("", "")):
            dialog.backup_btn.click()
        self.assertFalse(dialog.delete_btn.isEnabled())

    def test_nothing_is_cut_off_and_it_fits_the_smallest_window(self) -> None:
        self.fill()
        self.file("a file of yours with a rather long name, to see it go to the next line.txt")
        with mock.patch.object(wipe.autostart, "applies", return_value=True), \
                mock.patch.object(wipe.autostart, "registered", return_value="x"):
            for theme in ("dark", "light"):
                dialog = self.dialog(theme)
                self.assertIn("Start with Windows", dict(dialog.lines))
                for note in ("", "The backup could not be made: " + "C:\\a long folder" * 9):
                    dialog._note(note or dialog.backup_note.text(), wrong=bool(note))
                    self.app.processEvents()
                    self.assertLessEqual(dialog.height(), 600)
                    self.assertLessEqual(dialog.width(), 1040)
                    for w in dialog.findChildren(QLabel) + dialog.findChildren(QPushButton):
                        wraps = isinstance(w, QLabel) and w.wordWrap()
                        need = w.heightForWidth(w.width()) if wraps else w.minimumSizeHint().height()
                        self.assertGreaterEqual(w.height(), need, (theme, w.text()))
                        if not wraps:
                            self.assertGreaterEqual(w.width(), w.minimumSizeHint().width())
                        self.assertTrue(dialog.rect().contains(w.geometry()), w.text())


# The whole app, in a process of its own: it opens, the button is clicked, the word is
# typed, and it closes. `before` runs first; `messages` is what it said on the way out.
DRIVE = """
import json, os, sys, time
sys.path.insert(0, {tests!r}); import guard; guard.arm()
sys.path.insert(0, {root!r})
from unittest import mock
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon
from nandtrack import app, autostart, discovery, fetcher, net, paths, wipe
from nandtrack.config import Settings
from nandtrack.ui import delete_data, main_window
net.reachable = lambda *a, **k: True
HOME = os.environ["NANDTRACK_HOME"]
out = dict(messages=[], opened=[], steps=[])
delete_data.QDesktopServices.openUrl = staticmethod(lambda url: out["opened"].append(url.toLocalFile()))
QSystemTrayIcon.showMessage = lambda *a, **k: None
ready = lambda: True
{before}
def step():
    box = QApplication.activeModalWidget()
    if isinstance(box, QMessageBox):
        out["messages"].append(box.text() + "\\n" + box.informativeText())
        out["steps"].append(sorted(os.listdir(HOME)) if os.path.isdir(HOME) else None)
        box.accept()
    elif isinstance(box, delete_data.DeleteDataDialog):
        if not box.delete_btn.isEnabled():
            box.word.setText("DELETE")
        else:
            box.delete_btn.click()
    elif box is None:
        window = next((w for w in QApplication.topLevelWidgets()
                       if isinstance(w, main_window.MainWindow) and w.isVisible()), None)
        if window is not None and not window.delete_data and not out.get("asked") and ready():
            out["asked"] = True
            window.show_view("settings")
            window.settings_view.delete_button.click()
def tick():                             # each step apart: a dialog opens inside one
    QTimer.singleShot(0, step)
timers = []
class App(QApplication):
    def __init__(self, *a):
        super().__init__(*a)
        timer = QTimer(self); timer.timeout.connect(tick); timer.start(40); timers.append(timer)
app.QApplication = App
the_end, app.end_if_a_page_is_still_awaited = app.end_if_a_page_is_still_awaited, lambda: None
out["code"] = app.main()
out["left"] = [t.isRunning() for t, _ in fetcher.left_running]
print("RESULT" + json.dumps(out), flush=True)
the_end()
os._exit(0)
"""


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class WholeAppTests(WipeTest):
    def run_app(self, before: str = "", timeout: int = 60) -> dict:
        code = DRIVE.format(tests=str(ROOT / "tests"), root=str(ROOT),
                            before=textwrap.dedent(before))
        ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=timeout, cwd=str(ROOT),
                             env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        line = next((x for x in ran.stdout.splitlines() if x.startswith("RESULT")), None)
        self.assertIsNotNone(line, (ran.returncode, ran.stdout[-500:], ran.stderr[-3000:]))
        self.stderr = ran.stderr
        return json.loads(line[6:])

    def test_everything_goes_and_stays_gone(self) -> None:
        self.database().close()
        Settings(theme="light", start_with_windows=True).save()
        for name in ("rules/foleja.json", "nandtrack.log.1",
                     "prices.before-recheck-20261218-043540.db"):
            self.file(name, "{}")
        self.assertTrue(autostart.enable())                  # someone else's: not this folder's
        self.addCleanup(autostart.disable)
        out = self.run_app()
        self.assertEqual((out["code"], len(out["messages"])), (0, 1), out)
        self.assertIn("All data was deleted", out["messages"][0])
        self.assertIn("NANDTRACK_HOME", out["messages"][0])
        self.assertEqual(out["steps"], [None], "gone while the message is up")
        self.assertFalse(self.folder.exists(), "and after it")
        self.assertEqual(out["opened"], [])
        self.assertIsNotNone(autostart.registered())
        self.assertNotIn("Traceback", self.stderr)

    def test_your_own_files_and_one_in_use(self) -> None:
        self.database().close()
        self.file("exports/chart.png", "a chart")
        self.file("notes.txt")
        held = self.file("sources.json", "{}")
        with open(held, encoding="utf-8"):
            out = self.run_app()
        if WINDOWS:
            self.assertIn("Some of the data could not be deleted", out["messages"][0])
            self.assertIn(str(held), out["messages"][0])
            self.assertIn("another program is using it", out["messages"][0])
            held.unlink()
        self.assertIn("chart.png", out["messages"][0])
        self.assertIn("notes.txt", out["messages"][0])
        self.assertEqual(self.names(), {"exports", "exports/chart.png", "notes.txt"})

    CRAWL = """
        {start}
        asked = []
        def page(url):
            asked.append(url); time.sleep({seconds}); return b"<html></html>"
        discovery._default_get = lambda *a, **k: page
        ready = lambda: bool(asked)
        """

    def test_a_crawl_waiting_for_a_page_is_stopped_first(self) -> None:
        """Longer than Quit waits, and it writes what it read when the page comes."""
        self.database().close()
        Settings(discovery=True).save()
        out = self.run_app(self.CRAWL.format(start="", seconds=6))
        self.assertIn("All data was deleted", out["messages"][0])
        self.assertEqual((out["left"], out["steps"]), ([False], [None]))
        self.assertFalse(self.folder.exists())

    def test_one_that_will_not_stop_keeps_everything(self) -> None:
        self.database().close()
        Settings(discovery=True).save()
        out = self.run_app(self.CRAWL.format(start="delete_data.STOP_PATIENCE_S = 0.5",
                                             seconds=60).replace("time.sleep(60)",
                                                                 "time.sleep(20)"))
        self.assertIn("Nothing was deleted", out["messages"][0])
        self.assertGreaterEqual(self.names(), {"prices.db", "settings.json"})
        self.assertEqual(Database().tally()["prices"], 3)

    @unittest.skipUnless(autostart.supported(), "Windows only")
    def test_the_startup_entry_goes_on_the_real_folder(self) -> None:
        """As on your own data folder, but with this run's registry keys."""
        self.database().close()
        Settings(start_with_windows=True).save()
        self.addCleanup(autostart.disable)
        out = self.run_app("autostart.scratch_folder = lambda: False\n"
                           "ready = lambda: autostart.registered() is not None")
        self.assertIn("All data was deleted", out["messages"][0])
        self.assertNotIn("NANDTRACK_HOME", out["messages"][0])
        self.assertIsNone(autostart.registered())

    def test_the_exe_says_to_delete_itself_and_opens_its_folder(self) -> None:
        self.database().close()
        exe = self.folder.parent / "program" / "NANDTrack.exe"
        exe.parent.mkdir()
        exe.write_text("the program")
        out = self.run_app(f"sys.frozen = True; sys.executable = {str(exe)!r}")
        self.assertIn("delete NANDTrack.exe", out["messages"][0])
        self.assertIn(str(exe.parent), out["messages"][0])
        self.assertEqual([Path(p) for p in out["opened"]], [exe.parent])
        self.assertTrue(exe.exists(), "it does not delete itself")
        self.assertFalse(self.folder.exists())

    @unittest.skipUnless(autostart.supported(), "Windows only")
    def test_what_someone_who_downloaded_the_exe_reads_last(self) -> None:
        """The whole message, on what stands in for the usual data folder."""
        self.database().close()
        self.addCleanup(autostart.disable)
        exe = self.folder.parent / "Downloads" / "NANDTrack.exe"
        exe.parent.mkdir()
        exe.write_text("the program")
        out = self.run_app(f"sys.frozen = True; sys.executable = {str(exe)!r}\n"
                           "autostart.scratch_folder = lambda: False")
        self.assertEqual(out["messages"], [
            "All data was deleted\n"
            "To remove the program too, delete NANDTrack.exe. The folder it is in opens when "
            f"you close this message:\n{exe.parent}"])

    def test_the_guard_covers_the_deletion_itself(self) -> None:
        """The whole of it, let loose on a folder the guard was told is real."""
        self.database().close()
        Settings().save()
        before = {n: (self.folder / n).read_bytes() for n in self.names()}
        code = (f"import os, sys; sys.path[:0] = [{str(ROOT / 'tests')!r}, {str(ROOT)!r}]; "
                "import guard; from nandtrack import wipe; "
                f"guard.arm(also=[{str(self.folder)!r}])\n"
                f"try: wipe.delete({str(self.folder)!r})\nexcept BaseException: pass\n"
                "print('went on')")
        ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual((ran.returncode, ran.stdout), (guard.EXIT_CODE, ""), ran.stderr[-800:])
        self.assertEqual({n: (self.folder / n).read_bytes() for n in self.names()}, before)


if __name__ == "__main__":
    unittest.main()
