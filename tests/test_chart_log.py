"""Switching the chart to and from log scale must not overflow.

Needs Qt: runs offscreen, and skips if PySide6 is not installed.
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import math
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

    def test_the_axis_title_is_centred_at_once(self) -> None:
        """pyqtgraph centres it when the axis next changes size, which may be never."""
        axis = self.chart.plot.getAxis("left")
        for mode in ("percent", "price"):
            self.chart.set_mode(mode)
            title = axis.label.mapRectToParent(axis.label.boundingRect())
            self.assertAlmostEqual(title.center().y(), axis.size().height() / 2, delta=1.5)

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

    def test_a_small_move_fills_the_chart_however_it_is_fitted(self) -> None:
        """Half a point on an index of 100 is the movement the dashboard's chart is
        for, and every fit frames it alike: 95 to 105 drew it as a flat line."""
        from nandtrack.ui.dashboard import INDEX_SMALLEST_RANGE
        self.chart._smallest = INDEX_SMALLEST_RANGE
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        start = datetime(2026, 12, 14, 3, tzinfo=timezone.utc)
        ys = [100.0, 100.1, 99.9, 100.2, 100.4, 100.3, 100.1]
        self.chart.set_series([Series("index", [(start + timedelta(days=i), y)
                                                for i, y in enumerate(ys)])])
        vb = self.chart.plot.getPlotItem().vb

        def fitted_by(step):
            self.chart.plot.setYRange(50, 150, padding=0)     # somewhere else first
            step()
            for _ in range(3):
                self.app.processEvents()
            return tuple(round(v, 6) for v in vb.viewRange()[1])

        a_button = fitted_by(vb.enableAutoRange)
        self.assertLess(a_button[1] - a_button[0], 1.2)       # the move fills near half of it
        where = self.chart.plot.mapFromScene(vb.sceneBoundingRect().center())
        for name, step in (("reset", self.chart.reset_view),
                           ("double-click", lambda: QTest.mouseDClick(
                               self.chart.plot.viewport(), Qt.LeftButton, pos=where)),
                           ("real prices", self.chart.zoom_to_data),
                           ("set_series", lambda: self.chart.set_series(
                               [Series("index", [(start + timedelta(days=i), y)
                                                 for i, y in enumerate(ys)])]))):
            with self.subTest(name):
                self.assertEqual(fitted_by(step), a_button)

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

    # -- the numbers beside it, and the smallest range --------------------
    def show_prices(self, ys, mode="price", log=False):
        start = datetime(2026, 12, 14, 3, tzinfo=timezone.utc)
        self.chart.set_mode(mode)
        self.chart.set_log(log)
        self.chart.set_series([Series("one", [(start + timedelta(days=i), y)
                                              for i, y in enumerate(ys)])])
        for _ in range(3):
            self.app.processEvents()

    def numbers(self):
        """What the value axis says, and where that is on it."""
        from PySide6.QtGui import QPainter, QPicture
        axis, picture = self.chart.plot.getAxis("left"), QPicture()
        painter = QPainter(picture)
        texts = axis.generateDrawSpecs(painter)[2]
        painter.end()
        return sorted((float(text), rect.center().y()) for rect, _, text in texts)

    def test_the_numbers_are_the_real_ones_however_small(self) -> None:
        """pyqtgraph wrote 0.4 % as 400, and "(x0.001)" after the title."""
        vb = self.chart.plot.getPlotItem().vb
        for mode, log, ys in (("percent", False, [250.0, 251.0]), ("price", False, [0.4, 0.5]),
                              ("price", False, [2e6, 3e6]), ("price", True, [0.4, 0.5])):
            for near in (1, 50):                          # as fitted, and zoomed far in
                with self.subTest(mode=mode, log=log, near=near, prices=ys):
                    self.show_prices(ys, mode, log)
                    low, high = vb.viewRange()[1]
                    middle, half = (low + high) / 2, (high - low) / 2 / near
                    vb.setYRange(middle - half, middle + half, padding=0)
                    for _ in range(3):                    # the axis takes the width they need
                        self.chart.plot.grab()
                        self.app.processEvents()
                    said, top = self.numbers(), vb.sceneBoundingRect().height()
                    self.assertGreaterEqual(len(said), 3)
                    self.assertNotIn("(x", self.chart.plot.getAxis("left").label.toPlainText())
                    for value, y in said:
                        there = math.log10(value) if log else value
                        self.assertAlmostEqual(
                            (middle + half - there) / (2 * half), y / top, delta=0.02)

    def test_a_price_that_never_moved_is_a_calm_line_in_every_view(self) -> None:
        for before in (None, [100.0, 900.0]):             # nothing kept from what it showed
            for price in (9.9, 245.5, 1800.0):
                for mode, log in (("price", False), ("price", True), ("percent", False)):
                    with self.subTest(price=price, mode=mode, log=log, before=before):
                        if before:
                            self.show_prices(before, mode, log)
                        self.show_prices([price] * 6, mode, log)
                        low, high = self.y_range()
                        if log:
                            low, high = 10 ** low, 10 ** high
                        at, wide = (0.0, 10.0) if mode == "percent" else (price, price / 10)
                        self.assertAlmostEqual((low + high) / 2, at, delta=wide / 50)
                        self.assertTrue(wide <= high - low <= wide * 1.2, (low, high))
                        self.assertGreaterEqual(len(self.numbers()), 3)

    def test_log_put_on_and_off_a_flat_price_keeps_the_range_near_it(self) -> None:
        """With no range to give, pyqtgraph keeps the one it had: 500 euros, read as
        500 powers of ten."""
        self.show_prices([100.0, 900.0])
        self.show_prices([245.5] * 6)
        self.chart.plot.setYRange(0, 900, padding=0)
        seen = []
        self.chart.plot.getPlotItem().vb.sigYRangeChanged.connect(lambda _, r: seen.append(tuple(r)))
        self.assertEqual(self.run_quietly(lambda: self.chart.set_log(True)), [])
        self.assertTrue(seen and all(2 < low < high < 3 for low, high in seen), seen)

    def test_a_tiny_change_does_not_fill_the_chart_and_a_big_one_does(self) -> None:
        for mode in ("price", "percent"):
            for ys, least, most in (([245.5, 246.5], 0.02, 0.06), ([100.0, 250.0], 0.8, 1.0)):
                with self.subTest(mode=mode, prices=ys):
                    self.show_prices(ys, mode)
                    low, high = self.y_range()
                    moved = ys[1] - ys[0] if mode == "price" else (ys[1] / ys[0] - 1) * 100
                    self.assertTrue(least < moved / (high - low) < most, (low, high))

    def test_by_hand_it_zooms_in_closer_than_that(self) -> None:
        vb = self.chart.plot.getPlotItem().vb
        for mode, log in (("price", False), ("price", True), ("percent", False)):
            with self.subTest(mode=mode, log=log):
                self.show_prices([245.5] * 6, mode, log)
                low, high = self.y_range()
                for _ in range(10):
                    vb.scaleBy((0.5, 0.5))
                    self.app.processEvents()
                near = self.y_range()
                self.assertAlmostEqual(near[1] - near[0], (high - low) / 1024, delta=1e-6)
                self.chart.reset_view()
                self.app.processEvents()
                self.assertAlmostEqual(self.y_range()[1], high, places=6)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class RealFirstTests(unittest.TestCase):
    """The dashboard opens on the real index: a modelled curve 16 months long
    behind a three-day real stub was read as the data."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.chart = PriceChart()
        self.chart.resize(800, 500)
        self.chart.show()
        self.addCleanup(self.chart.close)
        start = datetime(2025, 9, 1, tzinfo=timezone.utc)
        self.model = [(start + timedelta(days=i), 20.0 + i / 6) for i in range(470)]
        self.first = start + timedelta(days=467)
        real = [(self.first + timedelta(days=i), 100.0 + i, True) for i in range(3)]
        self.chart.set_series([Series("RAM", real, None, backdrop=self.model)])

    def model_curve(self):
        return next(c for k, c in self.chart._curves.items() if k.startswith("__model__"))

    def test_fitting_the_real_points_leaves_the_model_out(self) -> None:
        self.chart.set_backdrop_visible(False)
        self.assertTrue(self.chart.zoom_to_data())
        self.app.processEvents()
        (x0, x1), (y0, y1) = self.chart.plot.getPlotItem().vb.viewRange()
        span = x1 - x0
        self.assertLess(span, 9 * 86400)                       # a week, not 16 months
        self.assertLessEqual(x0, self.first.timestamp())
        self.assertGreater(y0, 90)                              # the model's 20 is off-axis
        self.assertLess(y1, 115)
        self.assertFalse(self.model_curve().isVisible())

    def test_the_model_comes_back_as_context(self) -> None:
        self.chart.set_backdrop_visible(False)
        self.chart.set_backdrop_visible(True)
        self.assertTrue(self.model_curve().isVisible())
        self.chart.set_series(self.chart_series())             # survives a redraw
        self.assertTrue(self.model_curve().isVisible())

    def chart_series(self):
        real = [(self.first, 100.0, True)]
        return [Series("RAM", real, None, backdrop=self.model)]

    def test_hidden_stays_hidden_through_a_redraw(self) -> None:
        self.chart.set_backdrop_visible(False)
        self.chart.set_series(self.chart_series())
        self.assertFalse(self.model_curve().isVisible())

    def test_no_real_points_nothing_to_fit(self) -> None:
        self.chart.set_series([Series("RAM", [], None, backdrop=self.model)])
        self.assertFalse(self.chart.has_data())
        self.assertFalse(self.chart.zoom_to_data())


if __name__ == "__main__":
    unittest.main()
