"""The numbers the views show: real prices only, and the chained real index.

Offline and Qt-free. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import math
import random
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from itertools import product as every
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import alerts, analytics, market  # noqa: E402
from nandtrack.analytics import IndexPoint, chain_index, index_change  # noqa: E402
from nandtrack.db import Database, iso  # noqa: E402

T0 = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)


def ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def day(n: int) -> datetime:
    return T0 + timedelta(days=n)


class TempDb(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))
        self._shop_ids = 0

    def tearDown(self) -> None:
        self.db.close()

    def product(self, sku: str, category: str = "nvme_ssd", name: str = "",
                shop: str = "gjirafa50") -> int:
        self._shop_ids += 1
        return self.db.add_discovered({
            "shop": shop, "shop_id": str(self._shop_ids), "sku": sku,
            "name": name or sku.upper(), "url": f"https://x/{sku}", "category": category,
            "brand": "B", "capacity_gb": 1000, "form_factor": "M.2", "interface": "PCIe",
            "seen": iso(T0), "review_reason": None})

    def stat(self, pid: int) -> analytics.ProductStat:
        return next(s for s in analytics.product_stats(self.db) if s.id == pid)

    def crawl(self, when: datetime, prices: dict, complete: bool = True,
              in_stock: bool = True, shop: str = "gjirafa50") -> None:
        """A finished crawl that recorded these {product_id: price}."""
        stamp = iso(when)
        crawl_id = self.db.start_crawl(shop, "daily", stamp, "{}")
        self.db.insert_prices([(pid, stamp, price, shop, in_stock)
                               for pid, price in prices.items()])
        self.db.end_crawl(crawl_id, "done", complete, stamp, "{}")


# -- products ---------------------------------------------------------------------
class ProductStatTests(TempDb):
    def test_no_price_shows_nothing(self) -> None:
        s = self.stat(self.product("a"))
        self.assertEqual((s.current, s.updated, s.week, s.since_first, s.peak), (None,) * 5)
        self.assertFalse(s.available)
        self.assertFalse(hasattr(s, "is_estimate"))
        self.assertFalse(hasattr(s, "baseline"))

    def test_real_figures(self) -> None:
        pid = self.product("a")
        self.db.insert_prices([(pid, ago(50), 200.0, "shop", True),
                               (pid, ago(8), 250.0, "shop", True),
                               (pid, ago(1), 300.0, "shop", True)])
        s = self.stat(pid)
        self.assertEqual((s.current, s.first, s.peak, s.trough), (300.0, 200.0, 300.0, 200.0))
        self.assertAlmostEqual(s.since_first, 50.0)
        self.assertAlmostEqual(s.week, 20.0)

    def test_a_single_price_has_no_change_since_first(self) -> None:
        pid = self.product("a")
        self.db.insert_prices([(pid, ago(1), 300.0, "shop", True)])
        self.assertIsNone(self.stat(pid).since_first)

    def test_a_week_needs_a_reading_a_week_ago(self) -> None:
        pid = self.product("a")
        self.db.insert_prices([(pid, ago(3), 200.0, "shop", True),
                               (pid, ago(1), 220.0, "shop", True)])
        self.assertIsNone(self.stat(pid).week)


class MoversTests(TempDb):
    def test_both_prices_were_in_stock(self) -> None:
        """An old price of a product nobody could buy is not what it cost a week ago."""
        for then, now, listed in every((True, False, None), (True, False, None), (True,)):
            pid = self.product(f"{then} {now}")
            self.db.insert_prices([(pid, ago(8), 100.0, "gjirafa50", then),
                                   (pid, ago(1), 250.0, "gjirafa50", now)])
            with self.subTest(then=then, now=now):
                self.assertEqual([m[0].id for m in analytics.movers(self.db) if m[0].id == pid],
                                 [pid] if then and now else [])
                stat = self.stat(pid)                # the category tables' "7 days" as well
                self.assertEqual(stat.week, 150.0 if then and now else None)
                self.assertEqual((stat.week_ago, stat.week_ago_stock), (100.0, then))
                self.assertEqual(stat.since_first, 150.0)            # as its page said

    def test_a_product_that_sold_out_unseen_is_not_one(self) -> None:
        pid = self.product("a")
        self.db.insert_prices([(pid, ago(8), 100.0, "gjirafa50", True),
                               (pid, ago(1), 250.0, "gjirafa50", True)])
        self.assertEqual(len(analytics.movers(self.db)), 1)
        self.assertEqual(self.stat(pid).week, 150.0)
        crawl = self.db.start_crawl("gjirafa50", "daily", ago(0), "{}")
        self.db.end_crawl(crawl, "done", True, ago(0), "{}", [pid])
        self.assertEqual(analytics.movers(self.db), [])
        self.assertIsNone(self.stat(pid).week)

    def test_the_reading_a_week_ago_is_the_one_judged(self) -> None:
        pid = self.product("a")                              # in stock before it, not at it
        self.db.insert_prices([(pid, ago(10), 100.0, "gjirafa50", True),
                               (pid, ago(8), 100.0, "gjirafa50", False),
                               (pid, ago(1), 250.0, "gjirafa50", True)])
        self.assertEqual(analytics.movers(self.db), [])
        self.assertIsNone(self.stat(pid).week)

    def test_only_real_moves_largest_first(self) -> None:
        small, big, still, unpriced = (self.product(s) for s in "abcd")
        self.db.insert_prices([
            (small, ago(8), 100.0, "shop", True), (small, ago(1), 101.0, "shop", True),
            (big, ago(8), 100.0, "shop", True), (big, ago(1), 80.0, "shop", True),
            (still, ago(8), 100.0, "shop", True), (still, ago(1), 100.0, "shop", True),
        ])
        moved = analytics.movers(self.db)
        self.assertEqual([(m[0].id, round(m[1], 1)) for m in moved],
                         [(big, -20.0), (small, 1.0)])


class CameBackTests(TempDb):
    """ "Back in stock this week": gone for two days or more, back within seven."""

    def sell_out(self, when: str, *pids: int) -> None:
        """A complete crawl no longer found them: no price, only that."""
        crawl = self.db.start_crawl("gjirafa50", "daily", when, "{}")
        self.db.end_crawl(crawl, "done", True, when, "{}", pids)

    def read(self, pid: int, *readings) -> int:
        """(days ago, price, in stock) each."""
        self.db.insert_prices([(pid, ago(days), price, "gjirafa50", stock)
                               for days, price, stock in readings])
        return pid

    def back(self) -> list:
        return [(r.stat.id, round(r.change, 1)) for r in analytics.came_back(self.db)]

    def test_gone_two_days_and_back(self) -> None:
        said = self.read(self.product("said"), (9, 100.0, True), (5, 100.0, False),
                         (2, 130.0, True))
        unseen = self.read(self.product("unseen"), (9, 100.0, True))
        self.sell_out(ago(5), unseen)
        self.read(unseen, (2, 80.0, True))
        self.assertEqual(self.back(), [(said, 30.0), (unseen, -20.0)])
        self.assertEqual(analytics.movers(self.db), [(self.stat(said), 30.0),
                                                     (self.stat(unseen), -20.0)])

    def test_two_days_are_counted_to_the_nearest(self) -> None:
        """A daily crawl runs at another hour each day: missed by two is 40 to 58 hours."""
        for hours, counts in ((20, False), (29, False), (35, False), (37, True), (46, True),
                              (48, True), (58, True)):
            pid = self.read(self.product(str(hours)), (6, 100.0, True),
                            (1 + hours / 24, 100.0, False), (1, 150.0, True))
            self.assertEqual(pid in dict(self.back()), counts, hours)

    def test_a_long_absence_seen_only_at_its_ends_counts_from_when_it_was_found(self) -> None:
        pid = self.read(self.product("a"), (30, 100.0, True))        # in stock for all we know
        self.sell_out(ago(2), pid)
        self.read(pid, (1, 150.0, True))
        self.assertEqual(self.back(), [])

    def test_the_stretch_right_before_is_the_one_judged(self) -> None:
        pid = self.read(self.product("a"), (20, 100.0, True), (15, 100.0, False),
                        (4, 110.0, True), (3, 110.0, False), (2, 120.0, True))
        self.assertEqual(self.back(), [])                  # then for days, now for one
        pid = self.read(self.product("b"), (20, 100.0, True), (6, 100.0, False),
                        (5, 100.0, None), (4, 105.0, False), (3, 120.0, True), (1, 130.0, True))
        found, = analytics.came_back(self.db)
        self.assertEqual((found.stat.id, found.old_price, round(found.change, 1)),
                         (pid, 105.0, 23.8))
        self.assertAlmostEqual((analytics._now() - found.back) / timedelta(days=1), 3, 2)
        self.assertAlmostEqual((analytics._now() - found.old_seen) / timedelta(days=1), 4, 2)

    def test_the_old_price_is_the_last_one_shown_in_stock_or_not(self) -> None:
        pid = self.read(self.product("a"), (9, 100.0, True))
        self.sell_out(ago(6), pid)
        self.read(pid, (4, 125.0, False), (1, 150.0, True))
        self.assertEqual(self.back(), [(pid, 20.0)])

    def test_what_does_not_count(self) -> None:
        self.read(self.product("new"), (1, 100.0, True))
        self.read(self.product("always there"), (9, 100.0, True), (1, 150.0, True))
        self.read(self.product("long back"), (20, 100.0, False), (8, 150.0, True),
                  (1, 160.0, True))
        self.read(self.product("gone again"), (9, 100.0, False), (3, 150.0, True),
                  (1, 150.0, False))
        self.read(self.product("stock unknown now"), (9, 100.0, False), (3, 150.0, True),
                  (1, 150.0, None))
        self.read(self.product("stock was unknown"), (9, 100.0, None), (1, 150.0, True))
        self.sell_out(ago(0), self.read(self.product("gone unseen"), (9, 100.0, False),
                                        (3, 150.0, True)))
        never_priced = self.product("no price before")
        self.sell_out(ago(5), never_priced)
        self.read(never_priced, (1, 150.0, True))
        self.read(self.product("in review", "unclassified"), (9, 100.0, False), (1, 150.0, True))
        away = self.read(self.product("delisted"), (9, 100.0, False), (1, 150.0, True))
        self.assertEqual(self.back(), [(away, 50.0)])
        self.db.conn.execute("UPDATE products SET status='delisted' WHERE id=?", (away,))
        self.db.conn.commit()
        self.assertEqual(self.back(), [])
        self.assertEqual(analytics.came_back(
            self.db, analytics.product_stats(self.db, include_delisted=True)), [])

    def test_first_found_out_of_stock_is_not_new(self) -> None:
        pid = self.read(self.product("a"), (9, 100.0, False), (1, 150.0, True))
        self.assertEqual(self.back(), [(pid, 50.0)])

    def test_the_newest_day_first_then_the_largest_change(self) -> None:
        noon = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)
        with mock.patch.object(analytics, "_now", lambda: noon):
            ids = {}
            for name, days, hour, price in (("a", 3, 6, 101.0), ("b", 3, 9, 100.0),
                                            ("c", 3, 7, 60.0), ("d", 1, 6, 101.0),
                                            ("e", 1, 6, 130.0)):
                ids[self.product(name)] = name
                pid = max(ids)
                when = (noon - timedelta(days=days)).replace(hour=hour)
                self.db.insert_prices([
                    (pid, iso(noon - timedelta(days=8)), 100.0, "gjirafa50", False),
                    (pid, iso(when), price, "gjirafa50", True)])
            self.assertEqual("".join(ids[pid] for pid, _ in self.back()), "edcab")

    def test_the_average_is_the_geometric_mean(self) -> None:
        self.assertIsNone(analytics.average_change([]))
        for name, price in (("a", 200.0), ("b", 50.0)):
            self.read(self.product(name), (9, 100.0, False), (1, price, True))
        self.assertAlmostEqual(analytics.average_change(analytics.came_back(self.db)), 0.0)
        self.read(self.product("c"), (9, 100.0, False), (1, 270.0, True))
        self.assertAlmostEqual(analytics.average_change(analytics.came_back(self.db)),
                               (2.7 ** (1 / 3) - 1) * 100)


# -- the chained index: pure maths -------------------------------------------------
def snap(n: int, prices: dict):
    return (day(n), prices)


class ChainIndexTests(unittest.TestCase):
    BASE = {i: 100.0 + i for i in range(12)}

    def test_starts_at_100_and_moves_by_the_geometric_mean(self) -> None:
        up = {i: p * (1.10 if i % 2 else 1.0) for i, p in self.BASE.items()}
        points = chain_index([snap(0, self.BASE), snap(1, up)])
        self.assertEqual([p.value for p in points][0], 100.0)
        self.assertAlmostEqual(points[1].value, 100.0 * math.sqrt(1.10))
        self.assertEqual(points[1].matched, 12)

    def test_entries_and_exits_change_nothing(self) -> None:
        later = dict(self.BASE)
        del later[0]                                   # one leaves...
        later[99] = 5000.0                             # ...a dear one arrives
        points = chain_index([snap(0, self.BASE), snap(1, later)])
        self.assertAlmostEqual(points[1].value, 100.0)
        self.assertEqual(points[1].matched, 11)

    def test_the_mix_never_masquerades_as_a_price_rise(self) -> None:
        # Every price is flat; the shop only starts listing bigger drives. An
        # average price would double; the index must not move.
        big = {100 + i: 1000.0 for i in range(12)}
        points = chain_index([snap(0, self.BASE), snap(1, {**self.BASE, **big}),
                              snap(2, {**self.BASE, **big})])
        self.assertEqual([round(p.value, 9) for p in points], [100.0, 100.0, 100.0])

    def test_too_few_matches_is_a_gap_and_the_next_links_across_it(self) -> None:
        thin = {i: self.BASE[i] * 2 for i in range(5)}            # 5 shared < 10
        later = {i: p * 1.05 for i, p in self.BASE.items()}
        points = chain_index([snap(0, self.BASE), snap(1, thin), snap(2, later)])
        self.assertEqual([p.when for p in points], [day(0), day(2)])
        self.assertAlmostEqual(points[1].value, 105.0)

    def test_it_waits_for_enough_products_to_start(self) -> None:
        few = {i: 10.0 for i in range(3)}
        points = chain_index([snap(0, few), snap(1, self.BASE)])
        self.assertEqual([(p.when, p.value) for p in points], [(day(1), 100.0)])

    def test_links_compound(self) -> None:
        a = {i: p * 1.10 for i, p in self.BASE.items()}
        b = {i: p * 0.90 for i, p in a.items()}
        points = chain_index([snap(0, self.BASE), snap(1, a), snap(2, b)])
        self.assertAlmostEqual(points[-1].value, 100.0 * 1.10 * 0.90)

    def test_it_can_be_carried_on_from_anywhere(self) -> None:
        market, _ = made_up(lambda d: 0.01 if d < 14 else -0.02, returns_at=1.7, never=0.1)
        whole, seen = chain_index(market), {}
        for cut in (1, 9, 20):
            seen = {}
            first = chain_index(market[:cut], seen=seen)
            self.assertEqual(first + chain_index(market[cut:], seen=seen, value=first[-1].value),
                             whole)

    def test_index_change_needs_a_point_about_that_long_ago(self) -> None:
        points = [IndexPoint(day(n), 100.0 + n, 12) for n in range(10)]
        self.assertAlmostEqual(index_change(points, 7), (109.0 / 102.0 - 1) * 100)
        self.assertIsNone(index_change(points, 30))
        self.assertIsNone(index_change(points[:1], 7))


def made_up(rate, returns_at: float = 1.0, never: float = 0.0, products: int = 1000):
    """Four weeks of a market where the true change is known: every price moves by
    `rate(day)`, and three in ten products sell out for a week some day and come back at
    `returns_at` times what they would cost, all of them by the end - or, for the share
    `never`, not at all. Gives the snapshots of what is in stock and the true change, over
    the products there at the end."""
    rng = random.Random(4)
    level = [0.0]
    for d in range(1, 29):
        level.append(level[-1] + math.log1p(rate(d)))
    days, true = [{} for _ in level], []
    for pid in range(products):
        own, out = rng.uniform(30, 900), rng.randint(1, 21) if pid < products * 0.3 else 99
        gone = pid < products * never
        for d, moved in enumerate(level):
            if d < out or d >= out + 7 and not gone:
                days[d][pid] = own * math.exp(moved) * (returns_at if d >= out + 7 else 1)
        if pid in days[-1]:
            true.append(math.log(days[-1][pid] / own))
    return [snap(d, prices) for d, prices in enumerate(days)], \
        100 * math.exp(math.fsum(true) / len(true))


class MadeUpMarketTests(unittest.TestCase):
    """Products sell out and come back; the index must say what prices did."""

    def test_the_index_finds_the_true_change(self) -> None:
        def flat(d):
            return 0.0

        def rising(d):
            return 0.01

        def up_and_down(d):
            return 0.01 if d <= 14 else -0.01

        for name, rate, more, about in (
                ("flat, back at the old price", flat, {}, 100.0),
                ("flat, back at 2.5 times it", flat, {"returns_at": 2.5}, 131.6),
                ("flat, back cheaper", flat, {"returns_at": 0.6}, 85.8),
                ("rising 1 % a day", rising, {}, 132.1),
                ("rising, and back dearer still", rising, {"returns_at": 1.5}, 149.2),
                ("rising, and back cheaper", rising, {"returns_at": 0.6}, 113.4),
                ("rising, then falling", up_and_down, {}, 99.9),
                ("rising, then falling, back dearer", up_and_down, {"returns_at": 1.5}, 112.8),
                ("rising, a tenth never back", rising, {"never": 0.1}, 132.1),
                ("falling, a tenth never back, the rest dearer", lambda d: -0.01,
                 {"never": 0.1, "returns_at": 1.5}, 82.6)):
            with self.subTest(name):
                market, true = made_up(rate, **more)
                self.assertAlmostEqual(true, about, delta=0.1)       # the market is as named
                points = chain_index(market)
                # To the last digits, unless some left for good before their price jumped:
                # the index goes on counting those as moving with it.
                self.assertAlmostEqual(points[-1].value, true,
                                       delta=0.3 if len(more) > 1 else 1e-6)
                if not more or set(more) == {"never"}:               # all move alike: every day
                    level = 100.0
                    for d, point in enumerate(points):
                        level *= 1 + rate(d) if d else 1
                        self.assertAlmostEqual(point.value, level, places=6)

    def test_ten_of_a_hundred_come_back_at_two_and_a_half_times(self) -> None:
        full = {i: 100.0 for i in range(100)}
        points = chain_index([snap(0, full), snap(1, {i: 100.0 for i in range(10, 100)}),
                              snap(2, {i: 250.0 if i < 10 else 100.0 for i in full})])
        self.assertEqual([round(p.value, 6) for p in points],
                         [100, 100, round(100 * 2.5 ** 0.1, 6)])
        self.assertEqual([p.matched for p in points], [100, 90, 100])

    def test_one_that_kept_pace_moves_nothing_when_it_comes_back(self) -> None:
        def prices(factor, ids=range(12)):
            return {i: (50.0 + i) * factor for i in ids}
        points = chain_index([snap(0, prices(1)), snap(1, prices(1.5, range(1, 12))),
                              snap(2, prices(1.2, range(1, 12))), snap(3, prices(1.2))])
        self.assertAlmostEqual(points[-1].value, 120.0)
        self.assertEqual(points[-1].matched, 12)


# -- the index from what crawls recorded ------------------------------------------
class RealIndexTests(TempDb):
    def setUp(self) -> None:
        super().setUp()
        self.ids = [self.product(f"n{i}") for i in range(12)]

    def prices(self, factor: float = 1.0) -> dict:
        return {pid: (100.0 + i) * factor for i, pid in enumerate(self.ids)}

    def test_complete_crawls_make_the_index(self) -> None:
        self.crawl(day(0), self.prices())
        self.crawl(day(1), self.prices(1.02))
        points = analytics.real_index(self.db, "nvme_ssd")
        self.assertEqual([p.when for p in points], [day(0), day(1)])
        self.assertAlmostEqual(points[-1].value, 102.0)

    def test_an_incomplete_crawl_and_a_page_read_are_left_out(self) -> None:
        self.crawl(day(0), self.prices())
        self.crawl(day(1), self.prices(3.0), complete=False)
        # A product page read between crawls is a price, but not part of a crawl.
        self.db.insert_prices([(self.ids[0], iso(day(1) + timedelta(hours=2)), 1.0,
                                "gjirafa50", True)])
        self.crawl(day(2), self.prices(1.01))
        points = analytics.real_index(self.db, "nvme_ssd")
        self.assertEqual([p.when for p in points], [day(0), day(2)])
        self.assertAlmostEqual(points[-1].value, 101.0)

    def test_only_what_is_in_stock_counts(self) -> None:
        more = [self.product(f"m{i}") for i in range(12)]
        for stock in (False, None):                          # sold out, or not known
            with self.subTest(stock=stock):
                self.db.conn.execute("DELETE FROM prices")
                self.db.conn.execute("DELETE FROM crawls")
                self.db.conn.commit()
                for n, factor in enumerate((1.0, 1.05)):
                    self.crawl(day(n), self.prices(factor))
                    self.db.insert_prices([(pid, iso(day(n)), 100.0 * (1 + n), "gjirafa50", stock)
                                           for pid in more])
                points = analytics.real_index(self.db, "nvme_ssd")
                self.assertEqual([p.matched for p in points], [12, 12])
                self.assertAlmostEqual(points[-1].value, 105.0)

    def test_nothing_in_stock_makes_no_index(self) -> None:
        for n in range(2):
            self.crawl(day(n), self.prices(1 + n), in_stock=False)
        self.assertEqual(analytics.real_index(self.db, "nvme_ssd"), [])

    def test_back_in_stock_it_is_compared_with_its_last_price_in_stock(self) -> None:
        """Not with what its page said meanwhile."""
        away = self.ids[0]
        def rest(factor):
            return {p: v for p, v in self.prices(factor).items() if p != away}
        self.crawl(day(0), self.prices())
        self.crawl(day(1), rest(1.0))
        self.db.insert_prices([(away, iso(day(1)), 10.0, "gjirafa50", False)])
        self.crawl(day(2), rest(1.0))
        self.crawl(day(3), {**rest(1.0), away: 200.0})
        points = analytics.real_index(self.db, "nvme_ssd")
        self.assertEqual([p.matched for p in points], [12, 11, 11, 12])
        self.assertAlmostEqual(points[-1].value, 100.0 * 2 ** (1 / 12))

    def test_other_categories_stay_out(self) -> None:
        gpus = [self.product(f"g{i}", category="gpu") for i in range(12)]
        self.crawl(day(0), {**self.prices(), **{g: 500.0 for g in gpus}})
        self.crawl(day(1), {**self.prices(), **{g: 1000.0 for g in gpus}})
        self.assertAlmostEqual(analytics.real_index(self.db, "nvme_ssd")[-1].value, 100.0)
        self.assertAlmostEqual(analytics.real_index(self.db, "gpu")[-1].value, 200.0)

    def test_category_card(self) -> None:
        self.crawl(day(0), self.prices())
        self.crawl(day(8), self.prices(1.04))
        self.db.insert_prices([(self.ids[0], iso(day(8) + timedelta(hours=1)), 99.0,
                                "gjirafa50", False)])           # cheapest, but out of stock
        card = next(c for c in analytics.category_stats(self.db) if c.key == "nvme_ssd")
        self.assertEqual((card.listed, card.priced, card.in_stock), (12, 12, 11))
        self.assertEqual(card.lowest, 101.0 * 1.04)
        self.assertAlmostEqual(card.since_start, 4.0)
        self.assertAlmostEqual(card.week, 4.0)
        self.assertEqual(card.started, day(0))
        self.assertFalse(hasattr(card, "average"))

    def test_an_empty_category(self) -> None:
        card = next(c for c in analytics.category_stats(self.db) if c.key == "ram")
        self.assertEqual((card.listed, card.priced, card.in_stock, card.lowest),
                         (0, 0, 0, None))
        self.assertEqual((card.index, card.week, card.since_start, card.started),
                         ([], None, None, None))


class ModelledContextTests(unittest.TestCase):
    def test_rebased_to_100_on_the_day_the_index_starts(self) -> None:
        start = datetime.combine(market.today() - timedelta(days=20), datetime.min.time(),
                                 tzinfo=timezone.utc)
        curve = analytics.modelled_context("gpu", start)
        self.assertEqual(curve[0][0].date(), market.BASELINE_DATE)
        self.assertEqual(curve[-1][0].date(), market.today())
        at_start = next(v for when, v in curve if when.date() == start.date())
        self.assertAlmostEqual(at_start, 100.0)
        self.assertLess(curve[0][1], 100.0)          # the shortage: lower back in 2025

    def test_without_an_index_it_is_100_today(self) -> None:
        self.assertAlmostEqual(analytics.modelled_context("ram")[-1][1], 100.0)


class LaptopRamModelTests(unittest.TestCase):
    def test_laptop_ram_follows_the_ram_curve_not_a_fallback(self) -> None:
        for d in (date(2025, 12, 1), date(2026, 6, 1)):
            with self.subTest(day=d):
                self.assertEqual(market.category_index("ram_sodimm", d),
                                 market.category_index("ram", d))
        self.assertNotEqual(market.category_index("ram_sodimm", date(2026, 6, 1)),
                            market.category_index("nvme_ssd", date(2026, 6, 1)))


class NoPerProductModelTests(unittest.TestCase):
    def test_it_is_gone(self) -> None:
        for name in ("price_for", "model_series", "model_range", "today_estimate",
                     "implied_baseline", "PROMOS"):
            self.assertFalse(hasattr(market, name), name)
        with self.assertRaises(ImportError):
            __import__("nandtrack.calibrate")


# -- the memory bill ----------------------------------------------------------------
class CombineIndexTests(unittest.TestCase):
    """Several shops' indexes in one, each weighing the same."""

    @staticmethod
    def series(*points):
        return [IndexPoint(day(0) + timedelta(days=d), v, 12) for d, v in points]

    def combine(self, **shops):
        return analytics.combine_indexes(shops)

    def test_one_shop_is_its_own_index_to_the_last_digit(self) -> None:
        a = self.series((0, 100.0), (0.1, 100.0441), (1, 100.2117), (30, 91.3))
        self.assertEqual(self.combine(a=a), a)
        self.assertEqual(self.combine(), [])

    def test_shops_weigh_the_same(self) -> None:
        out = self.combine(a=self.series((0, 100), (1, 121)), b=self.series((0.01, 100), (1.01, 100)))
        self.assertAlmostEqual(out[-1].value, 110.0)                 # sqrt(1.21 * 1.00)

    def test_one_round_is_one_point(self) -> None:
        out = self.combine(a=self.series((0, 100), (1, 110)), b=self.series((0.01, 100), (1.01, 110)))
        self.assertEqual([p.when for p in out], [day(0) + timedelta(days=d) for d in (0.01, 1.01)])
        self.assertAlmostEqual(out[-1].value, 110.0)
        self.assertEqual(out[-1].matched, 24)

    def test_a_shop_joins_without_a_jump_or_a_rebase(self) -> None:
        a = self.series((0, 100), (1, 150), (2, 150), (3, 150))
        out = self.combine(a=a, b=self.series((2.01, 100), (3.01, 100)))
        self.assertEqual([round(p.value, 9) for p in out], [100, 150, 150, 150])

    def test_a_missed_day_is_made_up_not_counted_twice(self) -> None:
        # Both shops rise 2 % a day; b misses day 1 and reports 4.04 % on day 2.
        out = self.combine(a=self.series((0, 100), (1, 102), (2, 104.04)),
                           b=self.series((0.01, 100), (2.01, 104.04)))
        self.assertAlmostEqual(out[1].value, 100 * 1.02 ** 0.5)
        self.assertAlmostEqual(out[-1].value, 104.04)

    def test_a_shop_gone_quiet_stops_holding_the_others_back(self) -> None:
        a = self.series(*[(d, 100 + d) for d in range(0, 21)])
        out = self.combine(a=a, b=self.series((0.01, 100), (20.5, 500)))
        at = {round((p.when - day(0)).total_seconds() / 86400): p.value for p in out}
        self.assertAlmostEqual(at[10] / at[9], 110 / 109)            # a alone again
        self.assertAlmostEqual(out[-1].value, out[-2].value)         # b back: no jump

    def test_the_app_closed_for_weeks_is_a_gap_for_both_not_a_restart(self) -> None:
        out = self.combine(a=self.series((0, 100), (30, 120)), b=self.series((0.01, 100), (30.01, 120)))
        self.assertAlmostEqual(out[-1].value, 120.0)


class TwoShopTests(TempDb):
    """Two shops' crawls in one database: neither hides the other."""

    def setUp(self) -> None:
        super().setUp()
        self.a = [self.product(f"a{i}") for i in range(12)]
        self.b = [self.product(f"b{i}", shop="other") for i in range(12)]

    def both(self, when, a: float, b: float, apart: timedelta = timedelta(minutes=5)) -> None:
        self.crawl(when, {p: 100.0 * a for p in self.a})
        self.crawl(when + apart, {p: 80.0 * b for p in self.b}, shop="other")

    def test_interleaved_crawls_chain_shop_by_shop(self) -> None:
        self.both(day(0), 1, 1)
        self.both(day(1), 1.21, 1)
        by_shop = analytics.shop_indexes(self.db, "nvme_ssd")
        self.assertEqual({s: round(p[-1].value, 9) for s, p in by_shop.items()},
                         {"gjirafa50": 121.0, "other": 100.0})
        self.assertAlmostEqual(analytics.real_index(self.db, "nvme_ssd")[-1].value, 110.0)

    def test_crawls_sharing_a_stamp_do_not_mix(self) -> None:
        self.both(day(0), 1, 1, apart=timedelta(0))
        self.both(day(1), 1.21, 1, apart=timedelta(0))
        self.assertEqual([p.matched for p in analytics.shop_indexes(self.db, "nvme_ssd")["other"]],
                         [12, 12])

    def test_the_bill_takes_the_cheapest_at_any_shop(self) -> None:
        kit = self.product("k", "ram", "Memorie Kingston Fury 32GB (2x16GB) DDR5 6000MHz CL30")
        gpu = self.product("g", "gpu", "Kartelë grafike MSI GeForce RTX 5070 12GB GDDR7")
        mine = self.product("n", "nvme_ssd", "SSD Samsung 990 EVO Plus 2TB M.2 NVMe")
        theirs = self.product("m", "nvme_ssd", "SSD Kingston NV3 2TB M.2 NVMe", shop="other")
        self.crawl(day(0), {theirs: 150.0}, shop="other")
        self.crawl(day(0) + timedelta(minutes=5), {kit: 300.0, gpu: 700.0, mine: 200.0})
        bill = analytics.memory_bill(self.db)
        self.assertEqual((bill.total, bill.lines[1].product_id), (1150.0, theirs))
        # A shop's prices are not used once they are over a week behind the other's.
        self.crawl(day(9), {kit: 300.0, gpu: 700.0, mine: 200.0})
        self.assertEqual(analytics.memory_bill(self.db).total, 1200.0)


class MemoryBillTests(TempDb):
    def setUp(self) -> None:
        super().setUp()
        p = self.product
        self.kit_cheap = p("k1", "ram", "Memorie Kingston Fury 32GB (2x16GB) DDR5 6000MHz CL30")
        self.kit_dear = p("k2", "ram", "Memorie Corsair Vengeance 32GB (2x16GB) DDR5 6400MHz")
        self.kit_ddr4 = p("k3", "ram", "Memorie Corsair 32GB (2x16GB) DDR4 3200MHz")
        self.single = p("k4", "ram", "Memorie Kingston 32GB DDR5 5600MHz")
        self.nvme = p("n1", "nvme_ssd", "SSD Samsung 990 EVO Plus 2TB M.2 NVMe")
        self.nvme_1tb = p("n2", "nvme_ssd", "SSD Samsung 990 EVO Plus 1TB M.2 NVMe")
        self.gpu = p("g1", "gpu", "Kartelë grafike MSI GeForce RTX 5070 12GB GDDR7")
        self.gpu_ti = p("g2", "gpu", "Kartelë grafike MSI GeForce RTX 5070 Ti 16GB GDDR7")

    def test_cheapest_in_stock_match_for_each_part(self) -> None:
        self.crawl(day(0), {self.kit_cheap: 300.0, self.kit_dear: 320.0, self.kit_ddr4: 150.0,
                            self.single: 140.0, self.nvme: 200.0, self.nvme_1tb: 100.0,
                            self.gpu: 700.0, self.gpu_ti: 650.0})
        # The cheap kit goes out of stock: the dearer one is what you could buy.
        self.db.insert_prices([(self.kit_cheap, iso(day(31)), 280.0, "gjirafa50", False)])
        self.crawl(day(31), {self.kit_dear: 330.0, self.nvme: 210.0, self.gpu: 690.0})
        bill = analytics.memory_bill(self.db)
        self.assertEqual([(l.part, l.product_id, l.price) for l in bill.lines],
                         [("32 GB DDR5 kit", self.kit_dear, 330.0),
                          ("2 TB NVMe", self.nvme, 210.0),
                          ("RTX 5070", self.gpu, 690.0)])
        self.assertEqual(bill.total, 1230.0)
        self.assertEqual(bill.when, day(31))
        self.assertAlmostEqual(bill.month, (1230.0 / 1200.0 - 1) * 100)

    def test_a_2048_gb_drive_is_2_tb_however_the_shop_writes_it(self) -> None:
        for i, size in enumerate(("2048GB", "2.05 TB")):
            drive = self.product(f"s{i}", "nvme_ssd", f"SSD Kingston KC3000, {size}, M.2 NVMe")
            self.crawl(day(i), {self.kit_cheap: 300.0, self.nvme: 200.0, self.nvme_1tb: 100.0,
                                self.gpu: 700.0, drive: 190.0})
            with self.subTest(size=size):
                line = analytics.memory_bill(self.db).lines[1]
                self.assertEqual((line.product_id, line.price), (drive, 190.0))

    def test_a_part_with_no_match_in_stock_leaves_the_bill_empty(self) -> None:
        self.crawl(day(0), {self.kit_cheap: 300.0, self.nvme: 200.0})
        bill = analytics.memory_bill(self.db)
        self.assertEqual((bill.total, bill.month, bill.when), (None, None, None))
        self.assertEqual([l.part for l in bill.lines],
                         ["32 GB DDR5 kit", "2 TB NVMe", "RTX 5070"])

    def test_no_change_without_a_bill_a_month_earlier(self) -> None:
        self.crawl(day(0), {self.kit_cheap: 300.0, self.nvme: 200.0, self.gpu: 700.0})
        bill = analytics.memory_bill(self.db)
        self.assertEqual((bill.total, bill.month), (1200.0, None))


class ChartLayersTests(TempDb):
    def test_real_prices_only(self) -> None:
        pid = self.product("a")
        self.db.insert_prices([(pid, ago(2), 200.0, "shop", True),
                               (pid, ago(1), 210.0, "shop", False)])
        layers = analytics.chart_layers(self.db, pid)
        self.assertEqual([(p, s) for _, p, s in layers.observed], [(200.0, True), (210.0, False)])
        self.assertFalse(hasattr(layers, "backdrop"))


class AlertTests(TempDb):
    def test_only_real_prices_fire(self) -> None:
        unpriced = self.product("unpriced")
        real = self.product("real")
        self.db.insert_prices([(real, ago(1), 200.0, "shop", True)])
        self.db.add_alert(unpriced, "both", 0.5, 1.0)
        self.db.add_alert(real, "both", 5.0, 100.0)                    # 200 vs 100: +100 %
        self.assertEqual([h.product_id for h in alerts.evaluate(self.db)], [real])


if __name__ == "__main__":
    unittest.main()
