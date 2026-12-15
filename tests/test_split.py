"""The storage split: `prices` holds observations only; the model is computed.

Offline and Qt-free. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import calibrate, market, sources  # noqa: E402
from nandtrack.db import Database  # noqa: E402
from nandtrack.seed import ensure_catalog  # noqa: E402


def price_rows(db: Database) -> int:
    return int(db.conn.execute("SELECT COUNT(*) c FROM prices").fetchone()["c"])


class TempDb(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))

    def tearDown(self) -> None:
        self.db.close()


class NothingWritesTheModelTests(TempDb):
    def test_catalogue_writes_products_and_no_prices(self) -> None:
        ensure_catalog(self.db)
        self.assertEqual(self.db.product_count(), 29)
        self.assertEqual(price_rows(self.db), 0)
        self.assertIsNone(self.db.last_ts())                # nothing observed yet

    def test_there_is_no_fallback_source(self) -> None:
        self.assertEqual(sources.build_sources(False), [])
        self.assertEqual(sources.build_sources(True), [])   # no sources.json here
        self.assertFalse(hasattr(sources, "ModelledSource"))
        self.assertFalse(hasattr(market, "intraday_price"))

    def test_a_fit_moves_the_curve_and_never_touches_prices(self) -> None:
        pid = self.db.upsert_product({
            "sku": "x", "name": "X", "category": "nvme_ssd", "brand": "B",
            "capacity_gb": 1000, "form_factor": "M.2", "interface": "PCIe 5.0",
            "baseline": 50.0, "surge_scale": 1.0})
        start = datetime.now(timezone.utc) - timedelta(days=3)
        self.db.insert_prices([
            (pid, (start + timedelta(days=i)).isoformat(), 300.0 + i, "shop", True)
            for i in range(3)])
        before = self.db.conn.execute("SELECT * FROM prices ORDER BY ts").fetchall()
        row = self.db.product(pid)
        model_before = market.today_estimate(dict(row))

        fits = calibrate.calibrate_all(self.db)

        self.assertEqual(len(fits), 1)
        self.assertEqual([tuple(r) for r in
                          self.db.conn.execute("SELECT * FROM prices ORDER BY ts")],
                         [tuple(r) for r in before])        # observations untouched
        refit = dict(self.db.product(pid))
        self.assertNotEqual(refit["baseline"], 50.0)
        model_after = market.today_estimate(refit)
        # The typed-in 50 put the model far from the ~300 the shop asks; the fit
        # pulls the curve through the observations without any redraw step.
        self.assertGreater(abs(model_before - 301.0), 50)
        self.assertLess(abs(model_after - 301.0) / 301.0, 0.06)


class ModelFunctionTests(unittest.TestCase):
    PRODUCT = {"sku": "nvme-sn850x-2tb", "category": "nvme_ssd",
               "baseline": 120.0, "surge_scale": 1.0}

    def test_series_is_daily_and_matches_price_for(self) -> None:
        start, end = date(2026, 1, 1), date(2026, 1, 10)
        series = market.model_series(self.PRODUCT, start, end)
        self.assertEqual([d for d, _ in series],
                         [start + timedelta(days=i) for i in range(10)])
        self.assertEqual([p for _, p in series],
                         [market.price_for(self.PRODUCT, d) for d, _ in series])

    def test_series_defaults_to_baseline_through_today(self) -> None:
        series = market.model_series(self.PRODUCT)
        self.assertEqual(series[0][0], market.BASELINE_DATE)
        self.assertEqual(series[-1][0], market.today())
        self.assertEqual(series[-1][1], market.today_estimate(self.PRODUCT))

    def test_deterministic(self) -> None:
        self.assertEqual(market.model_series(self.PRODUCT), market.model_series(self.PRODUCT))

    def test_cached_range_matches_the_series(self) -> None:
        values = [p for _, p in market.model_series(self.PRODUCT)]
        self.assertEqual(market.model_range(self.PRODUCT), (min(values), max(values)))

    def test_cached_range_follows_a_refit(self) -> None:
        before = market.model_range(self.PRODUCT)
        refit = dict(self.PRODUCT, baseline=240.0)
        after = market.model_range(refit)
        self.assertAlmostEqual(after[1] / before[1], 2.0, delta=0.05)

    def test_cached_range_follows_the_extension(self) -> None:
        before = market.model_range(self.PRODUCT)
        try:
            market.set_extension({"nvme_ssd": [(date(2026, 1, 1), 9.0),
                                               (market.today(), 9.0)]})
            self.assertGreater(market.model_range(self.PRODUCT)[1], before[1] * 1.5)
        finally:
            market.set_extension({})
        self.assertEqual(market.model_range(self.PRODUCT), before)


if __name__ == "__main__":
    unittest.main()
