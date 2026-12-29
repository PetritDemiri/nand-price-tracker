"""The derived tables are never stale.

price_summary and index_links hold what the views show, so a view opens as fast
after a year of crawls as after a week. SQLite triggers keep them right. Here
they are compared with the same figures worked out from the raw prices by a
second, slow implementation that reads nothing derived - after every way the
app, recheck or someone with the sqlite3 shell can change the database.

Offline and Qt-free. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import random
import sqlite3
import tempfile
import unittest
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import analytics, classify, db as db_module, recheck, review  # noqa: E402
from nandtrack.analytics import chain_index  # noqa: E402
from nandtrack.catalog import CATEGORY_ORDER  # noqa: E402
from nandtrack.db import Database, iso, parse_iso  # noqa: E402

T0 = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
SHOPS = ("gjirafa50", "foleja")
KIT = "Memorie Kingston Fury 32GB (2x16GB) DDR5 6000MHz nr"


def true_summary(conn) -> dict:
    """product -> what price_summary should say, from `prices` and `sold_out` alone."""
    rows, gone = defaultdict(list), defaultdict(str)
    for pid, ts in conn.execute("SELECT product_id, ts FROM sold_out"):
        gone[pid] = max(gone[pid], ts)
    for pid, ts, price, stock in conn.execute(
            "SELECT product_id, ts, price, in_stock FROM prices"):
        rows[pid].append((ts, price, stock))
    out = {}
    for pid, mine in rows.items():
        last, first = max(r[0] for r in mine), min(r[0] for r in mine)
        known = [r for r in mine if r[2] is not None]
        stock_ts = max((r[0] for r in known), default=None)
        stock = max((s for ts, _, s in known if ts == stock_ts), default=None)
        if gone[pid] > (stock_ts or ""):                     # a reading wins a tie
            stock_ts, stock = gone[pid], 0
        out[pid] = (last, min(p for ts, p, _ in mine if ts == last),
                    first, min(p for ts, p, _ in mine if ts == first),
                    stock_ts, stock,
                    min(r[1] for r in mine), max(r[1] for r in mine))
    return out


def true_indexes(conn) -> dict:
    """category -> shop -> its index, chained from the first crawl every time."""
    category = dict(conn.execute("SELECT id, category FROM products").fetchall())
    at = defaultdict(dict)
    for pid, ts, price, source, stock in conn.execute(
            "SELECT product_id, ts, price, source, in_stock FROM prices"):
        if stock:                                            # neither 0 nor unknown
            at[source, ts][pid] = price
    crawls = defaultdict(list)
    for shop, stamp in conn.execute("SELECT shop, stamp FROM crawls WHERE state='done' "
                                    "AND complete=1 ORDER BY stamp"):
        if stamp not in crawls[shop]:
            crawls[shop].append(stamp)
    out = {key: {} for key in CATEGORY_ORDER}
    for key in CATEGORY_ORDER:
        for shop, stamps in crawls.items():
            points = chain_index([(parse_iso(stamp), {
                pid: p for pid, p in at[shop, stamp].items() if category.get(pid) == key})
                for stamp in stamps])
            if points:
                out[key][shop] = points
    return out


class DerivedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))
        self.addCleanup(self.db.close)
        self.other = Database(self.db.path)          # the crawl's thread has its own
        self.addCleanup(self.other.close)
        self.raw = sqlite3.connect(self.db.path)     # reads for the slow figures
        self.addCleanup(self.raw.close)
        self.made = 0
        self.clock = T0

    def product(self, category: str = "ram", shop: str = SHOPS[0], db=None, **extra) -> int:
        self.made += 1
        return (db or self.db).add_discovered({
            "shop": shop, "shop_id": str(self.made), "sku": f"{shop}:{self.made}",
            "name": extra.get("name", f"{KIT} {self.made}"), "url": "https://x/", "brand": "B",
            "category": category, "capacity_gb": 32, "form_factor": "DIMM",
            "interface": "DDR5-6000", "seen": iso(self.clock),
            "review_reason": "x" if category == "unclassified" else None})

    def crawl(self, prices: dict, shop: str = SHOPS[0], complete: bool = True,
              state: str = "done", db=None) -> str:
        """Each crawl finds other products in stock: some sold out, some came back,
        and of some it doesn't know."""
        db = db or self.db
        self.clock += timedelta(hours=12)
        turn = int((self.clock - T0).total_seconds()) // 43200
        stamp = iso(self.clock)
        crawl_id = db.start_crawl(shop, "daily", stamp, "{}")
        db.insert_prices([(pid, stamp, price, shop, {0: False, 1: None}.get((pid * 5 + turn) % 9, True))
                          for pid, price in prices.items()])
        db.end_crawl(crawl_id, state, complete, stamp, "{}")
        return stamp

    def check(self, after: str = "") -> None:
        self.assertEqual({r[0]: tuple(r)[1:] for r in self.db.conn.execute(
            "SELECT * FROM price_summary")}, true_summary(self.raw), f"summary after {after}")
        self.assertEqual(analytics.all_shop_indexes(self.db, KOSOVO), true_indexes(self.raw),
                         f"index after {after}")


class EveryWriteTests(DerivedTest):
    """One kind of change at a time, each on a database whose index is stored."""

    def setUp(self) -> None:
        super().setUp()
        self.ram = [self.product() for _ in range(20)]
        self.gpu = [self.product("gpu") for _ in range(20)]
        self.theirs = [self.product(shop="foleja") for _ in range(20)]
        self.stamps = []
        for n in range(6):
            self.stamps.append(self.crawl(self.prices(self.ram + self.gpu, n)))
            self.crawl(self.prices(self.theirs, n), "foleja")
        self.check("the first crawls")

    @staticmethod
    def prices(ids, n: int) -> dict:
        return {pid: 100.0 + pid + (pid * 7 + n * 13) % 11 for pid in ids}

    def links(self, category: str = "ram", shop: str = SHOPS[0]) -> int:
        return self.db.conn.execute("SELECT COUNT(*) FROM index_links WHERE category=? AND shop=?",
                                    (category, shop)).fetchone()[0]

    def test_a_crawl(self) -> None:
        self.crawl(self.prices(self.ram + self.gpu, 9), db=self.other)
        self.assertEqual(self.links(), 6)                   # kept: only the new one is missing
        self.check("a crawl on the other thread")
        self.assertEqual(self.links(), 7)
        self.crawl(self.prices(self.ram, 10), complete=False)
        self.check("an incomplete crawl")
        self.crawl(self.prices(self.ram, 11), state="abandoned", complete=False)
        self.check("an abandoned crawl")
        self.crawl(self.prices(self.ram[:5], 12))
        self.check("a crawl that found too few to compare")
        self.crawl(self.prices(self.ram, 13))
        self.check("the crawl after it")

    def test_a_review_decision(self) -> None:
        waiting = [self.product("unclassified") for _ in range(3)]
        self.crawl(self.prices(self.ram + self.gpu + waiting, 7))
        self.crawl(self.prices(self.ram + self.gpu + waiting, 8))
        self.check("crawls with products in review")
        review.assign(self.db, waiting[:2], "ram")
        self.assertEqual(self.links(), 6)                   # from its first price on, no more
        self.check("placed in a category")
        review.ignore(self.db, waiting[2:])
        self.check("set aside")
        review.recategorise(self.db, self.ram[:2], "gpu")
        self.check("moved to another category")
        review.recategorise(self.db, self.gpu[:2], review.SET_ASIDE)
        self.check("set aside from a category")

    def test_what_was_away_when_it_moved(self) -> None:
        """Its last price in stock is in crawls the new link doesn't read."""
        away = self.ram[:6]
        for n in range(6, 9):
            self.crawl(self.prices(self.ram[6:] + self.gpu, n))
            self.check("a crawl without them")
        review.recategorise(self.db, away[:3], "gpu")
        self.check("moved while away")
        self.crawl(self.prices(self.ram + self.gpu, 30))
        self.assertEqual((self.links(), self.links("gpu")), (9, 9))   # only the new one missing
        self.check("the crawl they came back in")
        review.recategorise(self.db, away[:1], "ram")
        self.check("one decided back")
        review.recategorise(self.db, away[1:2], review.SET_ASIDE)
        self.check("one set aside")
        review.assign(self.db, away[1:2], "ram_sodimm")
        self.check("and brought back elsewhere")
        self.crawl(self.prices(self.ram + self.gpu, 31))
        self.check("the crawl after it")

    def test_recheck(self) -> None:
        moves = [recheck.Move(pid, KIT, "ram", "ram_sodimm") for pid in self.ram[:3]]
        moves.append(recheck.Move(self.ram[3], KIT, "ram", recheck.IGNORED, "server memory"))
        recheck.apply(self.other, moves, classifier=mock.Mock(attributes=classify.specs))
        self.check("recheck --apply")

    def test_removing_and_merging_products(self) -> None:
        self.db.delete_product(self.ram[0])
        self.check("a product removed")
        with self.other.conn:                               # by cascade, not price by price
            self.other.conn.execute("DELETE FROM products WHERE id=?", (self.gpu[0],))
        self.check("a product removed by SQL")
        with self.raw:                                      # foreign keys off: the prices stay
            self.raw.execute("DELETE FROM products WHERE id=?", (self.gpu[1],))
        self.check("a product removed in the sqlite3 shell")
        mine = self.db.upsert_product({
            "sku": "mine", "name": KIT, "category": "ram", "brand": "B", "capacity_gb": 32,
            "form_factor": "", "interface": "", "custom": 1})
        self.db.insert_prices([(mine, self.stamps[2], 1.0, "gjirafa50", True),
                               (mine, iso(T0), 2.0, "page", None)])
        self.check("prices of a product you added")
        row = self.db.product(self.ram[1])
        self.assertEqual(self.other.link_shop_id(mine, row["shop"], row["shop_id"]), self.ram[1])
        self.check("the crawl's row for it merged in")

    def test_selling_out_unseen(self) -> None:
        pid = self.ram[1]                                    # last read in stock
        with self.other.conn:
            self.other._mark_sold_out(1, [self.ram[0]])      # long before its last reading
        self.check("an old crawl that missed it")
        self.assertTrue(self.db.stock_flags()[self.ram[0]])
        stamp = iso(self.clock + timedelta(hours=1))
        crawl = self.other.start_crawl(SHOPS[0], "daily", stamp, "{}")
        self.other.end_crawl(crawl, "done", True, stamp, "{}", [pid, 10 ** 6])
        self.assertFalse(self.db.stock_flags()[pid])
        self.assertEqual(self.links(), 6)                    # none dropped
        self.check("a crawl that missed it, and a product removed meanwhile")
        mine = self.db.upsert_product({
            "sku": "mine", "name": KIT, "category": "ram", "brand": "B", "capacity_gb": 32,
            "form_factor": "", "interface": "", "custom": 1})
        row = self.db.product(pid)
        self.db.link_shop_id(mine, row["shop"], row["shop_id"])
        self.assertFalse(self.db.stock_flags()[mine])
        self.check("merged into yours")
        for sql, still in (("UPDATE sold_out SET ts='2020' WHERE product_id=?", True),
                           ("UPDATE sold_out SET ts='2030' WHERE product_id=?", False),
                           ("DELETE FROM sold_out WHERE product_id=?", True)):
            with self.other.conn:
                self.other.conn.execute(sql, (mine,))
            self.assertIs(self.db.stock_flags()[mine], still, sql)
            self.check(sql)
        self.db.insert_prices([(mine, stamp, 5.0, "gjirafa50", True)])
        self.assertTrue(self.db.stock_flags()[mine])
        self.check("a reading at that very moment")
        with self.other.conn:
            self.other.conn.execute("DELETE FROM sold_out")
        self.check("forgotten")

    def test_prices_changed_behind_the_apps_back(self) -> None:
        at = (self.ram[4], self.stamps[2])
        for what, sql, args in (
                ("a price corrected", "UPDATE prices SET price=999 WHERE product_id=? AND ts=?", at),
                ("a price deleted", "DELETE FROM prices WHERE product_id=? AND ts=?", at),
                ("a late price", "INSERT OR IGNORE INTO prices VALUES(?,?,5,'gjirafa50',1,NULL)", at),
                ("a price replaced",
                 "INSERT OR REPLACE INTO prices VALUES(?,?,900,'gjirafa50',0,NULL)", at),
                ("the stock corrected",
                 "UPDATE prices SET in_stock=1-in_stock WHERE ts=?", self.stamps[-1:]),
                ("one found to have been out of stock",
                 "UPDATE prices SET in_stock=0 WHERE product_id=? AND ts=?",
                 (self.ram[6], self.stamps[1])),
                ("one whose stock is not known after all",
                 "UPDATE prices SET in_stock=NULL WHERE product_id=? AND ts=?",
                 (self.ram[7], self.stamps[2])),
                ("a price given to another product",
                 "UPDATE prices SET product_id=? WHERE product_id=? AND ts > ?",
                 (self.product(), self.ram[5], self.stamps[3])),
                ("a crawl found incomplete", "UPDATE crawls SET complete=0 WHERE stamp=?",
                 self.stamps[1:2]),
                ("and complete after all", "UPDATE crawls SET complete=1 WHERE stamp=?",
                 self.stamps[1:2]),
                ("a crawl deleted", "DELETE FROM crawls WHERE stamp=?", self.stamps[3:4]),
                ("a crawl put back", "INSERT INTO crawls(shop, kind, stamp, state, complete) "
                 "VALUES('gjirafa50', 'daily', ?, 'done', 1)", self.stamps[3:4]),
                ("everything deleted", "DELETE FROM prices", ())):
            with self.other.conn:
                self.other.conn.execute(sql, tuple(args))
            with self.subTest(what):
                self.check(what)

    def test_what_changes_no_figure_drops_no_link(self) -> None:
        self.db.set_watched(self.ram[0], True)
        self.db.update_discovered(self.ram[1], {"name": "renamed", "category": "ram"})
        stamp = iso(self.clock + timedelta(days=1))
        self.db.end_full_crawl(self.db.start_crawl(SHOPS[0], "weekly", stamp, "{}"),
                               SHOPS[0], stamp, 1, True, stamp, {})
        self.db.insert_prices([(self.ram[2], iso(T0 + timedelta(hours=1)), 1.0, "page", True)])
        self.db.set_meta("last_poll", "now")
        self.assertEqual((self.links(), self.links("gpu")), (6, 6))
        self.check("changes that don't touch the index")


class AnyOrderTests(DerivedTest):
    """Hundreds of random changes, through either connection, checked against
    the raw prices as they go."""

    def test_random_histories(self) -> None:
        for seed in range(4):
            with self.subTest(seed=seed):
                DerivedTest.setUp(self)
                self.play(random.Random(seed))

    def play(self, rng: random.Random) -> None:
        ids = {shop: [self.product(rng.choice(("ram", "gpu")), shop) for _ in range(26)]
               for shop in SHOPS}
        stamps = {shop: [self.crawl({p: 100.0 + p for p in ids[shop]}, shop)] for shop in SHOPS}
        kinds = ("ram", "gpu", "ram_sodimm", "unclassified")

        def crawl(db, shop, pid) -> None:
            seen = [p for p in ids[shop] if rng.random() < rng.choice((0.3, 0.9, 1.0))]
            stamps[shop].append(self.crawl({p: round(rng.uniform(50, 150), 2) for p in seen}, shop,
                                           complete=rng.random() < 0.8, db=db))

        def price(db, shop, pid) -> None:
            ts = rng.choice(stamps[shop] + [iso(self.clock + timedelta(minutes=rng.randrange(99)))])
            db.insert_prices([(pid, ts, rng.uniform(1, 300), rng.choice((shop, "page")),
                               rng.choice((True, False, None)))])

        def sql(text, *args):
            def run(db, shop, pid) -> None:
                with db.conn:
                    db.conn.execute(text, [a(shop, pid) if callable(a) else a for a in args])
            return run

        def one(shop, pid):
            return pid

        def stamp(shop, pid):
            return rng.choice(stamps[shop])

        actions = [
            crawl, crawl, crawl, price, price,
            lambda db, shop, pid: ids[shop].append(self.product(rng.choice(kinds), shop, db)),
            lambda db, shop, pid: review.assign(db, [pid], rng.choice(kinds[:3])),
            lambda db, shop, pid: review.recategorise(db, [pid], rng.choice(kinds[:3])),
            lambda db, shop, pid: review.recategorise(db, [pid], review.SET_ASIDE),
            lambda db, shop, pid: (db.delete_product(pid), ids[shop].remove(pid)),
            sql("UPDATE OR IGNORE prices SET price=price*1.5 WHERE product_id=? AND ts>=?", one, stamp),
            sql("DELETE FROM prices WHERE product_id=? AND ts=?", one, stamp),
            sql("INSERT OR IGNORE INTO sold_out VALUES(?,?)", one, stamp),
            sql("INSERT OR IGNORE INTO sold_out VALUES(?,?)", one, stamp),
            sql("UPDATE OR IGNORE sold_out SET ts=? WHERE product_id=?", stamp, one),
            sql("DELETE FROM sold_out WHERE product_id=?", one),
            sql("UPDATE crawls SET complete=1-complete WHERE stamp=?", stamp),
            sql("UPDATE products SET category='gpu' WHERE id=?", one),
        ]
        for step in range(120):
            shop = rng.choice(SHOPS)
            rng.choice(actions)(rng.choice((self.db, self.other)), shop, rng.choice(ids[shop]))
            if rng.random() < 0.6:                  # sometimes several between two looks
                self.check(f"step {step}")
        self.check("the last step")


class UpkeepTests(DerivedTest):
    def filled(self) -> list:
        ids = [self.product() for _ in range(18)]
        for n in range(3):
            self.crawl({pid: 100.0 + pid + n for pid in ids})
        return ids

    def test_a_database_from_before_is_brought_up_to_date(self) -> None:
        self.filled()
        with self.db.conn:
            self.db.conn.execute("DROP TABLE price_summary")
            self.db.conn.execute("DROP TABLE index_links")
            for name in db_module._TRIGGERS:
                self.db.conn.execute(f"DROP TRIGGER {name}")
            self.db.conn.execute("DELETE FROM meta WHERE key IN ('derived_tables', 'index_rule')")
        self.db = Database(self.db.path)
        self.addCleanup(self.db.close)
        self.check("the upgrade")

    def test_an_index_of_everything_listed_is_worked_out_again(self) -> None:
        """As v2.6.0 and before made it. By itself, at the first start, from the first
        crawl on, and no recorded price changes."""
        ids = self.filled()
        def prices():
            return self.raw.execute("SELECT * FROM prices ORDER BY 1, 2, 4").fetchall()
        before = prices()
        self.check("a first look")
        old = db_module._TRIGGERS["tr_links_price_update"].replace(", in_stock ON", " ON")
        self.assertNotEqual(old, db_module._TRIGGERS["tr_links_price_update"])
        with self.db.conn:
            self.db.conn.execute("UPDATE index_links SET value = value * 2, matched = 18")
            self.db.conn.execute("DROP TRIGGER tr_links_price_update")
            self.db.conn.execute(f"CREATE TRIGGER tr_links_price_update {old}")
            self.db.set_meta("index_rule", "1, at least 10 matched")
        self.assertNotEqual(analytics.INDEX_RULE, "1, at least 10 matched")
        self.db.set_meta("derived_tables", "0123456789abcdef")
        self.db = Database(self.db.path)
        self.addCleanup(self.db.close)
        self.check("the first start")
        self.assertEqual(prices(), before)
        with self.db.conn:                                   # its triggers are the new ones
            self.db.conn.execute("UPDATE prices SET in_stock=0 WHERE product_id=?", ids[:1])
        self.check("the stock corrected")

    def test_a_missing_trigger_is_noticed_at_the_next_start(self) -> None:
        ids = self.filled()
        for name in db_module._TRIGGERS:
            with self.subTest(name), self.db.conn:
                self.db.conn.execute(f"DROP TRIGGER {name}")
        self.crawl({pid: 5.0 for pid in ids})               # unseen by any trigger
        self.db = Database(self.db.path)
        self.addCleanup(self.db.close)
        self.check("the restart")

    def test_links_made_by_another_rule_are_not_used(self) -> None:
        self.filled()
        self.check("a first look")
        with self.db.conn:
            self.db.conn.execute("UPDATE index_links SET value = value * 2")
        self.assertNotEqual(analytics.all_shop_indexes(self.db, KOSOVO), true_indexes(self.raw))
        with mock.patch.object(analytics, "INDEX_RULE", "2"):
            self.check("a change of rule")

    def test_in_parts_it_is_the_same_index(self) -> None:
        """Left off after any part, by crawls that came in meanwhile, or by nobody."""
        ids = self.filled()
        true = true_indexes(self.raw)
        parts = sum(1 for _ in analytics.link_in_parts(self.db, KOSOVO))
        self.assertGreaterEqual(parts, 2)
        with mock.patch.object(analytics, "_extend", side_effect=AssertionError):
            self.assertEqual(analytics.all_shop_indexes(self.db, KOSOVO), true, "nothing was left")
        self.assertEqual(sum(1 for _ in analytics.link_in_parts(self.db, KOSOVO)), 0)
        for stop in range(parts + 1):
            with self.db.conn:
                self.db.conn.execute("DELETE FROM index_links")
            work = analytics.link_in_parts(self.db, KOSOVO)
            for _ in range(stop):
                next(work)
            if stop % 2:
                self.crawl({pid: 100.0 + stop + i for i, pid in enumerate(ids)}, db=self.other)
                for _ in work:
                    pass
            work.close()
            self.check(f"{stop} parts")

    def test_storing_the_index_is_no_change(self) -> None:
        ids = self.filled()
        before = self.db.changes()
        self.check("a first look")                          # which stores it
        self.assertTrue(self.db.conn.execute("SELECT 1 FROM index_links").fetchone())
        self.assertEqual(self.db.changes(), before)
        with self.assertRaises(ZeroDivisionError), self.db.index_update(analytics.INDEX_RULE):
            1 / 0
        self.assertEqual(self.db.changes(), before)
        self.db.set_watched(ids[0], True)
        self.assertNotEqual(self.db.changes(), before)

    def test_nothing_is_written_between_reading_and_storing(self) -> None:
        pid = self.filled()[0]
        self.check("a first look")
        self.other.conn.execute("PRAGMA busy_timeout = 0")
        with self.db.index_update(analytics.INDEX_RULE):
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                self.other.update_discovered(pid, {"category": "gpu"})

    def test_a_busy_database_still_gets_the_right_index(self) -> None:
        self.filled()
        self.db.conn.execute("PRAGMA busy_timeout = 0")
        self.other.conn.execute("BEGIN IMMEDIATE")
        with self.assertLogs("nandtrack.analytics", "WARNING"):
            self.check("a look while another writes")
        self.other.conn.rollback()
        self.check("a look when it is done")

    def test_the_seven_day_change_moves_with_the_clock(self) -> None:
        # Nothing is written between the two looks: only time passes.
        pid = self.product()
        for days, price in ((0, 100.0), (3, 200.0), (9, 300.0)):
            self.db.insert_prices([(pid, iso(T0 + timedelta(days=days)), price, SHOPS[0], True)])
        for now, change in ((9, 200.0), (10.1, 50.0)):
            with mock.patch.object(analytics, "_now", lambda: T0 + timedelta(days=now)):
                [stat] = analytics.product_stats(self.db, KOSOVO)
            self.assertAlmostEqual(stat.week, change)


class CostTests(DerivedTest):
    """Counted in SQLite's own steps, which are the same on any machine."""

    def steps(self, db, work) -> int:
        count = [0]

        def tick() -> None:
            count[0] += 1
        db.conn.set_progress_handler(tick, 50)
        work()
        db.conn.set_progress_handler(None, 0)
        return count[0] * 50

    def figures(self) -> None:
        products = analytics.product_stats(self.db, KOSOVO)
        analytics.category_stats(self.db, KOSOVO, products)
        analytics.movers(self.db, KOSOVO, products=products)
        analytics.came_back(self.db, KOSOVO, products)
        analytics.memory_bill(self.db, KOSOVO)
        self.db.review_list(KOSOVO)

    def test_a_long_history_costs_little_more(self) -> None:
        ids = [self.product() for _ in range(60)]
        seen = {}
        for crawls in (20, 200):
            while self.db.conn.execute("SELECT COUNT(*) FROM crawls").fetchone()[0] < crawls:
                self.crawl({pid: 100.0 + pid + self.clock.day * pid % 9 for pid in ids})
            self.figures()                                  # the new links, worked out once
            # Dearest ever: last, for a lookup that goes by price instead of time.
            page = [(pid, iso(self.clock + timedelta(hours=1)), 900.0, "page", True) for pid in ids]
            # A moment with the same number of prices in its 7-day window both times.
            with mock.patch.object(analytics, "_now", lambda: self.clock):
                seen[crawls] = (self.steps(self.db, self.figures),
                                self.steps(self.db, lambda: self.db.insert_prices(page)))
            # ... and what the next crawl is compared with.
            seen[crawls] += (self.steps(self.db, lambda: self.assertEqual(len(
                self.db.last_in_stock_prices(SHOPS[0], "ram", iso(self.clock))), 60)),)
        (read, write, last), (read_later, write_later, last_later) = seen[20], seen[200]
        self.assertLess(read_later, read * 2)
        self.assertLess(last_later, last * 1.5)
        self.assertLess(write_later, write * 1.5)


if __name__ == "__main__":
    unittest.main()
