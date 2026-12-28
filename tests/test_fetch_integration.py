"""Step 4: what each poll reads, and listed products in the rest of the app.

Offline and Qt-free. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import alerts, analytics, discovery  # noqa: E402
from nandtrack.config import Settings  # noqa: E402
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
                 "last_seen": r["last_seen"]} for r in self.db.products(KOSOVO)]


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
        src = HttpSource(use_config=use_config,
                         watched_shops=["gjirafa50"] if use_watched else [],
                         covered_since={"gjirafa50": self.crawl_stamp})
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
    def setUp(self) -> None:
        super().setUp()
        self.keep = listed(self.db, "1")
        listed(self.db, "2", category="unclassified")
        self.gone = listed(self.db, "3")
        self.starred_gone = listed(self.db, "4", watched=True)
        for pid in (self.gone, self.starred_gone):
            self.db.update_discovered(pid, {"status": DELISTED})

    def ids(self, **kw):
        return sorted(int(r["id"]) for r in self.db.products(KOSOVO, **kw))

    def test_unclassified_and_delisted_are_out(self) -> None:
        self.assertEqual(self.ids(), [self.keep])

    def test_delisted_on_request_and_starred_ones_stay_on_the_watchlist(self) -> None:
        self.assertEqual(self.ids(include_delisted=True),
                         [self.keep, self.gone, self.starred_gone])
        self.assertEqual(self.ids(watched_only=True), [self.starred_gone])

    def test_a_delisted_product_is_in_no_figure(self) -> None:
        self.db.insert_prices([(self.keep, iso(NOW), 100.0, "gjirafa50", True),
                               (self.starred_gone, iso(NOW), 10.0, "gjirafa50", True)])
        gpu = next(c for c in analytics.category_stats(self.db, KOSOVO) if c.key == "gpu")
        self.assertEqual((gpu.listed, gpu.lowest), (1, 100.0))
        [watched] = analytics.product_stats(self.db, KOSOVO, watched_only=True)
        self.assertFalse(watched.listed)
        self.assertFalse(watched.available)          # its last reading said in stock

    def test_its_alerts_pause_and_resume(self) -> None:
        self.db.insert_prices([(self.starred_gone, iso(NOW), 50.0, "gjirafa50", True)])
        self.db.add_alert(self.starred_gone, "both", 5.0, 100.0)          # -50 %: would fire
        self.assertEqual(alerts.evaluate(self.db, KOSOVO), [])
        self.db.update_discovered(self.starred_gone, {"status": "listed"})
        self.assertEqual([h.product_id for h in alerts.evaluate(self.db, KOSOVO)], [self.starred_gone])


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
                         "daily crawl: memory, in stock, page 2 of 2 (list 1 of 3)")
        result = discovery.run_due(self.db, crawler=self.crawler(), now=NOW)
        self.assertEqual(result.crawl_id, self.db.crawls("gjirafa50")[0]["id"])
        self.assertEqual(len(self.db.crawls("gjirafa50")), 1)
        self.assertEqual(discovery.progress(self.db, c), "", "finished: nothing running")


    def test_every_page_is_reported_and_finished_lists_are_flagged(self) -> None:
        calls = []
        result = discovery.run_due(self.db, crawler=self.crawler(), now=NOW,
                                   on_page=calls.append)
        self.assertEqual(len(calls), result.requests)
        self.assertEqual(sum(calls), 6)              # weekly: 3 feeds x 2 passes
        self.assertTrue(calls[-1])


class ListedProductsInAnalyticsTests(Base):
    """Products from a shop's listings show their real figures, and only those."""

    def setUp(self) -> None:
        super().setUp()
        self.pid = listed(self.db, "1", category="gpu", name="Kartelë grafike RTX 5070")
        week_ago = iso(NOW - timedelta(days=8))
        self.db.insert_prices([(self.pid, week_ago, 700.0, "gjirafa50", True),
                               (self.pid, iso(NOW), 650.0, "gjirafa50", True, 700.0)])

    def test_stats_are_real_only(self) -> None:
        [stat] = analytics.product_stats(self.db, KOSOVO, category="gpu")
        self.assertEqual((stat.current, stat.first), (650.0, 700.0))
        self.assertAlmostEqual(stat.since_first, -100 * 50 / 700)
        self.assertAlmostEqual(stat.week, -100 * 50 / 700)

    def test_category_card_movers_and_chart(self) -> None:
        gpu = next(c for c in analytics.category_stats(self.db, KOSOVO) if c.key == "gpu")
        self.assertEqual((gpu.listed, gpu.in_stock, gpu.lowest), (1, 1, 650.0))
        self.assertEqual(gpu.index, [])                   # no complete crawls here
        self.assertEqual([m[0].id for m in analytics.movers(self.db, KOSOVO)], [self.pid])
        self.assertEqual(len(analytics.chart_layers(self.db, self.pid).observed), 2)

    def test_the_old_price_is_stored(self) -> None:
        row = self.db.conn.execute("SELECT old_price FROM prices WHERE product_id=? "
                                   "ORDER BY ts DESC LIMIT 1", (self.pid,)).fetchone()
        self.assertEqual(row["old_price"], 700.0)

    def test_laptop_ram_is_a_category_of_its_own(self) -> None:
        listed(self.db, "9", category="ram_sodimm", name="Ram laptopi 16GB DDR5 SODIMM")
        self.db.insert_prices([(self.db.shop_product("gjirafa50", "9")["id"], iso(NOW),
                                45.0, "gjirafa50", True)])
        cats = {c.key: c for c in analytics.category_stats(self.db, KOSOVO)}
        self.assertEqual((cats["ram_sodimm"].listed, cats["ram"].listed), (1, 0))


class RunShopsTests(Base):
    """Several shops, one after another, in one round's budget."""

    def setUp(self) -> None:
        super().setUp()
        from tests.test_discovery_crawl import RULES, FakeShop
        self.sites = {"gjirafa50": FakeShop(), "other": FakeShop()}
        self.rules = {"gjirafa50": RULES, "other": {**RULES, "retailer": "other"}}
        self.order = []
        for key, site in self.sites.items():
            site.on_get = lambda url, k=key: self.order.append(k)

    def make(self, db, retailer):
        return discovery.Crawler(db, self.rules[retailer], get=self.sites[retailer].get,
                                 wait=lambda s, c: True, now=lambda: NOW)

    def run_shops(self, **kw):
        return discovery.run_shops(self.db, ["gjirafa50", "other"], make=self.make, **kw)

    def test_both_are_crawled_in_order_and_kept_apart(self) -> None:
        out = self.run_shops()
        self.assertEqual([(s, r.kind, r.complete) for s, _, r in out],
                         [("gjirafa50", WEEKLY, True), ("other", WEEKLY, True)])
        self.assertEqual(self.order, sorted(self.order))               # one, then the other
        counts = dict(self.db.conn.execute("SELECT shop, COUNT(*) FROM products GROUP BY shop"))
        self.assertEqual(counts["gjirafa50"], counts["other"])

    def test_a_running_crawl_goes_before_another_shops_new_one(self) -> None:
        self.make(self.db, "other").start(WEEKLY)
        self.assertEqual([s for s, _, _ in self.run_shops()], ["other", "gjirafa50"])

    def test_an_unreachable_shop_does_not_hold_the_other_up(self) -> None:
        url = "https://gjirafa50.com/memorie-operative-per-kompjuter?is=true&orderby=16"
        self.sites["gjirafa50"].fail[url] = 1
        out = self.run_shops()
        self.assertEqual([(s, r.finished) for s, _, r in out],
                         [("gjirafa50", False), ("other", True)])

    def test_a_shop_that_fails_outright_does_not_either(self) -> None:
        self.rules["gjirafa50"] = {"retailer": "gjirafa50"}              # no discovery section
        with self.assertLogs("nandtrack.discovery", "ERROR"):
            out = self.run_shops()
        self.assertEqual([(s, r is None) for s, _, r in out],
                         [("gjirafa50", True), ("other", False)])

    def test_out_of_budget_the_next_shop_waits(self) -> None:
        self.assertEqual([s for s, _, _ in self.run_shops(budget_seconds=0.001)], ["gjirafa50"])
        self.assertIsNone(self.db.running_crawl("other"))

    def test_only_the_shops_asked_for_are_forced(self) -> None:
        self.run_shops()
        self.assertEqual(self.run_shops(), [])
        self.assertEqual([(s, r.kind) for s, _, r in self.run_shops(force=["other"])],
                         [("other", DAILY)])


class ShopSwitchTests(unittest.TestCase):
    def setUp(self) -> None:
        from unittest import mock
        from nandtrack import scrape
        shops = [scrape.Shop("gjirafa50", "Gjirafa50"), scrape.Shop("other", "Other")]
        patch = mock.patch.object(scrape, "shops", lambda *countries: shops)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_old_switch_is_the_first_shops(self) -> None:
        s = Settings(discovery=True)
        self.assertEqual((s.tracked_shops(), s.shops_label()), (["gjirafa50"], "Gjirafa50"))
        s.track("other", True)
        self.assertEqual((s.tracked_shops(), s.shops_label()),
                         (["gjirafa50", "other"], "Gjirafa50 and Other"))
        s.track("gjirafa50", False)
        self.assertEqual((s.discovery, s.tracked_shops()), (False, ["other"]))

    def test_everything_is_off_by_default(self) -> None:
        self.assertEqual(Settings().tracked_shops(), [])

    def test_a_shop_switched_off_gets_no_page_read(self) -> None:
        star = {"sku": "x", "url": "https://gjirafa50.com/item-1", "watched": True}
        self.assertIsNone(HttpSource(False, ["other"])._rule_for(star))
        self.assertIsNotNone(HttpSource(False, ["gjirafa50"])._rule_for(star))


if __name__ == "__main__":
    unittest.main()
