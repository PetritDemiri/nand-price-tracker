"""Switching the chart to and from log scale must not overflow.

Needs Qt: runs offscreen, and skips if PySide6 is not installed.
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import os
import unittest
import warnings
from datetime import datetime, timedelta, timezone

from tests import HOME as _HOME  # noqa: F401  (sets NANDTRACK_HOME)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication
    from nandtrack.ui.charts import PriceChart, Series
except ImportError:                              # pragma: no cover
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class LogScaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.chart = PriceChart()
        self.chart.resize(800, 500)
        self.chart.show()
        start = datetime(2025, 9, 1, tzinfo=timezone.utc)
        model = [(start + timedelta(days=i), 600.0 + i) for i in range(470)]
        real = [(start + timedelta(days=469), 1099.5, False)]
        self.chart.set_series([Series("gpu", real, None, backdrop=model, baseline=590.0)])
        self.chart.zoom_to_baseline()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.chart.close()
        self.chart.deleteLater()
        self.app.processEvents()

    def run_quietly(self, *steps) -> list:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            for step in steps:
                step()
                self.app.processEvents()
        return [str(w.message) for w in caught]

    def y_range(self):
        return self.chart.plot.getPlotItem().vb.viewRange()[1]

    def test_log_on_and_off(self) -> None:
        caught = self.run_quietly(lambda: self.chart.set_log(True),
                                  lambda: self.chart.zoom_to_days(90),
                                  lambda: self.chart.set_log(False))
        self.assertEqual(caught, [])
        low, high = self.y_range()
        self.assertGreater(high, 500)                    # back in prices, not exponents

    def test_log_range_is_in_exponents(self) -> None:
        self.run_quietly(lambda: self.chart.set_log(True))
        low, high = self.y_range()
        self.assertTrue(2.5 < low < high < 3.2, (low, high))   # log10 of ~600-1100

    def test_percent_back_to_price_with_log_on(self) -> None:
        # RAM-like: +400 % since the baseline. Read as an exponent, a percent
        # range that high is 10**400, past what a float holds.
        start = datetime(2025, 9, 1, tzinfo=timezone.utc)
        model = [(start + timedelta(days=i), 100.0 + i) for i in range(470)]
        self.chart.set_series([Series("ram", [], None, backdrop=model, baseline=100.0)])
        self.app.processEvents()
        caught = self.run_quietly(lambda: self.chart.set_mode("percent"),
                                  lambda: self.chart.set_log(True),       # no log in percent
                                  lambda: self.chart.set_mode("price"),   # log applies now
                                  lambda: self.chart.set_mode("percent"))
        self.assertEqual(caught, [])

    def test_a_single_price_shows_a_week_not_seconds(self) -> None:
        when = datetime(2026, 12, 15, 11, 23, tzinfo=timezone.utc)
        self.chart.set_series([Series("one", [(when, 236.5, False)])])
        for step in (lambda: None, lambda: self.chart.zoom_to_days(None)):
            step()
            self.app.processEvents()
            low, high = self.chart.plot.getPlotItem().vb.viewRange()[0]
            self.assertGreaterEqual(high - low, 7 * 86400 - 1)
            self.assertTrue(low < when.timestamp() < high)
            # ... and euros either side of the price, not cents.
            low, high = self.chart.plot.getPlotItem().vb.viewRange()[1]
            self.assertTrue(low <= 236.5 * 0.95 + 0.01 and high >= 236.5 * 1.05 - 0.01,
                            (low, high))

    def test_log_mode_on_a_single_price_still_works(self) -> None:
        when = datetime(2026, 12, 15, 11, 23, tzinfo=timezone.utc)
        self.chart.set_series([Series("one", [(when, 236.5, False)])])
        self.chart.set_log(True)
        self.app.processEvents()
        self.chart.set_log(False)
        self.chart.reset_view()
        self.app.processEvents()
        low, high = self.chart.plot.getPlotItem().vb.viewRange()[1]
        self.assertTrue(low < 236.5 < high)


if __name__ == "__main__":
    unittest.main()
