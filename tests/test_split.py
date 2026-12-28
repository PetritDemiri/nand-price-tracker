"""The storage split: `prices` holds observations only; nothing is modelled.

Offline and Qt-free. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import market, sources  # noqa: E402
from nandtrack.db import Database  # noqa: E402


def price_rows(db: Database) -> int:
    return int(db.conn.execute("SELECT COUNT(*) c FROM prices").fetchone()["c"])


class TempDb(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))

    def tearDown(self) -> None:
        self.db.close()


class NothingWritesTheModelTests(TempDb):
    def test_a_fresh_database_ships_no_products_and_no_prices(self) -> None:
        self.assertEqual(self.db.product_count(), 0)        # products are discovered
        self.assertEqual(price_rows(self.db), 0)
        self.assertIsNone(self.db.last_ts(KOSOVO))                # nothing observed yet

    def test_there_is_no_fallback_source(self) -> None:
        self.assertEqual(sources.build_sources(False), [])
        self.assertEqual(sources.build_sources(True), [])   # no sources.json here
        self.assertFalse(hasattr(sources, "ModelledSource"))
        self.assertFalse(hasattr(market, "intraday_price"))


if __name__ == "__main__":
    unittest.main()
