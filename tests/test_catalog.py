"""Loading the catalogue on every launch must not undo what happened since.

Offline and Qt-free. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import seed  # noqa: E402
from nandtrack.catalog import CATALOG, DEFAULT_WATCHLIST  # noqa: E402
from nandtrack.db import Database  # noqa: E402


class EnsureCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db")
        self.db = Database(self.path)
        seed.ensure_catalog(self.db)                   # first launch

    def tearDown(self) -> None:
        self.db.close()

    def row(self, sku: str):
        return self.db.conn.execute("SELECT * FROM products WHERE sku=?", (sku,)).fetchone()

    def relaunch(self) -> None:
        self.db.close()
        self.db = Database(self.path)
        seed.ensure_catalog(self.db)

    def test_first_launch_adds_everything_and_stars_the_defaults(self) -> None:
        self.assertEqual(self.db.skus(), {p["sku"] for p in CATALOG})
        starred = {r["sku"] for r in self.db.products(watched_only=True)}
        self.assertEqual(starred, set(DEFAULT_WATCHLIST))

    def test_a_fit_survives_a_relaunch(self) -> None:
        sku = CATALOG[0]["sku"]
        pid = int(self.row(sku)["id"])
        self.db.set_fit(pid, 123.45, 1.7, "2026-12-15T00:00:00+00:00")
        self.relaunch()
        row = self.row(sku)
        self.assertEqual((row["baseline"], row["surge_scale"], row["fitted"]), (123.45, 1.7, 1))

    def test_an_unfitted_product_still_takes_catalogue_corrections(self) -> None:
        sku = CATALOG[1]["sku"]
        self.db.conn.execute("UPDATE products SET baseline=1, surge_scale=9 WHERE sku=?", (sku,))
        self.db.conn.commit()
        self.relaunch()
        row = self.row(sku)
        self.assertEqual((row["baseline"], row["surge_scale"]),
                         (CATALOG[1]["baseline"], CATALOG[1]["surge_scale"]))

    def test_descriptive_fields_still_refresh_on_a_fitted_product(self) -> None:
        sku = CATALOG[0]["sku"]
        self.db.set_fit(int(self.row(sku)["id"]), 123.45, 1.7, "2026-12-15T00:00:00+00:00")
        self.db.conn.execute("UPDATE products SET name='old name' WHERE sku=?", (sku,))
        self.db.conn.commit()
        self.relaunch()
        self.assertEqual(self.row(sku)["name"], CATALOG[0]["name"])

    def test_an_unstarred_default_stays_unstarred(self) -> None:
        sku = DEFAULT_WATCHLIST[0]
        self.db.set_watched(int(self.row(sku)["id"]), False)
        self.relaunch()
        self.assertEqual(self.row(sku)["watched"], 0)

    def test_a_new_shipped_product_is_added_and_starred_if_a_default(self) -> None:
        new = dict(CATALOG[0], sku="nvme-new-in-this-release", name="New drive")
        with mock.patch.object(seed, "CATALOG", CATALOG + [new]), \
                mock.patch.object(seed, "DEFAULT_WATCHLIST",
                                  list(DEFAULT_WATCHLIST) + [new["sku"]]):
            self.relaunch()
        row = self.row(new["sku"])
        self.assertIsNotNone(row)
        self.assertEqual(row["watched"], 1)

    def test_a_new_shipped_product_outside_the_defaults_is_not_starred(self) -> None:
        new = dict(CATALOG[0], sku="nvme-another-new-one", name="Another drive")
        with mock.patch.object(seed, "CATALOG", CATALOG + [new]):
            self.relaunch()
        self.assertEqual(self.row(new["sku"])["watched"], 0)


if __name__ == "__main__":
    unittest.main()
