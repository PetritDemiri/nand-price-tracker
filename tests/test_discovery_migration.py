"""Moving an older database to the discovered catalogue: rebuild, retire, keep.

Offline and Qt-free. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import db as dbmod  # noqa: E402
from nandtrack.catalog import RETIRED_SKUS  # noqa: E402
from nandtrack.db import Database  # noqa: E402

# The layout v1.2 created, foreign keys and all: dropping `products` with
# foreign keys on would cascade-delete every price and alert below.
V1_2 = """
PRAGMA foreign_keys=ON;
CREATE TABLE products (
    id INTEGER PRIMARY KEY AUTOINCREMENT, sku TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL, category TEXT NOT NULL, brand TEXT NOT NULL,
    capacity_gb INTEGER, form_factor TEXT, interface TEXT,
    baseline REAL NOT NULL, surge_scale REAL NOT NULL DEFAULT 1.0,
    watched INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
    custom INTEGER NOT NULL DEFAULT 0, fitted INTEGER NOT NULL DEFAULT 0, fitted_at TEXT);
CREATE TABLE prices (
    product_id INTEGER NOT NULL, ts TEXT NOT NULL, price REAL NOT NULL,
    source TEXT NOT NULL, in_stock INTEGER,
    PRIMARY KEY (product_id, ts, source),
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE);
CREATE TABLE alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL,
    direction TEXT NOT NULL, threshold REAL NOT NULL, reference REAL,
    enabled INTEGER NOT NULL DEFAULT 1, last_fired TEXT,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
INSERT INTO meta VALUES ('prices_observed_only', '1');

-- two shipped products (one starred, with an alert), and two of yours
INSERT INTO products (id, sku, name, category, brand, baseline, surge_scale, watched)
    VALUES (1, 'nvme-sn850x-2tb', 'WD Black SN850X 2TB', 'nvme_ssd', 'WD', 129, 1.05, 1);
INSERT INTO products (id, sku, name, category, brand, baseline, surge_scale)
    VALUES (2, 'gpu-rtx5070', 'RTX 5070', 'gpu', 'NVIDIA', 589, 0.62);
INSERT INTO products (id, sku, name, category, brand, baseline, surge_scale, custom, watched)
    VALUES (3, 'nvme-9100pro-1tb', 'Samsung 9100 PRO 1TB', 'nvme_ssd', 'Samsung', 55, 1.0, 1, 1);
INSERT INTO products (id, sku, name, category, brand, baseline, surge_scale, custom, fitted)
    VALUES (4, 'gpu-rtx5070ti', 'My own 5070 Ti', 'gpu', 'NVIDIA', 800, 0.7, 1, 1);
INSERT INTO prices VALUES (3, '2026-12-15T05:55:00+00:00', 249.5, 'gjirafa50', 1);
INSERT INTO prices VALUES (4, '2026-12-15T05:55:00+00:00', 999.0, 'shop', NULL);
INSERT INTO alerts (product_id, direction, threshold, reference) VALUES (1, 'both', 5, 300);
INSERT INTO alerts (product_id, direction, threshold, reference) VALUES (3, 'down', 5, 249.5);
"""


def old_database() -> Path:
    path = Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"
    conn = sqlite3.connect(path)
    conn.executescript(V1_2)
    conn.commit()
    conn.close()
    return path


def backup_of(path: Path) -> Path:
    return Path(str(path) + dbmod.DISCOVERY_BACKUP_SUFFIX)


class RebuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = old_database()
        self.db = Database(str(self.path))

    def tearDown(self) -> None:
        self.db.close()

    def rows(self, sql: str):
        return [tuple(r) for r in self.db.conn.execute(sql)]

    def test_new_layout(self) -> None:
        cols = {r["name"]: r for r in self.db.conn.execute("PRAGMA table_info(products)")}
        for name in ("shop", "shop_id", "url", "status", "first_seen", "last_seen",
                     "missed_crawls", "gtin"):
            self.assertIn(name, cols)
        self.assertEqual(cols["baseline"]["notnull"], 0)
        self.assertEqual(cols["surge_scale"]["notnull"], 0)
        self.assertNotIn("fitted", cols)                  # the per-product model's fit
        self.assertNotIn("fitted_at", cols)
        prices = {r["name"] for r in self.db.conn.execute("PRAGMA table_info(prices)")}
        self.assertIn("old_price", prices)

    def test_every_row_kept_with_its_id(self) -> None:
        self.assertEqual(self.rows("SELECT id, sku, baseline, watched, custom "
                                   "FROM products ORDER BY id"),
                         [(1, "nvme-sn850x-2tb", 129.0, 1, 0),
                          (2, "gpu-rtx5070", 589.0, 0, 0),
                          (3, "nvme-9100pro-1tb", 55.0, 1, 1),
                          (4, "gpu-rtx5070ti", 800.0, 0, 1)])
        self.assertEqual(self.rows("SELECT product_id, price FROM prices ORDER BY product_id"),
                         [(3, 249.5), (4, 999.0)])         # nothing cascaded away
        self.assertEqual(self.rows("SELECT product_id FROM alerts ORDER BY id"), [(1,), (3,)])

    def test_shipped_products_are_retired(self) -> None:
        self.assertEqual(self.rows("SELECT id, status, active FROM products ORDER BY id"),
                         [(1, "retired", 0), (2, "retired", 0),
                          (3, "listed", 1), (4, "listed", 1)])     # yours never retire
        self.assertEqual(self.rows("SELECT product_id, enabled FROM alerts ORDER BY id"),
                         [(1, 0), (3, 1)])
        self.assertEqual(sorted(r["id"] for r in self.db.products(KOSOVO)), [3, 4])

    def test_foreign_keys_still_enforced(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.conn.execute(
                "INSERT INTO prices (product_id, ts, price, source) VALUES (99, 't', 1, 's')")
        self.db.conn.rollback()
        self.db.delete_product(3)
        self.assertEqual(self.rows("SELECT product_id FROM prices"), [(4,)])   # cascades

    def test_a_backup_of_the_old_layout(self) -> None:
        old = sqlite3.connect(backup_of(self.path))
        cols = [r[1] for r in old.execute("PRAGMA table_info(products)")]
        self.assertNotIn("status", cols)
        self.assertEqual(old.execute("SELECT COUNT(*) FROM products").fetchone()[0], 4)
        old.close()

    def test_runs_once(self) -> None:
        stamp = backup_of(self.path).stat().st_mtime_ns
        self.db.conn.execute("UPDATE products SET active=1, status='listed' WHERE id=2")
        self.db.conn.commit()
        self.db.close()
        self.db = Database(str(self.path))
        self.assertEqual(self.db.conn.execute(
            "SELECT status FROM products WHERE id=2").fetchone()[0], "listed")   # not re-retired
        self.assertEqual(backup_of(self.path).stat().st_mtime_ns, stamp)


class SafetyTests(unittest.TestCase):
    def test_fresh_database_needs_no_rebuild_or_backup(self) -> None:
        path = Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"
        db = Database(str(path))
        self.assertEqual(db.product_count(), 0)
        self.assertEqual(db.get_meta(dbmod.RETIRED_META_KEY), "1")
        db.close()
        self.assertFalse(backup_of(path).exists())

    def test_no_backup_no_change(self) -> None:
        path = old_database()
        real_connect = sqlite3.connect

        def connect(target, *args, **kwargs):
            if dbmod.DISCOVERY_BACKUP_SUFFIX in str(target):
                raise sqlite3.OperationalError("disk full")
            return real_connect(target, *args, **kwargs)

        with mock.patch("nandtrack.db.sqlite3.connect", side_effect=connect), \
                self.assertLogs("nandtrack.db", "ERROR"):
            db = Database(str(path))
        cols = [r["name"] for r in db.conn.execute("PRAGMA table_info(products)")]
        self.assertNotIn("status", cols)                           # old layout, untouched
        self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0], 2)
        self.assertIsNone(db.get_meta(dbmod.RETIRED_META_KEY))     # tries again next start
        db.close()

        db = Database(str(path))                                   # next start works
        self.assertEqual(db.conn.execute(
            "SELECT status FROM products WHERE id=1").fetchone()[0], "retired")
        db.close()

    def test_a_failed_rebuild_rolls_back_completely(self) -> None:
        path = old_database()
        bad = dbmod._LEGACY_PRODUCT_COLUMNS + ("no_such_column",)
        with mock.patch.object(dbmod, "_LEGACY_PRODUCT_COLUMNS", bad), \
                mock.patch("nandtrack.db.Database._retire_builtins") as retire:
            # A column the old table has but the new one lacks makes the copy fail.
            conn = sqlite3.connect(path)
            conn.execute("ALTER TABLE products ADD COLUMN no_such_column TEXT")
            conn.commit()
            conn.close()
            with self.assertLogs("nandtrack.db", "ERROR"):
                db = Database(str(path))
        retire.assert_not_called()
        names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("products_rebuild", names)
        self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM products").fetchone()[0], 4)
        self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0], 2)
        self.assertEqual(db.conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        db.close()

    def test_retired_list_is_the_29_shipped(self) -> None:
        self.assertEqual(len(RETIRED_SKUS), 29)


if __name__ == "__main__":
    unittest.main()
