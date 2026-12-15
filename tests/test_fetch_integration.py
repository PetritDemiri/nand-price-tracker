"""Step 4: what each poll reads, and listed products in the rest of the app.

Offline and Qt-free. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import analytics, calibrate, discovery  # noqa: E402
from nandtrack.db import DELISTED, Database, iso  # noqa: E402
from nandtrack.discovery import DAILY, WEEKLY  # noqa: E402
from nandtrack.sources import HttpSource  # noqa: E402

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def listed(db: Database, shop_id: str, category: str = "gpu", name: str = "",
           seen: str = "", watched: bool = False) -> int:
    pid = db.add_discovered({
        "shop": "gjirafa50", "shop_id": shop_id, "sku": f"gjirafa50:{shop_id}",
        "name": name or f"Item {shop_id}", "url": f"https://gjirafa50.com/item-{shop_id}",
        "category": category, "brand": "", "capacity_gb": None, "form_factor": "",
        "interface": "", "review_reason": None, "seen": seen or iso(NOW)})
    if watched:
        db.set_watched(pid, True)
    return pid


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))

    def tearDown(self) -> None:
        self.db.close()

    def products(self):
        return [{"id": int(r["id"]), "sku": r["sku"], "url": r["url"], "shop": r["shop"],
                 "shop_id": r["shop_id"], "watched": bool(r["watched"]),
                 "last_seen": r["last_seen"]} for r in self.db.products()]


class PageSelectionTests(Base):
    """Which product pages a poll reads."""

    def setUp(self) -> None:
        super().setUp()
        self.crawl_stamp = iso(NOW - timedelta(hours=2))
        self.covered = listed(self.db, "1", seen=self.crawl_stamp)          # in the last crawl
        self.not_in_listings = listed(self.db, "2", seen=iso(NOW - timedelta(days=9)))
        self.starred = listed(self.db, "3", seen=self.crawl_stamp, watched=True)
        self.plain = listed(self.db, "4", seen=self.crawl_stamp)

    def source(self, use_config: bool, use_watched: bool) -> HttpSource:
        src = HttpSource(use_config=use_config, use_watched=use_watched,
                         covered_since=self.crawl_stamp)
        src.config = {"products": {
            "gjirafa50:1": {"url": "https://gjirafa50.com/item-1", "adapter": "gjirafa50"},
            "gjirafa50:2": {"url": "https://gjirafa50.com/item-2", "adapter": "gjirafa50"},
        }}
        return src

    def read(self, src: HttpSource):
        return sorted(p["sku"] for p in src._ordered(self.products()))

    def test_the_crawler_owns_what_it_priced_your_page_list_keeps_the_rest(self) -> None:
        # item-1 was in the last crawl: not read twice. item-2 (like the Samsung,
        # live but in no listing) still is.
        self.assertEqual(self.read(self.source(True, False)), ["gjirafa50:2"])

    def test_starred_listed_products_get_their_page_read(self) -> None:
        self.assertEqual(self.read(self.source(False, True)), ["gjirafa50:3"])
        self.assertEqual(self.read(self.source(True, True)), ["gjirafa50:2", "gjirafa50:3"])

    def test_nothing_without_opt_in(self) -> None:
        src = self.source(False, False)
        self.assertEqual(self.read(src), [])
        self.assertFalse(src.available())


class ProductListTests(Base):
    def test_unclassified_and_delisted_are_out_starred_delisted_stays(self) -> None:
        keep = listed(self.db, "1")
        listed(self.db, "2", category="unclassified")
        gone = listed(self.db, "3")
        starred_gone = listed(self.db, "4", watched=True)
        for pid in (gone, starred_gone):
            self.db.update_discovered(pid, {"status": DELISTED})
        self.assertEqual(sorted(int(r["id"]) for r in self.db.products()),
                         [keep, starred_gone])


class RunDueTests(Base):
    def crawler(self):
        from tests.test_discovery_crawl import RULES, FakeShop
        shop = FakeShop()
        return discovery.Crawler(self.db, RULES, get=shop.get, wait=lambda s, c: True,
                                 now=lambda: NOW)

    def test_the_first_crawl_is_the_weekly_one(self) -> None:
        result = discovery.run_due(self.db, crawler=self.crawler(), now=NOW)
        self.assertEqual((result.kind, result.finished), (WEEKLY, True))

    def test_nothing_due_means_no_request_unless_forced(self) -> None:
        discovery.run_due(self.db, crawler=self.crawler(), now=NOW)
        self.assertIsNone(discovery.run_due(self.db, crawler=self.crawler(), now=NOW))
        forced = discovery.run_due(self.db, crawler=self.crawler(), now=NOW, force=True)
        self.assertEqual(forced.kind, DAILY)

    def test_a_running_crawl_is_carried_on_not_restarted(self) -> None:
        c = self.crawler()
        c.start(DAILY)
        c.run(budget_seconds=0.001)                   # one page, then out of budget
        self.assertEqual(discovery.progress(self.db, c),
                         "daily crawl: 0 of 3 lists read, 1 pages")
        result = discovery.run_due(self.db, crawler=self.crawler(), now=NOW)
        self.assertEqual(result.crawl_id, self.db.crawls("gjirafa50")[0]["id"])
        self.assertEqual(len(self.db.crawls("gjirafa50")), 1)
        self.assertEqual(discovery.progress(self.db, c), "", "finished: nothing running")


class ListedProductsInAnalyticsTests(Base):
    """Products from a shop's listings have no modelled baseline: the app must
    show their real figures and never invent a model figure for them."""

    def setUp(self) -> None:
        super().setUp()
        self.pid = listed(self.db, "1", category="gpu", name="Kartelë grafike RTX 5070")
        week_ago = iso(NOW - timedelta(days=8))
        self.db.insert_prices([(self.pid, week_ago, 700.0, "gjirafa50", True),
                               (self.pid, iso(NOW), 650.0, "gjirafa50", True, 700.0)])

    def test_stats_are_real_only(self) -> None:
        [stat] = analytics.product_stats(self.db, category="gpu")
        self.assertEqual((stat.current, stat.current_kind), (650.0, analytics.OBSERVED))
        self.assertIsNone(stat.baseline)
        self.assertIsNone(stat.since_surge)
        self.assertAlmostEqual(stat.week, -100 * 50 / 700)
        self.assertIsNone(stat.month)                     # no reading 30 days back: no guess

    def test_category_card_movers_chart_and_calibration_cope(self) -> None:
        gpu = next(c for c in analytics.category_stats(self.db) if c.key == "gpu")
        self.assertEqual((gpu.count, gpu.average), (1, 650.0))
        self.assertEqual([m[0].id for m in analytics.movers(self.db)], [self.pid])
        layers = analytics.chart_layers(self.db, self.pid)
        self.assertEqual((layers.backdrop, layers.baseline), ([], None))
        self.assertEqual(len(layers.observed), 2)
        self.assertIsNone(calibrate.fit_product(self.db, self.pid))
        self.assertEqual(calibrate.calibrate_all(self.db, min_days=1), [])

    def test_the_old_price_is_stored(self) -> None:
        row = self.db.conn.execute("SELECT old_price FROM prices WHERE product_id=? "
                                   "ORDER BY ts DESC LIMIT 1", (self.pid,)).fetchone()
        self.assertEqual(row["old_price"], 700.0)

    def test_laptop_ram_is_a_category_of_its_own(self) -> None:
        listed(self.db, "9", category="ram_sodimm", name="Ram laptopi 16GB DDR5 SODIMM")
        self.db.insert_prices([(self.db.shop_product("gjirafa50", "9")["id"], iso(NOW),
                                45.0, "gjirafa50", True)])
        cats = {c.key: c for c in analytics.category_stats(self.db)}
        self.assertEqual((cats["ram_sodimm"].count, cats["ram"].count), (1, 0))


if __name__ == "__main__":
    unittest.main()
