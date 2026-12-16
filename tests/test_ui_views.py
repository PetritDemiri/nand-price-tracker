"""The step 6 views: the first-run panel, the review list, the category filters.

Needs Qt: runs offscreen, and skips if PySide6 is not installed.
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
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


if __name__ == "__main__":
    unittest.main()
