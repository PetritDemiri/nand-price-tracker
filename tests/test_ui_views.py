"""The step 6 views: the first-run panel, the review list, the category filters.

Needs Qt: runs offscreen, and skips if PySide6 is not installed.
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication
    from nandtrack.config import Settings
    from nandtrack.db import DELISTED, Database, iso
    from nandtrack.ui.category import CategoryView
    from nandtrack.ui.dashboard import Dashboard
    from nandtrack.ui.review import ReviewView
    from nandtrack.fetcher import FetchWorker
except ImportError:                              # pragma: no cover
    QApplication = None

NOW = datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class ViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))
        self.settings = Settings()
        self._ids = 0

    def tearDown(self) -> None:
        self.db.close()

    def product(self, name: str, category: str, price: float = 0.0, **extra) -> int:
        self._ids += 1
        pid = self.db.add_discovered({
            "shop": "gjirafa50", "shop_id": str(self._ids), "sku": f"gjirafa50:{self._ids}",
            "name": name, "url": f"https://gjirafa50.com/p-{self._ids}", "category": category,
            "brand": extra.get("brand", ""), "capacity_gb": extra.get("capacity_gb"),
            "form_factor": extra.get("form_factor", ""), "interface": extra.get("interface", ""),
            "review_reason": extra.get("reason"), "seen": iso(NOW)})
        if price:
            self.db.insert_prices([(pid, iso(NOW), price, "gjirafa50", True)])
        return pid


class FirstRunTests(ViewTest):
    def dashboard(self) -> "Dashboard":
        view = Dashboard(self.db, self.settings)
        view.refresh()
        return view

    def test_the_chart_opens_on_real_prices(self) -> None:
        view = self.dashboard()
        self.assertTrue(view._range_buttons["real"].isChecked())
        # No real index yet in this database: the model is all there is, so it shows.
        self.assertTrue(view.chart._backdrop_visible)
        view.set_range("1y")
        self.assertTrue(view._range_buttons["1y"].isChecked())
        self.assertIn("Dashed lines", view.legend_note.text())

    def test_before_you_opt_in_it_offers_to_start(self) -> None:
        view = self.dashboard()
        self.assertFalse(view.first_run.isHidden())
        self.assertFalse(view.start_button.isHidden())
        self.assertIn("260 page loads", view.first_run_text.text())
        started = []
        view.start_tracking.connect(lambda: started.append(True))
        view.start_button.click()
        self.assertEqual(started, [True])

    def test_not_now_hides_it_for_good(self) -> None:
        view = self.dashboard()
        view.not_now.click()
        self.assertTrue(view.first_run.isHidden())
        self.assertTrue(self.dashboard().first_run.isHidden())

    def test_while_the_first_crawl_runs_it_shows_progress(self) -> None:
        self.settings.discovery = True
        view = self.dashboard()
        self.assertTrue(view.start_button.isHidden())
        view.set_crawl_progress("weekly crawl: memory, in stock, page 3 of 45 (list 1 of 6)")
        self.assertIn("page 3 of 45", view.first_run_text.text())

    def test_gone_once_a_crawl_has_finished(self) -> None:
        crawl = self.db.start_crawl("gjirafa50", "weekly", iso(NOW), "{}")
        self.db.end_crawl(crawl, "done", True, iso(NOW), "{}")
        self.assertTrue(self.dashboard().first_run.isHidden())


class ReviewViewTests(ViewTest):
    def setUp(self) -> None:
        super().setUp()
        self.gpu = self.product("Kartelë grafike e panjohur 8GB", "unclassified", 99.0,
                                reason="looks like gpu but names no GPU chip")
        self.camera = self.product("Modul kamere Dell 5MP", "unclassified", 40.0,
                                   reason="the name does not say it is one of the tracked "
                                          "kinds of product")
        self.view = ReviewView(self.db, self.settings)
        self.view.refresh()

    def select(self, pid: int) -> None:
        for r in range(self.view.table.rowCount()):
            if self.view.table.item(r, 0).data(256) == pid:          # Qt.UserRole
                self.view.table.selectRow(r)

    def test_lists_what_waits_with_readable_reasons(self) -> None:
        self.assertEqual(self.view.table.rowCount(), 2)
        reasons = {self.view.table.item(r, 1).text() for r in range(2)}
        self.assertIn("looks like Graphics cards but names no GPU chip", reasons)
        self.assertEqual(self.view.summary.text(), "2 waiting · 0 set aside")

    def test_assign_moves_it_into_the_category(self) -> None:
        self.select(self.gpu)
        self.view.category.setCurrentIndex(self.view.category.findData("gpu"))
        self.view.assign_btn.click()
        self.assertEqual(self.view.table.rowCount(), 1)
        self.assertEqual(self.db.product(self.gpu)["category"], "gpu")

    def test_set_aside_and_bring_back(self) -> None:
        self.select(self.camera)
        self.view.aside_btn.click()
        self.assertEqual(self.view.summary.text(), "1 waiting · 1 set aside")
        self.view.which.setCurrentIndex(1)
        self.assertEqual(self.view.table.rowCount(), 1)
        self.assertEqual(self.view.aside_btn.text(), "Bring back")
        self.select(self.camera)
        self.view.aside_btn.click()
        self.assertEqual(self.db.review_count(), 2)


class CategoryFilterTests(ViewTest):
    def setUp(self) -> None:
        super().setUp()
        self.ddr5 = self.product("Memorie Kingston 32GB DDR5 6000MHz", "ram", 300.0,
                                 interface="DDR5-6000", capacity_gb=32)
        self.ddr4 = self.product("Memorie Corsair 16GB DDR4 3200MHz", "ram", 90.0,
                                 interface="DDR4-3200", capacity_gb=16)
        self.gone = self.product("Memorie Old 8GB DDR4", "ram", 40.0,
                                 interface="DDR4-2666", capacity_gb=8)
        self.db.update_discovered(self.gone, {"status": DELISTED})
        self.view = CategoryView(self.db, self.settings, "ram")
        self.view.refresh()

    def shown(self) -> set:
        return {s.id for s in self.view._visible}

    def test_generation_filter(self) -> None:
        combo = self.view.form
        self.assertEqual([combo.itemText(i) for i in range(combo.count())],
                         ["Any generation", "DDR4", "DDR5"])
        combo.setCurrentIndex(combo.findData("DDR5"))
        self.assertEqual(self.shown(), {self.ddr5})

    def test_no_longer_listed_only_on_request(self) -> None:
        self.assertEqual(self.shown(), {self.ddr5, self.ddr4})
        self.view.show_gone.setChecked(True)
        self.assertEqual(self.shown(), {self.ddr5, self.ddr4, self.gone})
        row = next(r for r in range(self.view.table.rowCount())
                   if self.view.table.item(r, 1).data(256) == self.gone)
        self.assertTrue(self.view.table.item(row, 1).font().italic())
        # Counts and the cheapest stay on what is listed.
        self.assertTrue(self.view.summary.text().startswith("2 products"))
        self.assertIn("at €90.00", self.view.summary.text())

    def test_refiltering_a_big_category_does_not_freeze(self) -> None:
        # Replacing the cells of a filled table cost a relayout per cell, which
        # grows with the rows: 200 products took 16 s, 500 several minutes.
        for i in range(200):
            pid = self.product(f"Kartelë grafike Test {i} RTX 5070 12GB GDDR7", "gpu",
                               capacity_gb=4 + i % 20)
            self.db.insert_prices([(pid, iso(NOW), 500.0 + i, "gjirafa50", i % 3 == 0)])
        view = CategoryView(self.db, self.settings, "gpu")
        view.resize(1300, 900)
        view.show()
        view.refresh()
        self.app.processEvents()
        started = time.perf_counter()
        view._apply_filters()
        self.app.processEvents()
        self.assertEqual(view.table.rowCount(), 200)
        self.assertLess(time.perf_counter() - started, 4.0)

    def test_gpu_chip_filter(self) -> None:
        self.product("Kartelë grafike MSI GeForce RTX 5070 12GB GDDR7", "gpu", 700.0)
        self.product("Kartelë grafike ASUS Radeon RX 9070 XT 16GB", "gpu", 800.0)
        view = CategoryView(self.db, self.settings, "gpu")
        view.refresh()
        self.assertEqual([view.form.itemText(i) for i in range(view.form.count())],
                         ["Any chip", "RTX 5070", "RX 9070 XT"])


class PollTimerTests(ViewTest):
    """A tick falling due during a long round used to start another round the
    moment it ended: four rounds in 20 minutes on a 10-minute interval."""

    def setUp(self) -> None:
        super().setUp()
        self.worker = FetchWorker(self.db.path, 600, False, self.settings)
        self.worker.start()
        self.addCleanup(self.worker.stop)

    def test_no_tick_is_due_while_a_round_runs(self) -> None:
        during = []
        self.worker._crawl = lambda: during.append(self.worker._timer.isActive()) or ""
        self.worker.poll()
        self.assertEqual(during, [False])

    def test_the_next_round_is_a_full_interval_after_one_ends(self) -> None:
        self.worker._crawl = lambda: time.sleep(1.5) or ""      # a long round
        self.worker.poll()
        self.assertTrue(self.worker._timer.isActive())
        self.assertGreater(self.worker._timer.remainingTime(), 599_000)

    def test_shutting_down_does_not_rearm_it(self) -> None:
        self.worker.cancel()
        self.worker.poll()
        self.assertFalse(self.worker._timer.isActive())


class MoveTests(ViewTest):
    """Changing your mind after review: from the category view (a product with
    a category) or the review view's set-aside list (one without)."""

    def setUp(self) -> None:
        super().setUp()
        self.module = self.product("Memorie RAM Kingston Fury Impact DDR4 16GB 3200MHz",
                                   "ram", 60.0)
        self.view = CategoryView(self.db, self.settings, "ram")
        self.view.refresh(keep_selection=False)

    def test_move_to_another_category_is_your_decision(self) -> None:
        self.view.table.clearSelection()
        self.assertFalse(self.view.move_btn.isEnabled())          # nothing selected
        self.view.select_product(self.module)
        self.assertTrue(self.view.move_btn.isEnabled())
        moved = []
        self.view.recategorised.connect(lambda: moved.append(True))
        self.assertEqual(self.view.move_selected("ram_sodimm"), 1)
        row = self.db.product(self.module)
        self.assertEqual((row["category"], row["reviewed"]), ("ram_sodimm", "assigned"))
        self.assertEqual(moved, [True])
        self.assertNotIn(self.module, [s.id for s in self.view._stats])   # left this list

    def test_set_aside_from_a_category(self) -> None:
        self.view.select_product(self.module)
        self.view.move_selected("ignored")
        row = self.db.product(self.module)
        self.assertEqual((row["category"], row["reviewed"]), ("unclassified", "ignored"))
        self.assertIn("was in Desktop RAM", row["review_reason"])
        self.assertEqual(self.db.review_count(), 0)              # not back in the queue

    def test_a_set_aside_can_be_put_in_a_category_from_review(self) -> None:
        self.view.select_product(self.module)
        self.view.move_selected("ignored")
        rv = ReviewView(self.db, self.settings)
        rv.which.setCurrentIndex(rv.which.findData("set_aside") if rv.which.findData("set_aside") >= 0
                                 else 1)
        rv.refresh()
        for r in range(rv.table.rowCount()):
            if rv.table.item(r, 0).data(256) == self.module:
                rv.table.selectRow(r)
        self.assertTrue(rv.assign_btn.isEnabled())
        rv.category.setCurrentIndex(rv.category.findData("ram_sodimm"))
        rv.assign_btn.click()
        row = self.db.product(self.module)
        self.assertEqual((row["category"], row["reviewed"]), ("ram_sodimm", "assigned"))


class CatchUpTests(ViewTest):
    """The app only crawls while open: the launch round runs whatever fell due
    while it was closed, instead of waiting a full interval for the timer."""

    def stale(self, kind: str, age) -> None:
        stamp = iso(datetime.now(timezone.utc) - age)
        cid = self.db.start_crawl("gjirafa50", kind, stamp, "{}")
        self.db.end_crawl(cid, "done", True, stamp, "{}")

    def launch_round(self) -> list:
        from unittest import mock
        from nandtrack import discovery
        self.settings.discovery = True
        started = []
        worker = FetchWorker(self.db.path, 600, False, self.settings)
        worker.start()
        self.addCleanup(worker.stop)
        with mock.patch.object(discovery.Crawler, "start", lambda c, kind: started.append(kind)), \
             mock.patch.object(discovery.Crawler, "run", lambda c, **kw: None), \
             mock.patch("nandtrack.fetcher.build_sources", lambda *a: []):
            deadline = time.monotonic() + 5            # the launch round fires at 1.2 s
            while not started and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.05)
        return started

    def test_a_day_old_daily_crawl_runs_at_launch(self) -> None:
        from datetime import timedelta
        self.stale("weekly", timedelta(days=3))
        self.stale("daily", timedelta(days=2))
        self.assertEqual(self.launch_round(), ["daily"])

    def test_a_week_old_weekly_crawl_runs_at_launch(self) -> None:
        from datetime import timedelta
        self.stale("weekly", timedelta(days=8))
        self.stale("daily", timedelta(hours=2))
        self.assertEqual(self.launch_round(), ["weekly"])

    def test_at_logon_the_first_round_waits_for_the_network(self) -> None:
        worker = FetchWorker(self.db.path, 600, False, self.settings, first_round_ms=60_000)
        self.assertEqual(worker._first_round_ms, 60_000)
        self.assertEqual(FetchWorker(self.db.path, 600, False)._first_round_ms, 1200)


class DelistingNoteTests(ViewTest):
    """Delisting that has stopped says so: in Settings at once, in the status
    bar from the second full crawl in a row."""

    def setUp(self) -> None:
        super().setUp()
        self.settings.track("gjirafa50", True)
        self.day = 0

    def full(self, repeats: int = 0, complete: bool = True, counted: bool = False) -> None:
        self.day += 7
        stamp = iso(NOW + timedelta(days=self.day))
        report = {"all/ram": {"complete": complete, "repeats": repeats},
                  "absent": 3 if counted else None}
        self.db.end_crawl(self.db.start_crawl("gjirafa50", "weekly", stamp, "{}"),
                          "done", complete, stamp, json.dumps(report))

    def daily(self) -> None:
        stamp = iso(NOW + timedelta(days=self.day, hours=20))
        self.db.end_crawl(self.db.start_crawl("gjirafa50", "daily", stamp, "{}"), "done", True,
                          stamp, json.dumps({"in_stock/ram": {"complete": True}}))

    def note(self) -> str:
        from nandtrack.ui.settings_view import SettingsView
        view = SettingsView(self.db, self.settings)
        self.assertEqual(view.delisting_note.isHidden(), not view.delisting_note.text())
        return view.delisting_note.text()

    def window(self):
        from unittest import mock
        from nandtrack.ui.main_window import MainWindow
        with mock.patch.object(MainWindow, "_start_fetching"):
            window = MainWindow(self.db, self.settings)
        self.addCleanup(window.deleteLater)
        window.tray.hide()
        window._clock.stop()
        return window

    def status(self) -> str:
        return self.window().status_text.text()

    def test_restoring_the_window_keeps_it_maximised(self) -> None:
        from PySide6.QtCore import Qt
        window = self.window()
        window.setWindowState(Qt.WindowMaximized | Qt.WindowMinimized)
        self.assertFalse(window.isVisible())
        window.restore()
        self.assertTrue(window.isVisible())
        self.assertEqual((window.isMaximized(), window.isMinimized()), (True, False))
        window.hide()

    def test_quiet_while_absences_are_counted(self) -> None:
        self.assertEqual(self.note(), "")
        self.full(counted=True)
        self.assertEqual(self.note(), "")

    def test_one_then_two_then_cleared(self) -> None:
        self.full(counted=True)
        self.full(repeats=4)
        self.daily()                             # says nothing either way
        self.assertIn("the last full crawl was", self.note())
        self.assertIn("4 products came up on two pages", self.note())
        self.assertNotIn("Delisting", self.status())
        self.full(complete=False)
        self.assertIn("the last 2 full crawls were", self.note())
        self.assertIn("not every list could be read in full", self.note())
        self.assertIn("Delisting paused at Gjirafa50 - see Settings", self.status())
        self.full(counted=True)
        self.assertEqual(self.note(), "")
        self.assertNotIn("Delisting", self.status())

    def test_a_shop_switched_off_is_not_mentioned(self) -> None:
        self.full(repeats=1)
        self.settings.track("gjirafa50", False)
        self.assertEqual(self.note(), "")


class AutostartTests(ViewTest):
    """Start with Windows: a value under HKCU's Run key. Tested on a scratch key."""

    KEY = r"Software\NANDTrack-tests\Run"

    def setUp(self) -> None:
        super().setUp()
        from nandtrack import autostart
        if not autostart.supported():
            self.skipTest("Windows only")
        self.autostart = autostart
        self.addCleanup(self._remove_scratch_key)

    def _remove_scratch_key(self) -> None:
        import winreg
        for key in (self.KEY, self.KEY.rsplit("\\", 1)[0]):   # Run, then its parent
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
            except OSError:
                pass                                  # never created

    def test_off_by_default(self) -> None:
        self.assertFalse(Settings().start_with_windows)

    def test_on_writes_a_minimised_command_off_removes_it(self) -> None:
        self.assertIsNone(self.autostart.registered(self.KEY))
        self.assertTrue(self.autostart.sync(True, self.KEY))
        cmd = self.autostart.registered(self.KEY)
        self.assertTrue(cmd.endswith(" --minimised"), cmd)
        self.assertIn("run.py", cmd)                    # from source; the .exe when frozen
        self.assertTrue(self.autostart.sync(False, self.KEY))
        self.assertIsNone(self.autostart.registered(self.KEY))
        self.assertTrue(self.autostart.sync(False, self.KEY))   # already off: fine

    def test_the_settings_checkbox_saves_and_registers(self) -> None:
        from unittest import mock
        from nandtrack.ui.settings_view import SettingsView
        calls = []
        with mock.patch.object(self.autostart, "sync", lambda on: calls.append(on) or True), \
             mock.patch.object(Settings, "save", lambda s: None):
            view = SettingsView(self.db, self.settings)
            self.assertFalse(view.autostart.isChecked())
            view.autostart.setChecked(True)
            view.autostart.setChecked(False)
        self.assertEqual(calls, [True, False])
        self.assertFalse(self.settings.start_with_windows)


if __name__ == "__main__":
    unittest.main()
