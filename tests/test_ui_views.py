"""The step 6 views: the first-run panel, the review list, the category filters.

Needs Qt: runs offscreen, and skips if PySide6 is not installed.
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import itertools
import ast
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QObject, Qt, Signal
    from PySide6.QtWidgets import QAbstractButton, QApplication, QHeaderView, QWidget
    from nandtrack import discovery, market, marketdata, review
    from nandtrack.config import Settings
    from nandtrack.db import DELISTED, Database, iso
    from nandtrack.ui.category import CategoryView
    from nandtrack.ui.dashboard import Dashboard
    from nandtrack.ui.review import ReviewView
    from nandtrack.ui.settings_view import SettingsView
    from nandtrack.ui.theme import stylesheet
    from nandtrack.fetcher import FetchWorker
except ImportError:                              # pragma: no cover
    QApplication = None

NOW = datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc)


def cell(table, row: int, col: int, role=0):
    """What a table shows there (role 0), or its data for another role."""
    return table.model().index(row, col).data(role)


if QApplication is not None:
    class FakeWatch(QObject):
        """Windows' word on the connection, said by the test. Nothing real is asked."""
        changed = Signal(bool)
        says = True

        def online(self):
            return self.says

        def say(self, online: bool) -> None:
            FakeWatch.says = online
            self.changed.emit(online)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class ViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))
        self.settings = Settings()
        self._ids = 0
        self.internet = [True]                   # what a try to connect finds
        FakeWatch.says = True
        for target, stand_in in (("net.reachable", lambda *a, **k: self.internet[0]),
                                 ("fetcher.NetWatch", FakeWatch)):
            patch = mock.patch(f"nandtrack.{target}", stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.delete_widgets)     # first in, so it runs last

    @staticmethod
    def delete_widgets() -> None:
        """Now, not at the next event loop: there is none here, and every widget
        still alive is restyled whenever a window opens."""
        from PySide6.QtCore import QEvent
        for widget in QApplication.topLevelWidgets():
            # The app's own views only: menus and popups go with their owners.
            if widget.parent() is None and type(widget).__module__.startswith("nandtrack."):
                widget.hide()
                widget.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def tearDown(self) -> None:
        self.db.close()

    def product(self, name: str, category: str, price: float = 0.0, shop: str = "gjirafa50",
                **extra) -> int:
        self._ids += 1
        pid = self.db.add_discovered({
            "shop": shop, "shop_id": str(self._ids), "sku": f"{shop}:{self._ids}",
            "name": name, "url": f"https://gjirafa50.com/p-{self._ids}", "category": category,
            "brand": extra.get("brand", ""), "capacity_gb": extra.get("capacity_gb"),
            "form_factor": extra.get("form_factor", ""), "interface": extra.get("interface", ""),
            "review_reason": extra.get("reason"), "seen": iso(NOW)})
        if price:
            self.db.insert_prices([(pid, iso(NOW), price, shop, True)])
        return pid


class FirstRunTests(ViewTest):
    def dashboard(self) -> "Dashboard":
        view = Dashboard(self.db, self.settings)
        view.refresh()
        return view

    def test_the_chart_opens_on_real_prices(self) -> None:
        view = self.dashboard()
        self.assertTrue(view._range_buttons["real"].isChecked())
        self.assertTrue(all(b.isHidden() for b in view._range_buttons.values()))
        self.assertIn("No real index yet", view.legend_note.text())
        self.assertEqual(view.chart._curves, {})             # nothing stands in for it
        for side in ("left", "bottom"):                      # ... nor numbers for nothing
            self.assertFalse(view.chart.plot.getAxis(side).style["showValues"])
        view.chart.set_series([("RAM", [(NOW, 100.0)])])
        for side in ("left", "bottom"):
            self.assertTrue(view.chart.plot.getAxis(side).style["showValues"])
        self.assertNotIn("ashed curve", view.first_run_text.text())

    def test_before_you_opt_in_it_offers_to_start(self) -> None:
        view = self.dashboard()
        self.assertFalse(view.first_run.isHidden())
        self.assertFalse(view.start_button.isHidden())
        self.assertIn("300 page loads", view.first_run_text.text())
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


class AlertThresholdTests(ViewTest):
    def test_a_new_alert_starts_at_the_threshold_from_settings(self) -> None:
        pid = self.product("Memorie RAM Kingston FURY Beast, 16GB DDR5", "ram", 100.0)
        view = CategoryView(self.db, self.settings, "ram")
        view.refresh()
        view.select_product(pid)
        self.settings.notify_threshold_pct = 12.0     # changed while the view is open
        with mock.patch("nandtrack.ui.category.ask_number",
                        side_effect=lambda *a: (a[3], True)) as dialog:     # accept as offered
            view.alert_btn.click()
        self.assertEqual(dialog.call_count, 1)
        self.assertEqual([(a["product_id"], a["threshold"]) for a in self.db.alerts(KOSOVO)],
                         [(pid, 12.0)])


class SettingsTakeEffectTests(ViewTest):
    """A setting that does nothing is worse than no setting."""

    def test_every_setting_is_read_outside_its_own_page(self) -> None:
        package = Path(__file__).resolve().parent.parent / "nandtrack"
        read = set()
        for path in package.rglob("*.py"):
            if path.name in ("settings_view.py", "config.py"):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) \
                        and ast.unparse(node.value).endswith("settings"):
                    read.add(node.attr)
                elif isinstance(node, ast.Call) and ast.unparse(node.func) == "getattr" \
                        and ast.unparse(node.args[0]).endswith("settings"):
                    read.add(node.args[1].value)
        # Read through a method of Settings: what stands for each.
        through = {"currency": "shown_money", "poll_minutes": "poll_seconds",
                   "discovery": "tracked_shops", "shops": "tracked_shops",
                   "collect_unseen": "unseen_shops", "country": "country_shown"}
        unread = [f for f in Settings.__dataclass_fields__
                  if f not in read and through.get(f) not in read]
        self.assertEqual(unread, [])

    def test_an_older_settings_file_with_removed_entries_loads(self) -> None:
        with mock.patch("nandtrack.config.config_path",
                        return_value=self.file({"theme": "light", "window_geometry": "x",
                                                "extra": {}, "poll_when_minimised": True})):
            self.assertEqual(Settings.load().theme, "light")

    def file(self, content: dict) -> Path:
        path = Path(tempfile.mkdtemp(dir=_HOME)) / "settings.json"
        path.write_text(json.dumps(content), encoding="utf-8")
        return path

    def test_market_index_off_drops_a_fetched_curve(self) -> None:
        self.addCleanup(market.set_monthly, {})
        for holds in marketdata.SERIES:
            self.db.replace_index(holds, marketdata.FEED,
                                  [("2026-10-01", 14.0), ("2026-11-01", 15.0)])
        self.settings.index_provider = marketdata.FEED
        marketdata.load_into_chart(self.db, self.settings)
        view = SettingsView(self.db, self.settings)
        fetched = market.monthly("DDR5")
        self.assertEqual(len(fetched), 2)

        view.index_provider.setCurrentIndex(view.index_provider.findData("off"))
        self.assertEqual(market.monthly("DDR5"), [])
        marketdata.load_into_chart(self.db, self.settings)          # the next start
        self.assertEqual(market.monthly("DDR5"), [])

        with mock.patch.object(marketdata, "fetch", side_effect=AssertionError):
            view.index_provider.setCurrentIndex(view.index_provider.findData(marketdata.FEED))
        self.assertEqual(market.monthly("DDR5"), fetched)

    def test_charts_open_in_applies_without_a_restart(self) -> None:
        view, page = CategoryView(self.db, self.settings, "ram"), SettingsView(self.db, self.settings)
        page.chart_mode.setCurrentIndex(page.chart_mode.findData("percent"))
        view.refresh()                                               # shown again
        self.assertEqual((view.mode.currentData(), view.chart._mode), ("percent", "percent"))
        view.mode.setCurrentIndex(view.mode.findData("price"))       # your pick for this view
        page.interval.setValue(45)                                   # some other setting
        view.refresh()
        self.assertEqual((view.mode.currentData(), view.chart._mode), ("price", "price"))

    def test_the_log_scale_is_kept_and_shared_by_every_chart(self) -> None:
        path = self.file({})
        with mock.patch("nandtrack.config.config_path", return_value=path):
            ram, gpu = (CategoryView(self.db, self.settings, c) for c in ("ram", "gpu"))
            ram.log_toggle.click()
            gpu.refresh()
            self.assertEqual((ram.chart._log, gpu.chart._log, gpu.log_toggle.isChecked()),
                             (True, True, True))
            again = CategoryView(self.db, Settings.load(), "ram")     # the next start
            self.assertEqual((again.log_toggle.isChecked(), again.chart._log), (True, True))
            gpu.log_toggle.click()
            self.assertFalse(Settings.load().log_scale)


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
        reasons = {self.view.table.item(r, 2).text() for r in range(2)}
        self.assertIn("looks like Graphics cards but names no GPU chip", reasons)
        self.assertEqual(self.view.summary.text(), "2 waiting · 0 set aside")

    def test_prices_sort_by_amount(self) -> None:
        for price in (1008.5, 0.0, 250.0):                           # 0: no price yet
            self.product(f"Produkt {price}", "unclassified", price, reason="unclear")
        up = ["—", "€40.00", "€99.00", "€250.00", "€1,008.50"]

        def shown() -> list:
            return [cell(self.view.table, r, 3) for r in range(self.view.table.rowCount())]
        self.view.refresh()
        self.view.table.sortByColumn(3, Qt.AscendingOrder)
        self.assertEqual(shown(), up)
        self.view.refresh()
        self.assertEqual(shown(), up, "the order outlives a refresh")
        self.view.table.sortByColumn(3, Qt.DescendingOrder)
        self.assertEqual(shown(), up[::-1])

    def test_assign_moves_it_into_the_category(self) -> None:
        self.select(self.gpu)
        self.view.category.setCurrentIndex(self.view.category.findData("gpu"))
        self.view.assign_btn.click()
        self.assertEqual(self.view.table.rowCount(), 1)
        self.assertEqual(self.db.product(self.gpu)["category"], "gpu")

    def test_placed_by_hand_in_laptop_ram_it_is_a_so_dimm(self) -> None:
        # The name never says so: only the photo on the shop's page did (2026-12-20).
        name = "RAM ADATA Premier 16GB DDR5 ECC, 4800MHz, modul 1x16GB"
        waiting = self.product(name, "unclassified", 279.5, reason="server or ECC memory")
        misfiled = self.product(name, "ram", 279.5, form_factor="DIMM")
        review.assign(self.db, [waiting], "ram_sodimm")
        review.recategorise(self.db, [misfiled], "ram_sodimm")
        self.assertEqual([self.db.product(p)["form_factor"] for p in (waiting, misfiled)],
                         ["SO-DIMM", "SO-DIMM"])
        review.recategorise(self.db, [misfiled], "ram")             # and back
        self.assertEqual(self.db.product(misfiled)["form_factor"], "DIMM")

    def test_set_aside_and_bring_back(self) -> None:
        self.select(self.camera)
        self.view.aside_btn.click()
        self.assertEqual(self.view.summary.text(), "1 waiting · 1 set aside")
        self.view.which.setCurrentIndex(1)
        self.assertEqual(self.view.table.rowCount(), 1)
        self.assertEqual(self.view.aside_btn.text(), "Bring back")
        self.select(self.camera)
        self.view.aside_btn.click()
        self.assertEqual(self.db.review_count(KOSOVO), 2)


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
        table = self.view.table
        row = next(r for r in range(table.model().rowCount())
                   if cell(table, r, 1, Qt.UserRole) == self.gone)
        self.assertTrue(cell(table, row, 1, Qt.FontRole).italic())
        self.assertFalse(cell(table, row, 4, Qt.FontRole).italic())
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
        self.assertEqual(view.table.model().rowCount(), 200)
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
        self.assertEqual(self.db.review_count(KOSOVO), 0)              # not back in the queue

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

    def test_a_crawl_the_pc_was_shut_down_on_is_replaced_at_launch(self) -> None:
        self.stale("weekly", timedelta(days=3))
        stamp = iso(datetime.now(timezone.utc) - timedelta(hours=14))
        self.db.start_crawl("gjirafa50", "daily", stamp, '{"step": 0, "page": 5}')
        run = []

        def crawl(crawler, **_):
            row = self.db.running_crawl("gjirafa50")
            run.append(row["stamp"])
            old = row["stamp"] == stamp
            self.db.end_crawl(row["id"], "abandoned" if old else "done", not old, stamp, "{}")
            return discovery.RunResult(row["id"], row["kind"], True, not old, 0, abandoned=old)
        self.settings.discovery = True
        worker = self.worker()
        with mock.patch.object(discovery.Crawler, "run", crawl), \
             mock.patch("nandtrack.fetcher.build_sources", lambda *a: []):
            worker.poll()
        self.assertEqual((len(run), run[0]), (2, stamp))         # both in the one round

    def worker(self) -> "FetchWorker":
        worker = FetchWorker(self.db.path, 3600, False, self.settings, first_round_ms=600_000)
        worker.start()
        self.addCleanup(worker.stop)
        return worker

    def test_every_launch_checks_the_live_prices(self) -> None:
        # Whenever the last check was: there is no schedule to have missed.
        self.db.set_meta("last_poll", iso(datetime.now(timezone.utc)))
        checks = []
        worker = FetchWorker(self.db.path, 3600, False, self.settings)
        worker.start()
        self.addCleanup(worker.stop)
        with mock.patch("nandtrack.fetcher.build_sources", lambda *a: checks.append(1) or []):
            deadline = time.monotonic() + 5
            while not checks and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.05)
        self.assertEqual(checks, [1])

    def test_offline_it_tries_again_soon_and_then_keeps_to_the_interval(self) -> None:
        class Source:
            name, error, offline = "pages", None, True
            def fetch(self, products): return []
            def describe(self): return "product pages"
        worker, source, errors = self.worker(), Source(), []
        worker.finished_cycle.connect(lambda _m, _l, error: errors.append(error))
        with mock.patch("nandtrack.fetcher.build_sources", lambda *a: [source]):
            self.internet[0] = False
            worker.poll()
            self.assertLessEqual(worker._timer.remainingTime(), 120_000)
            self.assertIn("no internet connection", errors[-1])
            self.internet[0], source.offline = True, False
            worker.poll()
        self.assertGreater(worker._timer.remainingTime(), 3_500_000)
        self.assertEqual(errors[-1], "")

    def test_one_shop_out_of_reach_does_not_hurry_the_others(self) -> None:
        self.settings.discovery = True
        outcomes = [("gjirafa50", None, discovery.RunResult(1, "daily", True, True, 60)),
                    ("foleja", None, discovery.RunResult(2, "daily", True, False, 1,
                                                         unreachable=True, offline=True))]
        worker = self.worker()
        with mock.patch("nandtrack.fetcher.build_sources", lambda *a: []), \
             mock.patch.object(discovery, "run_shops", lambda *a, **k: outcomes):
            worker.poll()
        self.assertGreater(worker._timer.remainingTime(), 3_500_000)

    def test_changing_a_setting_offline_keeps_the_short_wait(self) -> None:
        worker = self.worker()
        worker._connection_lost()
        worker.set_interval(1800)
        self.assertLessEqual(worker._timer.remainingTime(), 120_000)
        worker._connection_back()
        worker.set_interval(1800)
        self.assertGreater(worker._timer.remainingTime(), 1_700_000)

    def test_at_logon_the_first_round_waits_for_the_network(self) -> None:
        worker = FetchWorker(self.db.path, 600, False, self.settings, first_round_ms=60_000)
        self.assertEqual(worker._first_round_ms, 60_000)
        self.assertEqual(FetchWorker(self.db.path, 600, False)._first_round_ms, 1200)


class OutageTests(ViewTest):
    """No connection: one log line when it goes and one when it is back."""

    class Source:
        name, error, offline, visited = "pages", None, True, 0
        quotes: list = []

        def fetch(self, products):
            self.visited = 0 if self.offline else 4
            return self.quotes

        def describe(self):
            return "product pages"

    def setUp(self) -> None:
        super().setUp()
        self.worker = FetchWorker(self.db.path, 3600, False, self.settings, first_round_ms=10**8)
        self.worker.start()
        self.addCleanup(self.worker.stop)
        self.source, self.told, self.outcomes = self.Source(), [], []
        self.worker.connection_changed.connect(self.told.append)
        self.now = datetime(2026, 12, 22, 8, 13, tzinfo=timezone.utc)
        clock = mock.Mock(wraps=datetime)
        clock.now.side_effect = lambda tz=None: self.now
        for patch in (mock.patch("nandtrack.fetcher.build_sources",
                                 lambda *a: [self.source] if self.source else []),
                      mock.patch("nandtrack.fetcher.datetime", clock),
                      mock.patch.object(discovery, "run_shops", lambda *a, **k: self.outcomes)):
            patch.start()
            self.addCleanup(patch.stop)

    def round(self, minutes: float = 2) -> None:
        self.worker.poll()
        self.now += timedelta(minutes=minutes)

    def crawled(self, *shops) -> None:
        self.settings.discovery = True
        self.outcomes = [(shop, None, discovery.RunResult(
            1, "daily", True, not offline, requests, unreachable=offline, offline=offline))
            for shop, requests, offline in shops]

    def test_two_lines_for_an_hour_without_it(self) -> None:
        with self.assertLogs("nandtrack", "INFO") as said:
            self.internet[0] = False
            for _ in range(34):
                self.round()
                self.assertLessEqual(self.worker._timer.remainingTime(), 120_000)
            self.internet[0], self.source.offline = True, False
            self.round()
        self.assertEqual([line.split(":", 2)[2] for line in said.output],
                         ["no internet connection; trying again every 2 min",
                          "the internet connection is back after 1 h 8 min"])
        self.assertLess(max(map(len, said.output)), 100)
        self.assertEqual(self.told, ["2026-12-22T08:13:00+00:00", ""])
        self.assertGreater(self.worker._timer.remainingTime(), 3_500_000)

    def test_a_second_outage_is_told_again(self) -> None:
        with self.assertLogs("nandtrack", "INFO") as said:
            for offline in (True, False, False, True, True, False):
                self.internet[0], self.source.offline = not offline, offline
                self.round()
        self.assertEqual(len(said.output), 4)

    def test_lost_in_the_middle_of_a_crawl_it_is_lost(self) -> None:
        self.source = None
        self.internet[0] = False
        self.crawled(("gjirafa50", 30, True), ("foleja", 1, True))
        with self.assertLogs("nandtrack.fetcher", "WARNING") as said:
            self.round()
        self.assertEqual(len(said.output), 1)
        self.assertIn("no internet connection", said.output[0])
        self.assertLessEqual(self.worker._timer.remainingTime(), 120_000)

    def test_one_shop_out_of_reach_is_not_the_connection(self) -> None:
        self.source = None
        self.crawled(("gjirafa50", 60, False), ("foleja", 1, True))
        with self.assertLogs("nandtrack.fetcher", "WARNING") as said:
            self.round()
        self.assertEqual(len(said.output), 1)
        self.assertIn("a shop's address could not be reached", said.output[0])
        self.assertEqual(self.told, [])

    def test_a_failed_page_alone_is_never_the_connection(self) -> None:
        self.source = None
        self.internet[0] = True                          # it works: only the shop doesn't
        for outcome in (("gjirafa50", 1, True), ("gjirafa50", 9, True)):
            self.crawled(outcome)
            with self.assertLogs("nandtrack.fetcher", "WARNING") as said:
                self.round()
            self.assertIn("a shop's address could not be reached", said.output[0])
            self.assertGreater(self.worker._timer.remainingTime(), 3_500_000)
        self.outcomes[0][2].offline = False              # it timed out, or cut us off
        self.round()
        self.assertEqual(self.told, [])
        self.internet[0] = False                         # the same, and nothing else answers
        self.round()
        self.assertEqual(len(self.told), 1)

    def test_offline_no_shop_is_asked_for_anything(self) -> None:
        self.internet[0] = False
        self.round()
        with mock.patch.object(discovery, "run_shops") as crawl, \
                mock.patch.object(self.source, "fetch") as pages:
            self.round()
        self.assertEqual((crawl.call_count, pages.call_count), (0, 0))

    def test_back_the_same_round_checks_prices_and_crawls_on(self) -> None:
        self.internet[0] = False
        self.crawled(("gjirafa50", 1, True))
        self.round()
        self.internet[0], self.source.offline = True, False
        self.crawled(("gjirafa50", 60, False))
        with mock.patch.object(discovery, "run_shops", wraps=lambda *a, **k: self.outcomes) as crawl:
            self.round()
        self.assertEqual((self.told[-1], self.source.visited, crawl.call_count), ("", 4, 1))

    def test_a_crawl_asked_for_offline_is_kept_for_when_it_is_back(self) -> None:
        self.settings.discovery = True
        self.internet[0] = False
        self.round()
        self.worker.crawl_now()
        self.assertEqual(self.worker._force_crawl, ["gjirafa50"])
        self.internet[0], self.source = True, None
        with mock.patch.object(discovery, "run_shops", return_value=[]) as crawl:
            self.round()
        self.assertEqual(crawl.call_args.kwargs["force"], ["gjirafa50"])

    def test_windows_is_believed_only_after_a_try(self) -> None:
        self.internet[0] = True
        self.worker.doubt_connection()                   # Windows is wrong
        self.assertEqual(self.told, [])
        self.internet[0] = False
        with self.assertLogs("nandtrack.fetcher", "WARNING") as said:
            self.worker.doubt_connection()
            self.worker.doubt_connection()
        self.assertEqual((len(said.output), len(self.told)), (1, 1))
        self.assertLessEqual(self.worker._timer.remainingTime(), 120_000)

    def test_back_says_windows_a_little_early(self) -> None:
        self.internet[0] = False
        self.round()
        self.worker.expect_connection()                  # names are not found yet
        waits = []
        for _ in range(5):
            waits.append(self.worker._timer.interval() // 1000)
            self.worker.poll()
        self.assertEqual(waits, [3, 7, 15, 30, 120])
        self.internet[0] = True
        self.source.offline = False
        self.worker.expect_connection()
        self.assertEqual(self.told[-1], "")
        with mock.patch.object(self.worker, "poll") as poll:
            self.worker.expect_connection()              # nothing was lost: nothing to do
        self.assertFalse(poll.called)

    def test_a_starred_products_page_adds_no_lines_of_its_own(self) -> None:
        import requests
        from socket import gaierror
        from nandtrack import sources
        lost = requests.ConnectionError("Max retries exceeded " + "x" * 300)
        lost.__cause__ = gaierror(11001, "getaddrinfo failed")
        self.source = sources.HttpSource()
        self.source.config = {"retailer": "mine", "products": {
            "ssd": {"url": "https://example.com/ssd", "selector": "span"}}}
        product = {"id": 1, "sku": "ssd", "url": "", "watched": True, "shop": None,
                   "shop_id": None, "last_seen": None, "category": "nvme_ssd", "name": "SSD"}
        with mock.patch.object(self.source, "_ordered", lambda _p: [product]), \
             mock.patch("requests.get", side_effect=lost) as get, \
             self.assertLogs("nandtrack", "INFO") as said:
            self.internet[0] = False
            for _ in range(5):
                self.round()
        self.assertEqual(get.call_count, 1, "the later rounds try to connect first")
        self.assertEqual(len(said.output), 1, said.output)
        self.assertIn("no internet connection", said.output[0])

    def test_how_long_in_words(self) -> None:
        from nandtrack.fetcher import spell
        self.assertEqual([spell(s) for s in (-5, 40, 60, 3599, 3600, 4020, 86400, 183600)],
                         ["0 s", "40 s", "1 min", "59 min", "1 h", "1 h 7 min", "1 day",
                          "2 days 3 h"])


class ShutdownTests(ViewTest):
    """Quitting: the timer belongs to the worker's thread and is stopped there."""

    def setUp(self) -> None:
        super().setUp()
        from PySide6.QtCore import qInstallMessageHandler
        self.complaints = []
        before = qInstallMessageHandler(lambda _t, _c, text: self.complaints.append(text))
        self.addCleanup(qInstallMessageHandler, before)

    def controller(self, first_round_ms: int = 10**8):
        from nandtrack.fetcher import FetchController
        controller = FetchController(self.db.path, 3600, False, self.settings,
                                     first_round_ms=first_round_ms)
        self.where = {}
        close = Database.close

        def noted(db):
            if db is not self.db:
                self.where["closed"] = threading.get_ident()
            close(db)
        patch = mock.patch.object(Database, "close", noted)
        patch.start()
        self.addCleanup(patch.stop)
        return controller

    def started(self, controller) -> None:
        controller.start()
        end = time.monotonic() + 5
        while controller.worker._timer is None and time.monotonic() < end:
            time.sleep(0.01)
        self.assertIsNotNone(controller.worker._timer)

    def test_the_timer_is_stopped_in_its_own_thread(self) -> None:
        import gc
        controller = self.controller()
        self.started(controller)
        controller.shutdown()
        self.assertFalse(controller.thread.isRunning())
        self.assertIsNone(controller.worker._timer, "stop() ran before the thread ended")
        self.assertNotEqual(self.where.get("closed", threading.get_ident()),
                            threading.get_ident(), "the connection too, by its own thread")
        controller.shutdown()                            # aboutToQuit asks a second time
        controller.worker = None
        gc.collect()
        self.assertEqual([c for c in self.complaints if "another thread" in c], [])

    def test_quitting_at_once_after_the_start(self) -> None:
        controller = self.controller()
        controller.start()
        controller.shutdown()
        self.assertFalse(controller.thread.isRunning())
        self.assertIsNone(controller.worker._timer)

    def test_a_round_under_way_ends_first(self) -> None:
        controller = self.controller(first_round_ms=1)
        working, done = threading.Event(), []

        def crawl():
            working.set()
            controller.worker._cancel.wait(5)
            time.sleep(0.2)                              # the page it is on
            done.append(controller.worker._db is not None)
            return ""
        with mock.patch.object(controller.worker, "_crawl", crawl), \
             mock.patch("nandtrack.fetcher.build_sources", lambda *a: []):
            controller.start()
            self.assertTrue(working.wait(5))
            controller.shutdown()
        self.assertEqual(done, [True])
        self.assertFalse(controller.thread.isRunning())

    def test_a_page_that_never_answers_is_not_waited_for_or_killed(self) -> None:
        from nandtrack import fetcher
        controller = self.controller(first_round_ms=1)
        working, answer = threading.Event(), threading.Event()

        def crawl():
            working.set()
            answer.wait(10)
            return ""
        with mock.patch.object(controller.worker, "_crawl", crawl), \
             mock.patch("nandtrack.fetcher.build_sources", lambda *a: []), \
             mock.patch.object(fetcher, "left_running", []) as left:
            controller.start()
            self.assertTrue(working.wait(5))
            asked = time.monotonic()
            controller.shutdown(patience_ms=1000)
            controller.shutdown(patience_ms=1000)         # aboutToQuit: no second wait
            self.assertLess(time.monotonic() - asked, 1.9)
            self.assertTrue(controller.thread.isRunning(), "left alone, not killed")
            self.assertEqual(len(left), 1)
            answer.set()                                 # it does answer: it ends as usual
            self.assertTrue(controller.thread.wait(5000))
        self.assertIsNone(controller.worker._timer)

    def test_the_app_itself_quits_cleanly_with_a_page_awaited(self) -> None:
        import subprocess
        code = (
            "import sys, time\n"
            "from PySide6.QtCore import Qt, QTimer, qInstallMessageHandler\n"
            "from nandtrack import app, fetcher\n"
            "from nandtrack.ui.main_window import MainWindow, QApplication\n"
            "qInstallMessageHandler(lambda t, c, m: print('QT', m, flush=True))\n"
            "fetcher.build_sources = lambda *a: []\n"
            "fetcher.FetchWorker._crawl = lambda self: time.sleep(30) or ''\n"
            "end = fetcher.FetchController.shutdown\n"
            "fetcher.FetchController.shutdown = lambda self: end(self, 300)\n"
            "begin = MainWindow._start_fetching\n"
            "def start(self):\n"
            "    begin(self); QTimer.singleShot(1800, self._really_quit)\n"
            "    print('STYLE', QApplication.style().objectName(), "
            "[e.name for e in EFFECTS if QApplication.isEffectEnabled(e)], flush=True)\n"
            "MainWindow._start_fetching = start\n"
            "sys.argv = ['run.py']\n"
            "own = QApplication(sys.argv)\n"
            "EFFECTS = (Qt.UI_General, Qt.UI_AnimateCombo, Qt.UI_AnimateMenu, Qt.UI_AnimateTooltip)\n"
            "for effect in EFFECTS: own.setEffectEnabled(effect, True)\n"
            "sys.exit(app.main())\n")
        home = Path(tempfile.mkdtemp(dir=_HOME))
        env = {**os.environ, "NANDTRACK_HOME": str(home), "QT_QPA_PLATFORM": "offscreen",
               "PYTHONUTF8": "1",
               "QT_STYLE_OVERRIDE": "windows"}        # what this Windows would give it
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             cwd=str(Path(__file__).resolve().parent.parent), env=env, timeout=25)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        self.assertIn("STYLE fusion []", out.stdout)     # its own look, nothing sliding
        self.assertNotIn("hread", out.stdout)            # no complaint about any thread
        log = (home / "nandtrack.log").read_text(encoding="utf-8")
        self.assertIn("closing without waiting", log)
        self.assertIn("NANDTrack closed", log)


class TwoShopViewTests(ViewTest):
    """Gjirafa50 and Foleja side by side: every price says whose it is."""

    GPU = "Kartelë grafike Palit GeForce RTX 5070, 12GB GDDR7"

    def setUp(self) -> None:
        super().setUp()
        self.settings.track("gjirafa50", True)
        self.settings.track("foleja", True)
        self.mine = self.product(self.GPU, "gpu", 700.0)
        self.theirs = self.product(self.GPU, "gpu", 650.0, shop="foleja")

    def view(self) -> "CategoryView":
        view = CategoryView(self.db, self.settings, "gpu")
        view.refresh()
        return view

    def column(self, table, col: int) -> list:
        return sorted(cell(table, r, col) for r in range(table.model().rowCount()))

    def test_the_shop_column_and_filter(self) -> None:
        view = self.view()
        self.assertEqual(view.table.model().headerData(2, Qt.Horizontal), "Shop")
        self.assertEqual(self.column(view.table, 2), ["Foleja", "Gjirafa50"])
        self.assertEqual([view.shop.itemText(i) for i in range(view.shop.count())],
                         ["All shops", "Foleja", "Gjirafa50"])
        view.shop.setCurrentIndex(view.shop.findData("foleja"))
        self.assertEqual(self.column(view.table, 2), ["Foleja"])
        view.refresh()
        self.assertEqual(view.shop.currentData(), "foleja", "kept over a refresh")
        view._clear_filters()
        self.assertEqual(view.table.model().rowCount(), 2)

    def test_the_cheapest_names_its_shop(self) -> None:
        self.assertIn("€650.00 \u00b7 Foleja", self.view().summary.text())
        dash = Dashboard(self.db, self.settings)
        dash.refresh()
        foot = dash._cards["gpu"].foot.text().replace("\u00a0", " ")
        self.assertIn("cheapest €650 \u00b7 Foleja", foot)

    def test_a_shop_silent_for_over_a_week_is_not_the_cheapest(self) -> None:
        later = iso(NOW + timedelta(days=7, hours=1))
        self.db.insert_prices([(self.mine, later, 690.0, "gjirafa50", True)])
        self.assertIn("€690.00 \u00b7 Gjirafa50", self.view().summary.text())

    def test_the_same_name_at_two_shops_draws_two_lines(self) -> None:
        view = self.view()
        view.table.selectAll()
        self.assertEqual(sorted(view.chart._series),
                         [f"Foleja: {self.GPU}", f"Gjirafa50: {self.GPU}"])

    def test_one_you_added_has_no_shop(self) -> None:
        self.db.upsert_product({
            "sku": "mine", "name": "My RTX 5070", "category": "gpu", "brand": "X",
            "capacity_gb": 12, "form_factor": "", "interface": "", "baseline": 0,
            "surge_scale": 1.0, "custom": 1})
        self.assertIn("\u2014", self.column(self.view().table, 2))

    def test_the_review_list_says_which_shop(self) -> None:
        self.product("Kartelë grafike e panjohur", "unclassified", 9.0, shop="foleja", reason="x")
        view = ReviewView(self.db, self.settings)
        view.refresh()
        self.assertEqual(self.column(view.table, 1), ["Foleja"])
        view.search.setText("gjirafa")
        self.assertEqual(view.table.rowCount(), 0)

    # -- the index ---------------------------------------------------------
    def crawls(self, shop: str, *factors: float) -> None:
        ids = [self.product(f"{self.GPU} {shop} {i}", "gpu", shop=shop) for i in range(10)]
        for day, factor in enumerate(factors):
            stamp = iso(NOW + timedelta(days=day))
            crawl = self.db.start_crawl(shop, "daily", stamp, "{}")
            self.db.insert_prices([(pid, stamp, 100.0 * factor, shop, True) for pid in ids])
            self.db.end_crawl(crawl, "done", True, stamp, "{}")

    def test_shop_lines_are_offered_once_two_shops_have_an_index(self) -> None:
        self.crawls("gjirafa50", 1.0, 1.21)
        dash = Dashboard(self.db, self.settings)
        dash.refresh()
        self.assertTrue(dash.shop_row.isHidden())
        self.assertEqual(dash.index_title.text(), "Price index across Kosovo")

        self.crawls("foleja", 1.0, 1.0)
        dash.refresh()
        self.assertFalse(dash.shop_row.isHidden())
        self.assertEqual(dash.index_title.text(), "Price index across Kosovo")
        self.assertIn("Gjirafa50 and Foleja, each weighing the same", dash.legend_note.text())
        self.assertIn("indexes of what is in stock", dash.legend_note.text())
        self.assertAlmostEqual(dash.chart._series["Graphics cards"].ys[-1], 110.0)
        drawn = dash.chart._series
        self.assertFalse(drawn["Graphics cards, Foleja"].shown)

        dash._shop_buttons["foleja"].setChecked(True)
        self.assertEqual(drawn["Graphics cards, Foleja"].ys, [100.0, 100.0])
        self.assertTrue(drawn["Graphics cards, Foleja"].shown)
        self.assertFalse(drawn["Graphics cards, Gjirafa50"].shown)
        self.assertEqual(dash.chart.legend_names(), ["Graphics cards"])
        dash._shop_buttons["gjirafa50"].setChecked(True)
        self.assertTrue(drawn["Graphics cards, Gjirafa50"].shown)
        self.assertAlmostEqual(drawn["Graphics cards, Gjirafa50"].ys[-1], 121.0)

    # -- settings ----------------------------------------------------------
    def test_each_shop_has_its_switch_and_last_crawl(self) -> None:
        from nandtrack.ui.settings_view import SettingsView
        settings = Settings()
        view = SettingsView(self.db, settings)
        self.assertEqual({k: b.isChecked() for k, b in view.shop_boxes.items()},
                         {"gjirafa50": False, "foleja": False, "anhoch": False})
        self.assertFalse(view.crawl_button.isEnabled())
        view.shop_boxes["foleja"].setChecked(True)
        self.assertEqual(settings.tracked_shops(), ["foleja"])
        self.assertEqual(Settings.load().tracked_shops(), ["foleja"])
        self.assertTrue(view.crawl_button.isEnabled())
        self.assertIn("Not crawled yet", view.shop_status["foleja"].text())
        self.assertEqual(view.shop_status["gjirafa50"].text(), "Never crawled.")
        self.crawls("foleja", 1.0)
        view.refresh_crawl_status()
        self.assertIn("Last crawl: daily", view.shop_status["foleja"].text())
        Settings().save()

    def test_the_first_run_panel_gives_each_shops_cost(self) -> None:
        dash = Dashboard(self.db, self.settings)
        dash.refresh()
        self.assertIn("Gjirafa50 about 300 page loads over 16 minutes and "
                      "Foleja about 50 page loads", dash.first_run_text.text())

    def test_the_window_names_the_shops_switched_on(self) -> None:
        from unittest import mock
        from nandtrack.ui.main_window import MainWindow
        with mock.patch.object(MainWindow, "_start_fetching"):
            window = MainWindow(self.db, self.settings)
        self.addCleanup(window.deleteLater)
        window.tray.hide()
        window._clock.stop()
        window.fetcher = mock.Mock()
        self.assertTrue(window.windowTitle().endswith("from Gjirafa50 and Foleja"))
        window.settings_view.shop_boxes["foleja"].setChecked(False)
        self.assertTrue(window.windowTitle().endswith("from Gjirafa50"))
        self.assertEqual(window.shops_text.text(), "real prices from Gjirafa50")
        Settings().save()


class ReadoutTests(ViewTest):
    """The crosshair's readout is whole wherever the pointer is, and leaves the names be."""

    def chart(self, width: int, height: int, lines: int) -> "PriceChart":
        from nandtrack.ui.charts import PriceChart, Series
        chart = PriceChart()
        self.addCleanup(chart.deleteLater)
        chart.resize(width, height)
        chart.show()
        chart.set_series([Series(
            f"Kartelë grafike Gigabyte GeForce RTX 507{i} EAGLE OC, 12GB GDDR7",
            [(NOW + timedelta(days=d), 700.0 + 40 * i + d) for d in range(10)])
            for i in range(lines)])
        QApplication.processEvents()
        return chart

    def sweep(self, chart) -> list:
        """The readout's place in the chart, over the whole plot."""
        from PySide6.QtCore import QPointF, QRectF
        view = chart.plot.getPlotItem().vb
        area, seen = view.sceneBoundingRect(), []
        for i in range(1, 20):
            for j in range(1, 12):
                chart._on_move(QPointF(area.left() + area.width() * i / 20,
                                       area.top() + area.height() * j / 12))
                self.assertNotEqual(chart.readout.isVisible(), chart.tall_readout.isVisible())
                if chart.tall_readout.isVisible():
                    box = QRectF(chart.tall_readout.geometry())
                else:                    # not the item's own scene rect: right only once painted
                    box = QRectF(view.mapViewToScene(chart.readout.pos()),
                                 chart.readout.textItem.boundingRect().size())
                    self.assertTrue(area.adjusted(-2, -2, 2, 2).contains(box))
                    box.translate(chart.plot.x(), chart.plot.y())
                seen.append(box)
        return seen

    def test_with_room_it_is_beside_the_names(self) -> None:
        for lines in (1, 3, 10):
            chart = self.chart(1100, 600, lines)
            for box in self.sweep(chart):
                self.assertFalse(box.intersects(chart._key.geometry()))

    def test_it_covers_half_of_the_plot_at_most(self) -> None:
        for size in ((460, 215), (460, 300), (460, 440), (700, 215), (1100, 215), (1100, 600)):
            for lines in (1, 3, 10):
                with self.subTest(size=size, lines=lines):
                    chart = self.chart(*size, lines)
                    area = chart.plot.getPlotItem().vb.sceneBoundingRect()
                    for box in self.sweep(chart):
                        covered = box.width() * min(box.height(), area.height())
                        self.assertLessEqual(covered, 0.52 * area.width() * area.height())
                    said = chart.readout.textItem.toPlainText().splitlines()[1:]
                    if said[-1].startswith("+"):
                        self.assertEqual(said[-1], f"+{lines - len(said) + 1} more")
                        self.assertEqual((size[0] < 1100, lines), (True, 10), "there was room")
                    else:
                        self.assertEqual(len(said), lines)

    def test_with_too_many_lines_it_has_those_nearest_to_the_pointer(self) -> None:
        from PySide6.QtCore import QPointF
        from nandtrack.ui.charts import Series
        for how in ("price", "percent", "log"):
            chart = self.chart(460, 300, 10)
            if how == "percent":                        # each from its own first price
                chart.set_series([Series(f"Gigabyte GeForce RTX 507{i} EAGLE OC, 12GB", [
                    (NOW + timedelta(days=d), 700.0 * (1 + 0.04 * i * d / 9)) for d in range(10)])
                    for i in range(10)])
                chart.set_mode("percent")
            elif how == "log":
                chart.set_series([Series(f"Gigabyte GeForce RTX 507{i} EAGLE OC, 12GB", [
                    (NOW + timedelta(days=d), 30.0 * 1.7 ** i) for d in range(10)])
                    for i in range(10)])
                chart.set_log(True)
            QApplication.processEvents()
            view, seen = chart.plot.getPlotItem().vb, set()
            area, x = view.sceneBoundingRect(), (NOW + timedelta(days=9)).timestamp()
            height = {i: view.mapViewToScene(QPointF(0, chart._curves[name].getData()[1][-1])).y()
                      for i, name in enumerate(chart._series)}
            across = view.mapViewToScene(QPointF(x, 0)).x()
            for k in range(1, 20):
                with self.subTest(how=how, k=k):
                    at = area.top() + area.height() * k / 20
                    chart._on_move(QPointF(across, at))
                    said = chart.readout.textItem.toPlainText().splitlines()[1:]
                    rows = [int(re.search(r"507(\d)", line)[1]) for line in said[:-1]]
                    self.assertEqual(said[-1], f"+{10 - len(rows)} more")
                    self.assertEqual(rows, sorted(rows), "in their usual order")
                    self.assertLessEqual(max(abs(height[i] - at) for i in rows),
                                         min(abs(height[i] - at) for i in range(10)
                                             if i not in rows) + 0.01)
                    seen.add(tuple(rows))
            self.assertGreater(len(seen), 3)

    def test_a_low_and_wide_chart_has_it_whole_over_the_names(self) -> None:
        from PySide6.QtCore import QEvent, QRectF
        chart = self.chart(1100, 215, 10)
        for box in self.sweep(chart):
            self.assertTrue(QRectF(chart.rect()).contains(box), box)
        self.assertTrue(chart.tall_readout.isVisible())
        said = chart.tall_readout.text()
        self.assertEqual(len(said.splitlines()), 11)
        self.assertEqual(said, chart.readout.textItem.toPlainText())
        self.assertGreaterEqual(chart.tall_readout.width(), chart.tall_readout.sizeHint().width())
        chart.leaveEvent(QEvent(QEvent.Type.Leave))
        self.assertFalse(chart.tall_readout.isVisible() or chart.readout.isVisible())


class WindowTest(ViewTest):
    """The whole window, with nothing fetched."""

    def window(self):
        from nandtrack.ui.main_window import MainWindow
        with mock.patch.object(MainWindow, "_start_fetching"):
            window = MainWindow(self.db, self.settings)
        window.tray.hide()
        window._clock.stop()
        window.show()
        return window

    def two_shops(self) -> None:
        for shop in ("gjirafa50", "foleja"):
            self.settings.track(shop, True)
            ids = [self.product(f"Kartelë grafike MSI GeForce RTX 5070 {shop} {i}", "gpu",
                                shop=shop) for i in range(10)]
            for day, price in enumerate((700.0, 812.5)):
                stamp = iso(NOW + timedelta(days=day))
                crawl = self.db.start_crawl(shop, "daily", stamp, "{}")
                self.db.insert_prices([(pid, stamp, price, shop, True) for pid in ids])
                self.db.end_crawl(crawl, "done", True, stamp, "{}")

    def monthly_prices(self) -> None:
        """Two months of them, so that every range has a button."""
        self.addCleanup(market.set_monthly, {})
        market.set_monthly({holds: [(date(2026, 10, 1), 14.0), (date(2026, 11, 1), 15.0)]
                            for holds in marketdata.SERIES})


class FirstDayTests(WindowTest):
    """A card says in words that there is nothing to compare yet, and shows no dash."""

    def crawled(self, shop: str, day: float, ids=None, complete: bool = True) -> list:
        ids = ids or [self.product(f"Kartelë grafike MSI GeForce RTX 5070 {shop} {i}", "gpu",
                                   shop=shop) for i in range(10)]
        stamp = iso(NOW + timedelta(days=day))
        crawl = self.db.start_crawl(shop, "daily", stamp, "{}")
        self.db.insert_prices([(pid, stamp, 700.0 + 7 * day, shop, True) for pid in ids])
        if complete:
            self.db.end_crawl(crawl, "done", True, stamp, "{}")
        return ids

    def card(self):
        board = Dashboard(self.db, self.settings)
        board.refresh()
        self.board = board
        return board._cards["gpu"]

    def says(self, card) -> tuple:
        """(what it says instead of figures, the figures), "" for what is hidden."""
        def text(label) -> str:
            return "" if label.isHidden() else label.text()
        self.assertEqual(card.value.isHidden(), card.since.isHidden())
        for label in (card.value, card.pill, card.waiting):
            self.assertNotIn("\u2014", text(label))
        return text(card.waiting), text(card.value)

    def test_before_during_and_after_the_first_crawl(self) -> None:
        self.assertEqual(self.says(self.card()), ("No prices yet.", ""))
        ids = self.crawled("gjirafa50", 0, complete=False)
        self.assertEqual(self.says(self.card()),
                         ("Prices saved. Changes appear once two crawls are complete.", ""))
        self.db.end_crawl(1, "done", True, iso(NOW), "{}")
        self.assertEqual(self.says(self.card()),
                         ("First prices saved. Changes appear after the next crawl.", ""))
        self.crawled("gjirafa50", 1, ids)
        self.assertEqual(self.says(self.card()), ("", "+1.0%"))

    def test_two_shops_first_crawls_are_not_a_change(self) -> None:
        self.settings.track("foleja", True)
        self.crawled("gjirafa50", 0)
        ids = self.crawled("foleja", 1)          # one switched on the day after the other
        card = self.card()
        self.assertEqual(self.says(card),
                         ("First prices saved. Changes appear after the next crawl.", ""))
        self.assertEqual(card.spark._values, [])
        self.crawled("foleja", 2, ids)
        self.assertEqual(self.says(self.card())[0], "")

    def test_the_seven_day_change_shows_once_there_is_one(self) -> None:
        ids = self.crawled("gjirafa50", 0)
        self.crawled("gjirafa50", 1, ids)
        self.assertTrue(self.card().pill.isHidden())
        for day in range(2, 9):
            self.crawled("gjirafa50", day, ids)
        card = self.card()
        self.assertFalse(card.pill.isHidden())
        self.assertIn("7d", card.pill.text())

    def test_the_bill_leaves_out_a_change_it_does_not_know(self) -> None:
        self.crawled("gjirafa50", 0, [self.product(name, category) for name, category in (
            ("Memorie Kingston FURY, DDR5, 32GB (2x16GB), 6000MHz, DIMM", "ram"),
            ("SSD Samsung 990 PRO, 2TB, M.2 NVMe, PCIe 4.0", "nvme_ssd"),
            ("Kartelë grafike MSI GeForce RTX 5070, 12GB GDDR7", "gpu"))])
        self.card()
        self.assertIn("2,100", self.board.basket.value.text())
        self.assertNotIn("30 days", self.board.basket.foot.text())
        self.assertIn("RTX 5070", self.board.basket.foot.text())


class ShopPageTests(WindowTest):
    """Open shop page wherever products are listed, as the review list has it:
    a button for the one product selected, and double-click in the categories
    and the watchlist. The movers' double-click keeps opening the category."""

    def setUp(self) -> None:
        super().setUp()
        self.ids = []
        today = datetime.now(timezone.utc)           # a 7-day change is judged from now
        for i in range(3):
            pid = self.product(f"Kartelë grafike MSI GeForce RTX 5070 {i}", "gpu")
            self.ids.append(pid)
            for days, price in ((8, 700.0 + 10 * i), (0, 730.0 + 30 * i)):
                stamp = iso(today - timedelta(days=days))
                crawl = self.db.start_crawl("gjirafa50", "daily", stamp, "{}")
                self.db.insert_prices([(pid, stamp, price, "gjirafa50", True)])
                self.db.end_crawl(crawl, "done", True, stamp, "{}")
        self.settings.track("gjirafa50", True)
        self.db.set_watched(self.ids[1], True)
        self.main = self.window()
        self.opened = []
        patch = mock.patch("nandtrack.ui.widgets.QDesktopServices.openUrl",
                           side_effect=lambda url: self.opened.append(url.toString()) or True)
        patch.start()
        self.addCleanup(patch.stop)

    def url(self, pid: int) -> str:
        return self.db.product(pid)["url"]

    def view(self, key: str):
        self.main.show_view(key)
        self.app.processEvents()
        return self.main._views[key]

    def double_click(self, view, row: int, col: int) -> None:
        from PySide6.QtTest import QTest
        # As a mouse does it: an item view takes a double-click only on the row
        # it saw pressed, and QTest.mouseDClick sends no press of its own.
        where = view.table.visualRect(view.model.index(row, col)).center()
        QTest.mouseClick(view.table.viewport(), Qt.LeftButton, Qt.NoModifier, where)
        QTest.mouseDClick(view.table.viewport(), Qt.LeftButton, Qt.NoModifier, where)

    def test_a_category_opens_the_selected_products_page(self) -> None:
        view = self.view("gpu")
        view._select_ids([])
        view.table.clearSelection()
        self.assertFalse(view.open_btn.isEnabled())
        view._select_ids([self.ids[2]])
        self.assertTrue(view.open_btn.isEnabled())
        view.open_btn.click()
        self.assertEqual(self.opened, [self.url(self.ids[2])])
        view._select_ids(self.ids[:2])                   # several: which one?
        self.assertFalse(view.open_btn.isEnabled())

    def test_double_click_opens_it_but_not_on_the_star(self) -> None:
        view = self.view("gpu")
        row = next(r for r, s in enumerate(view.model.rows) if s.id == self.ids[0])
        self.double_click(view, row, 1)
        self.assertEqual(self.opened, [self.url(self.ids[0])])
        self.double_click(view, row, 0)                  # the star toggles; no page
        self.assertEqual(len(self.opened), 1)

    def test_no_page_no_button(self) -> None:
        self.db.update_discovered(self.ids[0], {"url": ""})
        view = self.view("gpu")
        view._select_ids([self.ids[0]])
        self.assertFalse(view.open_btn.isEnabled())
        row = next(r for r, s in enumerate(view.model.rows) if s.id == self.ids[0])
        self.double_click(view, row, 1)
        self.assertEqual(self.opened, [])

    def test_the_watchlist_opens_it_too(self) -> None:
        view = self.view("watchlist")
        self.assertEqual([s.id for s in view.model.rows], [self.ids[1]])
        view._select_ids([self.ids[1]])
        view.open_btn.click()
        self.double_click(view, 0, 2)
        self.assertEqual(self.opened, [self.url(self.ids[1])] * 2)

    def test_the_movers_open_it_and_double_click_still_shows_the_category(self) -> None:
        board = self.view("dashboard")
        self.assertGreater(board.movers.rowCount(), 0)
        self.assertFalse(board.mover_page_btn.isEnabled())
        board.movers.selectRow(0)
        pid = int(board.movers.item(0, 0).data(Qt.UserRole))
        self.assertTrue(board.mover_page_btn.isEnabled())
        board.mover_page_btn.click()
        self.assertEqual(self.opened, [self.url(pid)])
        shown = []
        board.open_product.connect(shown.append)
        board.movers.cellDoubleClicked.emit(0, 0)
        self.assertEqual((shown, len(self.opened)), ([pid], 1))


class StockMarkTests(WindowTest):
    """The out-of-stock mark is drawn, not a character: neither font has U+2298,
    and the one Windows borrowed drew a 6-pixel smudge."""

    def setUp(self) -> None:
        super().setUp()
        self.ids = [self.product(f"Kartelë grafike MSI GeForce RTX 5070 {i}", "gpu")
                    for i in range(4)]
        crawl = self.db.start_crawl("gjirafa50", "daily", iso(NOW), "{}")
        # Five figures, so that the prices and not the header set the column's width.
        self.db.insert_prices([(pid, iso(NOW), 12000.0 + i, "gjirafa50", i % 2 == 0)
                               for i, pid in enumerate(self.ids)])
        self.db.end_crawl(crawl, "done", True, iso(NOW), "{}")
        self.settings.track("gjirafa50", True)

    @staticmethod
    def stamp(scale: float, offset: float):
        """The mark painted at `offset` on an image of `scale`: its ink, as
        (x, y, rgba) relative to the top-left of the ink."""
        from PySide6.QtGui import QImage, QPainter
        from nandtrack.ui.widgets import paint_stock_mark
        image = QImage(round(40 * scale), round(40 * scale), QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(scale)
        image.fill(0)
        painter = QPainter(image)
        # Smooth scaling on: then only putting it on whole pixels keeps it sharp.
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.translate(offset, offset / 3)
        paint_stock_mark(painter, 5.3, 17.7, "#8996A8")
        painter.end()
        ink = [(x, y, image.pixel(x, y)) for y in range(image.height())
               for x in range(image.width()) if image.pixel(x, y) >> 24]
        left, top = min(p[0] for p in ink), min(p[1] for p in ink)
        return {(x - left, y - top, c) for x, y, c in ink}

    def test_it_is_put_on_whole_pixels_at_any_scaling(self) -> None:
        for scale, size in ((1.0, 12), (1.25, 15), (1.5, 18), (2.0, 24)):
            with self.subTest(scale=scale):
                first = self.stamp(scale, 0.0)
                self.assertEqual(max(p[0] for p in first) + 1, size)
                self.assertEqual(max(p[1] for p in first) + 1, size)
                for offset in (0.17, 0.5, 0.71, 3.33):
                    self.assertEqual(self.stamp(scale, offset), first, offset)   # never resampled
                # The ring's wall, across its middle row: two solid pixels at least,
                # where the borrowed glyph's was one, half-covered.
                solid = sorted(x for x, y, c in first if y == size // 2 and (c >> 24) >= 200)
                self.assertGreaterEqual(len([x for x in solid if x < size // 3]), 2)

    def test_the_price_is_text_and_the_mark_is_drawn_beside_it(self) -> None:
        from PySide6.QtGui import QFontMetrics
        from nandtrack.ui.category import OUT_OF_STOCK_ROLE, PRICE_COLUMN
        from nandtrack.ui.widgets import num_font
        main = self.window()
        main.resize(1700, 700)
        main.show_view("gpu")
        view = main._views["gpu"]
        view.table.clearSelection()
        for _ in range(4):
            self.app.processEvents()
        image = view.table.viewport().grab().toImage()
        x0 = view.table.columnViewportPosition(PRICE_COLUMN)
        for row, stat in enumerate(view.model.rows):
            index = view.model.index(row, PRICE_COLUMN)
            self.assertNotIn("\u2298", index.data())
            self.assertEqual(index.data(OUT_OF_STOCK_ROLE), stat.in_stock is False)
            rect = view.table.visualRect(index)
            width = QFontMetrics(num_font(10)).horizontalAdvance(index.data())
            room = view.table.columnWidth(PRICE_COLUMN)
            back = image.pixelColor(x0 + 1, rect.center().y())
            # left of the price, where the mark goes
            strip = [image.pixelColor(x, y) for y in range(rect.top() + 2, rect.bottom() - 1)
                     for x in range(x0 + 2, x0 + room - width - 12)]
            inked = sum(c != back for c in strip)
            if stat.in_stock is False:
                self.assertGreater(inked, 20, stat.name)
            else:
                self.assertEqual(inked, 0, stat.name)

    def test_a_column_sized_to_its_prices_has_room_for_the_mark(self) -> None:
        from nandtrack.ui.category import PRICE_COLUMN, PriceDelegate
        from nandtrack.ui.widgets import STOCK_MARK_SIZE
        main = self.window()
        main.show_view("gpu")
        view = main._views["gpu"]
        from PySide6.QtWidgets import QStyledItemDelegate
        ours = view.table.itemDelegateForColumn(PRICE_COLUMN)
        plain = QStyledItemDelegate(view.table)          # what the price alone needs
        view.table.setItemDelegateForColumn(PRICE_COLUMN, plain)
        alone = max(view.table.sizeHintForIndex(view.model.index(r, PRICE_COLUMN)).width()
                    for r in range(view.model.rowCount()))
        view.table.setItemDelegateForColumn(PRICE_COLUMN, ours)
        self.assertGreaterEqual(view.table.columnWidth(PRICE_COLUMN),
                                alone + STOCK_MARK_SIZE + PriceDelegate.GAP)

    def test_the_legend_draws_it_in_the_labels_ink(self) -> None:
        from PySide6.QtGui import QPalette
        main = self.window()
        main.show_view("gpu")
        legend = main._views["gpu"].stock_legend
        for theme in ("dark", "light"):
            main.apply_theme(theme)
            self.app.processEvents()
            ink = legend._ink_of.palette().color(QPalette.WindowText)
            image = legend.grab().toImage()
            colours = {image.pixelColor(x, y).rgb() for y in range(image.height())
                       for x in range(image.width())}
            self.assertIn(ink.rgb(), colours, theme)


class NumberFontTests(WindowTest):
    """One list of families for the numbers, and the first that is installed is
    what is drawn. num_font() asked for the first alone: on a PC without it,
    Windows chose Courier New for the tables and Tahoma for the hover box."""

    FIGURES = "\u20ac1,234.56 \u22120.3% +12.0% ~99.8 \u2014"

    def first_installed(self) -> str:
        from PySide6.QtGui import QFontDatabase
        from nandtrack.ui.theme import NUM_FAMILIES
        installed = set(QFontDatabase.families())
        return next((f for f in NUM_FAMILIES if f in installed), "none of the list")

    def drawn_with(self, font) -> set:
        """The families that really draw the figures, not the one asked for."""
        from PySide6.QtGui import QTextLayout
        layout = QTextLayout(self.FIGURES, font)
        layout.beginLayout()
        layout.createLine()
        layout.endLayout()
        return {run.rawFont().familyName() for run in layout.glyphRuns()}

    def test_the_number_font_is_always_one_of_its_own_list(self) -> None:
        from PySide6.QtGui import QFont, QFontInfo
        from nandtrack.ui.theme import NUM_FAMILIES
        from nandtrack.ui.widgets import num_font
        for size in (9, 10, 13):
            for weight in (QFont.Normal, QFont.DemiBold):
                with self.subTest(size=size, weight=weight):
                    font = num_font(size, weight)
                    self.assertIn(QFontInfo(font).family(), NUM_FAMILIES)
                    self.assertEqual(QFontInfo(font).family(), self.first_installed())
                    self.assertEqual(self.drawn_with(font), {self.first_installed()})
                    self.assertTrue(QFontInfo(font).fixedPitch())

    def test_a_family_that_is_not_installed_is_passed_over(self) -> None:
        # Whatever this PC has: Cascadia Mono comes with Windows Terminal.
        from PySide6.QtGui import QFontInfo
        from nandtrack.ui import widgets
        real = self.first_installed()
        with mock.patch.object(widgets, "NUM_FAMILIES", ("No Such Font", "Nor This One", real)):
            self.assertEqual(QFontInfo(widgets.num_font(10)).family(), real)

    def test_every_number_in_the_app_is_in_it(self) -> None:
        self.two_shops()
        self.product("Memorie RAM Foo 16GB", "unclassified", 50.0, reason="no DDR generation")
        main = self.window()
        for key in ("review", "gpu", "dashboard"):
            main.show_view(key)
        self.app.processEvents()
        gpu, review, board = (main._views[k] for k in ("gpu", "review", "dashboard"))
        fonts = {f"gpu column {c}": gpu.model.index(0, c).data(Qt.FontRole) for c in range(4, 8)}
        fonts["review price"] = review.table.item(0, 3).font()
        fonts["hover box"] = gpu.chart.readout.textItem.font()
        fonts["dashboard hover box"] = board.chart.readout.textItem.font()
        fonts["memory bill"] = board.basket.value.font()
        for name, card in board._cards.items():
            fonts[f"{name} card"] = card.value.font()
        for where, font in fonts.items():
            self.assertEqual(self.drawn_with(font), {self.first_installed()}, where)

    def test_no_font_is_asked_for_by_one_name(self) -> None:
        """The same mistake anywhere else: a family named outside the shared lists."""
        root = Path(__file__).resolve().parent.parent / "nandtrack"
        for path in root.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call):
                    name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                    self.assertNotEqual(name, "setFamily", f"{path.name}:{node.lineno}")
                    if name == "QFont":
                        self.assertEqual(node.args, [], f"{path.name}:{node.lineno}")

    def test_the_hover_box_stays_inside_a_narrow_plot(self) -> None:
        from PySide6.QtCore import QPointF, QRectF
        from nandtrack.ui.charts import PriceChart
        when = [NOW, NOW + timedelta(days=4)]
        for width in (340, 420, 700):
            with self.subTest(width=width):
                chart = PriceChart("dark")
                self.addCleanup(chart.deleteLater)
                chart.set_money_formatter(self.settings.money_for(KOSOVO))
                chart.resize(width, 320)
                chart.show()
                chart.set_series([
                    ("Kartelë grafike NVIDIA RTX PRO 6000 Blackwell Server Edition 96GB",
                     [(t, 42268.0, False) for t in when], "#F2994A"),
                    ("Kartelë grafike MSI GeForce RTX 5070 Ventus 2X OC 12GB",
                     [(t, 700.0, True) for t in when], "#6C8CFF")])
                for _ in range(4):
                    self.app.processEvents()
                plot = chart.plot.getPlotItem().vb.sceneBoundingRect()
                item = chart.readout.textItem
                for i in range(1, 20):
                    chart._on_move(QPointF(plot.left() + plot.width() * i / 20, plot.center().y()))
                    self.assertTrue(chart.readout.isVisible())
                    box = QRectF(item.mapToScene(item.boundingRect().topLeft()),
                                 item.boundingRect().size())
                    self.assertGreaterEqual(box.left(), plot.left() - 1)
                    self.assertLessEqual(box.right(), plot.right() + 1)
                lines = item.toPlainText().splitlines()
                self.assertIn("\u20ac42,268.00  out of stock", lines[1])   # never the price
                self.assertIn("MSI", lines[2])
                self.assertIn("5070" if width > 340 else "\u20ac700.00", lines[2])
                name = lines[2].split("  \u20ac")[0]
                self.assertLessEqual(len(name), 34)
                if width == 700:                          # with room, as much as ever
                    self.assertGreater(len(name), 25)


class LongNameTests(WindowTest):
    """A product's name is cut where it has no room, and nothing else is; no two come
    to look the same; the pointer shows it whole."""

    LONGEST = ("Kartë grafike ASUS Prime Radeon RX 9060 XT OC 16GB GDDR6 (PRIME-RX9060XT-O16G), "
               "PCIe 5.0, 1x HDMI 2.1b, 2x DisplayPort 2.1a, e zezë")
    XFX = "Kartë grafike XFX Swift AMD Radeon RX 9070XT, 16GB GDDR6, PCI Express 5.0, "

    def setUp(self) -> None:
        super().setUp()
        self.ids = [self.product(self.XFX + "e bardhë", "gpu", 1023.5),
                    self.product(self.XFX + "e zezë", "gpu", 1021.5),
                    self.product(self.LONGEST, "gpu", 960.0),
                    self.product(self.LONGEST, "gpu", 955.25, shop="foleja")]
        self.main = self.window()
        self.main.show_view("gpu")
        self.view = self.main._views["gpu"]
        self.at(1040, 640)

    def at(self, width: int, height: int) -> None:
        self.main.resize(width, height)
        self.settle()

    def settle(self) -> None:
        for _ in range(6):
            self.app.processEvents()

    def pick(self, *ids) -> list:
        self.view._select_ids(list(ids))
        self.settle()
        return self.legend()

    def legend(self) -> list:
        """[(shown, tooltip, its place in the chart)] of its names."""
        import html
        import re
        return [(html.unescape(re.sub("<[^>]+>", "", entry.text())).removeprefix("\u25cf "),
                 entry.toolTip(), entry.geometry().translated(self.view.chart._key.pos()))
                for entry in self.view.chart._key.names if entry.isVisible()]

    def plot(self):
        return self.view.chart.plot.getPlotItem().vb.sceneBoundingRect()

    def test_the_header_cuts_the_name_and_never_the_price(self) -> None:
        label = self.view.summary
        end = " at \u20ac955.25 \u00b7 Foleja"
        for width in (1040, 1360, 1040, 1900):
            with self.subTest(width=width):
                self.at(width, 860)
                line = label.text().splitlines()[1]
                self.assertTrue(line.startswith("cheapest available: "), line)
                self.assertTrue(line.endswith(end), line)
                self.assertLessEqual(label.fontMetrics().horizontalAdvance(line),
                                     label.contentsRect().width())
                whole = f"cheapest available: {self.LONGEST}{end}"
                self.assertEqual(label.toolTip(), "" if line == whole else self.LONGEST)
                self.assertEqual(line == whole, width == 1900)

    def test_the_names_stay_in_the_chart_and_are_told_apart(self) -> None:
        self.pick(*self.ids[:2])
        for width, height in ((1040, 640), (1360, 860), (1040, 640)):
            with self.subTest(width=width):
                self.at(width, height)                    # the window alone, nothing picked
                entries = self.legend()
                self.assertIn("bardhë", " ".join(e[0] for e in entries))
                self.assertIn("zezë", " ".join(e[0] for e in entries))
                self.assertEqual({e[1] for e in entries} - {""},
                                 {self.XFX + "e bardhë", self.XFX + "e zezë"}
                                 if width == 1040 else set())
                self.assertLessEqual(max(e[2].right() for e in entries), self.view.chart.width())

    def test_the_legend_names_each_shop_in_full(self) -> None:
        texts = [e[0] for e in self.pick(*self.ids[2:])]
        self.assertEqual(sorted(t.split(": ")[0] for t in texts), ["Foleja", "Gjirafa50"])
        self.assertFalse(any("(2)" in t for t in texts), texts)

    def test_a_name_comes_back_whole_when_there_is_room(self) -> None:
        self.assertIn("\u2026", self.pick(self.ids[0])[0][0])
        self.at(2400, 860)
        shown, tip, _ = self.legend()[0]
        self.assertEqual((shown, tip), (self.XFX + "e bardhë", ""))

    def tip_at(self, label) -> str:
        """What the pointer brings up, asked the way Windows does."""
        from PySide6.QtCore import QEvent, QPoint
        from PySide6.QtGui import QHelpEvent
        from PySide6.QtWidgets import QToolTip
        self.addCleanup(QToolTip.hideText)
        chart, at = self.view.chart, label.rect().center()
        self.assertIs(chart.childAt(label.mapTo(chart, at)), label, "something lies over it")
        self.app.sendEvent(label, QHelpEvent(QEvent.ToolTip, QPoint(at), label.mapToGlobal(at)))
        return QToolTip.text()

    def test_the_pointer_on_a_cut_name_shows_it_whole(self) -> None:
        entries = self.pick(*self.ids)
        self.assertEqual(len(entries), 4)
        for label, (shown, tip, _) in zip(self.view.chart._key.names, entries):
            self.assertIn("\u2026", shown)
            self.assertEqual(self.tip_at(label), tip)
            self.assertIn(self.LONGEST if "ASUS" in shown else self.XFX, tip)

    def test_four_rows_at_most_and_the_last_says_how_many_more(self) -> None:
        import html
        key = self.view.chart._key
        for size in ((1040, 640), (1360, 860), (1900, 860)):
            self.at(*size)
            for count in (1, 3, 4, 5, 10):
                with self.subTest(size=size, count=count):
                    ids = self.with_more(8)[:count]
                    shown = self.pick(*ids)
                    rows = {e[2].top() for e in shown}
                    left = count - len(shown)
                    self.assertEqual(key.more.isVisible(), left > 0)
                    if left:
                        rows.add(key.more.y() + key.y())
                        self.assertEqual(key.more.text(), f"+{left} more")
                        self.assertEqual(key.more.y() + key.y(), max(rows), "in the last row")
                        tip = self.tip_at(key.more)
                        whole = [str(s.label) for s in self.view.chart._series.values()]
                        self.assertEqual([html.escape(name) in tip for name in whole],
                                         [False] * len(shown) + [True] * left)
                        for name in list(self.view.chart._series.values())[len(shown):]:
                            self.assertIn(name.colour, tip)
                    self.assertLessEqual(len(rows), 4)
                    self.assertEqual(sorted(rows), [20 * n for n in range(len(rows))])
                    self.assertEqual(key.height(), 20 * len(rows))
                    self.assertEqual(len({e[0] for e in shown}), len(shown))
                    boxes = [e[2] for e in shown] + [key.more.geometry()] * (left > 0)
                    for i, box in enumerate(boxes):
                        self.assertTrue(key.rect().contains(box))
                        self.assertFalse(any(box.intersects(b) for b in boxes[i + 1:]))

    def test_names_that_differ_only_in_the_middle_are_told_apart(self) -> None:
        from nandtrack.ui.names import Label, shorten
        names = ["Kartelë grafike Gigabyte GeForce RTX 5070 Ti WINDFORCE OC SFF 16GB GDDR7, PCI "
                 f"Express 5.0 x16, 1x HDMI 2.1b, versioni {tell}, 3x DisplayPort 2.1b, me tre "
                 "ventilatorë, e zezë" for tell in "AB"]
        for room in range(55, 85, 5):
            alone = [shorten([Label("", name)], lambda _, text: len(text) <= room)[0]
                     for name in names]
            self.assertEqual(alone[0], alone[1], "or this shows nothing")
        ids = [self.product(name, "gpu", 800.0 + n) for n, name in enumerate(names)]
        self.view.refresh()
        shown = [e[0] for e in self.pick(*ids)]
        self.assertTrue(all("\u2026" in name for name in shown), shown)
        self.assertNotEqual(shown[0], shown[1])

    def test_short_names_share_a_row(self) -> None:
        short = [self.product(f"MSI RTX 50{n}0 8GB", "gpu", 300.0 + n) for n in range(5, 8)]
        self.view.refresh()
        self.at(1360, 860)
        self.assertEqual({e[2].top() for e in self.pick(*short)}, {0})
        self.assertEqual(len(self.legend()), 3)

    def test_a_name_is_drawn_whole_in_its_place(self) -> None:
        """Measured as the label itself would, or its last letter could be cut."""
        for size in ((1040, 640), (1360, 860)):
            self.at(*size)
            self.pick(*self.with_more(8))
            key = self.view.chart._key
            for label in [n for n in key.names if n.isVisible()] + [key.more]:
                self.assertLessEqual(label.sizeHint().width(), label.width(), label.text())
                self.assertLessEqual(label.sizeHint().height(), label.height())

    def test_ten_names_leave_the_lines_room_on_the_smallest_screen(self) -> None:
        """1920x1080 at 175 %: what is left of the window there."""
        self.main.setMinimumSize(100, 100)
        self.at(1095, 536)
        self.pick(*self.with_more(8))
        self.assertGreaterEqual(self.plot().height(), 180)
        self.assertLessEqual(self.view.minimumSizeHint().width(), self.view.width())

    def test_the_plot_is_never_low_and_the_page_scrolls_instead(self) -> None:
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QPushButton
        self.main.setMinimumSize(100, 100)
        ids, area = self.with_more(8), self.view.scroll
        buttons = [b for b in self.view._chart_panel.findChildren(QPushButton)
                   if b.text() in ("Save chart", "Export data")]
        self.assertEqual(len(buttons), 2)
        for size in ((1360, 860), (1040, 640), (1095, 536), (1040, 400)):
            self.at(*size)
            across = None
            for count in (1, 3, 10, 1):                  # and back
                with self.subTest(size=size, count=count):
                    self.pick(*ids[:count])
                    self.assertGreaterEqual(self.plot().height(), 180)
                    self.assertGreaterEqual(self.view.chart._key.height(), 20 * min(count, 3))
                    bar = area.verticalScrollBar()
                    if size == (1360, 860):
                        self.assertEqual(bar.maximum(), 0)
                    elif count == 10:
                        self.assertGreater(bar.maximum(), 0)
                    self.assertEqual(area.horizontalScrollBar().maximum(), 0)
                    # Beside its bar the page is as wide as without.
                    across = across or self.view._panels.width()
                    self.assertEqual(self.view._panels.width(), across)
                    bar.setValue(bar.maximum())
                    for button in buttons:
                        self.assertTrue(area.viewport().rect().contains(
                            QRect(button.mapTo(area.viewport(), QPoint()), button.size())))
                    bar.setValue(0)

    def test_the_names_never_hold_the_chart_wide(self) -> None:
        self.at(1900, 860)
        wide = self.view.chart.minimumSizeHint().width()
        self.pick(*self.with_more(8))
        self.assertEqual(self.view.chart.minimumSizeHint().width(), wide)

    def test_the_saved_picture_has_every_name(self) -> None:
        from PySide6.QtGui import QImage
        from nandtrack import paths
        chart, path = self.view.chart, paths.data_dir() / "names.png"
        self.addCleanup(path.unlink, missing_ok=True)
        for count in (1, 3, 10):
            with self.subTest(count=count):
                shown = self.pick(*self.with_more(8)[:count])
                self.assertTrue(chart.save_png(str(path)))
                image, ratio = QImage(str(path)), chart.devicePixelRatioF()
                top = image.height() / ratio - chart.plot.height()
                self.assertGreaterEqual(top, 20 * count)       # each on its own row here
                self.assertLess(len(shown), 11 if count < 10 else count)
                ground = image.pixelColor(0, 0)
                for s, row in zip(chart._series.values(), range(count)):
                    band = [image.pixelColor(x, round((row * 20 + dy) * ratio))
                            for x in range(1, round(12 * ratio)) for dy in range(4, 17)]
                    self.assertIn(s.colour.lower(), {c.name() for c in band}, f"row {row}")
                self.assertNotEqual(ground.name(), "#000000")
                self.assertEqual(self.legend(), shown, "the one on the screen is left alone")

    def with_more(self, count: int) -> list:
        more = [self.product(f"{self.XFX}model {n}", "gpu", 900.0 + n) for n in range(count)]
        self.view.refresh()
        return self.ids[:2] + more

    def test_the_hover_box_tells_the_names_apart_and_keeps_shop_and_price(self) -> None:
        import re
        from PySide6.QtCore import QPointF
        self.pick(*self.ids)
        chart, plot = self.view.chart, self.plot()
        chart._on_move(QPointF(plot.center().x(), plot.bottom() - 6))
        lines = chart.readout.textItem.toPlainText().splitlines()[1:]
        self.assertEqual(len(lines), 4)
        found = [re.fullmatch(r"(Gjirafa50|Foleja): (.+)  (\u20ac[\d,.]+)", line) for line in lines]
        self.assertTrue(all(found), lines)
        self.assertEqual({m[3] for m in found},
                         {"\u20ac1,023.50", "\u20ac1,021.50", "\u20ac960.00", "\u20ac955.25"})
        self.assertEqual(len({(m[1], m[2]) for m in found}), 4, lines)
        self.assertFalse(any("Gjirafa50" in m[2] or "Foleja" in m[2] for m in found))
        by_price = {m[3]: m[2] for m in found}
        self.assertIn("bardhë", by_price["\u20ac1,023.50"])
        self.assertIn("zezë", by_price["\u20ac1,021.50"])

    def test_the_hover_box_keeps_the_shop_when_the_name_has_almost_no_room(self) -> None:
        from PySide6.QtCore import QPointF
        from nandtrack.ui.charts import PriceChart, Series
        chart = PriceChart()
        self.addCleanup(chart.deleteLater)
        chart.set_money_formatter(self.settings.money_for(KOSOVO))
        chart.resize(400, 320)                            # a little narrower than it gets
        chart.show()
        name = "Memorie G.Skill Ripjaws M5 RGB, DDR5, 32 GB, 6000 MHz, CL30, F5-6000J3040F16GX2-"
        chart.set_series([Series(name + end, [(NOW, 42268.0, False)], lead="Gjirafa50: ")
                          for end in ("RM5RK", "RM5RW")])
        self.settle()
        plot = chart.plot.getPlotItem().vb.sceneBoundingRect()
        chart._on_move(QPointF(plot.center().x(), plot.bottom() - 6))
        for line, end in zip(chart.readout.textItem.toPlainText().splitlines()[1:],
                             ("RM5RK", "RM5RW")):
            self.assertRegex(line, f"^Gjirafa50: \u2026.*{end}  \u20ac42,268.00  out of stock$")
        self.assertLessEqual(chart.readout.textItem.boundingRect().width(), plot.width() + 1)


class TableNameTests(WindowTest):
    """The tables draw a short name and hold the full one."""

    XFX = "Kartelë grafike XFX Swift AMD Radeon RX 9070XT, 16GB GDDR6, PCI Express 5.0, e zezë"

    def setUp(self) -> None:
        super().setUp()
        self.ids = [self.product(self.XFX.replace("XFX", f"{maker} {n:03}"), "gpu", 500.0 + n,
                                 brand=maker)
                    for n in range(150) for maker in ("XFX", "Asus")]
        self.main = self.window()
        self.main.resize(1360, 860)
        self.main.show_view("gpu")
        self.view = self.main._views["gpu"]
        self.settle()

    def settle(self) -> None:
        for _ in range(6):
            self.app.processEvents()

    def counted(self, act) -> int:
        """How many names are worked out for it, painting included."""
        from nandtrack.ui import widgets
        with mock.patch.object(widgets, "brief", side_effect=widgets.brief) as brief:
            act()
            self.settle()
        return brief.call_count

    @staticmethod
    def drawn(table, row: int, column: int):
        from PySide6.QtWidgets import QStyleOptionViewItem
        option = QStyleOptionViewItem()
        table.initViewItemOption(option)
        index = table.model().index(row, column)
        option.rect = table.visualRect(index)
        table.itemDelegateForIndex(index).initStyleOption(option, index)
        return option

    def test_the_repeated_words_go_and_the_core_stays(self) -> None:
        from PySide6.QtWidgets import QStyle
        for width in (1040, 1360, 1900):
            self.main.resize(width, 860)
            self.settle()
            for row in range(8):
                option = self.drawn(self.view.table, row, 1)
                name = self.view.model.rows[row].name
                maker, number = name.split()[2:4]
                if width < 1900:
                    self.assertTrue(option.text.startswith(f"\u2026{maker}"), option.text)
                    self.assertIn("16GB" if width == 1360 else "RX 9070XT", option.text)
                # Qt has nothing left to cut off the end.
                room = option.widget.style().subElementRect(
                    QStyle.SE_ItemViewItemText, option, option.widget).width()
                self.assertEqual(option.fontMetrics.elidedText(
                    option.text, Qt.ElideRight, room), option.text)

    def test_only_the_rows_in_view_are_worked_out_and_once(self) -> None:
        table = self.view.table
        in_view = table.viewport().height() // table.rowHeight(0) + 2
        self.assertLess(in_view, 40)
        self.assertLessEqual(self.counted(lambda: table.sortByColumn(4, Qt.AscendingOrder)), in_view)
        self.assertLessEqual(self.counted(lambda: table.sortByColumn(4, Qt.DescendingOrder)), in_view)
        for again in (self.view.refresh, table.viewport().update,
                      lambda: self.main.apply_theme("light"),
                      lambda: table.sortByColumn(4, Qt.AscendingOrder),
                      lambda: self.main.resize(1360, 820)):
            self.assertEqual(self.counted(again), 0)
        self.assertLessEqual(self.counted(lambda: self.main.resize(1700, 820)), in_view)

        def type_in() -> None:
            self.view.search.setText("asus")
            self.view._apply_filters()
        self.assertLessEqual(self.counted(type_in), in_view)
        self.assertEqual(len(self.view.model.rows), 150)

    def test_the_names_kept_do_not_pile_up(self) -> None:
        delegate = self.view.table.itemDelegateForColumn(1)
        with mock.patch.object(type(delegate), "KEPT", 30):
            bar = self.view.table.verticalScrollBar()
            for page in range(8):
                bar.setValue(page * bar.pageStep())
                self.settle()
            self.assertLessEqual(len(delegate._texts), 30)

    def test_sorting_searching_export_and_a_screen_reader_have_the_full_name(self) -> None:
        import csv
        import tempfile
        view = self.view
        view.table.sortByColumn(1, Qt.AscendingOrder)
        names = [s.name for s in view.model.rows]
        # Not assertEqual: working out how 300 names differ takes it minutes.
        self.assertTrue(names == sorted(names))
        self.assertTrue([view.model.index(r, 1).data() for r in range(300)] == names)
        for word, found in (("kartelë grafike", 300), ("pci express 5.0", 300), ("xfx 007", 1)):
            view.search.setText(word)
            view._apply_filters()
            self.assertEqual(len(view.model.rows), found, word)
        view._select_rows([0])
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "out.csv")
            with mock.patch("nandtrack.ui.category.QFileDialog.getSaveFileName",
                            return_value=(path, "")):
                view._export_csv()
            with open(path, encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))
        self.assertEqual({row[1] for row in rows[1:]}, {view.model.rows[0].name})

    def test_alike_names_are_not_numbered(self) -> None:
        twins = [self.product(self.XFX.replace("16GB GDDR6", spelled), "sata_ssd", 9.0)
                 for spelled in ("16GB GDDR6", "16GB, GDDR6")]
        self.main.show_view("sata_ssd")
        self.settle()
        view = self.main._views["sata_ssd"]
        self.assertEqual({s.id for s in view.model.rows}, set(twins))
        self.assertFalse(any("(2)" in self.drawn(view.table, r, 1).text for r in (0, 1)))

    def test_the_pointer_shows_the_full_name(self) -> None:
        tip = self.view.model.index(0, 1).data(Qt.ToolTipRole)
        self.assertEqual(tip.splitlines()[0], self.view.model.rows[0].name)

    def test_the_price_stays_in_view_beside_a_wider_name(self) -> None:
        from nandtrack.ui.category import NAME_GOOD_WIDTH, NAME_MIN_WIDTH, PRICE_COLUMN
        table = self.view.table
        for width in range(1040, 2200, 40):
            self.main.resize(width, 860)
            self.settle()
            name = table.columnWidth(1)
            self.assertGreaterEqual(name, NAME_MIN_WIDTH)
            if width == 1360:                             # as the window opens
                self.assertGreater(name, NAME_MIN_WIDTH + 40)
            if name > NAME_MIN_WIDTH:
                price = table.columnViewportPosition(PRICE_COLUMN) + table.columnWidth(PRICE_COLUMN)
                self.assertLessEqual(price, table.viewport().width(), width)
        self.assertGreater(name, NAME_GOOD_WIDTH)

    def test_the_movers_and_the_watchlist_line(self) -> None:
        import re
        from nandtrack.ui.dashboard import WATCH_NAME_MOST
        today = datetime.now(timezone.utc)           # a 7-day change is judged from now
        for days, price in ((8, 900.0), (0, 1400.0)):
            stamp = iso(today - timedelta(days=days))
            crawl = self.db.start_crawl("gjirafa50", "daily", stamp, "{}")
            self.db.insert_prices([(pid, stamp, price, "gjirafa50", True)
                                   for pid in self.ids[:6]])
            self.db.end_crawl(crawl, "done", True, stamp, "{}")
        there = self.product(self.XFX, "gpu", 700.0, shop="foleja")
        here = self.product(self.XFX, "gpu", 700.0)
        other = self.product(self.XFX.replace("e zezë", "e bardhë"), "gpu", 700.0)
        for pid in (there, here, other):
            self.db.set_watched(pid, True)
        self.main.show_view("dashboard")
        self.settle()
        board = self.main.dashboard
        self.assertEqual(board.movers.rowCount(), 6)
        for row in range(board.movers.rowCount()):
            full = board.movers.item(row, 0)
            self.assertTrue(full.text().startswith("Kartelë grafike "))
            self.assertEqual(full.toolTip().splitlines()[0], full.text())
            said = self.drawn(board.movers, row, 0).text
            self.assertRegex(said, "^(XFX|Asus) .*16GB")
            self.assertNotRegex(said, "[\u2026,]$")
        line = board.watch_note.text()
        names = re.split(", (?=\u2026)", line.removeprefix("On your watchlist: "))
        self.assertEqual(len(names), 3, line)
        self.assertLessEqual(max(map(len, names)), WATCH_NAME_MOST)
        self.assertEqual(len(set(names)), 3, line)
        self.assertEqual(sum("(Foleja)" in n for n in names), 1, line)
        self.assertEqual(sum("(Gjirafa50)" in n for n in names), 1, line)
        self.assertEqual(sum("bardhë" in n for n in names), 1, line)
        self.assertEqual(board.watch_note.toolTip().count(self.XFX[:-6]), 3)


class StarTests(WindowTest):
    """The watchlist star is drawn, like the out-of-stock mark, and the whole of
    its cell takes the click."""

    def setUp(self) -> None:
        super().setUp()
        self.ids = [self.product(f"Kartelë grafike MSI GeForce RTX 5070 {i}", "gpu", 700.0 + i)
                    for i in range(4)]
        self.db.set_watched(self.ids[2], True)
        self.main = self.window()
        self.main.show_view("gpu")
        self.view = self.main._views["gpu"]
        for _ in range(4):
            self.app.processEvents()

    @staticmethod
    def stamp(scale: float, filled: bool, offset: float = 0.0) -> dict:
        """Its ink, as {(x, y): alpha} from the ink's own top-left corner."""
        from PySide6.QtGui import QImage, QPainter
        from nandtrack.ui.widgets import paint_star
        image = QImage(round(40 * scale), round(40 * scale), QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(scale)
        image.fill(0)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.translate(offset, offset / 3)
        paint_star(painter, 5.3, 17.7, "#E8C547", filled)
        painter.end()
        ink = {(x, y): image.pixel(x, y) >> 24 for y in range(image.height())
               for x in range(image.width()) if image.pixel(x, y) >> 24}
        left, top = min(x for x, _ in ink), min(y for _, y in ink)
        return {(x - left, y - top): a for (x, y), a in ink.items()}

    def test_filled_and_hollow_differ_in_the_middle_and_only_there(self) -> None:
        for scale in (1.0, 1.25, 1.5, 2.0):
            with self.subTest(scale=scale):
                full, hollow = self.stamp(scale, True), self.stamp(scale, False)
                across = max(x for x, _ in full) + 1
                self.assertGreaterEqual(across, round(15 * scale))
                self.assertEqual(across, max(x for x, _ in hollow) + 1)     # the same outline
                self.assertEqual(max(y for _, y in full), max(y for _, y in hollow))
                solid = sum(a >= 250 for a in full.values())
                gap = sum(hollow.get(at, 0) < 40 for at, a in full.items() if a >= 250)
                self.assertGreater(gap / solid, 0.2, "the hollow one is open inside")
                for offset in (0.17, 0.5, 3.33):                            # never resampled
                    self.assertEqual(self.stamp(scale, True, offset), full)
                    self.assertEqual(self.stamp(scale, False, offset), hollow)

    def test_the_whole_cell_takes_the_click(self) -> None:
        from PySide6.QtTest import QTest
        table = self.view.table
        cell = table.visualRect(self.view.model.index(1, 0))
        self.assertGreaterEqual(cell.width(), 30)
        self.assertGreaterEqual(cell.height(), 30)
        for corner in (cell.topLeft(), cell.topRight(), cell.bottomLeft(), cell.bottomRight(),
                       cell.center()):
            before = {s.id for s in self.view.model.rows if s.watched}
            QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, corner)
            after = {s.id for s in self.view.model.rows if s.watched}
            self.assertEqual(len(before ^ after), 1, corner)

    def test_each_row_shows_its_state_in_both_themes_selected_or_not(self) -> None:
        from PySide6.QtGui import QColor
        for theme in ("dark", "light"):
            self.main.apply_theme(theme)
            for picked in ([], self.ids):
                self.view.table.clearSelection()
                if picked:
                    self.view._select_ids(picked)
                for _ in range(4):
                    self.app.processEvents()
                image = self.view.table.viewport().grab().toImage()
                for row, stat in enumerate(self.view.model.rows):
                    index = self.view.model.index(row, 0)
                    middle = self.view.table.visualRect(index).center()
                    ink = QColor(index.data(Qt.ForegroundRole).color())
                    inked = image.pixelColor(middle).rgb() == ink.rgb()
                    self.assertEqual(inked, stat.watched, (theme, bool(picked), stat.name))

    def test_its_colours_stand_out_on_every_row(self) -> None:
        from nandtrack.ui.theme import palette

        def light(colour) -> float:
            parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = [p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
            return 0.2126 * r + 0.7152 * g + 0.0722 * b

        for theme in ("dark", "light"):
            self.settings.theme = theme
            for stat in self.view.model.rows:
                ink = self.view.model._ink(stat, 0)
                for ground in ("panel", "panel_hi", "select"):
                    low, high = sorted((light(ink), light(palette(theme)[ground])))
                    self.assertGreaterEqual((high + 0.05) / (low + 0.05), 3.0,
                                            (theme, ground, stat.watched))

    def test_the_followed_come_first_and_a_screen_reader_hears_which(self) -> None:
        rows = self.view.model.rows
        self.assertEqual([s.watched for s in rows], [True, False, False, False])
        self.assertEqual([self.view.model.index(r, 0).data(Qt.AccessibleTextRole)
                          for r in (0, 1)], ["On your watchlist", "Not on your watchlist"])


class ChartGestureTests(WindowTest):
    """Double-click fits everything back into view, on every chart; right-click
    says so. pyqtgraph's "A" button is gone. At the smallest window."""

    def setUp(self) -> None:
        super().setUp()
        self.two_shops()
        self.main = self.window()
        low = self.main.minimumSize()
        self.main.resize(low.width(), low.height())

    def charts(self):
        for key in ("dashboard", "gpu"):
            self.main.show_view(key)
            view = self.main._views[key]
            if key == "gpu":
                view._select_ids([r.id for r in view.model.rows[:2]])
            for _ in range(4):
                self.app.processEvents()
            yield key, view.chart

    def middle(self, chart):
        """The centre of the plot area, in the chart widget's own coordinates."""
        vb = chart.plot.getPlotItem().vb
        return chart.plot.mapFromScene(vb.sceneBoundingRect().center())

    def ranges(self, chart):
        return [tuple(round(v, 3) for v in r) for r in chart.plot.getPlotItem().vb.viewRange()]

    def zoomed(self, chart):
        """Fit, note where that is, then zoom far in."""
        chart.reset_view()
        self.app.processEvents()
        fitted = self.ranges(chart)
        (x0, x1), (y0, y1) = chart.plot.getPlotItem().vb.viewRange()
        chart.plot.setXRange(x0 + (x1 - x0) * 0.45, x0 + (x1 - x0) * 0.5, padding=0)
        chart.plot.setYRange(y0 + (y1 - y0) * 0.45, y0 + (y1 - y0) * 0.5, padding=0)
        self.app.processEvents()
        self.assertNotEqual(self.ranges(chart), fitted)
        return fitted

    def test_the_auto_range_button_never_shows(self) -> None:
        for key, chart in self.charts():
            item = chart.plot.getPlotItem()
            item.mouseHovering = True              # it used to show on hover
            item.updateButtons()
            self.assertFalse(item.autoBtn.isVisible(), key)

    def test_a_double_click_anywhere_on_the_plot_fits_everything(self) -> None:
        from PySide6.QtTest import QTest
        for key, chart in self.charts():
            fitted = self.zoomed(chart)
            where = self.middle(chart)
            QTest.mouseClick(chart.plot.viewport(), Qt.LeftButton, pos=where)   # one: nothing
            self.app.processEvents()
            self.assertNotEqual(self.ranges(chart), fitted, key)
            QTest.mouseDClick(chart.plot.viewport(), Qt.LeftButton, pos=where)
            self.app.processEvents()
            self.assertEqual(self.ranges(chart), fitted, key)

    def test_right_click_offers_view_all_and_names_the_gesture(self) -> None:
        from PySide6.QtTest import QTest
        for key, chart in self.charts():
            fitted = self.zoomed(chart)
            QTest.mouseClick(chart.plot.viewport(), Qt.RightButton, pos=self.middle(chart))
            self.app.processEvents()
            menu = chart.menu()
            self.assertTrue(menu.isVisible(), key)
            actions = [a.text() for a in menu.actions()]
            self.assertEqual(actions, ["View all (double-click)"], key)   # one entry
            menu.actions()[0].trigger()
            menu.hide()
            self.app.processEvents()
            self.assertEqual(self.ranges(chart), fitted, key)

    def test_the_status_strip_has_room_around_check_now(self) -> None:
        from PySide6.QtWidgets import QPushButton
        for theme in ("dark", "light"):
            self.main.apply_theme(theme)
            self.app.processEvents()
            strip = self.main.status_strip
            button = next(b for b in strip.findChildren(QPushButton) if b.text() == "Check now")
            box = button.geometry()
            above, below = box.top(), strip.height() - box.bottom() - 1
            self.assertGreaterEqual(min(above, below), 4, (theme, above, below))
            self.assertLessEqual(strip.height() - box.height(), 14, theme)   # not a band


class DashboardExportTests(WindowTest):
    """Save chart and Export data on the dashboard, as in the categories. The
    export is the real index alone: never the dashed context, which is not
    made from prices a shop showed."""

    def setUp(self) -> None:
        super().setUp()
        self.folder = Path(tempfile.mkdtemp(dir=_HOME))

    def save(self, button_text: str, name: str):
        from PySide6.QtWidgets import QPushButton
        board = self.main.dashboard
        button = next(b for b in board.findChildren(QPushButton) if b.text() == button_text)
        said = []
        board.saved.connect(said.append)
        path = self.folder / name
        with mock.patch("nandtrack.ui.dashboard.QFileDialog.getSaveFileName",
                        return_value=(str(path), "")):
            button.click()
        return path, said, button

    def test_export_data_is_the_real_index_and_nothing_else(self) -> None:
        import csv
        self.two_shops()
        self.addCleanup(market.set_monthly, {})
        market.set_monthly({"DDR5": [(date(2026, 10, 1), 14.0), (date(2026, 11, 1), 15.0)]})
        self.main = self.window()
        self.main.show_view("dashboard")
        board = self.main.dashboard
        for key in board._range_buttons:              # whatever is drawn at the time
            board.set_range(key)
            path, said, _ = self.save("Export data", f"index-{key}.csv")
            with open(path, encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(rows[0], ["category", "index", "timestamp_utc",
                                       "value_100_at_first_crawl"])
            expected = []
            for stat in board._cats:
                for index, points in [("all shops", stat.index)] + [
                        (name, stat.by_shop[shop]) for shop, name in
                        (("gjirafa50", "Gjirafa50"), ("foleja", "Foleja")) if shop in stat.by_shop]:
                    expected += [[stat.label, index, p.when.astimezone(timezone.utc).isoformat(),
                                  str(round(p.value, 4))] for p in points]
            self.assertEqual(rows[1:], expected, key)
            self.assertEqual({(r[0], r[1]) for r in rows[1:]},
                             {("Graphics cards", "all shops"), ("Graphics cards", "Gjirafa50"),
                              ("Graphics cards", "Foleja")})
            context = {p[0].astimezone(timezone.utc).isoformat()
                       for stat in board._cats for p in stat.context}
            self.assertTrue(context, "the test needs context lines to be drawn")
            self.assertFalse(context & {r[2] for r in rows[1:]} - {
                p.when.astimezone(timezone.utc).isoformat()
                for stat in board._cats for p in stat.index}, "a context point was exported")
            self.assertIn("Saved the price index", said[0])

    def test_with_no_index_yet_there_is_nothing_to_export(self) -> None:
        self.main = self.window()
        self.main.show_view("dashboard")
        path, said, button = self.save("Export data", "none.csv")
        self.assertFalse(button.isEnabled())
        self.assertFalse(path.exists())

    def test_save_chart_keeps_the_legend_above_the_plot(self) -> None:
        from PySide6.QtGui import QColor, QImage
        from nandtrack.ui.theme import palette
        self.two_shops()
        self.main = self.window()
        low = self.main.minimumSize()
        self.main.resize(low.width(), low.height())
        self.main.show_view("dashboard")
        for _ in range(4):
            self.app.processEvents()
        chart = self.main.dashboard.chart
        for theme in ("dark", "light"):
            self.main.apply_theme(theme)
            self.app.processEvents()
            path, said, _ = self.save("Save chart", f"chart-{theme}.png")
            image = QImage(str(path))
            ratio = chart.devicePixelRatioF()
            self.assertEqual((image.width(), image.height()),
                             (round(chart.width() * ratio), round(chart.height() * ratio)))
            self.assertGreater(image.height(), chart.plot.height() * ratio, "the legend row")
            panel = QColor(palette(theme)["panel"])
            corner = image.pixelColor(1, 1)
            self.assertEqual((corner.red(), corner.green(), corner.blue(), corner.alpha()),
                             (panel.red(), panel.green(), panel.blue(), 255), theme)
            legend = [image.pixelColor(x, y) for y in range(round(chart.plot.y() * ratio))
                      for x in range(0, image.width(), 3)]
            self.assertTrue(any(c != corner for c in legend), "the legend is drawn")
            self.assertIn("Chart saved to", said[0])
            self.assertIn("Chart saved to", self.main.flash_text.text())   # in the status bar


class DisabledLookTests(WindowTest):
    """What can't be used must not look as if it could. Drawn on and off, in both
    themes: every kind of control there is, not only those switched off today."""

    @staticmethod
    def contrast(widget, background: str) -> float:
        """Of what stands out most in it, against the page."""
        def light(c) -> float:
            parts = (v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
                     for v in (c.redF(), c.greenF(), c.blueF()))
            return sum(share * v for share, v in zip((0.2126, 0.7152, 0.0722), parts))
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QColor, QPixmap, QRegion
        from PySide6.QtWidgets import QWidget
        widget.ensurePolished()
        size = widget.size().expandedTo(widget.sizeHint())
        picture = QPixmap(size)
        picture.fill(QColor(background))
        widget.render(picture, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)
        image, page = picture.toImage(), light(QColor(background))
        seen = {image.pixel(x, y) for x in range(image.width()) for y in range(image.height())}
        return max((max(v, page) + 0.05) / (min(v, page) + 0.05)
                   for v in (light(QColor(rgb)) for rgb in seen))

    def test_every_control_looks_switched_off_when_it_is(self) -> None:
        from PySide6.QtWidgets import (QAbstractSpinBox, QCheckBox, QComboBox, QLabel,
                                       QLineEdit)
        from nandtrack.paths import data_dir
        from nandtrack.catalog import CATEGORY_ORDER
        from nandtrack.ui.add_product import AddProductDialog
        from nandtrack.ui.delete_data import DeleteDataDialog
        from nandtrack.ui.pages import NavButton
        from nandtrack.ui.theme import palette
        for theme in ("dark", "light"):
            self.settings.theme = theme
            window = self.window()
            for page in ("dashboard", *CATEGORY_ORDER, "watchlist", "review", "settings"):
                window.show_view(page)                   # a page is dressed when it opens
            settings = window.settings_view
            dialogs = [AddProductDialog(self.db, self.settings, "ram", settings),
                       DeleteDataDialog(self.db, data_dir(), settings)]
            seen = set()
            for root in (window, *dialogs):
                controls = [w for kind in (QAbstractButton, QComboBox, QAbstractSpinBox, QLineEdit)
                            for w in root.findChildren(kind)]
                for w in (*controls, *getattr(root, "settings_view", root).findChildren(QLabel)):
                    name = w.objectName()
                    inside = isinstance(w.parentWidget(), (QAbstractSpinBox, QComboBox))
                    if inside or name.startswith("qt_") or isinstance(w, NavButton):
                        continue                     # part of another; the pages never go off
                    if isinstance(w, QLabel) and (name or not w.text()):
                        continue                     # notes are faint to begin with
                    kind = (type(w).__name__, name, isinstance(w, QCheckBox) and w.isChecked())
                    if kind in seen or (isinstance(w, QAbstractButton) and not w.text()):
                        continue
                    seen.add(kind)
                    if isinstance(w, QLineEdit) and not w.text():
                        w.blockSignals(True)
                        w.setText("something")
                    back = palette(theme)["warn" if name == "BannerButton" else "bg"]
                    w.setEnabled(True)
                    on = self.contrast(w, back)
                    w.setEnabled(False)
                    off = self.contrast(w, back)
                    self.assertLess(off, 0.7 * on, (theme, kind, w.text() if hasattr(w, "text") else ""))
            self.assertGreaterEqual({k[1] for k in seen if k[0] == "QPushButton"},
                                    {"", "Primary", "Ghost", "Danger", "BannerButton"})
            self.assertGreaterEqual({k[0] for k in seen},
                                    {"TickBox", "QLineEdit", "NumberBox", "DropDown", "QLabel"})
            for dialog in dialogs:
                dialog.deleteLater()

    def test_start_with_windows_says_why_it_is_off(self) -> None:
        from nandtrack import autostart
        if not autostart.supported():
            self.skipTest("Windows only")
        window = self.window()
        window.show_view("settings")
        view = window.settings_view
        self.assertFalse(view.autostart.isEnabled())           # the tests' own data folder
        self.assertTrue(view.autostart_why.isVisible())
        self.assertIn("another data folder", view.autostart_why.text())
        with mock.patch.object(autostart, "scratch_folder", lambda: False):
            view = SettingsView(self.db, self.settings)
        self.addCleanup(view.deleteLater)
        self.assertTrue(view.autostart.isEnabled())
        self.assertTrue(view.autostart_why.isHidden())

    def test_the_index_labels_go_off_with_their_fields(self) -> None:
        window = self.window()
        view = window.settings_view
        for provider, on in (("off", False), ("stanford", True)):
            view.settings.index_provider = provider
            view.refresh_index_status()
            for part in (view.index_url, view.index_hours, *view.index_labels):
                self.assertEqual(part.isEnabled(), on)
            self.assertEqual(len(view.index_labels), 2)


class MoversListTests(WindowTest):
    """ "Moved most this week": a dot in the category's colour, then the name in the text's."""

    NAMES = {"gpu": "Kartelë grafike XFX Swift AMD Radeon RX 9070XT, 16GB GDDR6, PCI Express 5.0",
             "ram": "Memorie RAM Kingston Fury Beast KF560C30BWE-16, DDR5, 16GB 6000MHz CL30, e bardhë",
             "ram_sodimm": "Memorie RAM për laptop AFOX DDR4, 16GB, 3200MHz",
             "sata_ssd": "SSD i brendshëm ADATA SU650 512GB, 2.5-inch, SATA III, 520 MB/s, i zi",
             "nvme_ssd": "SSD M.2 Transcend MTE260S 2TB, PCIe Gen5 x4 NVMe, M.2 2280, 9000 MB/s"}

    def setUp(self) -> None:
        super().setUp()
        now = datetime.now(timezone.utc)
        ids = [self.product(name, key, 500.0) for key, name in self.NAMES.items()]
        for days, factor in ((8, 1.0), (0, 1.6)):
            stamp = iso(now - timedelta(days=days))
            crawl = self.db.start_crawl("gjirafa50", "daily", stamp, "{}")
            self.db.insert_prices([(pid, stamp, 500.0 * (factor + factor * i / 50), "gjirafa50", True)
                                   for i, pid in enumerate(ids)])
            self.db.end_crawl(crawl, "done", True, stamp, "{}")
        self.main = self.window()
        self.board = self.main.dashboard
        self.table = self.board.movers

    def at(self, width: int, height: int, theme: str) -> None:
        self.main.resize(width, height)
        self.main.apply_theme(theme)
        self.main.show_view("dashboard")
        for _ in range(6):
            self.app.processEvents()

    def rows(self):
        from nandtrack.catalog import CATEGORIES
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            key = next(k for k, name in self.NAMES.items() if name == item.text())
            yield row, item, CATEGORIES[key]

    def test_a_dot_in_the_exact_colour_and_the_name_in_the_texts(self) -> None:
        from PySide6.QtGui import QColor, QPalette
        from nandtrack.ui.theme import palette
        self.assertEqual(self.table.rowCount(), 5)
        for theme in ("light", "dark"):
            for width, height in ((1040, 640), (1360, 860)):
                self.at(width, height, theme)
                ink = palette(theme)["ink"].lower()
                for picked in (False, True):
                    for row, item, category in self.rows():
                        self.table.clearSelection()
                        if picked:
                            self.table.selectRow(row)
                        self.table.scrollToItem(item)
                        cell = self.table.visualItemRect(item)
                        image = self.table.viewport().grab(cell).toImage()
                        ratio = image.devicePixelRatio()
                        seen = {}
                        for x in range(image.width()):
                            for y in range(image.height()):
                                seen.setdefault(image.pixelColor(x, y).name(), []).append(x / ratio)
                        dot = seen[category["colour"].lower()]
                        where = (theme, width, picked, category["label"])
                        self.assertGreater(len(dot), 30 * ratio * ratio, where)
                        self.assertLess(max(dot) - min(dot), 8.1, where)
                        self.assertGreater(min(seen[ink]), max(dot) + 3, where)
                        self.assertNotIn(QColor(category["colour"]).lighter(120).name(), seen, where)
                        self.assertIsNone(item.data(Qt.ForegroundRole))
                self.assertEqual(self.table.palette().color(QPalette.Text).name(), ink)

    def test_hovering_says_the_category_and_the_whole_name(self) -> None:
        for _, item, category in self.rows():
            lines = item.toolTip().splitlines()
            self.assertEqual(lines[0], item.text())
            self.assertTrue(lines[1].startswith(category["label"] + " \u00b7 "), lines[1])
            # The dot is in the name's own cell, so it is the same tooltip on both.
        self.at(1360, 860, "dark")
        for _, item, _ in self.rows():
            cell = self.table.visualItemRect(item)
            self.assertIs(self.table.itemAt(cell.left() + 12, cell.center().y()), item)

    def test_a_name_has_the_room_it_had_before_the_dot(self) -> None:
        """Beside the same prices, in a table of the same width with neither dots nor their
        narrower sides, as it was before."""
        from PySide6.QtWidgets import (QHeaderView, QStyle, QTableWidget, QTableWidgetItem)
        from nandtrack.ui.theme import stylesheet
        from nandtrack.ui.widgets import DottedNames, NameDelegate, num_font

        def room(name: str, delegate, width: int, texts) -> int:
            table = QTableWidget(1, 3)
            self.addCleanup(table.deleteLater)
            table.setObjectName(name)
            table.setHorizontalHeaderLabels(["Product", "Now", "7 days"])
            table.setItemDelegateForColumn(0, delegate(table))
            table.verticalHeader().setVisible(False)
            for column, text in enumerate(("A name", *texts)):
                item = QTableWidgetItem(text)
                if column:
                    item.setFont(num_font(10))
                table.setItem(0, column, item)
                table.horizontalHeader().setSectionResizeMode(
                    column, QHeaderView.ResizeToContents if column else QHeaderView.Stretch)
            table.setStyleSheet(stylesheet("dark"))
            table.resize(width, 200)
            table.show()
            self.app.processEvents()
            option = TableNameTests.drawn(table, 0, 0)
            return table.style().subElementRect(QStyle.SE_ItemViewItemText, option, table).width()
        for texts in (("\u20ac9.90", "+0.1%"), ("\u20ac175.50", "+160.0%"),
                      ("\u20ac12,345.00", "+1,160.0%")):
            for width in (270, 358, 736):
                self.assertGreaterEqual(room("Movers", DottedNames, width, texts),
                                        room("", NameDelegate, width, texts), (texts, width))
        self.assertEqual(self.table.objectName(), "Movers")
        for width, height in ((1040, 640), (1360, 860)):
            self.at(width, height, "dark")
            self.assertEqual(self.table.horizontalScrollBar().maximum(), 0)


class BackInStockTests(WindowTest):
    """ "Back in stock this week": the movers' table as a second list, and the line under it."""

    MOVED, BACK = "Moved most this week", "Back in stock this week"

    def setUp(self) -> None:
        super().setUp()
        self.settings.track("gjirafa50", True)
        self.now = datetime.now(timezone.utc)
        self.moved = [self.product(f"Kartelë grafike MSI GeForce RTX 5070 {i}", "gpu")
                      for i in range(12)]
        for days, factor in ((8, 1.0), (0.1, 1.1)):
            self.read(days, {pid: 700.0 * (factor + (factor - 1) * i / 50)
                             for i, pid in enumerate(self.moved)})
        crawl = self.db.start_crawl("gjirafa50", "daily", iso(self.now), "{}")
        self.db.end_crawl(crawl, "done", True, iso(self.now), "{}")      # no first-run panel
        self.opened = []
        patch = mock.patch("nandtrack.ui.widgets.QDesktopServices.openUrl",
                           side_effect=lambda url: self.opened.append(url.toString()) or True)
        patch.start()
        self.addCleanup(patch.stop)

    def read(self, days: float, prices: dict, stock: bool = True) -> None:
        stamp = iso(self.now - timedelta(days=days))
        self.db.insert_prices([(pid, stamp, price, "gjirafa50", stock)
                               for pid, price in prices.items()])

    def return_some(self, count: int, days: float = 1, price: float = 130.0,
                    category: str = "ram", step: float = 1) -> list:
        ids = [self.product(f"Memorie RAM Kingston Fury Beast, DDR5, 16GB {days} {i}", category)
               for i in range(count)]
        self.read(6.5, {pid: 100.0 for pid in ids}, stock=False)
        self.read(days, {pid: price + i * step for i, pid in enumerate(ids)})
        return ids

    def open(self, theme: str = "dark", size=(1360, 860)) -> None:
        self.main = self.window()
        self.main.apply_theme(theme)
        self.main.resize(*size)
        self.main.show_view("dashboard")
        self.board = self.main.dashboard
        self.table, self.line = self.board.movers, self.board.back_line
        self.settle()

    def settle(self) -> None:
        for _ in range(8):
            self.app.processEvents()

    def switch(self) -> None:
        self.line.link.click()
        self.settle()

    def ids(self) -> list:
        return [self.table.item(r, 0).data(Qt.UserRole) for r in range(self.table.rowCount())]

    def says(self) -> str:
        return self.line.text.text() + self.line.link.text() if self.line.isVisible() else ""

    def head(self) -> tuple:
        return self.board.movers_title.text(), self.table.horizontalHeaderItem(2).text()

    def places(self) -> list:
        """Of everything on the page, but not of what is inside the table or the line."""
        return [w.geometry().getRect() for w in self.board.scroll.widget().findChildren(QWidget)
                if w is not self.board.movers_title
                and w not in (self.line.text, self.line.link)
                and (w is self.table or not self.table.isAncestorOf(w))]

    def test_the_link_turns_one_list_into_the_other_and_nothing_moves(self) -> None:
        returned = self.return_some(40)
        for theme, size in itertools.product(("dark", "light"), ((1360, 860), (1040, 640))):
            with self.subTest(theme=theme, size=size):
                self.open(theme, size)
                self.assertEqual(self.head(), (self.MOVED, "7 days"))
                self.assertEqual(self.says(), "40 back in stock, on average 49% dearer \u00b7 "
                                              "Show them")
                first, places = self.ids(), self.places()
                self.switch()
                self.assertEqual(self.head(), (self.BACK, "Change"))
                self.assertEqual(self.says(), "Compared with their old price \u00b7 "
                                              "Show moved most")
                self.assertEqual(self.ids(), returned[::-1])         # all, dearest first
                self.assertEqual(self.table.item(0, 2).text(), "+69.0%")
                self.assertGreater(self.table.verticalScrollBar().maximum(), 0)
                self.assertEqual(self.table.horizontalScrollBar().maximum(), 0)
                self.assertEqual(self.places(), places)
                self.table.verticalScrollBar().setValue(20)
                self.switch()
                self.assertEqual((self.head(), self.ids()), ((self.MOVED, "7 days"), first))
                self.assertEqual(self.table.verticalScrollBar().value(), 0)
                self.assertEqual(self.places(), places)

    def test_ten_rows_fit_at_the_first_size_under_a_long_watchlist(self) -> None:
        self.return_some(3)
        for i in range(5):
            self.db.set_watched(self.product("Kartelë grafike Gigabyte GeForce RTX 5060 Ti "
                                             f"WINDFORCE OC, 16GB GDDR7, e zezë {i}", "gpu"), True)
        self.open()
        self.assertEqual(self.table.rowCount(), 10)
        self.assertGreaterEqual(self.board.watch_note.height(),
                                3 * self.board.watch_note.fontMetrics().height())
        self.assertGreaterEqual(self.table.viewport().height(),
                                sum(self.table.rowHeight(r) for r in range(10)))
        self.assertEqual(self.table.verticalScrollBar().maximum(), 0)

    def test_the_line_is_one_line_between_the_table_and_the_watchlist(self) -> None:
        self.return_some(1100, price=99.6, step=0)
        for size in ((1040, 640), (1290, 700), (1360, 860)):
            self.open(size=size)
            self.assertEqual(self.says(), "1,100 back in stock, on average about the same price \u00b7 "
                                          "Show them")
            for _ in range(2):
                for part in (self.line.text, self.line.link):
                    self.assertFalse(getattr(part, "wordWrap", bool)())
                    self.assertGreaterEqual(part.width(),
                                            part.fontMetrics().horizontalAdvance(part.text()))
                self.assertLess(self.line.height(), 1.6 * self.line.text.fontMetrics().height())
                self.assertGreater(self.line.y(), self.table.geometry().bottom())
                self.assertLess(self.line.geometry().bottom(), self.board.watch_note.y())
                self.switch()

    def test_what_it_says(self) -> None:
        for price, count, text in ((100.2, 1, "1 back in stock, about the same price"),
                                   (70.0, 1, "2 back in stock, on average 16% cheaper"),
                                   (143.0, 1, "3 back in stock, on average about the same price")):
            self.return_some(count, price=price)
            self.open()
            self.assertEqual(self.says(), text + " \u00b7 Show them")

    def test_pointing_at_it_shows_each_category(self) -> None:
        self.return_some(2, price=130.0)
        self.return_some(1, price=80.0, category="nvme_ssd")
        self.open()
        for _ in range(2):
            self.assertEqual(self.line.toolTip().splitlines()[1:],
                             ["Desktop RAM: 2, 30% dearer", "NVMe SSDs: 1, 20% cheaper"])
            self.assertEqual((self.line.text.toolTip(), self.line.link.toolTip()), ("", ""))
            self.switch()                                   # so theirs is the line's own

    def test_pointing_at_a_product_shows_its_old_price(self) -> None:
        self.return_some(1)
        self.open()
        self.assertNotIn("Old price", self.table.item(0, 0).toolTip())
        self.switch()
        seen, back = (f"{(self.now - timedelta(days=d)).astimezone():%d %b %Y}" for d in (6.5, 1))
        lines = self.table.item(0, 0).toolTip().splitlines()
        self.assertEqual(lines[0], self.table.item(0, 0).text())
        self.assertEqual(lines[2], f"Old price \u20ac100.00, last seen {seen} "
                                   f"\u00b7 back in stock {back}")
        self.assertEqual(lines[3], "Double-click to open the chart")

    def test_nothing_came_back_no_line(self) -> None:
        self.open()
        self.assertEqual((self.says(), self.line.isVisible()), ("", False))
        returned = self.return_some(2)
        self.main.pages.changed()
        self.settle()
        self.assertTrue(self.line.isVisible())
        self.switch()
        self.read(0, {pid: 130.0 for pid in returned}, stock=False)
        self.main.pages.changed()                          # the last ones are gone again
        self.settle()
        self.assertFalse(self.line.isVisible())
        self.assertEqual(self.head(), (self.MOVED, "7 days"))
        self.assertEqual(self.table.rowCount(), 10)

    def test_with_returns_but_no_week_to_compare_nothing_moves_either(self) -> None:
        self.db.conn.execute("UPDATE products SET status='delisted'")
        self.db.conn.commit()
        self.return_some(3)
        self.open()
        self.assertEqual((self.table.rowCount(), self.board.movers_empty.isVisible()), (0, True))
        places = self.places()
        self.switch()
        self.assertEqual((self.table.rowCount(), self.board.movers_empty.isVisible()), (3, False))
        self.assertEqual(self.places(), places)

    def test_new_data_leaves_the_list_and_your_place(self) -> None:
        returned = self.return_some(40, days=2)
        self.open()
        self.switch()
        self.table.setCurrentCell(24, 1)
        self.table.verticalScrollBar().setValue(18)
        pid, top = self.ids()[24], self.ids()[18]
        for elsewhere in (False, True):                     # on screen, and behind another page
            if elsewhere:
                self.main.show_view("gpu")
            newer = self.return_some(5, days=0, price=400.0 if elsewhere else 300.0)
            self.read(0, {top: 999.0} if elsewhere else {returned[0]: 50.0})
            self.main.pages.changed()
            self.settle()
            self.main.show_view("dashboard")
            self.settle()
            self.assertEqual(self.head()[0], self.BACK)
            self.assertEqual(set(self.ids()[:5]), set(newer))
            self.assertEqual(self.board._selected_mover(), pid)
            self.assertEqual(self.table.currentColumn(), 1)
            if not elsewhere:                               # there the top one itself moved
                self.assertEqual(self.ids()[self.table.verticalScrollBar().value()], top)
        self.assertTrue(self.board.mover_page_btn.isEnabled())

    def test_the_top_one_in_view_gone_the_next_takes_its_place(self) -> None:
        self.return_some(40)
        self.open()
        self.switch()
        self.table.verticalScrollBar().setValue(18)
        top, following = self.ids()[18:20]
        self.read(0, {top: 130.0}, stock=False)
        self.main.pages.changed()
        self.settle()
        self.assertEqual(self.ids()[self.table.verticalScrollBar().value()], following)
        self.assertIsNone(self.board._selected_mover())

    def test_new_data_keeps_the_mover_you_chose(self) -> None:
        self.open()
        self.table.selectRow(3)
        pid = self.board._selected_mover()
        self.read(0, {pid: 2000.0})                         # now the one that moved most
        self.main.pages.changed()
        self.settle()
        self.assertEqual((self.ids()[0], self.board._selected_mover()), (pid, pid))

    def test_the_app_starts_on_moved_most(self) -> None:
        self.return_some(3)
        self.open()
        self.switch()
        self.assertEqual(self.head()[0], self.BACK)
        self.open()
        self.assertEqual(self.head()[0], self.MOVED)

    def test_double_click_and_open_shop_page(self) -> None:
        self.return_some(3)
        self.open()
        self.switch()
        self.assertFalse(self.board.mover_page_btn.isEnabled())
        self.table.selectRow(1)
        pid = self.ids()[1]
        self.board.mover_page_btn.click()
        self.assertEqual(self.opened, [self.db.product(pid)["url"]])
        shown = []
        self.board.open_product.connect(shown.append)
        self.table.cellDoubleClicked.emit(1, 2)
        self.assertEqual(shown, [pid])

    def test_both_links_by_key(self) -> None:
        from PySide6.QtTest import QTest
        self.return_some(3)
        self.open()
        self.main.activateWindow()
        self.settle()
        for key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.table.setFocus(Qt.MouseFocusReason)
            QTest.keyClick(self.table, Qt.Key_Tab)
            self.assertIs(QApplication.focusWidget(), self.line.link)
            self.settle()
            ring, = KeyboardFocusTests.rings()
            self.assertGreaterEqual(ring.width(), self.line.link.width())
            for expected in (self.BACK, self.MOVED):
                QTest.keyClick(self.line.link, key)
                self.settle()
                self.assertEqual(self.head()[0], expected, key)
                self.assertIs(QApplication.focusWidget(), self.line.link)
                self.assertEqual(ring.width(), self.line.link.width() + 6)

    def test_the_other_theme_colours_the_list(self) -> None:
        from nandtrack.ui.theme import change_colour
        self.return_some(3)
        self.open("dark")
        self.switch()
        self.settings.theme = "light"
        self.main.apply_theme("light")
        self.settle()
        for row in range(3):
            self.assertEqual(self.table.item(row, 2).foreground().color().name().upper(),
                             change_colour("light", 30.0).upper())


class TextInTheWindowTests(WindowTest):
    """The colours of text that the stylesheet doesn't set, taken from the window itself just
    after a switch of theme: readable, and none left from the theme before. What the
    stylesheet sets is in test_look (TextColourTests)."""

    def setUp(self) -> None:
        super().setUp()
        now = datetime.now(timezone.utc)
        ids = [self.product(f"Kartelë grafike MSI GeForce RTX 5070 nr {i}, 12GB", "gpu", 700.0)
               for i in range(9)]
        for days, factor in ((8, 1.0), (0, 1.0)):
            stamp = iso(now - timedelta(days=days))
            crawl = self.db.start_crawl("gjirafa50", "daily", stamp, "{}")
            self.db.insert_prices([(pid, stamp, 700.0 + (0, 90, -90)[i % 3] * (days == 0),
                                    "gjirafa50", i < 6) for i, pid in enumerate(ids)])
            self.db.end_crawl(crawl, "done", True, stamp, "{}")
        with self.db.conn:
            self.db.conn.execute("UPDATE products SET status='delisted' WHERE id=?", (ids[-1],))
        self.db.add_alert(ids[0], "both", 2.0, 700.0)
        self.main = self.window()
        self.main.resize(1360, 860)

    def used(self, theme: str) -> dict:
        """what -> (its colour, the backgrounds it lies on)"""
        from PySide6.QtGui import QPalette
        import re
        from PySide6.QtGui import QColor
        from nandtrack.ui.theme import palette
        from nandtrack.ui.widgets import ChangePill
        from tests.contrast import over
        c, out = palette(theme), {}
        page = [c["bg"], c["panel"], c["panel_hi"]]
        view = self.main._views["gpu"]
        view.show_gone.setChecked(True)
        for row, col in ((r, k) for r in range(view.model.rowCount()) for k in range(1, 8)):
            brush = view.model.data(view.model.index(row, col), Qt.ForegroundRole)
            if brush is not None:
                stat = view.model.rows[row]
                kind = "unlisted" if col == 1 else "out of stock" if col == 4 else (
                    "flat" if not stat.week else "rise" if stat.week > 0 else "fall")
                out[f"table: {kind}"] = (brush.color().name(), page + [c["select"]])
        board = self.main.dashboard
        for row in range(board.movers.rowCount()):
            item = board.movers.item(row, 2)
            out[f"movers: {item.text()[0]}"] = (item.foreground().color().name(), page)
        for pill in board.findChildren(ChangePill):
            sheet = pill.styleSheet()
            ink = re.search(r"color:(#\w{6})", sheet).group(1)
            r, g, b, alpha = re.search(r"rgba\((\d+),(\d+),(\d+),([\d.]+)\)", sheet).groups()
            ground = over(QColor(int(r), int(g), int(b)).name(), c["panel"], float(alpha))
            out[f"pill: {pill.text()}"] = (ink, [ground])
        for name, chart in (("index", board.chart), ("prices", view.chart)):
            for side in ("left", "bottom"):
                axis = chart.plot.getAxis(side)
                out[f"{name}: {side} numbers"] = (axis.textPen().color().name(), [c["panel"]])
            out[f"{name}: axis title"] = (
                re.search(r"#\w{6}", chart.plot.getAxis("left").labelString()).group(), [c["panel"]])
            out[f"{name}: shortage"] = (chart.surge_line.label.color.name(), [c["panel"]])
            out[f"{name}: readout"] = (chart.readout.textItem.defaultTextColor().name(),
                                       [c["panel_hi"]])
        for what, label in (("legend", view.chart._key.names[0]), ("more names", view.chart._key.more)):
            out[f"prices: {what}"] = (label.palette().color(QPalette.WindowText).name(), [c["panel"]])
        alerts = self.main.settings_view.alerts_table
        out["alerts: Remove"] = (alerts.item(0, 3).foreground().color().name(), page)
        for state in ("ok", "checking", "error"):
            self.main._set_status(state)
            out[f"status: {state}"] = (
                re.search(r"#\w{6}", self.main.status_dot.styleSheet()).group(), [c["panel"]])
        return out

    def test_every_other_text_can_be_read_and_changes_with_the_theme(self) -> None:
        from tests.contrast import TEXT, contrast
        for page in ("gpu", "settings", "dashboard"):
            self.main.show_view(page)
        seen = {}
        for theme in ("light", "dark", "light"):
            self.main.apply_theme(theme)
            self.wait_for_pages()
            seen[theme] = self.used(theme)
            for what, (ink, grounds) in seen[theme].items():
                for ground in grounds:
                    self.assertGreaterEqual(contrast(ink, ground), TEXT, (theme, what, ink, ground))
        self.assertEqual(set(seen["dark"]), set(seen["light"]))
        self.assertGreaterEqual(set(seen["dark"]), {
            "table: unlisted", "table: out of stock", "table: rise", "table: fall", "table: flat",
            "movers: +", "movers: \u2212", "prices: legend", "prices: shortage", "index: axis title",
            "alerts: Remove", "status: ok"})
        for what, (ink, _) in seen["dark"].items():
            self.assertNotEqual(ink, seen["light"][what][0], what)
        from nandtrack.ui.theme import palette
        for theme, what in itertools.product(("dark", "light"), ("out of stock", "unlisted")):
            self.assertGreaterEqual(contrast(seen[theme][f"table: {what}"][0], palette(theme)["ink"]),
                                    1.75, "not to be taken for the prices and names beside it")

    def wait_for_pages(self) -> None:
        for _ in range(30):
            self.app.processEvents()

    def test_the_page_on_the_screen_changes_at_once(self) -> None:
        """No event has passed: the hidden pages follow, this one never waits."""
        from PySide6.QtGui import QPalette
        from nandtrack.ui.theme import palette
        self.main.show_view("gpu")
        self.wait_for_pages()
        view = self.main._views["gpu"]
        for theme in ("light", "dark"):
            self.main.apply_theme(theme)
            c = palette(theme)
            self.assertEqual(view.search.palette().color(QPalette.PlaceholderText).name(),
                             c["ink_hint"].lower())
            for box, ink in ((view.watch_only, "focus_ink"), (view.brand, "ink")):
                box.blockSignals(True)
                view.watch_only.setChecked(True)
                image = box.grab().toImage()
                part = (image.copy(0, 0, 17, image.height()) if box is view.watch_only
                        else image.copy(image.width() - 20, 2, 18, image.height() - 4))
                seen = {part.pixelColor(x, y).name() for x in range(part.width())
                        for y in range(part.height())}
                self.assertIn(c[ink].lower(), seen)
                self.assertNotIn(palette("dark" if theme == "light" else "light")["focus"].lower(), seen)
            view.watch_only.setChecked(False)
            view.watch_only.blockSignals(False)
            view.brand.blockSignals(False)
            self.assertEqual(view.chart.plot.getAxis("left").textPen().color().name(),
                             c["ink_dim"].lower())


class SmallWindowTests(WindowTest):
    """Nothing is cut off or drawn over something else, down to the minimum size."""

    named = 5                                            # lines the dashboard's chart names

    def monthly(self) -> None:
        self.settings.index_provider = marketdata.FEED
        self.addCleanup(market.set_monthly, {})
        for holds in marketdata.SERIES:
            self.db.replace_index(holds, marketdata.FEED,
                                  [("2026-10-01", 14.0), ("2026-11-01", 15.0)])
        marketdata.load_into_chart(self.db, self.settings)

    def faults(self, view) -> list:
        """Controls narrower or lower than their own text, or over one another."""
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QLabel, QLineEdit, QComboBox, QPushButton, QTableView
        found, boxes = [], []
        for kind in (QPushButton, QLabel, QLineEdit, QComboBox, QTableView):
            for w in view.findChildren(kind):
                if not w.isVisible() or any(isinstance(p, (QTableView, QComboBox, QLineEdit))
                                            for p in self.parents(w, view)):
                    continue
                name = getattr(w, "text", lambda: "")() or type(w).__name__
                if kind in (QPushButton, QLabel):
                    need = w.minimumSizeHint()
                    if w.width() < need.width():
                        found.append(f"cut off: {name} has {w.width()}, needs {need.width()}")
                    if kind is QLabel and w.wordWrap() and w.height() < w.heightForWidth(w.width()):
                        found.append(f"lines cut off: {name}")
                boxes.append((name, QRect(w.mapTo(view, QPoint(0, 0)), w.size())))
        for i, (name, box) in enumerate(boxes):
            found += [f"{name} over {other}" for other, at in boxes[i + 1:] if box.intersects(at)]
        return found

    @staticmethod
    def parents(widget, top):
        parent = widget.parentWidget()
        while parent is not None and parent is not top:
            yield parent
            parent = parent.parentWidget()

    def check(self, *sizes) -> None:
        window = self.window()
        low = window.minimumSize()
        for size in sizes or ((low.width(), low.height()),):
            for key, view in window._views.items():
                window.show_view(key)
                window.resize(*size)
                for _ in range(4):
                    self.app.processEvents()
                with self.subTest(view=key, size=size):
                    self.assertEqual((window.width(), window.height()), size)
                    if key != "settings":                       # a scrolling form
                        self.assertEqual(self.faults(view), [])
                    if key == "dashboard":
                        self.assertEqual(view.scroll.horizontalScrollBar().maximum(), 0)
                        self.check_chart(view.chart)
                    else:
                        self.assertLessEqual(view.minimumSizeHint().width(), view.width())

    def check_chart(self, chart) -> None:
        """The y-axis label fits its axis, and the legend is outside the plot."""
        axis = chart.plot.getAxis("left")
        label = axis.label.mapRectToParent(axis.label.boundingRect())
        self.assertGreaterEqual(label.top(), 0)
        self.assertLessEqual(label.bottom(), axis.height() + 1)
        self.assertEqual(sum(name.isVisible() for name in chart._key.names), self.named)
        self.assertLessEqual(chart._key.geometry().bottom(), chart.plot.geometry().top())

    def test_the_dashboard_does_not_scroll_for_a_few_pixels(self) -> None:
        self.does_not_scroll()

    def test_nor_with_the_note_on_the_monthly_prices(self) -> None:
        for kind, parts in (("ram", "555558888"), ("ram_sodimm", "5558")):
            for i, part in enumerate(parts):
                self.product(f"Memorie {kind} {i}", kind, 90.0, interface="DDR5-5600" if part == "5"
                             else "DDR4-3200")
        self.monthly()
        board = self.does_not_scroll()
        for button in board._range_buttons.values():
            button.click()
            for _ in range(8):
                self.app.processEvents()
            self.assertEqual(board.scroll.verticalScrollBar().maximum(), 0, button.text())
        for words in ("in dollars", "to Nov 2026", "from Stanford's DAM project",
                      "DDR5 for Desktop RAM (56% of its listings) and Laptop RAM (75%)",
                      "Diamonds, a stand-in: NVMe for SATA SSDs", "None for Graphics cards"):
            self.assertIn(words, board.legend_note.text())

    def does_not_scroll(self) -> Dashboard:
        """A 1920x1080 screen at 125 % leaves 785 pixels inside the window. Windows' letters
        make the page 6 higher there than it is here."""
        self.two_shops()
        stamp = iso(NOW + timedelta(days=9))             # a week's change on the cards
        for shop in ("gjirafa50", "foleja"):
            crawl = self.db.start_crawl(shop, "daily", stamp, "{}")
            self.db.insert_prices([(int(p["id"]), stamp, 790.0, shop, True)
                                   for p in self.db.products(KOSOVO) if p["shop"] == shop])
            self.db.end_crawl(crawl, "done", True, stamp, "{}")
        window = self.window()
        window.show_view("dashboard")
        board = window.dashboard
        board.basket.set("\u20ac1,408", "32 GB DDR5 kit + 2 TB NVMe + RTX 5070")
        for card in board._cards.values():           # two lines, as with real figures
            card.foot.setText("300 listed \u00b7 200 in stock \u00b7 cheapest \u20ac40 \u00b7 Gjirafa50")
        window.resize(1360, 785 - 6)
        for _ in range(8):
            self.app.processEvents()
        self.assertTrue(board.shop_row.isVisible() and board.legend_note.text())
        self.assertEqual({c.height() for c in board._cards.values()}, {187})
        self.assertEqual(board.scroll.verticalScrollBar().maximum(), 0)
        return board

    def test_the_longest_entries_of_the_filters_fit_beside_their_arrows(self) -> None:
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox
        for i, (name, brand) in enumerate((("PowerColor R9700S AI PRO 32GB GDDR6", "PowerColor"),
                                           ("Sapphire Radeon Pro WX 3200 4GB", "Sapphire"),
                                           ("Gainward GeForce RTX 5070 Ti 16GB", "Gainward"))):
            for shop in ("gjirafa50", "foleja"):
                self.product("Kartelë grafike " + name, "gpu", 500.0 + i, shop=shop, brand=brand,
                             capacity_gb=32)
        window = self.window()
        for size in ((1040, 640), (1360, 860)):
            window.resize(*size)
            window.show_view("gpu")
            for _ in range(6):
                self.app.processEvents()
            view = window._views["gpu"]
            self.assertGreater(view.form.count(), 3)
            for combo in (view.shop, view.brand, view.capacity, view.form, view.mode):
                option = QStyleOptionComboBox()
                combo.initStyleOption(option)
                room = combo.style().subControlRect(QStyle.CC_ComboBox, option,
                                                    QStyle.SC_ComboBoxEditField, combo).width()
                for i in range(combo.count()):
                    self.assertLessEqual(combo.fontMetrics().horizontalAdvance(combo.itemText(i)),
                                         room, (size, combo.itemText(i)))

    def test_a_fresh_install_at_the_minimum(self) -> None:
        self.named = 0
        self.check()

    def test_the_note_on_the_monthly_prices_fits(self) -> None:
        self.monthly()
        self.named = 4                                   # no graphics cards in the file
        self.check((1040, 640), (1360, 860))

    def test_two_shops_from_the_minimum_up(self) -> None:
        self.two_shops()
        self.monthly()                                   # four more names, and a longer note
        self.check((1040, 640), (1160, 640), (1200, 700), (1280, 690), (1360, 860), (1700, 950))

    def test_the_default_size_shows_the_dashboard_without_scrolling(self) -> None:
        self.two_shops()
        window = self.window()
        window.show_view("dashboard")
        for _ in range(4):
            self.app.processEvents()
        self.assertEqual(window.dashboard.scroll.verticalScrollBar().maximum(), 0)


class StillChartTests(WindowTest):
    """Nothing in a chart moves, for even one frame, that didn't have to."""

    def setUp(self) -> None:
        super().setUp()
        for shop, prices in (("gjirafa50", (700.0, 812.5)), ("foleja", (640.0, 603.0))):
            self.settings.track(shop, True)      # drifting apart: each shop's line is outside
            ids = [self.product(f"Kartelë grafike MSI GeForce RTX 5070 {shop} {i}", "gpu",
                                shop=shop) for i in range(10)]
            for day, price in enumerate(prices):
                stamp = iso(NOW + timedelta(days=day))
                crawl = self.db.start_crawl(shop, "daily", stamp, "{}")
                self.db.insert_prices([(pid, stamp, price, shop, True) for pid in ids])
                self.db.end_crawl(crawl, "done", True, stamp, "{}")
        self.monthly_prices()                    # dashed lines too, for the other four
        self.main = self.window()

    def settle(self) -> None:
        for _ in range(8):
            self.app.processEvents()

    @staticmethod
    def geometry(chart) -> tuple:
        """Where the plot is, in the chart and inside its axes."""
        area = chart.plot.getPlotItem().vb.sceneBoundingRect()
        return (chart.plot.geometry().getRect(),
                tuple(round(v, 2) for v in area.getRect()))

    def frames(self, chart, look, act) -> list:
        """look() before, after, and at every resize, change of range and repaint."""
        from PySide6.QtCore import QObject
        seen = []

        class Watch(QObject):
            def eventFilter(self, _watched, event) -> bool:  # noqa: N802
                if event.type() in (QEvent.Type.Resize, QEvent.Type.Paint):
                    painted.append(event.type() == QEvent.Type.Paint)
                    seen.append(look())
                return False
        painted, watch = [], Watch()
        for target in (chart.plot, chart.plot.viewport()):
            target.installEventFilter(watch)
        ranged = chart.plot.getPlotItem().vb.sigRangeChanged
        note = lambda *_: seen.append(look())  # noqa: E731
        ranged.connect(note)
        self.settle()
        seen.clear()
        painted.clear()
        seen.append(look())
        act()
        self.settle()
        seen.append(look())
        ranged.disconnect(note)
        for target in (chart.plot, chart.plot.viewport()):
            target.removeEventFilter(watch)
        self.assertTrue(any(painted))            # or there was nothing to see
        return seen

    def unseen(self, chart, act) -> list:
        """The repaints of the plot while nothing should be drawn."""
        from PySide6.QtCore import QObject
        painted = []

        class Watch(QObject):
            def eventFilter(self, _watched, event) -> bool:  # noqa: N802
                if event.type() == QEvent.Type.Paint:
                    painted.append(event)
                return False
        self.settle()
        watch = Watch()
        chart.plot.viewport().installEventFilter(watch)
        act()
        self.settle()
        chart.plot.viewport().removeEventFilter(watch)
        return painted

    def test_a_shops_index_moves_nothing(self) -> None:
        self.main.show_view("dashboard")
        board = self.main.dashboard
        chart = board.chart

        def look() -> tuple:
            labels = chart._key.names
            return (self.geometry(chart), chart.plot.getPlotItem().vb.viewRange(),
                    [(id(w), w.text(), w.isVisible(), w.geometry().getRect()) for w in labels])
        for size in ((1360, 860), (1040, 640)):
            self.main.resize(*size)
            for key in board._range_buttons:
                board.set_range(key)
                for shop in ("gjirafa50", "foleja", "gjirafa50", "foleja"):
                    with self.subTest(size=size, range=key, shop=shop):
                        seen = self.frames(chart, look, board._shop_buttons[shop].click)
                        self.assertEqual(len(seen[0][2]), 5)
                        for frame in seen[1:]:
                            self.assertEqual(frame, seen[0])

    def test_the_line_itself_comes_and_goes(self) -> None:
        self.main.show_view("dashboard")
        board = self.main.dashboard
        self.settle()
        off = board.chart.plot.grab().toImage()
        button = board._shop_buttons["foleja"]
        button.click()
        self.settle()
        self.assertNotEqual(board.chart.plot.grab().toImage(), off)
        line = board.chart._series["Graphics cards, Foleja"]
        low, high = board.chart.plot.getPlotItem().vb.viewRange()[1]
        self.assertTrue(low < min(line.ys) and max(line.ys) < high)
        self.assertIn("Graphics cards, Foleja", self.readout(board.chart))
        board.refresh()                          # a crawl ended: it stays
        self.assertIn("Graphics cards, Foleja", self.readout(board.chart))
        button.click()
        self.settle()
        self.assertEqual(board.chart.plot.grab().toImage(), off)
        self.assertNotIn("Foleja", self.readout(board.chart))

    def test_a_line_that_appears_is_inside_the_chart(self) -> None:
        self.main.show_view("dashboard")
        board = self.main.dashboard
        for key in board._range_buttons:
            for shop, name in (("gjirafa50", "Gjirafa50"), ("foleja", "Foleja")):
                board.set_range(key)             # fitted while the line is hidden
                self.settle()
                board._shop_buttons[shop].click()
                self.settle()
                line = board.chart._series[f"Graphics cards, {name}"]
                low, high = board.chart.plot.getPlotItem().vb.viewRange()[1]
                with self.subTest(range=key, shop=shop):
                    self.assertTrue(line.shown)
                    self.assertLess(low, min(line.ys))
                    self.assertGreater(high, max(line.ys))
                board._shop_buttons[shop].click()

    def readout(self, chart) -> str:
        self.settle()
        chart._on_move(chart.plot.getPlotItem().vb.sceneBoundingRect().center())
        text = chart.readout.textItem.toPlainText()
        chart._hide_crosshair()
        return text

    def test_a_zoom_is_kept(self) -> None:
        self.main.show_view("dashboard")
        board = self.main.dashboard
        view = board.chart.plot.getPlotItem().vb
        view.setYRange(99.0, 101.0, padding=0)
        self.settle()
        before = view.viewRange()
        board._shop_buttons["foleja"].click()
        self.settle()
        self.assertEqual(view.viewRange(), before)

    def test_new_figures_update_the_legend_in_place(self) -> None:
        self.main.show_view("dashboard")
        board = self.main.dashboard
        chart = board.chart

        def look() -> tuple:
            labels = chart._key.names
            return self.geometry(chart), [(id(w), w.isVisible()) for w in labels]
        self.assertEqual(self.unseen(chart, board.refresh), [], "the same figures draw nothing")
        stamp = iso(NOW + timedelta(days=5))
        crawl = self.db.start_crawl("foleja", "daily", stamp, "{}")
        self.db.insert_prices([(int(p["id"]), stamp, 815.0, "foleja", True)
                               for p in self.db.products(KOSOVO) if p["shop"] == "foleja"])
        self.db.end_crawl(crawl, "done", True, stamp, "{}")
        points = len(chart._series["Graphics cards"].xs)
        seen = self.frames(chart, look, board.refresh)
        self.assertEqual(len(chart._series["Graphics cards"].xs), points + 1)
        self.assertEqual([frame for frame in seen if frame != seen[0]], [])

    def test_the_legends_row_is_kept_while_it_is_empty(self) -> None:
        self.main.show_view("dashboard")
        chart = self.main.dashboard.chart
        seen = self.frames(chart, lambda: chart.plot.geometry().getRect(), chart.clear)
        self.assertEqual(set(seen), {seen[0]})

    def test_picking_another_product_does_not_move_the_plot(self) -> None:
        ids = [self.product(f"Memorie RAM Kingston FURY {price}", "ram", price)
               for price in (9.0, 55.5, 100.0, 1290.0)]
        self.main.show_view("ram")
        view = self.main._views["ram"]
        self.settle()
        view._select_ids([ids[0]])
        for picked in ([ids[1]], [ids[2]], [ids[3]], [ids[0]]):
            with self.subTest(picked=picked):
                seen = self.frames(view.chart, lambda: (
                    self.geometry(view.chart), view.chart._key.geometry().getRect()),
                    lambda: view._select_ids(picked))
                self.assertEqual([frame for frame in seen if frame != seen[0]], [])

    def test_several_products_move_the_plot_once(self) -> None:
        """Their names need rows: it goes to its new place at once, not by way of others."""
        ids = [self.product(f"Memorie RAM Kingston FURY Beast RGB {n}, 32 GB DDR5, 6000 MHz CL30, "
                            "KF560C30BBEAK2-32", "ram", 100.0 + n) for n in range(10)]
        self.main.show_view("ram")
        view = self.main._views["ram"]
        view._select_ids([ids[0]])
        for picked, rows in ((ids[:3], 3), (ids, 4), (ids[:1], 1)):
            with self.subTest(picked=len(picked)):
                seen = self.frames(view.chart, lambda: view.chart.plot.geometry().getRect(),
                                   lambda: view._select_ids(picked))
                self.assertEqual(list(dict.fromkeys(seen)), [seen[0], seen[-1]])
                self.assertEqual(seen[-1][1], 20 * rows + 2)


class AxisLabelTests(WindowTest):
    """No two axis labels touch, however far the chart is zoomed and wherever it is
    moved. Measured from the text itself, not from the boxes the axis works with."""

    DAY = 86400.0
    APRIL = datetime(2026, 4, 1, tzinfo=timezone.utc).timestamp()

    def setUp(self) -> None:
        super().setUp()
        self.two_shops()
        self.main = self.window()

    def labels(self, chart) -> list:
        """(axis, text, where it is in the scene) for all that the axes write."""
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QFontMetricsF, QPainter, QPicture
        found = []
        for side in ("bottom", "left"):
            axis, picture = chart.plot.getAxis(side), QPicture()
            painter = QPainter(picture)
            texts = axis.generateDrawSpecs(painter)[2]
            metrics = QFontMetricsF(painter.font(), picture)
            painter.end()
            for box, _flags, text in texts:
                wide, ink = metrics.horizontalAdvance(text), metrics.tightBoundingRect(text)
                left = box.right() - wide if side == "left" else box.center().x() - wide / 2
                top = box.center().y() - metrics.height() / 2 if side == "left" else box.top()
                found.append((side, text, axis.mapRectToScene(QRectF(
                    left, top + metrics.ascent() + ink.top(), wide, ink.height()))))
            if axis.label.isVisible():
                title = axis.label.boundingRect().adjusted(4, 4, -4, -4)
                found.append((side, axis.label.toPlainText(), axis.label.mapRectToScene(title)))
        return found

    def touching(self, chart) -> list:
        """Labels over one another, or under 3 pixels apart along the dates."""
        labels = self.labels(chart)
        self.seen.update(text for _, text, _ in labels)
        out = []
        for i, (side, text, box) in enumerate(labels):
            for other_side, other, at in labels[i + 1:]:
                beside = 3.0 if side == other_side == "bottom" else 0.0
                shared = box.adjusted(-beside, 0, beside, 0).intersected(at)
                if shared.width() > 0.5 and shared.height() > 0.5:
                    out.append((text, other))
        return out

    def views(self, log: bool):
        """(dates, values) to show: from seconds to centuries, half of them where
        days and months meet, each moved somewhere else."""
        spans = [0.5 * 1.55 ** i for i in range(54)] + [self.DAY * (15 + 1.6 * i)
                                                       for i in range(54)]
        for i, span in enumerate(spans):
            middle = self.APRIL + ((i * 5) % 31 - 15) * (
                2.03 * self.DAY if i >= 54 else 0.031 * span)
            high = 0.1 * 1.065 ** i if log else 0.01 * 1.16 ** i
            at = 1.5 if log else 100.0
            at += ((i * 7) % 9 - 4) * 0.137 * high
            yield (middle - span / 2, middle + span / 2), (at - high / 2, at + high / 2)

    def sweep(self, chart, log: bool = False) -> set:
        bottom, left = chart.plot.getAxis("bottom"), chart.plot.getAxis("left")
        bad = set()
        for dates, values in self.views(log):
            bottom.setRange(*dates)              # as the plot does when it is moved
            left.setRange(*values)
            bad.update(self.touching(chart))
        return bad

    def test_no_two_labels_touch_at_any_zoom(self) -> None:
        low = self.main.minimumSize()
        for size in ((low.width(), low.height()), (1360, 860)):
            self.main.resize(*size)
            for theme in ("dark", "light"):
                self.main.apply_theme(theme)
                for key in ("dashboard", "gpu"):
                    self.main.show_view(key)
                    chart = self.main._views[key].chart
                    for mode in ("price",) if key == "dashboard" else ("price", "percent", "log"):
                        chart.set_mode("percent" if mode == "percent" else "price")
                        chart.set_log(mode == "log")
                        for _ in range(4):
                            self.app.processEvents()
                        self.seen: set = set()
                        with self.subTest(size=size, theme=theme, view=key, mode=mode):
                            self.assertEqual(self.sweep(chart, mode == "log"), set())
                            for kind in (r"\d{4}", "[A-Z][a-z]{2}", r"\d\d", r"[A-Z][a-z]{2} \d\d",
                                         r"\d\d:\d\d", r"\d\d:\d\d:\d\d"):
                                self.assertTrue(any(re.fullmatch(kind, t) for t in self.seen),
                                                f"never saw a label like {kind}")

    def test_the_value_axis_title_is_whole_at_every_size(self) -> None:
        low = self.main.minimumSize()
        for size in ((low.width(), low.height()), (1360, 860)):
            self.main.resize(*size)
            for key in ("dashboard", "ram", "gpu", "watchlist"):
                self.main.show_view(key)
                chart = self.main._views[key].chart
                for mode in ("price",) if key == "dashboard" else ("price", "percent"):
                    chart.set_mode(mode)
                    for _ in range(4):
                        self.app.processEvents()
                    axis = chart.plot.getAxis("left")
                    title = axis.label.mapRectToParent(axis.label.boundingRect())
                    with self.subTest(size=size, view=key, mode=mode):
                        self.assertGreaterEqual(title.top(), 0)
                        self.assertLessEqual(title.bottom(), axis.height())
                        self.assertNotIn("(x", axis.label.toPlainText())

    def test_the_month_is_kept_and_the_day_beside_it_goes(self) -> None:
        self.main.show_view("dashboard")
        chart = self.main.dashboard.chart
        self.seen = set()
        chart.plot.setXRange(self.APRIL - 20 * self.DAY, self.APRIL + 35 * self.DAY, padding=0)
        for _ in range(4):
            self.app.processEvents()
        dates = [text for side, text, _ in self.labels(chart) if side == "bottom" and text.strip()]
        self.assertEqual([t for t in dates if t.isalpha()], ["Apr", "May"])
        self.assertNotIn("02", dates)
        self.assertGreaterEqual(len(dates), 8)   # the other days are still there
        self.assertEqual(self.touching(chart), [])


class ToggleButtonTests(WindowTest):
    """Buttons with a selected look, judged by the pixels they draw.

    In Qt's "Windows" style, whose own minimum width is that of the style the app
    has on Windows: in Fusion, the default without a screen, the label that was cut
    off there had room to spare and nothing would show."""

    SCALES = (1.0, 1.25, 1.5, 1.75, 2.0)                  # Windows display scaling

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(QApplication.setStyle, QApplication.style().name())
        QApplication.setStyle("Windows")
        self.two_shops()
        self.monthly_prices()
        self.main = self.window()
        self.main.show_view("dashboard")
        self.main.resize(1400, 860)
        self.settle()
        self.board = self.main.dashboard

    def settle(self) -> None:
        for _ in range(4):
            self.app.processEvents()

    def toggles(self) -> list:
        from PySide6.QtWidgets import QPushButton
        found = [b for b in self.main.findChildren(QPushButton)
                 if b.isCheckable() and b.isVisible()]
        self.assertEqual(len(found), 9 + 4 + 2)            # sidebar, ranges, shops
        return found

    @staticmethod
    def drawn(button, scale: float):
        """The button's pixels inside its border, and each one's distance from the
        background there: the letters, whatever the colours."""
        import numpy as np
        from PySide6.QtCore import QPoint, QSize
        from PySide6.QtGui import QImage, QRegion
        from PySide6.QtWidgets import QWidget
        image = QImage(QSize(round(button.width() * scale), round(button.height() * scale)),
                       QImage.Format.Format_RGB32)
        image.setDevicePixelRatio(scale)
        image.fill(Qt.black)
        button.render(image, QPoint(), QRegion(), QWidget.RenderFlag(0))
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(
            image.height(), image.bytesPerLine())[:, :image.width() * 4].reshape(
            image.height(), image.width(), 4)[:, :, :3].astype(int)
        edge = round(5 * scale)
        inside = pixels[edge // 2:-(edge // 2), edge:-edge]
        return inside, np.abs(inside - inside[0, 0]).sum(axis=2)

    def letters(self, button, scale: float):
        """What is drawn in the button, cropped to it."""
        import numpy as np
        inside, ink = self.drawn(button, scale)
        seen = ink > 12                                    # not a border's faint edge
        rows, cols = np.flatnonzero(seen.any(axis=1)), np.flatnonzero(seen.any(axis=0))
        return inside[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1].copy()

    def is_cut(self, button, scale: float) -> bool:
        """Does the same button, with room all around, draw any of it differently?"""
        import numpy as np
        here = self.letters(button, scale)
        at = button.geometry()
        button.setGeometry(at.adjusted(0, 0, 80, 16))      # moves it by whole pixels
        whole = self.letters(button, scale)
        button.setGeometry(at)
        return not np.array_equal(here, whole)

    def both_states(self, button):
        """The button off, then on, with nothing else told."""
        group, was = button.group(), button.isChecked()
        button.blockSignals(True)
        if group:
            group.setExclusive(False)
        for on in (False, True):
            button.setChecked(on)
            yield on
        button.setChecked(was)
        if group:
            group.setExclusive(True)
        button.blockSignals(False)

    def test_no_letter_is_cut_off_selected_or_not(self) -> None:
        for button in self.toggles():
            for on in self.both_states(button):
                for scale in self.SCALES:
                    with self.subTest(button=button.text(), selected=on, scale=scale):
                        self.assertFalse(self.is_cut(button, scale))

    def test_a_cut_letter_would_be_seen(self) -> None:
        """The check itself, on a button narrower than its label by as much as the
        one that was cut off: 83 pixels where it takes 86."""
        button = self.board._range_buttons["real"]
        button.resize(button.sizeHint().width() - 3, button.height())
        for scale in self.SCALES:
            self.assertTrue(self.is_cut(button, scale), scale)

    def test_the_label_stays_put_when_selected(self) -> None:
        """The same share of ink in every pixel, though the colours differ."""
        board = self.board
        for button in (*board._range_buttons.values(), *board._shop_buttons.values()):
            for scale in self.SCALES:
                (off, at), (on, now_at) = [
                    (ink / ink.max(), button.geometry()) for _ in self.both_states(button)
                    for ink in (self.drawn(button, scale)[1],)]
                with self.subTest(button=button.text(), scale=scale):
                    self.assertEqual(at, now_at)
                    self.assertLess(abs(off - on).max(), 0.15)

    def test_selecting_a_range_moves_nothing(self) -> None:
        """The note below the chart is longer for some ranges; a third line brought up
        the page's scroll bar, and the row moved over by half its width."""
        from PySide6.QtCore import QPoint
        board = self.board
        for width in range(1500, 1961, 40):
            self.main.resize(width, 700)
            places = set()
            for button in board._range_buttons.values():
                button.click()
                self.settle()
                places.add((board.legend_note.height(), board.chart.height(),
                            *(b.mapTo(self.main, QPoint(0, 0)).toTuple() + b.size().toTuple()
                              for b in board._range_buttons.values())))
            with self.subTest(width=width):
                self.assertEqual(len(places), 1)


class RangeButtonTests(WindowTest):
    """A range has a button only while it has more to show than Real prices."""

    def setUp(self) -> None:
        super().setUp()
        self.two_shops()
        self.addCleanup(market.set_monthly, {})

    def open(self):
        self.main = self.window()
        self.main.fetcher = mock.Mock()
        self.main.show_view("dashboard")
        self.settle()
        return self.main.dashboard

    def settle(self) -> None:
        for _ in range(8):
            self.app.processEvents()

    @staticmethod
    def shown(board) -> list:
        return [key for key, button in board._range_buttons.items() if button.isVisible()]

    @staticmethod
    def seconds(board) -> float:
        low, high = board.chart.plot.getPlotItem().vb.viewRange()[0]
        return high - low

    def put_on_file(self) -> None:
        for holds in marketdata.SERIES:
            self.db.replace_index(holds, marketdata.FEED,
                                  [("2026-10-01", 14.0), ("2026-11-01", 15.0)])

    def test_with_nothing_more_to_show_only_the_title_is_there(self) -> None:
        for provider, said in (("off", "Settings can add monthly memory prices as dashed lines."),
                               (marketdata.FEED, "The monthly prices haven\u2019t been read yet.")):
            with self.subTest(provider=provider):
                self.settings.index_provider = provider
                marketdata.load_into_chart(self.db, self.settings)
                board = self.open()
                self.assertEqual(self.shown(board), [])
                self.assertTrue(board.index_title.isVisible())
                self.assertIn(said, board.legend_note.text())
                self.assertNotIn("3M", board.legend_note.text())
                self.assertLess(self.seconds(board), 9 * 86400)       # the real prices fill it

    def test_hiding_them_moves_nothing(self) -> None:
        from PySide6.QtCore import QPoint
        board = self.open()

        def places() -> dict:
            self.settle()
            return {name: part.mapTo(self.main, QPoint(0, 0)).toTuple() + part.size().toTuple()
                    for name, part in (
                        ("panel", board.index_panel), ("title", board.index_title),
                        ("shops", board.shop_row), ("chart", board.chart),
                        ("note", board.legend_note), ("movers", board.movers_panel))}
        for size in ((1360, 860), (1200, 760), (1040, 640)):
            self.main.resize(*size)
            hidden = places()
            for some in (("real", "3m"), ("real", "3m", "1y"), ("real", "3m", "1y", "all")):
                for key, button in board._range_buttons.items():
                    button.setVisible(key in some)
                with self.subTest(size=size, shown=some):
                    self.assertEqual(places(), hidden)
                    last = board._range_buttons[some[-1]]             # they end at the right
                    self.assertEqual(last.mapTo(board.index_panel, last.rect().topRight()).x(),
                                     board.chart.geometry().right())
            for button in board._range_buttons.values():
                button.hide()

    def test_which_ranges_there_are(self) -> None:
        from types import SimpleNamespace as Some
        board = self.open()
        now = datetime.now(timezone.utc)
        every = ("real", "3m", "1y", "all")
        for first, last, monthly, expected in (
                (9, 0, False, ()), (89, 0, False, ()), (91, 0, False, ("real", "3m")),
                (364, 0, False, ("real", "3m")), (366, 0, False, ("real", "3m", "1y")),
                (120, 60, False, ()),                   # not three months of them
                (300, 100, False, ()),                  # none of them in the last three months
                (500, 100, False, ("real", "1y")),
                (9, 0, True, every), (None, None, True, every), (None, None, False, ())):
            points = [] if first is None else [Some(when=now - timedelta(days=d))
                                               for d in (first, last)]
            board._cats = [Some(index=points, context=[(now, 100.0)] if monthly else []),
                           Some(index=[], context=[])]
            with self.subTest(first=first, last=last, monthly=monthly):
                self.assertEqual(board._ranges(), expected)

    def test_none_chosen_goes_back_to_real_prices_and_stanford_brings_them_back(self) -> None:
        self.put_on_file()
        self.settings.index_provider = marketdata.FEED
        marketdata.load_into_chart(self.db, self.settings)
        board = self.open()
        self.assertEqual(self.shown(board), ["real", "3m", "1y", "all"])
        box = self.main.settings_view.index_provider
        for key in ("3m", "1y", "all"):
            with self.subTest(key=key):
                board._range_buttons[key].click()
                self.settle()
                self.assertGreater(self.seconds(board), 30 * 86400)
                box.setCurrentIndex(box.findData("off"))
                self.main.show_view("dashboard")
                self.settle()
                self.assertEqual(self.shown(board), [])
                self.assertLess(self.seconds(board), 9 * 86400)
                self.assertIn("Settings can add monthly", board.legend_note.text())
                box.setCurrentIndex(box.findData(marketdata.FEED))
                self.main.show_view("dashboard")
                self.settle()
                self.assertEqual(self.shown(board), ["real", "3m", "1y", "all"])
                self.assertTrue(board._range_buttons["real"].isChecked())
                self.assertIn("3M, 1Y and All add", board.legend_note.text())

    def test_once_read_they_appear_by_themselves(self) -> None:
        self.settings.index_provider = marketdata.FEED
        board = self.open()
        self.assertEqual(self.shown(board), [])
        self.put_on_file()                                  # as a check in the background does
        marketdata.load_into_chart(self.db, self.settings)
        self.main._on_catalog_changed()
        self.settle()
        self.assertEqual(self.shown(board), ["real", "3m", "1y", "all"])
        self.assertTrue(board._range_buttons["real"].isChecked())

    def test_a_range_that_is_still_there_stays_chosen(self) -> None:
        self.monthly_prices()
        board = self.open()
        board._range_buttons["3m"].click()
        market.set_monthly({})
        with mock.patch.object(Dashboard, "_ranges", return_value=("real", "3m")):
            board.refresh()
        self.settle()
        self.assertEqual(self.shown(board), ["real", "3m"])
        self.assertTrue(board._range_buttons["3m"].isChecked())
        self.assertGreater(self.seconds(board), 80 * 86400)

    def test_a_range_that_goes_while_the_lines_stay_is_left_too(self) -> None:
        with mock.patch.object(Dashboard, "_ranges", return_value=("real", "3m")):
            board = self.open()
            board.refresh()
            self.settle()
            board._range_buttons["3m"].click()
        self.assertGreater(self.seconds(board), 80 * 86400)
        board.refresh()                                     # the same lines, a day too late
        self.settle()
        self.assertEqual(self.shown(board), [])
        self.assertLess(self.seconds(board), 9 * 86400)


class KeyboardFocusTests(WindowTest):
    """Tab shows where it is, everywhere; a click shows nothing."""

    def setUp(self) -> None:
        super().setUp()
        style = QApplication.style().name()
        self.addCleanup(QApplication.setStyle, style)
        QApplication.setStyle("Windows")                   # draws Qt's own dotted rectangle
        self.two_shops()
        self.monthly_prices()
        for i in range(3):
            self.product(f"Produkt {i}", "unclassified", 10.0 + i, reason="unclear")
        gpu = self.db.products(KOSOVO, category="gpu")[0]["id"]
        self.db.set_watched(gpu, True)
        self.db.add_alert(gpu, "both", 5.0, 100.0)
        self.main = self.window()
        self.main.fetcher = mock.Mock()
        self.main.resize(1400, 1000)
        self.activate(self.main)

    def settle(self) -> None:
        for _ in range(3):
            self.app.processEvents()

    def activate(self, window) -> None:
        window.activateWindow()
        self.settle()
        self.assertTrue(window.isActiveWindow())

    def press(self, key, window=None) -> None:
        from PySide6.QtTest import QTest
        QTest.keyClick(QApplication.focusWidget() or window or self.main, key)
        self.settle()

    def click(self, widget) -> None:
        """Through the window, as the mouse does it."""
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        at = widget.mapTo(widget.window(), QPoint(min(12, widget.width() // 2),
                                                  widget.height() // 2))
        QTest.mouseClick(widget.window().windowHandle(), Qt.LeftButton, Qt.NoModifier, at)
        self.settle()

    @staticmethod
    def pixels(window, part=None):
        import numpy as np
        from PySide6.QtGui import QImage
        image = window.grab(part or window.rect()).toImage().convertToFormat(QImage.Format.Format_RGB32)
        return np.frombuffer(image.constBits(), np.uint8).reshape(
            image.height(), image.width(), 4)[:, :, :3].astype(int).copy()

    @staticmethod
    def rings() -> list:
        from nandtrack.ui.focus import _Ring
        return [w for w in QApplication.allWidgets() if isinstance(w, _Ring) and w.isVisible()]

    def walk(self, window, where: str) -> list:
        """Tab once round, checking that each stop can be seen on screen."""
        import numpy as np
        from PySide6.QtCore import QPoint, QRect
        stops = []
        while True:
            self.press(Qt.Key_Tab, window)
            here = QApplication.focusWidget()
            self.assertIsNotNone(here, where)
            if stops and here is stops[0]:
                return stops
            name = f"{where}: {type(here).__name__} {getattr(here, 'text', str)()}"
            self.assertNotIn(here, stops, f"Tab is stuck at {name}")
            stops.append(here)
            ring, = self.rings()
            # All of it on screen, in a colour that stands out, around this control.
            at = QRect(ring.mapTo(window, QPoint(0, 0)), ring.size())
            self.assertTrue(window.rect().contains(at), name)
            self.assertTrue(QRect(here.mapTo(window, QPoint(0, 0)), here.size())
                            .contains(at.center()), name)
            shown = self.pixels(window, at)
            ring.hide()
            changed = np.abs(shown - self.pixels(window, at)).sum(axis=2) > 150
            ring.show()
            self.assertGreater(changed.sum(), 1.5 * (ring.width() + ring.height()), name)

    def controls(self, root) -> set:
        from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QCheckBox, QComboBox,
                                       QLineEdit, QPushButton)
        found = set()
        kinds = (QPushButton, QCheckBox, QComboBox, QLineEdit, QAbstractSpinBox,
                 QAbstractItemView)
        for w in (w for kind in kinds for w in root.findChildren(kind)):
            inside = isinstance(w.parentWidget(), (QComboBox, QAbstractSpinBox, QAbstractItemView))
            group = w.group() if isinstance(w, QPushButton) else None
            reached_by_arrows = group and group.exclusive() and not w.isChecked()
            if (w.isVisibleTo(root) and w.isEnabled() and not inside and not reached_by_arrows
                    and w.window() is root.window() and not isinstance(w, QHeaderView)):
                found.add(w)
        return found

    def test_tab_reaches_everything_and_shows_where_it_is(self) -> None:
        for theme in ("dark", "light"):
            self.main.apply_theme(theme)
            for key, view in self.main._views.items():
                with self.subTest(theme=theme, view=key):
                    self.main.show_view(key)
                    self.settle()
                    stops = self.walk(self.main, key)
                    self.assertEqual([b for b in self.main._buttons.values() if b in stops],
                                     [self.main._buttons[key]])
                    self.assertEqual(self.controls(view) - set(stops), set())
                    self.assertEqual(set(stops) - self.controls(self.main), set())

    def test_the_add_product_dialog_too(self) -> None:
        from nandtrack.ui.add_product import AddProductDialog
        dialog = AddProductDialog(self.db, self.settings, "gpu", self.main._views["gpu"])
        dialog.show()
        self.activate(dialog)
        dialog.name.setText("Samsung 9100 PRO 2TB")        # enables Add product
        stops = self.walk(dialog, "add a product")
        self.assertEqual(self.controls(dialog) - set(stops), set())
        self.assertIn(dialog.live_group, stops)
        self.click(dialog.watch)
        self.assertFalse(dialog.watch.hasFocus())
        self.assertEqual(self.rings(), [])
        self.press(Qt.Key_Tab, dialog)
        self.assertEqual(len(self.rings()), 1)
        dialog.deleteLater()                                # and the ring in it
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.activate(self.main)
        self.press(Qt.Key_Tab)
        self.assertEqual(len(self.rings()), 1)

    def test_a_click_gives_no_focus_and_hides_the_ring(self) -> None:
        from PySide6.QtWidgets import QComboBox
        board, gpu = self.main.dashboard, self.main._views["gpu"]
        for key, widgets in (
                ("dashboard", [*board._range_buttons.values(), *board._shop_buttons.values()]),
                ("gpu", [gpu.show_gone, gpu.watch_only, gpu.in_stock, gpu.log_toggle, gpu.shop]),
                ("settings", [self.main.settings_view.notify]),
                ("dashboard", list(self.main._buttons.values()))):
            self.main.show_view(key)
            self.settle()
            for widget in widgets:
                self.press(Qt.Key_Tab)                      # keys were in use just before
                self.assertEqual(len(self.rings()), 1)
                self.click(widget)
                with self.subTest(view=key, widget=type(widget).__name__,
                                  text=getattr(widget, "text", str)()):
                    self.assertFalse(widget.hasFocus())
                    self.assertEqual(self.rings(), [])
                if isinstance(widget, QComboBox):
                    self.assertTrue(widget.view().isVisible())
                    widget.hidePopup()
                    self.settle()

    def test_the_click_still_works(self) -> None:
        self.click(self.main._buttons["gpu"])
        self.assertIs(self.main.stack.currentWidget(), self.main._views["gpu"])
        tick = self.main._views["gpu"].log_toggle
        was = tick.isChecked()
        self.click(tick)
        self.assertNotEqual(tick.isChecked(), was)

    def test_tab_stops_at_the_selected_item_and_arrows_go_on_from_it(self) -> None:
        self.click(self.main._buttons["gpu"])
        self.press(Qt.Key_Tab)
        self.assertIs(QApplication.focusWidget(), self.main._buttons["gpu"])
        self.press(Qt.Key_Down)
        self.assertIs(self.main.stack.currentWidget(), self.main._views["sata_ssd"])
        self.assertIs(QApplication.focusWidget(), self.main._buttons["sata_ssd"])
        self.assertEqual(len(self.rings()), 1)

    def test_the_ring_comes_back_before_a_key_acts_on_a_control(self) -> None:
        self.main.show_view("gpu")
        self.settle()
        self.press(Qt.Key_Tab)
        here = QApplication.focusWidget()
        self.click(self.main._views["gpu"].log_toggle)
        self.assertEqual((QApplication.focusWidget(), self.rings()), (here, []))
        self.press(Qt.Key_Shift)
        self.assertEqual(self.rings(), [])
        self.press(Qt.Key_Left)
        self.assertEqual(len(self.rings()), 1)

    def test_a_table_takes_a_click_without_a_mark_and_then_the_arrows(self) -> None:
        import numpy as np
        self.main.show_view("gpu")
        view = self.main._views["gpu"]
        self.settle()
        self.click(view.table.viewport())
        self.assertTrue(view.table.hasFocus())
        self.assertEqual(self.rings(), [])
        focused = self.pixels(view.table)
        row = view.table.currentIndex().row()
        view.table.clearFocus()
        self.settle()
        self.assertTrue(np.array_equal(focused, self.pixels(view.table)))
        view.table.setFocus(Qt.MouseFocusReason)
        self.press(Qt.Key_Down)
        self.assertEqual(view.table.currentIndex().row(), row + 1)

    def test_no_column_outlines_a_clicked_cell(self) -> None:
        """Columns with a delegate of their own (the star, the price) included."""
        import numpy as np
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QTableView
        from nandtrack.ui.focus import Cells
        for table in self.main.findChildren(QTableView):
            for column in range(table.model().columnCount()):
                delegate = table.itemDelegateForColumn(column) or table.itemDelegate()
                self.assertIsInstance(delegate, Cells, f"{table} column {column}")
        self.main.show_view("gpu")
        table = self.main._views["gpu"].table
        self.main.resize(1900, 800)
        self.settle()
        for column in range(1, table.model().columnCount()):        # a click on 0 stars it
            where = table.visualRect(table.model().index(1, column)).center()
            QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, where)
            self.settle()
            self.assertEqual(table.currentIndex().column(), column)
            focused = self.pixels(table.viewport())
            table.clearFocus()
            self.settle()
            self.assertTrue(np.array_equal(focused, self.pixels(table.viewport())), column)

    def test_by_key_the_current_cell_is_outlined(self) -> None:
        import numpy as np
        self.main.show_view("gpu")
        table = self.main._views["gpu"].table
        self.settle()
        for _ in range(60):
            if table.hasFocus():
                break
            self.press(Qt.Key_Tab)
        self.assertTrue(table.hasFocus())
        with_keys = self.pixels(table.viewport())
        self.main.setAttribute(Qt.WA_KeyboardFocusChange, False)
        table.viewport().update()
        self.settle()
        changed = np.abs(with_keys - self.pixels(table.viewport())).sum(axis=2) > 150
        self.assertGreater(changed.sum(), 40)

    def test_what_was_typed_in_settings_is_kept_when_a_button_is_clicked(self) -> None:
        """It is saved when the box loses focus, which buttons no longer take from it."""
        page = self.main.settings_view
        self.main.show_view("settings")
        patch = mock.patch.object(marketdata, "fetch",
                                  return_value=marketdata.Fetched(problem="not in a test"))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(market.set_monthly, {})
        page.index_provider.setCurrentIndex(page.index_provider.findData(marketdata.FEED))
        self.settle()
        for target in (page.live, self.main._buttons["dashboard"]):
            page.index_url.setFocus(Qt.MouseFocusReason)
            page.index_url.setText(f"https://example.com/{id(target)}.csv")
            self.assertTrue(page.index_url.hasFocus())
            area = page.index_url.parentWidget()
            while not hasattr(area, "ensureWidgetVisible"):
                area = area.parentWidget()
            area.ensureWidgetVisible(target) if page.isAncestorOf(target) else None
            self.settle()
            self.click(target)
            with self.subTest(target=target.text()):
                self.assertEqual(self.settings.index_url,
                                 f"https://example.com/{id(target)}.csv")


class ThemeSwitchTests(WindowTest):
    """A switch changes what is on screen at once and the rest bit by bit. It took
    19 s in one go: every table's columns measured again, every view rebuilt."""

    ROWS = 600

    def setUp(self) -> None:
        super().setUp()
        for category, name in (("gpu", "Kartelë grafike RTX 5070 nr"), ("ram", "Memorie DDR5 nr")):
            pids = [self.product(f"{name} {i}", category) for i in range(self.ROWS)]
            self.db.insert_prices([(p, iso(NOW), 100.0 + i, "gjirafa50", True)
                                   for i, p in enumerate(pids)])
            self.db.insert_prices([(p, iso(NOW + timedelta(days=1)), 130.0 + i, "gjirafa50", True)
                                   for i, p in enumerate(pids)])
        self.main = self.window()
        self.main.fetcher = mock.Mock()
        for key in ("gpu", "ram", "settings"):
            self.main.show_view(key)
        self.settle()

    def settle(self) -> None:
        for _ in range(30):
            self.app.processEvents()

    def switch(self, theme: str) -> None:
        box = self.main.settings_view.theme
        box.setCurrentIndex(box.findData(theme))

    def ink(self, key: str) -> str:
        """The stylesheet a view is in, by its text colour's theme."""
        sheet = self.main._views[key].styleSheet()
        return next(t for t in ("dark", "light") if sheet == stylesheet(t))

    def test_what_is_on_screen_first_the_rest_in_turns(self) -> None:
        self.assertEqual({self.ink(k) for k in self.main._views}, {"dark"})
        self.switch("light")
        self.assertEqual((self.ink("settings"), self.ink("gpu")), ("light", "dark"))
        self.assertEqual(self.main.nav.styleSheet(), stylesheet("light"))
        self.main.show_view("gpu")                       # opened before its turn
        self.assertEqual((self.ink("gpu"), self.ink("review")), ("light", "dark"))
        self.settle()
        self.assertEqual({self.ink(k) for k in self.main._views}, {"light"})
        self.assertFalse(self.main.pages.styling.isActive())

    def test_one_switch_reads_no_prices_and_starts_no_other(self) -> None:
        from nandtrack import analytics
        calls = []
        self.main.settings_view.theme_changed.connect(calls.append)
        with mock.patch.object(analytics, "product_stats", side_effect=AssertionError), \
             mock.patch.object(analytics, "category_stats", side_effect=AssertionError):
            self.switch("light")
            self.settle()
            self.main.apply_theme("dark")                # not through the box
            self.settle()
        self.assertEqual(calls, ["light"])
        self.assertEqual(self.main.settings_view.theme.currentData(), "dark")

    def test_the_window_keeps_answering(self) -> None:
        longest, started = 0.0, time.perf_counter()
        self.switch("light")
        while True:
            longest = max(longest, time.perf_counter() - started)
            if not self.main.pages.unstyled:
                break
            started = time.perf_counter()
            self.app.processEvents()
        self.assertLess(longest, 0.75)                   # 0.1 s or so; seconds before

    def test_an_open_category_is_recoloured(self) -> None:
        from nandtrack.ui.theme import palette
        self.main.show_view("gpu")
        table = self.main._views["gpu"].table
        self.assertEqual(cell(table, 0, 5, Qt.ForegroundRole).color().name().upper(),
                         palette("dark")["rise"])
        self.main.apply_theme("light")
        for row in (0, self.ROWS - 1):
            self.assertEqual(cell(table, row, 5, Qt.ForegroundRole).color().name().upper(),
                             palette("light")["rise"])

    def test_columns_still_fit_their_contents(self) -> None:
        for key in ("gpu", "review"):
            self.main.show_view(key)
            table = self.main._views[key].table
            header = table.horizontalHeader()
            for col in (range(2, table.model().columnCount()) if key == "gpu" else (1, 3)):
                self.assertNotEqual(header.sectionResizeMode(col), QHeaderView.ResizeToContents)
                self.assertGreaterEqual(header.sectionSize(col), table.sizeHintForColumn(col))


class FreshFiguresTests(WindowTest):
    """Opening a view shows what the database says now, whoever changed it: each
    view is compared with one in a window whose figures were all worked out anew."""

    def setUp(self) -> None:
        super().setUp()
        self.two_shops()
        self.kits = [self.product(f"Memorie Kingston Fury 32GB (2x16GB) DDR5 6000MHz nr {i}", "ram",
                                  300.0 + i, capacity_gb=32) for i in range(12)]
        self.waiting = self.product("Kartelë grafike RTX 5070 12GB nr 99", "unclassified", 1.0,
                                    reason="x")
        self.crawler = Database(self.db.path)            # the crawl's thread has its own
        self.addCleanup(self.crawler.close)
        self.main = self.window()

    def shown(self, window) -> dict:
        """Every word and number in every view, as it is opened."""
        from PySide6.QtWidgets import QLabel
        out = {}
        for key in ("dashboard", "gpu", "ram", "ram_sodimm", "nvme_ssd", "watchlist", "review"):
            window.show_view(key)
            view = window._views[key]
            # Legend labels that were replaced go now, not at the next event loop.
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            out[key] = sorted(label.text() + label.toolTip()
                              for label in view.findChildren(QLabel)
                              if not label.isHidden())   # a name the chart may need again
            for table in (getattr(view, "table", None), getattr(view, "movers", None)):
                model = table.model() if table is not None else None
                for row in range(model.rowCount() if model else 0):
                    out[key].append([cell(table, row, col) for col in range(model.columnCount())])
        return out

    def from_scratch(self) -> dict:
        with self.db.conn:
            self.db.conn.execute("DELETE FROM meta WHERE key='derived_tables'")
        db, self.db = self.db, Database(self.db.path)
        self.addCleanup(db.close)
        return self.shown(self.window())

    def changes(self, *views: str, **now) -> None:
        """Every view is right, and these show something else than before."""
        before, self.before = self.before, self.shown(self.main)
        for key in views:
            self.assertNotEqual(self.before[key], before[key], key)
        self.assertEqual(self.before, self.from_scratch())

    def test_after_every_kind_of_change(self) -> None:
        from nandtrack import classify, recheck
        self.before = self.shown(self.main)

        stamp = iso(NOW + timedelta(days=2))
        crawl = self.crawler.start_crawl("gjirafa50", "daily", stamp, "{}")
        rows = self.db.conn.execute("SELECT id FROM products WHERE shop='gjirafa50'").fetchall()
        self.crawler.insert_prices([(r["id"], stamp, 555.0, "gjirafa50", True) for r in rows])
        self.crawler.end_crawl(crawl, "done", True, stamp, "{}")
        self.changes("dashboard", "gpu", "ram", "review")

        review.assign(self.db, [self.waiting], "gpu")
        self.changes("dashboard", "gpu", "review")

        self.main._views["ram"].select_product(self.kits[0])
        self.main._views["ram"].move_selected("ignored")
        self.changes("dashboard", "ram")

        recheck.apply(self.crawler, [recheck.Move(self.kits[1], "Memorie 16GB DDR4 SODIMM", "ram",
                                                  "ram_sodimm")],
                      classifier=mock.Mock(attributes=classify.specs))
        self.changes("dashboard", "ram", "ram_sodimm")

        self.crawler.delete_product(self.kits[2])
        self.changes("dashboard", "ram")

    def test_a_star_rebuilds_nothing_hidden_and_shows_when_opened(self) -> None:
        self.main.show_view("gpu")
        view = self.main._views["gpu"]
        with mock.patch.object(Dashboard, "refresh_in_parts", side_effect=AssertionError), \
             mock.patch.object(CategoryView, "refresh_in_parts", side_effect=AssertionError):
            view._on_cell_clicked(view.model.index(3, 0))
        self.main.show_view("dashboard")
        self.assertIn("On your watchlist: Kartelë", self.main.dashboard.watch_note.text())
        self.main.show_view("watchlist")
        self.assertEqual(self.main._views["watchlist"].model.rowCount(), 1)

    def test_the_dashboard_reads_the_products_once(self) -> None:
        from nandtrack import analytics
        with mock.patch.object(analytics, "product_stats_in_parts",
                               wraps=analytics.product_stats_in_parts) as read:
            self.main.pages.finish("dashboard")          # an hour may just have ended
            read.reset_mock()
            self.main.show_view("dashboard")
            self.assertEqual(read.call_count, 0, "nothing changed since the window opened")
            self.crawler.set_watched(self.kits[0], True)
            self.main.show_view("dashboard")
        self.assertEqual(read.call_count, 1)


class ProductTableTests(ViewTest):
    """The table works its cells out as they are drawn; it behaves as before."""

    def setUp(self) -> None:
        super().setUp()
        self.ids = [self.product(name, "gpu", price, capacity_gb=8) for name, price in (
            ("Kartelë B", 300.0), ("kartele a", 100.0), ("Kartë C", 200.0), ("Adapter", 400.0))]
        self.view = CategoryView(self.db, self.settings, "gpu")
        self.view.refresh()

    def names(self) -> list:
        return [cell(self.view.table, r, 1) for r in range(self.view.model.rowCount())]

    def test_names_sort_as_words_and_prices_as_numbers(self) -> None:
        self.view.table.sortByColumn(1, Qt.AscendingOrder)
        self.assertEqual(self.names(), ["Adapter", "Kartë C", "kartele a", "Kartelë B"])
        self.view.table.sortByColumn(4, Qt.DescendingOrder)
        self.assertEqual(self.names(), ["Adapter", "Kartelë B", "Kartë C", "kartele a"])
        self.view.refresh()
        self.assertEqual(self.names()[0], "Adapter", "the order outlives a refresh")

    def test_no_number_sorts_as_text(self) -> None:
        sizes = [None, 8, 16, 128, 512, 1000, 2000]        # 1 TB is more than 512 GB
        prices = [8.0, 9.5, 10.0, 95.5, 250.0, 1008.5, 20000.0]
        changes = [-30.0, -4.0, 0.5, 3.0, 12.0, 20.0, 100.0]
        stat = self.view.model.rows[0]
        rows = [replace(stat, id=i, capacity_gb=sizes[i], current=prices[i], peak=prices[i],
                        since_first=changes[i], week=changes[i]) for i in range(7)]
        for col in range(3, 8):
            for order, right in ((Qt.AscendingOrder, list(range(7))),
                                 (Qt.DescendingOrder, list(range(6, -1, -1)))):
                with self.subTest(column=self.view.model.headerData(col, Qt.Horizontal),
                                  order=order):
                    self.view.model.show([rows[i] for i in (3, 0, 6, 2, 5, 1, 4)])
                    self.view.table.sortByColumn(col, order)
                    self.assertEqual([s.id for s in self.view.model.rows], right)

    def test_an_unknown_change_is_below_the_rest_either_way(self) -> None:
        stat = self.view.model.rows[0]
        changes = [None, -4.0, 0.0, None, 7.0]
        rows = [replace(stat, id=i, since_first=c, week=c) for i, c in enumerate(changes)]
        for col in (5, 6):
            for order, right in ((Qt.AscendingOrder, [1, 2, 4, 0, 3]),
                                 (Qt.DescendingOrder, [4, 2, 1, 0, 3])):
                with self.subTest(column=self.view.model.headerData(col, Qt.Horizontal),
                                  order=order):
                    self.view.model.show(rows)
                    self.view.table.sortByColumn(col, order)
                    self.assertEqual([s.id for s in self.view.model.rows], right)

    def test_a_dash_under_7_days_says_why(self) -> None:
        """The same rule as "Moved most this week": in stock both now and a week ago."""
        now = datetime.now(timezone.utc)
        week = "in stock a week ago"
        cases = {"both": (True, True, ""), "new": (None, True, "from a week ago"),
                 "then": (False, True, f"wasn\u2019t {week},"),
                 "now": (True, False, "it isn\u2019t in stock now,"),
                 "neither": (False, False, f"wasn\u2019t {week} and isn\u2019t in stock now,"),
                 "unknown then": ("?", True, f"wasn\u2019t known to be {week},"),
                 "unknown now": (True, "?", "it isn\u2019t known to be in stock now,")}
        for name, (then, at_last, _) in cases.items():
            pid = self.product(name, "nvme_ssd", None)
            stock = {"?": None}
            if then is not None:
                self.db.insert_prices([(pid, (now - timedelta(days=8)).isoformat(), 100.0,
                                        "gjirafa50", stock.get(then, then))])
            self.db.insert_prices([(pid, now.isoformat(), 250.0, "gjirafa50",
                                    stock.get(at_last, at_last))])
        self.product("no price", "nvme_ssd", None)
        cases["no price"] = (None, None, "No shop price yet")
        view = CategoryView(self.db, self.settings, "nvme_ssd")
        view.refresh()
        model, seen = view.model, set()
        for r, stat in enumerate(model.rows):
            said = [model.index(r, 6).data(role) for role in (Qt.DisplayRole, Qt.ToolTipRole)]
            with self.subTest(stat.name):
                seen.add(stat.name)
                if stat.name == "both":
                    self.assertEqual(said, ["+150.0%", None])
                    continue
                self.assertEqual(said[0], "\u2014")
                self.assertIn(cases[stat.name][2], said[1])
                first = model.index(r, 5)            # compares listed prices, and says so
                self.assertEqual(first.data(), "\u2014" if stat.name in ("new", "no price")
                                 else "+150.0%")
                self.assertIn("in stock or not", first.data(Qt.ToolTipRole))
        self.assertEqual(seen, set(cases))
        for col, words in ((5, "in stock or not"), (6, "both now and a week ago")):
            self.assertIn(words, model.headerData(col, Qt.Horizontal, Qt.ToolTipRole))
        self.assertIsNone(model.headerData(4, Qt.Horizontal, Qt.ToolTipRole))

    def test_drives_show_their_real_size_and_filter_by_it(self) -> None:
        for gb in (2000, 1024, 960, 1920, 1000, 1020, 1600, 2050, 2048, 512, None):
            self.product(f"SSD {gb}", "sata_ssd", 50.0, capacity_gb=gb)
        view = CategoryView(self.db, self.settings, "sata_ssd")
        view.refresh()
        view.table.sortByColumn(3, Qt.AscendingOrder)

        def shown(col: int) -> list:
            return [cell(view.table, r, col) for r in range(view.model.rowCount())]
        self.assertEqual(shown(3), ["\u2014", "512 GB", "960 GB", "1 TB", "1.02 TB", "1.02 TB",
                                    "1.6 TB", "1.92 TB", "2 TB", "2.05 TB", "2.05 TB"])
        entries = [view.capacity.itemText(i) for i in range(view.capacity.count())]
        self.assertEqual(entries, ["Any capacity", "512 GB", "960 GB", "1 TB", "1.02 TB",
                                   "1.6 TB", "1.92 TB", "2 TB", "2.05 TB"])
        view.capacity.setCurrentIndex(entries.index("1.02 TB"))
        self.assertEqual(shown(1), ["SSD 1020", "SSD 1024"])
        view.refresh()
        self.assertEqual(view.capacity.currentText(), "1.02 TB", "the choice outlives a refresh")
        self.assertEqual(shown(1), ["SSD 1020", "SSD 1024"])

    def test_the_selection_stays_on_its_products(self) -> None:
        picked = {self.ids[0], self.ids[2]}
        self.view._select_ids(picked)
        self.assertEqual(len(self.view.chart._series), 2)
        self.view.table.sortByColumn(4, Qt.DescendingOrder)
        self.assertEqual(set(self.view._selected_ids()), picked)
        self.view.refresh()
        self.assertEqual(set(self.view._selected_ids()), picked)
        self.view._on_cell_clicked(self.view.model.index(0, 0))      # starred, so it moves
        self.assertEqual(set(self.view._selected_ids()), picked)

    def test_a_big_table_works_out_only_what_it_shows(self) -> None:
        for i in range(300):
            self.product(f"Kartelë grafike {i}", "gpu", 10.0 + i)
        self.view.resize(1200, 700)
        self.view.show()
        self.view.refresh()
        with mock.patch.object(self.view.model, "text", wraps=self.view.model.text) as asked:
            self.view.table.grab()
        products = {call.args[0].id for call in asked.call_args_list}
        self.assertGreater(len(products), 5)
        self.assertLess(len(products), 60)


class InStockOnlyTests(WindowTest):
    """"In stock only" hides what carries the out-of-stock mark, from the tables alone."""

    def setUp(self) -> None:
        super().setUp()
        self.here = self.product("Memorie Kingston 32GB DDR5 6000MHz", "ram", 300.0,
                                 capacity_gb=32, interface="DDR5-6000", brand="Kingston")
        self.sold = self.product("Memorie Corsair 32GB DDR5 6000MHz", "ram",
                                 capacity_gb=32, interface="DDR5-6000", brand="Corsair")
        self.old = self.product("Memorie Corsair 16GB DDR4 3200MHz", "ram", 90.0,
                                capacity_gb=16, interface="DDR4-3200", brand="Corsair")
        self.unsaid = self.product("Memorie Patriot 16GB DDR4 3200MHz", "ram",
                                   capacity_gb=16, interface="DDR4-3200", brand="Patriot")
        self.price(self.sold, 250.0, False)
        self.price(self.unsaid, 80.0, None)
        self.card = self.product("Kartelë grafike MSI GeForce RTX 5070 12GB", "gpu")
        self.price(self.card, 700.0, False)
        self.main = self.window()
        self.main.show_view("ram")
        self.view = self.main._views["ram"]

    def price(self, pid: int, price: float, stock, days: int = 0) -> None:
        self.db.insert_prices([(pid, iso(NOW + timedelta(days=days)), price, "gjirafa50", stock)])

    def shown(self, view=None) -> set:
        return {s.id for s in (view or self.view).model.rows}

    def test_off_at_first_and_then_only_what_has_no_mark(self) -> None:
        from nandtrack.ui.category import OUT_OF_STOCK_ROLE, PRICE_COLUMN
        self.assertFalse(self.view.in_stock.isChecked())
        self.assertEqual(self.view.count.text(), "4 of 4")
        marked = {self.view.model.rows[r].id for r in range(4)
                  if cell(self.view.table, r, PRICE_COLUMN, OUT_OF_STOCK_ROLE)}
        self.assertEqual(marked, {self.sold})
        self.view.in_stock.setChecked(True)
        self.assertEqual(self.shown(), {self.here, self.old, self.unsaid})
        self.assertEqual(self.view.count.text(), "3 of 4")
        self.view.in_stock.setChecked(False)
        self.assertEqual(len(self.shown()), 4)

    def test_it_combines_with_the_other_filters(self) -> None:
        view = self.view
        view.in_stock.setChecked(True)
        view.capacity.setCurrentIndex(view.capacity.findText("32 GB"))
        self.assertEqual((self.shown(), view.count.text()), ({self.here}, "1 of 4"))
        view.capacity.setCurrentIndex(0)
        view.search.setText("corsair")
        view._apply_filters()
        self.assertEqual(self.shown(), {self.old})
        view._clear_filters()
        view._apply_filters()
        self.assertEqual(len(self.shown()), 4)
        self.assertFalse(self.settings.in_stock_only)

    def test_one_choice_for_every_category_kept_after_a_restart(self) -> None:
        self.view.in_stock.setChecked(True)
        self.assertTrue(Settings.load().in_stock_only)
        for key in ("ram_sodimm", "gpu", "sata_ssd", "nvme_ssd"):
            self.main.show_view(key)
            self.assertTrue(self.main._views[key].in_stock.isChecked(), key)
        self.assertEqual(self.shown(self.main._views["gpu"]), set())
        self.main.show_view("gpu")
        self.main._views["gpu"].in_stock.setChecked(False)
        self.main.show_view("ram")
        self.assertFalse(self.view.in_stock.isChecked())
        self.assertEqual(len(self.shown()), 4)
        self.view.in_stock.setChecked(True)
        self.settings = Settings.load()
        again = self.window()
        again.show_view("ram")
        self.assertEqual(self.shown(again._views["ram"]), {self.here, self.old, self.unsaid})

    def test_the_watchlist_has_none_and_hides_nothing(self) -> None:
        self.db.set_watched(self.sold, True)
        self.view.in_stock.setChecked(True)
        self.main.show_view("watchlist")
        watchlist = self.main._views["watchlist"]
        self.assertFalse(watchlist.in_stock.isVisibleTo(watchlist))
        self.assertFalse(watchlist.count.isVisibleTo(watchlist))
        self.assertEqual(self.shown(watchlist), {self.sold})

    def test_a_message_where_nothing_matches(self) -> None:
        view = self.view
        self.assertFalse(view.nothing.isVisible())
        view.search.setText("no such thing")
        view._apply_filters()
        self.assertTrue(view.nothing.isVisible())
        self.assertEqual((view.nothing.text(), view.count.text()),
                         ("No product matches these filters.", "0 of 4"))
        self.assertEqual(view.nothing.geometry(), view.table.viewport().geometry())
        view.search.clear()
        view._apply_filters()
        self.assertFalse(view.nothing.isVisible())
        view.in_stock.setChecked(True)
        self.main.show_view("gpu")
        gpu = self.main._views["gpu"]
        self.assertTrue(gpu.nothing.isVisible())
        self.assertIn("1 product is hidden as out of stock", gpu.nothing.text())
        self.main.show_view("sata_ssd")
        self.assertEqual(self.main._views["sata_ssd"].nothing.text(), "No products here yet.")

    def test_no_figure_follows_it(self) -> None:
        def figures() -> list:
            from PySide6.QtWidgets import QLabel
            self.main.show_view("dashboard")
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            said = sorted(w.text() for w in self.main.dashboard.findChildren(QLabel))
            self.main.show_view("ram")
            return [said, self.view.summary.text()]
        before = figures()
        self.view.in_stock.setChecked(True)
        self.assertEqual(figures(), before)
        self.assertIn("4 products", before[1])

    def test_the_chart_and_the_export_follow_the_table_as_with_any_filter(self) -> None:
        for hide, show in (
                (lambda: self.view.in_stock.setChecked(True),
                 lambda: self.view.in_stock.setChecked(False)),
                (lambda: self.view.brand.setCurrentIndex(self.view.brand.findText("Kingston")),
                 lambda: self.view.brand.setCurrentIndex(0))):
            self.view._select_ids([self.here, self.sold])
            self.assertEqual(len(self.view.chart._series), 2)
            hide()
            self.assertEqual(self.view._selected_ids(), [self.here])
            self.assertEqual(len(self.view.chart._series), 1)
            show()
            self.assertEqual(self.view._selected_ids(), [self.here])

    def test_a_check_that_changes_only_the_stock_shows_at_once(self) -> None:
        """No price moved, so the end of the round says nothing changed."""
        self.view.in_stock.setChecked(True)
        reading = [True]
        later = iter(range(1, 9))

        class Page:
            name, error = "page", None

            def fetch(source, _products):
                stamp = iso(NOW + timedelta(days=next(later)))
                return [(self.sold, stamp, 250.0, "gjirafa50", reading[0])]

            def describe(source):
                return "page"
        worker = FetchWorker(self.db.path, 3600, False, self.settings, first_round_ms=600_000)
        worker.start()
        self.addCleanup(worker.stop)
        told = []
        worker.catalog_changed.connect(lambda: told.append(1))
        worker.catalog_changed.connect(self.main._on_catalog_changed)
        with mock.patch("nandtrack.fetcher.build_sources", lambda *a: [Page()]):
            worker.poll()
            self.assertIn(self.sold, self.shown())
            self.assertEqual(self.view.count.text(), "4 of 4")
            worker.poll()                                    # still in stock: nothing to redraw
            self.assertEqual(len(told), 1)
            reading[0] = False
            worker.poll()
            self.assertNotIn(self.sold, self.shown())
            self.assertEqual(len(told), 2)

    def test_opening_a_hidden_product_shows_that_one(self) -> None:
        """From the dashboard: the first row used to be selected in its place."""
        self.view.in_stock.setChecked(True)
        self.view.brand.setCurrentIndex(self.view.brand.findText("Corsair"))
        self.main._open_product(self.sold)                   # the tick alone hides it
        self.assertEqual(self.view._selected_ids(), [self.sold])
        self.assertFalse(self.settings.in_stock_only)
        self.assertEqual(self.view.brand.currentText(), "Corsair")
        self.assertIn("In stock only", self.main.flash_text.text())
        self.main._open_product(self.here)                   # the brand hides it
        self.assertEqual(self.view._selected_ids(), [self.here])
        self.assertEqual(self.view.brand.currentIndex(), 0)
        self.view.in_stock.setChecked(True)
        self.main._open_product(self.old)                    # nothing does
        self.assertTrue(self.settings.in_stock_only)

    def test_no_word_in_the_filters_is_cut_at_any_size(self) -> None:
        from PySide6.QtWidgets import QAbstractButton, QBoxLayout
        view, ways = self.view, set()
        bar = view._filter_bar
        for width in (self.main.minimumWidth(), 1200, 1360, 1900, self.main.minimumWidth()):
            self.main.resize(width, 640)
            for _ in range(3):
                self.app.processEvents()
            ways.add(view._second_row.direction())
            for w in (view.count, *bar.findChildren(QAbstractButton)):
                if w.isVisible():
                    self.assertGreaterEqual(w.width(), w.sizeHint().width(), (width, w.text()))
            self.assertEqual((self.main.width(), self.main.height()), (width, 640))
        self.assertEqual(ways, {QBoxLayout.LeftToRight, QBoxLayout.TopToBottom})


class StatusBarTests(WindowTest):
    """It says what is being tracked, not what the last check happened to read."""

    def test_both_shops_are_named_whatever_the_last_check_read(self) -> None:
        self.two_shops()
        window = self.window()
        for last_round in ("product pages", "Foleja daily crawl done", ""):
            window._on_cycle([], last_round, "")
            self.assertEqual(window.status_text.text(), "Tracking Gjirafa50 and Foleja \u00b7 "
                                                        "last checked just now \u00b7 checks "
                                                        "every 60 min")
            self.assertIn(last_round, window.status_text.toolTip())
        window._on_cycle([], "", "the shop did not answer")
        self.assertIn("Tracking Gjirafa50 and Foleja", window.status_text.text())
        self.assertIn("the shop did not answer", window.status_text.text())

    def test_the_window_hears_it_from_the_worker(self) -> None:
        from nandtrack.fetcher import FetchController
        from nandtrack.ui.main_window import MainWindow
        with mock.patch.object(FetchController, "start"):          # no thread, no rounds
            window = MainWindow(self.db, self.settings)
        self.addCleanup(window.deleteLater)
        window.tray.hide()
        window._clock.stop()
        window.fetcher.worker._connection_lost()
        self.assertEqual(window.status_text.text(), "Offline \u00b7 trying again every 2 min")
        window._set_status("checking")
        self.assertEqual(window.status_text.text(), "Offline \u00b7 trying now\u2026")
        window.fetcher.worker._connection_back()
        window._on_cycle([], "", "")
        self.assertIn("last checked just now", window.status_text.text())

    def test_one_shop_or_none(self) -> None:
        self.assertTrue(self.window().status_text.text().startswith(
            "No shop is being tracked \u00b7 not checked yet"))
        self.settings.track("foleja", True)
        self.assertTrue(self.window().status_text.text().startswith("Tracking Foleja \u00b7"))


class BannerTests(WindowTest):
    """No internet connection, from the window's side. Time is not waited for: the
    timers are asked whether they run, and fired by hand."""

    def setUp(self) -> None:
        super().setUp()
        self.two_shops()
        self.win = self.window()
        self.asked = []
        self.win.fetcher = mock.Mock()
        self.win.fetcher.poll_now.side_effect = lambda: self.asked.append("poll")
        self.win.fetcher.crawl_now.side_effect = lambda: self.asked.append("crawl")
        self.messages = []
        for patch in (mock.patch.object(self.win.tray, "showMessage",
                                        lambda *a: self.messages.append(a)),
                      mock.patch("nandtrack.ui.main_window.QSystemTrayIcon.supportsMessages",
                                 lambda: True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.win.show()
        self.addCleanup(self.win.hide)
        self.app.processEvents()
        self.lost = datetime.now(timezone.utc) - timedelta(minutes=3)

    def lose(self, shown: bool = True) -> None:
        self.win._on_connection(self.lost.isoformat())
        if shown:
            self.fire(self.win._banner_wait)

    def fire(self, timer) -> None:
        self.assertTrue(timer.isActive())
        timer.stop()
        timer.timeout.emit()

    def shown(self) -> bool:
        return self.win.banner.isVisible()

    def test_a_brief_drop_shows_nothing(self) -> None:
        self.lose(shown=False)
        self.assertFalse(self.shown())
        self.assertEqual(self.win._banner_wait.interval(), 10_000)
        self.assertEqual(self.win.tray.toolTip(), "NANDTrack")
        self.win._on_connection("")
        self.assertFalse(self.win._banner_wait.isActive())
        self.assertEqual(self.win.flash_text.text(), "")

    def test_it_says_since_when_and_how_old_the_prices_are(self) -> None:
        now = datetime.now(timezone.utc)
        for shop in ("gjirafa50", "foleja"):
            for crawl in self.db.crawls(shop):
                self.db.end_crawl(crawl["id"], "abandoned", False, iso(now), "{}")
        read = now - timedelta(hours=1, minutes=8, seconds=5)
        for shop, stamp in (("gjirafa50", read), ("foleja", read + timedelta(minutes=3))):
            self.db.end_crawl(self.db.start_crawl(shop, "daily", iso(stamp), "{}"), "done", True,
                              iso(stamp), "{}")
        from nandtrack.ui.banner import moment
        self.lose()
        self.assertEqual(self.win.banner.title.text(),
                         f"No internet connection since {moment(self.lost)}")
        self.assertEqual(self.win.banner.detail.text(),
                         f"The prices on screen are from the crawl at {moment(read)}, "
                         "1 h 8 min old.")
        late = now + timedelta(hours=5)                  # a shop that is days behind is named
        self.db.end_crawl(self.db.start_crawl("foleja", "daily", iso(late), "{}"), "done", True,
                          iso(late), "{}")
        self.assertRegex(self.win._price_age(), "Prices on screen: Gjirafa50's 1 h 8 min old, Foleja's ")

    def test_it_stays_on_every_view_and_blocks_none(self) -> None:
        self.lose()
        for key, view in self.win._views.items():
            self.win.show_view(key)
            self.app.processEvents()
            self.assertTrue(self.shown(), key)
            top = self.win.banner.mapToGlobal(self.win.banner.rect().bottomLeft()).y()
            self.assertGreater(view.mapToGlobal(view.rect().topLeft()).y(), top, key)
            self.assertTrue(view.isEnabled() and view.isVisible(), key)
        self.win.show_view("ram")
        view = self.win._views["ram"]
        view.search.setText("nothing is called this")
        view._apply_filters()
        self.assertEqual(view.model.rowCount(), 0)       # search still answers
        self.assertIsNone(QApplication.activeModalWidget())
        self.assertIsNone(self.win.banner.findChild(QAbstractButton, "Close"))
        self.assertEqual([b.text() for b in self.win.banner.findChildren(QAbstractButton)],
                         ["Retry"])

    def test_failed_rounds_leave_it_and_only_the_connection_takes_it_away(self) -> None:
        self.lose()
        for _ in range(3):
            self.win._on_cycle([], "", "still no internet connection")
            self.assertTrue(self.shown())
        self.win._on_cycle([], "", "")                   # whatever a round says
        self.assertTrue(self.shown())
        self.win._on_connection("")
        self.assertFalse(self.shown())
        self.assertRegex(self.win.flash_text.text(), "^Connected again after 3 min")

    def test_retry_and_check_now_try_and_say_how_it_went(self) -> None:
        self.lose()
        banner = self.win.banner
        check = next(b for b in self.win.findChildren(QAbstractButton) if b.text() == "Check now")
        for button in (banner.button, check):
            self.asked.clear()
            button.click()
            self.assertEqual(self.asked, ["poll"])
            self.assertEqual(banner.result.text(), "Trying to connect\u2026")
            self.assertFalse(banner.button.isEnabled())
            self.win._on_cycle([], "", "still no internet connection")
            self.assertEqual(banner.result.text(), "Trying to connect\u2026", "seen, however fast")
            self.fire(banner._hold)
            self.assertRegex(banner.result.text(), r"^Tried at \d\d:\d\d: still no connection\.$")
            self.assertTrue(banner.button.isEnabled())
        banner.button.click()
        self.win._on_connection("")
        self.assertFalse(self.shown())
        self.assertIn("Connected again", self.win.flash_text.text())
        self.lose()
        self.assertEqual(banner.result.text(), "", "a new outage starts clean")
        self.assertTrue(banner.button.isEnabled())

    def test_asking_before_the_banner_is_due_brings_it_at_once(self) -> None:
        self.lose(shown=False)
        self.win._manual_poll()
        self.assertTrue(self.shown())
        self.assertFalse(self.win._banner_wait.isActive())

    def test_online_check_now_is_what_it_was(self) -> None:
        self.win._manual_poll()
        self.assertEqual((self.asked, self.shown()), (["poll"], False))

    def test_retry_keeps_the_keyboard_where_it_was(self) -> None:
        self.lose()
        self.win.activateWindow()
        banner = self.win.banner
        banner.button.setFocus(Qt.TabFocusReason)
        had = banner.button.hasFocus()
        banner.button.click()
        self.win._on_cycle([], "", "still no internet connection")
        self.fire(banner._hold)
        self.assertTrue(had and banner.button.hasFocus())

    def test_the_tray_shows_it_for_as_long_as_it_lasts(self) -> None:
        def icon():
            return self.win.tray.icon().pixmap(16, 16).toImage()
        before = icon()
        self.lose()
        self.assertTrue(icon() != before)
        self.assertIn("no internet connection since", self.win.tray.toolTip())
        self.win._on_connection("")
        self.assertTrue(icon() == before)
        self.assertEqual(self.win.tray.toolTip(), "NANDTrack")

    def test_one_notification_an_outage_and_only_out_of_sight(self) -> None:
        wait = self.win._notify_wait
        self.assertEqual(wait.interval(), 300_000)
        self.lose()
        self.assertFalse(wait.isActive(), "the banner is in sight")
        self.win.hide()
        self.assertTrue(wait.isActive())
        self.win.show()
        self.assertFalse(wait.isActive())
        self.win.showMinimized()
        self.app.processEvents()
        self.assertTrue(wait.isActive(), "minimised is out of sight too")
        self.fire(wait)
        self.assertEqual(len(self.messages), 1)
        self.assertIn("No internet connection", self.messages[0][0])
        self.win.showNormal()
        self.win.hide()
        self.assertFalse(wait.isActive(), "told once")
        self.win._on_connection("")
        self.lose()
        self.assertTrue(wait.isActive(), "a new outage")
        self.win._on_connection("")
        self.assertFalse(wait.isActive(), "back in time")
        self.settings.notifications = False
        self.lose()
        self.fire(wait)
        self.assertEqual(len(self.messages), 1)

    def test_clicking_the_notification_opens_the_window(self) -> None:
        self.win.hide()
        self.win.tray.messageClicked.emit()
        self.assertTrue(self.win.isVisible())


class OutageEndToEndTests(ViewTest):
    """The real window, controller and worker thread; only the connection is played."""

    def setUp(self) -> None:
        super().setUp()
        from nandtrack.ui import main_window
        self.settings.track("gjirafa50", True)
        self.crawls = []

        def run_shops(db, shops, **_):
            self.crawls.append(self.internet[0])
            return []
        for patch in (mock.patch.object(main_window, "BANNER_AFTER_MS", 150),
                      mock.patch("nandtrack.fetcher.HINT_SETTLES_MS", 20),
                      mock.patch("nandtrack.fetcher.build_sources", lambda *a: []),
                      mock.patch.object(discovery, "run_shops", run_shops)):
            patch.start()
            self.addCleanup(patch.stop)

    def open(self):
        from nandtrack.ui.main_window import MainWindow
        window = MainWindow(self.db, self.settings, at_logon=True)      # first round: in 1 min
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.fetcher.shutdown)
        window.show()
        self.addCleanup(window.hide)
        return window

    def until(self, ready, why: str) -> None:
        end = time.monotonic() + 8
        while not ready():
            self.assertLess(time.monotonic(), end, why)
            self.app.processEvents()
            time.sleep(0.005)

    def test_the_cable_is_pulled_and_put_back(self) -> None:
        window = self.open()
        watch, banner = window.fetcher._watch, window.banner
        with self.assertLogs("nandtrack.fetcher", "INFO") as said:
            self.internet[0] = False
            watch.say(False)
            self.until(banner.isVisible, "the banner")
            self.assertEqual(self.crawls, [])
            banner.button.click()                        # Windows still says no
            self.until(lambda: "still no connection" in banner.result.text(), "the answer")
            self.internet[0] = True
            watch.say(True)
            self.until(lambda: not banner.isVisible(), "gone by itself")
            self.until(lambda: self.crawls == [True], "a check straight away")
        lines = [line for line in said.output if "connection" in line]
        self.assertEqual(len(lines), 2, lines)

    def test_retry_works_though_windows_says_there_is_no_internet(self) -> None:
        FakeWatch.says = False                           # started without one
        self.internet[0] = False
        window = self.open()
        self.until(window.banner.isVisible, "noticed at the start")
        self.internet[0] = True
        window.banner.button.click()
        self.until(lambda: not window.banner.isVisible(), "connected")
        self.until(lambda: self.crawls == [True], "the check goes on")

    def test_windows_alone_can_not_bring_it_up(self) -> None:
        window = self.open()
        window.fetcher._watch.say(False)                 # wrong: a try gets through
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertFalse(window.banner.isVisible())
        self.assertIsNone(window._offline_since)


class TaskbarIdentityTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "a Windows taskbar matter")
    def test_from_source_the_process_has_its_own_id(self) -> None:
        import subprocess
        code = ("import ctypes; from nandtrack.app import own_taskbar_identity as own; own(); "
                "p = ctypes.c_wchar_p(); ctypes.windll.shell32."
                "GetCurrentProcessExplicitAppUserModelID(ctypes.byref(p)); print(p.value)")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             cwd=str(Path(__file__).resolve().parent.parent))
        self.assertEqual(out.stdout.strip(), "NANDTrack", out.stderr)

    def test_the_built_exe_is_left_alone(self) -> None:
        from unittest import mock
        from nandtrack.app import own_taskbar_identity
        with mock.patch.object(sys, "frozen", True, create=True):
            self.assertFalse(own_taskbar_identity())


class DelistingNoteTests(ViewTest):
    """Delisting that has stopped says so: in Settings at once, in the status
    bar from the second full crawl in a row. A shop's first full crawl is no part of it."""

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
        self.assertTrue(self.note().startswith(
            "Products that Gjirafa50 has stopped selling may still be listed here. The last full "
            "crawl met 4 products on two pages and may have missed others, so it can't tell what "
            "is gone. Prices are still recorded."), self.note())
        self.assertNotIn("no longer sold", self.status())
        self.full(complete=False)
        self.assertIn("The last 2 full crawls couldn't tell what is gone: the latest didn't get "
                      "through every list.", self.note())
        self.assertIn("Products no longer sold at Gjirafa50 may still be listed - see Settings",
                      self.status())
        self.full(counted=True)
        self.assertEqual(self.note(), "")
        self.assertNotIn("no longer sold", self.status())

    def test_a_first_full_crawl_is_no_cause_for_a_warning(self) -> None:
        for flaw in ({"repeats": 4}, {"complete": False}):
            self.db.conn.execute("DELETE FROM crawls")
            self.daily()                         # reads what is in stock only
            self.full(**flaw)
            self.assertEqual(self.note(), "")
            self.full(**flaw)                    # by now something could be missing
            self.assertIn("The last full crawl", self.note())
            self.full(**flaw)
            self.assertIn("The last 2 full crawls", self.note())

    def test_a_long_history_does_not_hide_a_warning(self) -> None:
        for _ in range(61):                      # more than are looked at
            self.full(repeats=1)
        self.assertEqual(discovery.delisting_paused(self.db, "gjirafa50")[0], 60)

    def test_a_shop_switched_off_is_not_mentioned(self) -> None:
        self.full(counted=True)
        self.full(repeats=1)
        self.assertNotEqual(self.note(), "")
        self.settings.track("gjirafa50", False)
        self.assertEqual(self.note(), "")


class AutostartTests(ViewTest):
    """Start with Windows: a value under HKCU's Run key, and Task Manager's flag
    for it. Tested on the run's own keys (tests/__init__), never on yours."""

    def setUp(self) -> None:
        super().setUp()
        from nandtrack import autostart
        if not autostart.supported():
            self.skipTest("Windows only")
        import winreg
        self.winreg, self.autostart = winreg, autostart
        from tests import APPROVED_KEY, RUN_KEY, remove_test_keys
        self.KEY, self.APPROVED = RUN_KEY, APPROVED_KEY
        self.assertIn("NANDTrack-tests", autostart.RUN_KEY)      # never the real one
        self.assertIn("NANDTrack-tests", autostart.APPROVED_KEY)
        self.addCleanup(remove_test_keys)

    def put(self, key: str, value) -> None:
        with self.winreg.CreateKey(self.winreg.HKEY_CURRENT_USER, key) as k:
            kind = self.winreg.REG_BINARY if isinstance(value, bytes) else self.winreg.REG_SZ
            self.winreg.SetValueEx(k, "NANDTrack", 0, kind, value)

    def on_the_real_folder(self):
        """As a copy on %APPDATA%\\NANDTrack would be. Only the answer changes:
        without NANDTRACK_HOME the data folder itself would be the real one."""
        return mock.patch.object(self.autostart, "scratch_folder", lambda: False)

    def test_off_by_default(self) -> None:
        self.assertFalse(Settings().start_with_windows)

    def test_the_clean_up_never_deletes_a_key_outside_the_tests_own(self) -> None:
        import tests
        real = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with mock.patch.object(tests, "RUN_KEY", real), \
             mock.patch.object(tests, "APPROVED_KEY", real.replace("Run", "StartupApproved")), \
             mock.patch.object(tests, "REGISTRY", r"Software\Microsoft\Windows\CurrentVersion"), \
             mock.patch.object(tests, "PARENT", r"Software\Microsoft"), \
             mock.patch.object(self.winreg, "DeleteKey") as deleted:
            tests.remove_test_keys()
        self.assertEqual(deleted.call_count, 0)
        with mock.patch.object(self.winreg, "DeleteKey") as deleted:
            tests.remove_test_keys()
        self.assertEqual([c.args[1] for c in deleted.call_args_list],
                         [tests.RUN_KEY, tests.APPROVED_KEY, tests.REGISTRY, tests.PARENT])

    def test_on_writes_a_minimised_command_off_removes_it(self) -> None:
        self.assertIsNone(self.autostart.registered(self.KEY))
        self.assertTrue(self.autostart.sync(True, self.KEY))
        cmd = self.autostart.registered(self.KEY)
        self.assertTrue(cmd.endswith(" --minimised"), cmd)
        self.assertIn("run.py", cmd)                    # from source; the .exe when frozen
        self.assertTrue(self.autostart.sync(False, self.KEY))
        self.assertIsNone(self.autostart.registered(self.KEY))
        self.assertTrue(self.autostart.sync(False, self.KEY))   # already off: fine

    def test_a_missing_entry_is_put_back_at_launch_and_the_log_says_so(self) -> None:
        with self.on_the_real_folder(), self.assertLogs("nandtrack.autostart", "WARNING") as said:
            self.assertEqual(self.autostart.at_launch(True), "restored")
        self.assertEqual(self.autostart.registered(), self.autostart.command())
        self.assertIn("missing", said.output[0])

    def test_one_there_is_kept_with_a_fresh_path(self) -> None:
        self.put(self.KEY, '"C:\\old\\NANDTrack.exe" --minimised')
        with self.on_the_real_folder():
            self.assertEqual(self.autostart.at_launch(True), "kept")
        self.assertEqual(self.autostart.registered(), self.autostart.command())

    def test_switched_off_in_task_manager_it_is_not_put_back(self) -> None:
        self.put(self.APPROVED, bytes([3]) + bytes(11))
        with self.on_the_real_folder():
            self.assertTrue(self.autostart.switched_off_in_task_manager())
            self.assertEqual(self.autostart.at_launch(True), "switched off in Task Manager")
        self.assertIsNone(self.autostart.registered())
        self.put(self.APPROVED, bytes([2]) + bytes(11))           # switched on again there
        with self.on_the_real_folder():
            self.assertFalse(self.autostart.switched_off_in_task_manager())
            self.assertEqual(self.autostart.at_launch(True), "restored")

    def test_off_in_settings_removes_it_at_launch(self) -> None:
        self.put(self.KEY, "x")
        with self.on_the_real_folder():
            self.assertEqual(self.autostart.at_launch(False), "off")
        self.assertIsNone(self.autostart.registered())

    def test_a_copy_on_another_data_folder_leaves_it_alone(self) -> None:
        self.put(self.KEY, "yours")                     # tests run with NANDTRACK_HOME set
        self.assertFalse(self.autostart.applies())
        self.assertEqual(self.autostart.at_launch(False), "left alone")
        self.assertEqual(self.autostart.registered(), "yours")
        self.winreg.DeleteKey(self.winreg.HKEY_CURRENT_USER, self.KEY)
        self.assertEqual(self.autostart.at_launch(True), "left alone")
        self.assertIsNone(self.autostart.registered())

    def test_the_settings_checkbox_saves_and_registers(self) -> None:
        from nandtrack.ui.settings_view import SettingsView
        calls = []
        with self.on_the_real_folder(), \
             mock.patch.object(self.autostart, "sync", lambda on: calls.append(on) or True), \
             mock.patch.object(Settings, "save", lambda s: None):
            view = SettingsView(self.db, self.settings)
            self.assertTrue(view.autostart.isEnabled())
            self.assertFalse(view.autostart.isChecked())
            view.autostart.setChecked(True)
            view.autostart.setChecked(False)
        self.assertEqual(calls, [True, False])
        self.assertFalse(self.settings.start_with_windows)

    def test_the_checkbox_says_when_task_manager_has_it_off(self) -> None:
        from nandtrack.ui.settings_view import SettingsView
        self.put(self.APPROVED, bytes([3]) + bytes(11))
        said = []
        with self.on_the_real_folder(), mock.patch.object(Settings, "save", lambda s: None):
            view = SettingsView(self.db, self.settings)
            view.notice.connect(said.append)
            view.autostart.setChecked(True)
        self.assertEqual(len(said), 1)
        self.assertIn("Task Manager", said[0])
        self.assertIsNotNone(self.autostart.registered())

    def test_on_another_data_folder_the_checkbox_changes_nothing(self) -> None:
        from nandtrack.ui.settings_view import SettingsView
        with mock.patch.object(Settings, "save", lambda s: None):
            view = SettingsView(self.db, self.settings)
            self.assertFalse(view.autostart.isEnabled())
            self.assertIn("NANDTRACK_HOME", view.autostart_why.text())
            view.autostart.setChecked(True)              # as if it could be clicked
        self.assertIsNone(self.autostart.registered())


class StartFailureTests(ViewTest):
    """A start that fails says so: in the log, and on screen if it stops."""

    def setUp(self) -> None:
        super().setUp()
        hooks = sys.excepthook, __import__("threading").excepthook
        self.addCleanup(lambda: (setattr(sys, "excepthook", hooks[0]),
                                 setattr(__import__("threading"), "excepthook", hooks[1])))

    def test_an_error_that_stops_the_start_is_logged_and_shown(self) -> None:
        from nandtrack import app as start
        one = mock.Mock(**{"start.return_value": "run"})
        with mock.patch.object(start, "SingleInstance", return_value=one), \
             mock.patch.object(start, "_run", side_effect=RuntimeError("boom")), \
             mock.patch.object(start.MessageBox, "critical") as box, \
             mock.patch.object(sys, "argv", ["run.py", "--minimised"]), \
             self.assertLogs("nandtrack.app", "INFO") as said:
            self.assertEqual(start.main(), 1)
        self.assertIn("starting", said.output[0])
        self.assertIn("--minimised", said.output[0])
        self.assertTrue(any("could not start" in line and "boom" in line for line in said.output))
        self.assertIn("could not start", box.call_args[0][2])
        one.release.assert_called_once()

    def shown(self, saved, windows: str = "", **broken) -> tuple:
        """The message of a start that fails: (its first line, what it is drawn on)."""
        from nandtrack import app as start
        from nandtrack.paths import config_path
        kept = config_path().read_bytes() if config_path().exists() else None
        self.addCleanup(lambda: config_path().write_bytes(kept) if kept is not None
                        else config_path().unlink(missing_ok=True))
        config_path().unlink(missing_ok=True)
        if saved is not None:
            config_path().write_text(saved, encoding="utf-8")
        boxes, verdict = [], broken.pop("verdict", "run")

        def look(box) -> int:
            box.show()
            self.app.processEvents()
            boxes.append((box.text().splitlines()[0],
                          box.grab().toImage().pixelColor(3, 3).name()))
            box.hide()
            return 1
        one = mock.Mock(path="there", **{"start.return_value": verdict})
        hints = mock.Mock(**{"colorScheme.return_value": getattr(
            Qt.ColorScheme, windows or "Unknown")})
        with mock.patch.object(start, "SingleInstance", return_value=one), \
             mock.patch.object(start.MessageBox, "exec", look), \
             mock.patch.object(start.QGuiApplication, "styleHints", return_value=hints), \
             mock.patch.object(sys, "argv", ["run.py"]), \
             mock.patch.multiple(start, **{"Database": mock.Mock(), **broken}), self.assertLogs("nandtrack", "INFO"):
            self.assertEqual(start.main(), 1)
        self.assertEqual(len(boxes), 1)
        return boxes[0]

    def test_its_message_is_in_the_theme_you_chose(self) -> None:
        from nandtrack.ui.theme import palette
        database = {"Database": mock.Mock(side_effect=OSError("no"))}
        window = {"MainWindow": mock.Mock(side_effect=RuntimeError("no"))}
        for theme, windows in (("dark", "Light"), ("light", "Dark")):
            for said, how in (("The price database could not be opened.", database),
                              ("NANDTrack could not start, so it is not collecting prices.", window),
                              ("NANDTrack is already running on this data folder but is not "
                               "answering.", {"verdict": "stuck"})):
                with self.subTest(theme=theme, said=said):
                    self.assertEqual(self.shown(json.dumps({"theme": theme}), windows, **how),
                                     (said, palette(theme)["bg"].lower()))

    def test_without_settings_it_is_dark_or_light_as_windows_is(self) -> None:
        from nandtrack.ui.theme import palette
        for saved in (None, "{not json", "[1]", "{}", '{"theme": 3}', '{"theme": "blue"}'):
            for windows, theme in (("Dark", "dark"), ("Light", "light"), ("Unknown", "light")):
                with self.subTest(saved=saved, windows=windows):
                    self.assertEqual(
                        self.shown(saved, windows, Database=mock.Mock(side_effect=OSError("no")))[1],
                        palette(theme)["bg"].lower())

    def test_nothing_wrong_with_its_colours_stops_the_message(self) -> None:
        bad = mock.Mock(side_effect=KeyError("ink"))
        for name, how in (("no stylesheet", {"stylesheet": bad}),
                          ("no text", {"stylesheet": mock.Mock(return_value=7)}),
                          ("no sense", {"stylesheet": mock.Mock(return_value="QWidget {{{ ;")}),
                          ("no style", {"use_own_style": bad}),
                          ("no icon", {"app_icon": bad}),
                          ("no settings", {"Settings": bad})):
            with self.subTest(name):
                self.assertTrue(self.shown('{"theme": "dark"}', MainWindow=bad, **how)[0]
                                .startswith("NANDTrack could not start"))

    def test_a_copy_that_leaves_it_to_another_says_so(self) -> None:
        from nandtrack import app as start
        one = mock.Mock(**{"start.return_value": "exit"})
        with mock.patch.object(start, "SingleInstance", return_value=one), \
             mock.patch.object(sys, "argv", ["run.py", "--minimised"]), \
             self.assertLogs("nandtrack.app", "INFO") as said:
            self.assertEqual(start.main(), 0)
        self.assertIn("another copy has this data folder", said.output[-1])

    def test_an_error_nothing_catches_goes_to_the_log(self) -> None:
        from nandtrack import app as start
        start.log_uncaught_errors()
        try:
            raise ValueError("lost before")
        except ValueError:
            error = sys.exc_info()
        with self.assertLogs("nandtrack.app", "CRITICAL") as said:
            sys.excepthook(*error)
        self.assertIn("lost before", "\n".join(said.output))

if __name__ == "__main__":
    unittest.main()
