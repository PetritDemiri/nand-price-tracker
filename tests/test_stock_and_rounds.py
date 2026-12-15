"""Stock flags in the database, "cheapest available", and resumable polling rounds.

Offline and Qt-free. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import analytics, sources  # noqa: E402
from nandtrack.db import Database  # noqa: E402


def product(db: Database, sku: str, baseline: float = 100.0) -> int:
    return db.upsert_product({
        "sku": sku, "name": sku.upper(), "category": "nvme_ssd", "brand": "Brand",
        "capacity_gb": 1000, "form_factor": "M.2 2280", "interface": "PCIe 4.0 x4",
        "baseline": baseline, "surge_scale": 1.0,
    })


class TempDb(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(dir=_HOME)
        self.db = Database(str(Path(self.dir) / "prices.db"))

    def tearDown(self) -> None:
        self.db.close()


class MigrationTests(unittest.TestCase):
    def test_v1_2_database_gains_in_stock_and_keeps_its_rows(self) -> None:
        path = Path(tempfile.mkdtemp(dir=_HOME)) / "old.db"
        conn = sqlite3.connect(path)
        conn.executescript("""
            CREATE TABLE products (
                id INTEGER PRIMARY KEY AUTOINCREMENT, sku TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL, category TEXT NOT NULL, brand TEXT NOT NULL,
                capacity_gb INTEGER, form_factor TEXT, interface TEXT,
                baseline REAL NOT NULL, surge_scale REAL NOT NULL DEFAULT 1.0,
                watched INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE prices (
                product_id INTEGER NOT NULL, ts TEXT NOT NULL, price REAL NOT NULL,
                source TEXT NOT NULL, PRIMARY KEY (product_id, ts, source));
            INSERT INTO products (sku, name, category, brand, baseline)
                VALUES ('old', 'Old', 'nvme_ssd', 'B', 50);
            INSERT INTO prices VALUES (1, '2026-01-01T00:00:00+00:00', 61.5, 'modelled');
            INSERT INTO prices VALUES (1, '2026-01-02T00:00:00+00:00', 62.5, 'shop');
        """)
        conn.commit()
        conn.close()

        db = Database(str(path))
        cols = {r["name"]: r for r in db.conn.execute("PRAGMA table_info(prices)")}
        self.assertIn("in_stock", cols)
        self.assertEqual(cols["in_stock"]["notnull"], 0)            # nullable
        # The modelled row is split out; the real quote stays, stock unknown.
        rows = db.conn.execute("SELECT price, source, in_stock FROM prices").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(62.5, "shop", None)])
        db.close()
        Database(str(path)).close()                                  # second open is a no-op


class SplitMigrationTests(unittest.TestCase):
    """Modelled rows leave `prices` once, after a backup, and never come back."""

    def make_v1_2(self) -> Path:
        path = Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"
        db = Database(str(path))
        db.conn.execute("DELETE FROM meta WHERE key='prices_observed_only'")   # pre-split state
        db.conn.commit()
        pid = product(db, "a")
        db.insert_prices([
            (pid, "2026-12-01T12:00:00+00:00", 100.0, "modelled"),
            (pid, "2026-12-02T12:00:00+00:00", 101.0, "modelled"),
            (pid, "2026-12-02T12:07:00+00:00", 99.0, "gjirafa50", True),
        ])
        db.close()
        return path

    def test_only_observations_remain_and_a_backup_is_kept(self) -> None:
        path = self.make_v1_2()
        db = Database(str(path))
        rows = db.conn.execute("SELECT source, price, in_stock FROM prices").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("gjirafa50", 99.0, 1)])
        self.assertEqual(db.get_meta("prices_observed_only"), "1")
        db.close()

        backup = Path(str(path) + ".pre-split.bak")
        self.assertTrue(backup.exists())
        old = sqlite3.connect(backup)
        self.assertEqual(old.execute("SELECT COUNT(*) FROM prices WHERE source='modelled'")
                         .fetchone()[0], 2)                          # the way back is intact
        old.close()

    def test_runs_once(self) -> None:
        path = self.make_v1_2()
        Database(str(path)).close()
        backup = Path(str(path) + ".pre-split.bak")
        stamp = backup.stat().st_mtime_ns
        db = Database(str(path))
        # A row with the legacy name written after the split is not swept again.
        db.insert_prices([(1, "2026-12-03T00:00:00+00:00", 5.0, "modelled")])
        db.close()
        db = Database(str(path))
        self.assertEqual(db.conn.execute("SELECT COUNT(*) c FROM prices").fetchone()["c"], 2)
        self.assertEqual(backup.stat().st_mtime_ns, stamp)            # not overwritten
        db.close()

    def test_fresh_database_needs_no_backup(self) -> None:
        path = Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"
        Database(str(path)).close()
        self.assertFalse(Path(str(path) + ".pre-split.bak").exists())

    def test_no_backup_no_delete(self) -> None:
        path = self.make_v1_2()
        real_connect = sqlite3.connect

        def connect(target, *args, **kwargs):
            if ".pre-split.bak" in str(target):
                raise sqlite3.OperationalError("disk full")
            return real_connect(target, *args, **kwargs)

        with mock.patch("nandtrack.db.sqlite3.connect", side_effect=connect), \
                self.assertLogs("nandtrack.db", "ERROR"):
            db = Database(str(path))
        self.assertEqual(db.conn.execute(
            "SELECT COUNT(*) c FROM prices WHERE source='modelled'").fetchone()["c"], 2)
        self.assertIsNone(db.get_meta("prices_observed_only"))        # tries again next time
        db.close()

    def test_a_backup_that_dies_half_way_is_never_trusted(self) -> None:
        path = self.make_v1_2()
        real_connect = sqlite3.connect

        def broken_target(target, *args, **kwargs):
            conn = real_connect(target, *args, **kwargs)
            if ".pre-split.bak" in str(target):
                conn.execute("CREATE TABLE junk(x)")                   # a file now exists
                conn.close()                                           # backup() into it fails
            return conn

        with mock.patch("nandtrack.db.sqlite3.connect", side_effect=broken_target), \
                self.assertLogs("nandtrack.db", "ERROR"):
            Database(str(path)).close()
        self.assertFalse(Path(str(path) + ".pre-split.bak").exists())
        self.assertFalse(Path(str(path) + ".pre-split.bak.partial").exists())

        db = Database(str(path))                                       # next start: real backup
        self.assertEqual(db.conn.execute(
            "SELECT COUNT(*) c FROM prices WHERE source='modelled'").fetchone()["c"], 0)
        db.close()
        old = sqlite3.connect(str(path) + ".pre-split.bak")
        self.assertEqual(old.execute("SELECT COUNT(*) FROM prices WHERE source='modelled'")
                         .fetchone()[0], 2)
        old.close()


class StockStorageTests(TempDb):
    def test_four_and_five_field_rows_both_insert(self) -> None:
        pid = product(self.db, "a")
        self.db.insert_prices([
            (pid, "2026-12-01T00:00:00+00:00", 10.0, "selector-shop"),
            (pid, "2026-12-02T00:00:00+00:00", 11.0, "shop", True),
            (pid, "2026-12-03T00:00:00+00:00", 12.0, "shop", False),
            (pid, "2026-12-04T00:00:00+00:00", 13.0, "shop", None),
        ])
        flags = [r["in_stock"] for r in
                 self.db.conn.execute("SELECT in_stock FROM prices ORDER BY ts")]
        self.assertEqual(flags, [None, 1, 0, None])

    def test_history_marks_the_row_its_cheapest_price_came_from(self) -> None:
        pid = product(self.db, "a")
        ts = "2026-12-05T10:00:00+00:00"
        self.db.insert_prices([
            (pid, ts, 100.0, "selector-shop", None),
            (pid, ts, 90.0, "shop", False),      # cheapest at this moment, out of stock
            (pid, "2026-12-06T10:00:00+00:00", 95.0, "shop", True),
            (pid, "2026-12-07T10:00:00+00:00", 80.0, "selector-shop", None),
            (pid, "2026-12-07T10:00:00+00:00", 85.0, "shop", False),
        ])
        marked = [(p, s) for _, p, s in self.db.history_marked(pid)]
        self.assertEqual(marked, [(90.0, False), (95.0, True), (80.0, None)])
        # history() is unchanged for every existing caller.
        self.assertEqual([p for _, p in self.db.history(pid)], [90.0, 95.0, 80.0])

    def test_stock_map_ignores_later_unknown_rows(self) -> None:
        a, b, c = product(self.db, "a"), product(self.db, "b"), product(self.db, "c")
        self.db.insert_prices([
            (a, "2026-12-01T00:00:00+00:00", 10.0, "shop", False),
            # A later quote from a source that reports no stock can't mask it.
            (a, "2026-12-09T00:00:00+00:00", 10.0, "selector-shop", None),
            (b, "2026-12-01T00:00:00+00:00", 10.0, "shop", False),
            (b, "2026-12-02T00:00:00+00:00", 10.0, "shop", True),       # back in stock
            (c, "2026-12-01T00:00:00+00:00", 10.0, "selector-shop", None),  # never known
        ])
        stock = {pid: flag for pid, (_, flag) in self.db.stock_map().items()}
        self.assertEqual(stock, {a: False, b: True})

    def test_one_shop_in_stock_is_enough(self) -> None:
        a = product(self.db, "a")
        ts = "2026-12-01T00:00:00+00:00"
        self.db.insert_prices([(a, ts, 10.0, "shop-1", False), (a, ts, 12.0, "shop-2", True)])
        self.assertTrue(self.db.stock_map()[a][1])

    def test_export_keeps_out_of_stock_rows_marked(self) -> None:
        a = product(self.db, "a")
        self.db.insert_prices([
            (a, "2026-12-01T00:00:00+00:00", 10.0, "shop", True),
            (a, "2026-12-02T00:00:00+00:00", 11.0, "shop", False),
            (a, "2026-12-03T00:00:00+00:00", 12.0, "selector-shop", None),
        ])
        self.assertEqual([(r[3], r[4]) for r in self.db.export_rows([a])],
                         [(10.0, "in_stock"), (11.0, "out_of_stock"), (12.0, "")])


class CheapestAvailableTests(TempDb):
    """Only real prices are "available"; out of stock never wins; estimates never do."""

    def setUp(self) -> None:
        super().setUp()
        now = "2026-12-15T00:00:00+00:00"
        self.cheap_out = product(self.db, "cheap-out")
        self.mid_unknown = product(self.db, "mid-unknown")
        self.dear_in = product(self.db, "dear-in")
        # No observations, and a tiny baseline: its estimate is the lowest number here.
        self.model_only = product(self.db, "model-only", baseline=1.0)
        self.db.insert_prices([
            (self.cheap_out, now, 50.0, "shop", False),
            (self.mid_unknown, now, 70.0, "selector-shop", None),   # real, stock unknown
            (self.dear_in, now, 90.0, "shop", True),
        ])

    def test_out_of_stock_and_estimates_never_win_but_unknown_stock_can(self) -> None:
        stats = analytics.product_stats(self.db)
        by_id = {s.id: s for s in stats}
        self.assertIs(by_id[self.cheap_out].in_stock, False)
        self.assertIsNone(by_id[self.mid_unknown].in_stock)
        model = by_id[self.model_only]
        self.assertTrue(model.is_estimate)
        self.assertLess(model.current, 50.0)                  # cheapest number on screen...
        self.assertFalse(model.available)                     # ...but never "available"
        self.assertEqual(analytics.cheapest_available(stats).id, self.mid_unknown)

    def test_category_card(self) -> None:
        card = next(c for c in analytics.category_stats(self.db) if c.key == "nvme_ssd")
        self.assertEqual((card.lowest, card.lowest_name), (70.0, "MID-UNKNOWN"))
        self.assertEqual((card.count, card.observed), (4, 3))
        self.assertTrue(card.estimated)                       # the average includes one

    def test_nothing_available(self) -> None:
        self.db.insert_prices([
            (self.mid_unknown, "2026-12-15T01:00:00+00:00", 70.0, "shop", False),
            (self.dear_in, "2026-12-15T01:00:00+00:00", 90.0, "shop", False),
        ])
        self.assertIsNone(analytics.cheapest_available(analytics.product_stats(self.db)))
        card = next(c for c in analytics.category_stats(self.db) if c.key == "nvme_ssd")
        self.assertEqual((card.lowest, card.lowest_name, card.observed), (None, "", 3))

    def test_category_with_no_real_prices(self) -> None:
        card = next(c for c in analytics.category_stats(self.db) if c.key == "ram")
        self.assertEqual((card.count, card.observed, card.lowest), (0, 0, None))


def product_page(price: str, availability: str = "InStock") -> bytes:
    return f"""<html><head><link rel="canonical" href="https://gjirafa50.com/p" /></head><body>
      <div data-productid="7">
      <div class="prices"><span id="price-value-1" class="product-price-1">{price} €</span></div>
      <div itemtype="https://schema.org/Product" itemscope>
        <meta itemprop="name" content="P" />
        <div itemprop="offers" itemscope>
          <meta itemprop="price" content="{price}" />
          <meta itemprop="availability" content="https://schema.org/{availability}" />
        </div></div></div></body></html>""".encode("utf-8")


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.content, self.text = body, body.decode("utf-8")

    def raise_for_status(self) -> None:
        pass


class RoundTests(TempDb):
    """Six products, a fake clock: each request costs 1 s, each pause exactly 2 s."""

    SKUS = [f"p{i}" for i in range(1, 7)]

    def setUp(self) -> None:
        super().setUp()
        self.products = [{"id": product(self.db, s), "sku": s, "name": s} for s in self.SKUS]
        config = {"retailer": "mine", "products": {
            s: {"url": f"https://gjirafa50.com/{s}", "adapter": "gjirafa50"} for s in self.SKUS}}
        (Path(_HOME) / "sources.json").write_text(json.dumps(config), encoding="utf-8")
        self.clock = 0.0
        self.requested: list = []

    def tearDown(self) -> None:
        (Path(_HOME) / "sources.json").unlink(missing_ok=True)
        super().tearDown()

    def fake_get(self, url, **_kw):
        self.clock += 1.0
        self.requested.append(url.rsplit("/", 1)[-1])
        return FakeResponse(product_page("10.00"))

    def fake_sleep(self, seconds: float) -> None:
        self.clock += seconds

    def run_round(self, budget=None, cancel=None, source=None, pause=None):
        source = source or sources.HttpSource()
        with mock.patch("requests.get", side_effect=lambda url, **kw: self.fake_get(url, **kw)), \
                mock.patch.object(sources.time, "sleep", side_effect=self.fake_sleep), \
                mock.patch.object(sources.time, "monotonic", side_effect=lambda: self.clock), \
                mock.patch.object(sources.random, "uniform",
                                  side_effect=lambda lo, hi: lo if pause is None else pause):
            quotes = source.fetch_round(self.products, self.db, budget, cancel)
        return source, quotes

    def test_round_stops_at_budget_and_the_next_one_resumes(self) -> None:
        # 7 s budget: p@0-1, pause 1-3, p@3-4, pause 4-6, p@6-7, next pause would pass 7.
        source, quotes = self.run_round(budget=7)
        self.assertEqual(self.requested, ["p1", "p2", "p3"])
        self.assertEqual((source.cursor, source.visited, source.remaining), ("p3", 3, 3))
        self.assertEqual(self.db.get_meta(sources.CURSOR_KEY), "p3")
        self.assertEqual(len(quotes), 3)

        self.requested.clear()
        self.run_round(budget=7)
        self.assertEqual(self.requested, ["p4", "p5", "p6"])           # not p1 again
        self.requested.clear()
        self.run_round(budget=7)
        self.assertEqual(self.requested, ["p1", "p2", "p3"])           # wraps round

    def test_short_rounds_sample_every_product_equally(self) -> None:
        for _ in range(8):                                             # 8 rounds x 3 = 24
            self.run_round(budget=7)
        self.assertEqual(Counter(self.requested), Counter({s: 4 for s in self.SKUS}))

    def test_without_a_budget_a_round_covers_everything_once(self) -> None:
        self.db.set_meta(sources.CURSOR_KEY, "p4")
        source, _ = self.run_round(budget=None)
        self.assertEqual(self.requested, ["p5", "p6", "p1", "p2", "p3", "p4"])
        self.assertEqual(source.remaining, 0)
        self.assertEqual(self.db.get_meta(sources.CURSOR_KEY), "p4")

    def test_cursor_survives_a_restart(self) -> None:
        self.run_round(budget=4)                                       # p1, p2
        self.db.close()
        self.db = Database(self.db.path)                               # "restart"
        self.requested.clear()
        self.run_round(budget=4)
        self.assertEqual(self.requested, ["p3", "p4"])

    def test_a_removed_cursor_product_restarts_from_the_top(self) -> None:
        self.db.set_meta(sources.CURSOR_KEY, "deleted-sku")
        self.run_round(budget=4)
        self.assertEqual(self.requested, ["p1", "p2"])

    def test_cancel_ends_the_round_between_products_and_keeps_its_work(self) -> None:
        cancel = threading.Event()
        original = self.fake_get

        def get_then_cancel(url, **kw):
            response = original(url, **kw)
            if len(self.requested) == 2:
                cancel.set()                                           # shutdown arrives
            return response

        self.fake_get = get_then_cancel
        # Zero pauses: an Event.wait would otherwise really sleep between products.
        source, quotes = self.run_round(budget=None, cancel=cancel, pause=0.0)
        self.assertEqual(self.requested, ["p1", "p2"])
        self.assertEqual(len(quotes), 2)                               # nothing lost
        self.assertEqual(self.db.get_meta(sources.CURSOR_KEY), "p2")

        self.fake_get = original
        self.requested.clear()
        self.run_round(budget=4)
        self.assertEqual(self.requested[0], "p3")

    def test_failed_products_still_advance_the_cursor(self) -> None:
        def broken_p2(url, **kw):
            response = self.fake_get(url, **kw) if not url.endswith("/p2") else None
            if response is None:
                self.clock += 1.0
                self.requested.append("p2")
                return FakeResponse(b"<html>redesigned</html>")
            return response

        with mock.patch("requests.get", side_effect=broken_p2), \
                mock.patch.object(sources.time, "sleep", side_effect=self.fake_sleep), \
                mock.patch.object(sources.time, "monotonic", side_effect=lambda: self.clock), \
                mock.patch.object(sources.random, "uniform", side_effect=lambda lo, hi: lo), \
                self.assertLogs("nandtrack", "ERROR"):
            source = sources.HttpSource()
            quotes = source.fetch_round(self.products, self.db, 7)
        self.assertEqual(self.requested, ["p1", "p2", "p3"])
        self.assertEqual(len(quotes), 2)
        self.assertEqual(source.cursor, "p3")                          # p2 is not retried first

    def test_round_budget_in_sources_json_overrides(self) -> None:
        path = Path(_HOME) / "sources.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        config["round_budget_seconds"] = 1
        path.write_text(json.dumps(config), encoding="utf-8")
        self.run_round(budget=999)
        self.assertEqual(self.requested, ["p1"])                       # one always goes

    def test_stock_flags_reach_the_quotes(self) -> None:
        pages = {"p1": "InStock", "p2": "OutOfStock", "p3": "PreOrder"}

        def get(url, **_kw):
            sku = url.rsplit("/", 1)[-1]
            self.requested.append(sku)
            return FakeResponse(product_page("10.00", pages.get(sku, "InStock")))

        with mock.patch("requests.get", side_effect=get), \
                mock.patch.object(sources.time, "sleep"):
            quotes = sources.HttpSource().fetch(self.products[:3])
        self.assertEqual([q[4] for q in quotes], [True, False, False])
        self.db.insert_prices(quotes)
        self.assertEqual(self.db.conn.execute(
            "SELECT COUNT(*) c FROM prices WHERE in_stock=0").fetchone()["c"], 2)


if __name__ == "__main__":
    unittest.main()
