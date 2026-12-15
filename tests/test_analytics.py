"""Which number the views show, and where it comes from.

Offline and Qt-free. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import alerts, analytics, market  # noqa: E402
from nandtrack.analytics import ESTIMATE, OBSERVED  # noqa: E402
from nandtrack.db import Database  # noqa: E402


def ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


class TempDb(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))

    def tearDown(self) -> None:
        self.db.close()

    def product(self, sku: str, baseline: float = 100.0, category: str = "nvme_ssd",
                scale: float = 1.0) -> int:
        return self.db.upsert_product({
            "sku": sku, "name": sku.upper(), "category": category, "brand": "B",
            "capacity_gb": 1000, "form_factor": "M.2", "interface": "PCIe",
            "baseline": baseline, "surge_scale": scale})

    def stat(self, pid: int) -> analytics.ProductStat:
        return next(s for s in analytics.product_stats(self.db) if s.id == pid)

    def params(self, pid: int) -> dict:
        row = self.db.product(pid)
        return {"sku": row["sku"], "category": row["category"],
                "baseline": float(row["baseline"]), "surge_scale": float(row["surge_scale"])}


class CurrentPriceTests(TempDb):
    def test_a_real_price_wins(self) -> None:
        pid = self.product("a")
        self.db.insert_prices([(pid, ago(2), 300.0, "shop", True)])
        s = self.stat(pid)
        self.assertEqual((s.current, s.current_kind, s.is_estimate), (300.0, OBSERVED, False))
        self.assertIsNotNone(s.updated)

    def test_without_one_the_estimate_stands_in_and_says_so(self) -> None:
        pid = self.product("a")
        s = self.stat(pid)
        self.assertEqual(s.current, market.today_estimate(self.params(pid)))
        self.assertEqual((s.current_kind, s.is_estimate, s.updated), (ESTIMATE, True, None))
        self.assertIsNone(s.in_stock)
        self.assertFalse(s.available)

    def test_since_surge_is_against_the_products_baseline(self) -> None:
        pid = self.product("a", baseline=100.0)
        self.db.insert_prices([(pid, ago(1), 450.0, "shop", True)])
        self.assertAlmostEqual(self.stat(pid).since_surge, 350.0)


class NeverMixKindsTests(TempDb):
    def test_observed_at_both_ends_gives_an_observed_change(self) -> None:
        pid = self.product("a")
        self.db.insert_prices([(pid, ago(8), 200.0, "shop", True),
                               (pid, ago(0.5), 220.0, "shop", True)])
        s = self.stat(pid)
        self.assertEqual(s.week_kind, OBSERVED)
        self.assertAlmostEqual(s.week, 10.0)

    def test_a_real_price_is_never_set_against_the_model(self) -> None:
        pid = self.product("a")
        self.db.insert_prices([(pid, ago(0.5), 220.0, "shop", True)])   # nothing a week ago
        s = self.stat(pid)
        today = market.today()
        model_week = analytics.pct(market.price_for(self.params(pid), today),
                                   market.price_for(self.params(pid), today - timedelta(days=7)))
        self.assertEqual(s.week_kind, ESTIMATE)
        self.assertAlmostEqual(s.week, model_week)                    # model-to-model
        self.assertNotAlmostEqual(
            s.week, analytics.pct(220.0, market.price_for(self.params(pid),
                                                          today - timedelta(days=7))))

    def test_a_stale_reading_does_not_pass_for_a_week_ago(self) -> None:
        pid = self.product("a")
        # 50 days back is outside both windows: [7, 10.5] days and [30, 45] days.
        self.db.insert_prices([(pid, ago(50), 150.0, "shop", True),
                               (pid, ago(0.5), 220.0, "shop", True)])
        s = self.stat(pid)
        self.assertEqual((s.week_kind, s.month_kind), (ESTIMATE, ESTIMATE))

    def test_month_window(self) -> None:
        pid = self.product("a")
        self.db.insert_prices([(pid, ago(35), 200.0, "shop", True),
                               (pid, ago(0.5), 250.0, "shop", True)])
        s = self.stat(pid)
        self.assertEqual((s.month_kind, s.week_kind), (OBSERVED, ESTIMATE))
        self.assertAlmostEqual(s.month, 25.0)

    def test_range_is_observed_when_there_is_data(self) -> None:
        pid = self.product("a")
        self.db.insert_prices([(pid, ago(3), 210.0, "shop", True),
                               (pid, ago(1), 190.0, "shop", True)])
        s = self.stat(pid)
        self.assertEqual((s.trough, s.peak, s.range_kind), (190.0, 210.0, OBSERVED))

    def test_range_is_the_models_otherwise(self) -> None:
        pid = self.product("a")
        values = [p for _, p in market.model_series(self.params(pid))]
        s = self.stat(pid)
        self.assertEqual((s.trough, s.peak, s.range_kind), (min(values), max(values), ESTIMATE))


class MoversTests(TempDb):
    def test_real_moves_rank_above_model_moves(self) -> None:
        small_real = self.product("small-real")
        self.db.insert_prices([(small_real, ago(8), 100.0, "shop", True),
                               (small_real, ago(0.5), 101.0, "shop", True)])   # +1 %
        self.product("model-only")
        rows = analytics.movers(self.db, days=7, limit=10)
        self.assertEqual((rows[0][0].id, rows[0][2]), (small_real, OBSERVED))
        self.assertAlmostEqual(rows[0][1], 1.0)
        self.assertEqual([kind for _, _, kind in rows[1:]], [ESTIMATE] * (len(rows) - 1))

    def test_tiny_moves_are_left_out(self) -> None:
        pid = self.product("flat")
        self.db.insert_prices([(pid, ago(8), 100.0, "shop", True),
                               (pid, ago(0.5), 100.01, "shop", True)])
        self.assertNotIn(pid, [s.id for s, _, _ in analytics.movers(self.db)])


class SummaryAndChartTests(TempDb):
    def test_memory_bill_says_when_it_is_estimated(self) -> None:
        for sku in ("ram-ddr5-32-6000c30", "nvme-sn850x-2tb", "gpu-rtx5070"):
            self.product(sku)
        self.assertTrue(analytics.portfolio_summary(self.db)["estimated"])

    def test_chart_layers(self) -> None:
        pid = self.product("a")
        self.db.insert_prices([(pid, ago(2), 300.0, "shop", False),
                               (pid, ago(1), 310.0, "shop", True)])
        before = self.db.conn.execute("SELECT COUNT(*) c FROM prices").fetchone()["c"]
        layers = analytics.chart_layers(self.db, pid)
        model = market.model_series(self.params(pid))
        self.assertEqual([p for _, p in layers.backdrop], [p for _, p in model])
        self.assertEqual(layers.backdrop[0][0].date(), market.BASELINE_DATE)
        self.assertEqual([(p, s) for _, p, s in layers.observed], [(300.0, False), (310.0, True)])
        self.assertEqual(layers.baseline, 100.0)
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) c FROM prices").fetchone()["c"],
                         before)                                       # drawing writes nothing

    def test_category_index_is_the_model_and_dots_are_real(self) -> None:
        pid = self.product("a", baseline=100.0)
        self.db.insert_prices([(pid, ago(1), 450.0, "shop", True)])
        card = next(c for c in analytics.category_stats(self.db) if c.key == "nvme_ssd")
        day, value = card.index_series[-1]
        self.assertEqual(day, market.today().isoformat())
        self.assertEqual(value, market.category_index("nvme_ssd", market.today()))
        self.assertEqual([v for _, v in card.observed_points], [4.5])


class AlertTests(TempDb):
    def test_estimates_never_fire_alerts(self) -> None:
        model_only = self.product("model-only")
        real = self.product("real")
        self.db.insert_prices([(real, ago(1), 200.0, "shop", True)])
        self.db.add_alert(model_only, "both", 0.5, 1.0)                # would fire on any value
        self.db.add_alert(real, "both", 5.0, 100.0)                    # 200 vs 100: +100 %
        hits = alerts.evaluate(self.db)
        self.assertEqual([h.product_id for h in hits], [real])



class LaptopRamModelTests(unittest.TestCase):
    def test_laptop_ram_follows_the_ram_curve_not_a_fallback(self) -> None:
        from datetime import date
        from nandtrack import market
        for day in (date(2025, 12, 1), date(2026, 6, 1), date(2026, 3, 7)):   # incl. a promo
            with self.subTest(day=day):
                self.assertEqual(market.category_index("ram_sodimm", day),
                                 market.category_index("ram", day))
        self.assertNotEqual(market.category_index("ram_sodimm", date(2026, 6, 1)),
                            market.category_index("nvme_ssd", date(2026, 6, 1)))


if __name__ == "__main__":
    unittest.main()
