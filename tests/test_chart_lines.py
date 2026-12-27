"""How thick the index chart's lines are, and that the quick way of drawing them shows the
same picture as pyqtgraph's own."""

from __future__ import annotations

import math
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME  # noqa: F401  (sets NANDTRACK_HOME)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    import pyqtgraph as pg
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from nandtrack.ui.charts import PriceChart, Series, _fewer
    from nandtrack.ui.dashboard import SHOP_DASHES, Dashboard
    from nandtrack.ui.theme import palette
except ImportError:                                               # no Qt here
    QApplication = None

START = datetime(2026, 9, 1, tzinfo=timezone.utc)


def days(count: int, turn: float = 6.0, up: float = 0.0) -> list:
    return [(START + timedelta(days=i), 100 + up + 5 * math.sin(i / turn)) for i in range(count)]


@unittest.skipUnless(QApplication, "PySide6 is not installed")
class ChartLines(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def chart(self, *series: "Series") -> "PriceChart":
        chart = PriceChart()
        self.addCleanup(chart.deleteLater)
        chart.resize(760, 420)
        chart.set_series(series)
        chart.show()
        self.app.processEvents()
        return chart

    def index(self, count: int = 20, **more) -> list:
        """The kinds of line the dashboard's chart has."""
        past = [(START - timedelta(days=30 * i), 60.0 + i) for i in range(1, 8)][::-1]
        return [Series("RAM", days(count), "#ff9f43", backdrop=past, backdrop_monthly=True,
                       **more),
                Series("SATA", days(count, up=9), "#4da3ff", backdrop=past, backdrop_monthly=True,
                       backdrop_stand_in=True, **more),
                Series("GPU", days(count, up=18), "#b57bee", backdrop=past, **more),
                Series("RAM one", days(count, up=27), "#ff9f43", thin=SHOP_DASHES[0]),
                Series("RAM two", days(count, up=36), "#ff9f43", thin=SHOP_DASHES[1])]

    def look(self, chart, name: str) -> tuple:
        o = chart._curves[name].opts
        return (round(o["pen"].widthF(), 2), o["pen"].color().alpha(),
                o["symbolSize"] if o["symbol"] else None)

    def test_the_index_charts_lines(self) -> None:
        chart = self.chart(*self.index())
        self.assertEqual({k: self.look(chart, k) for k in chart._curves if k != "__zero__"}, {
            "RAM": (3.2, 255, 8), "SATA": (3.2, 255, 8), "GPU": (3.2, 255, 8),
            "RAM one": (2.0, 225, 5), "RAM two": (2.0, 225, 5),
            "__model__RAM": (2.0, 125, 9), "__model__SATA": (2.0, 125, 17),
            "__model__GPU": (2.0, 125, None)})
        for name in ("__model__RAM", "__model__SATA"):
            outline = chart._curves[name].opts["symbolPen"]
            self.assertEqual((outline.widthF(), outline.color().alpha()), (2.0, 215))

    def test_a_category_pages_lines_stay_as_they_were(self) -> None:
        chart = self.chart(Series("one", days(20), "#ff9f43"), Series("two", days(20, up=9)))
        self.assertEqual({self.look(chart, name) for name in ("one", "two")}, {(1.8, 255, 5)})

    def test_a_shops_dots_never_hide_its_pattern(self) -> None:
        for count, size in ((45, 5), (46, None)):
            chart = self.chart(Series("shop", days(count), "#4da3ff", thin=SHOP_DASHES[1]),
                               Series("all", days(count), "#4da3ff"))
            self.assertEqual((self.look(chart, "shop")[2], self.look(chart, "all")[2]), (size, 5))

    # -- the quick way ------------------------------------------------------

    def ink(self, chart) -> "QImage":
        return chart.plot.grab().toImage().convertToFormat(QImage.Format_RGB32)

    def drawn(self, image, colour: str) -> set:
        """The pixels more like this colour than like the panel."""
        want, panel = QColor(colour), QColor(palette("dark")["panel"])
        far = [abs(want.red() - panel.red()), abs(want.green() - panel.green()),
               abs(want.blue() - panel.blue())]
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(
            image.height(), image.width(), 4)[:, 60:, 2::-1].astype(int)
        off = np.abs(pixels - np.array(want.getRgb()[:3])).sum(axis=2)
        ys, xs = np.nonzero(off < 0.4 * sum(far))
        return set(zip(xs.tolist(), ys.tolist()))

    def both_ways(self, *series: "Series") -> tuple:
        quick = self.ink(self.chart(*series))
        with mock.patch("nandtrack.ui.charts._Line.MOST", 0):    # none is few enough for it
            plain = self.ink(self.chart(*series))
        self.assertNotEqual(quick, plain, "both were drawn the same way")
        return quick, plain

    def test_a_shops_pattern_is_the_same_with_days_close_together(self) -> None:
        # One day every 7 pixels: a pattern begun anew at each would leave the second no gap.
        for dashes in SHOP_DASHES:
            with self.subTest(dashes=dashes):
                quick, plain = (self.drawn(image, "#4da3ff") for image in self.both_ways(
                    Series("shop", days(90), "#4da3ff", thin=dashes)))
                self.assertGreater(len(plain), 300)
                self.assertLess(abs(len(quick) - len(plain)), 0.08 * len(plain))
                self.assertLess(len(quick - self.near(plain)), 0.02 * len(plain))

    def near(self, pixels: set) -> set:
        return {(x + i, y + j) for x, y in pixels for i in (-1, 0, 1) for j in (-1, 0, 1)}

    def test_the_other_lines_lie_where_they_did_and_as_thick(self) -> None:
        for name, line in (("main", Series("RAM", days(30), "#4da3ff",
                                           backdrop=[(START, 100.0), (START, 100.0)])),
                           ("modelled", Series("RAM", [], "#4da3ff", backdrop=days(480, 60)))):
            with self.subTest(name):
                quick, plain = self.both_ways(line)
                colour = "#4da3ff"
                if name == "modelled":                       # half see-through
                    a, b = QColor(colour), QColor(palette("dark")["panel"])
                    colour = QColor(*((p * 125 + q * 130) // 255 for p, q in zip(
                        a.getRgb()[:3], b.getRgb()[:3]))).name()
                quick, plain = self.drawn(quick, colour), self.drawn(plain, colour)
                self.assertGreater(len(plain), 500)
                self.assertLess(abs(len(quick) - len(plain)), 0.08 * len(plain))
                self.assertLess(len(quick - self.near(plain)), 0.01 * len(plain))
                self.assertLess(len(plain - self.near(quick)), 0.01 * len(plain))

    def test_no_line_of_the_index_chart_takes_the_slow_way(self) -> None:
        chart = self.chart(*self.index())
        with mock.patch.object(pg.PlotCurveItem, "paint") as slow:
            self.ink(chart)
            slow.assert_not_called()

    def test_zoomed_far_in_it_is_drawn_as_ever(self) -> None:
        # Qt walks every dash of a piece, in sight or not: a screen's worth is 100 of them.
        chart = self.chart(*self.index())
        chart.plot.setXRange(START.timestamp(), START.timestamp() + 60, padding=0)
        self.app.processEvents()
        with mock.patch.object(pg.PlotCurveItem, "paint") as slow:
            self.ink(chart)
            self.assertGreater(slow.call_count, 0)

    def test_the_markers_frame_follows_the_view(self) -> None:
        chart = self.chart(*self.index())
        marks = chart._curves["RAM"].scatter
        first = marks.boundingRect()
        chart.plot.setYRange(0, 1000, padding=0)
        self.app.processEvents()
        self.assertGreater(marks.boundingRect().height(), first.height())
        self.assertEqual(marks.boundingRect(), pg.ScatterPlotItem.boundingRect(marks))

    def test_points_left_out_are_on_the_line(self) -> None:
        ys = [100 * 1.004 ** i if i < 200 else 222.0 - i / 9 for i in range(480)]
        xs = [float(i) for i in range(480)]
        fx, fy = _fewer(xs, ys)
        self.assertLess(len(fx), 30)
        self.assertEqual((fx[0], fx[-1], fy[0], fy[-1]), (xs[0], xs[-1], ys[0], ys[-1]))
        near, k = 0.001 * (max(ys) - min(ys)) + 1e-9, 0
        for x, y in zip(xs, ys):
            while fx[k + 1] < x:
                k += 1
            on = fy[k] + (fy[k + 1] - fy[k]) * (x - fx[k]) / (fx[k + 1] - fx[k])
            self.assertLessEqual(abs(on - y), near)

    def test_every_corner_and_every_gap_in_time_stays(self) -> None:
        for xs, ys in (([0.0, 1.0, 2.0], [5.0, 9.0, 5.0]), ([0.0, 1.0], [1.0, 1.0]),
                       ([0.0, 0.0, 1.0], [1.0, 3.0, 3.0]), ([4.0], [2.0]), ([], [])):
            self.assertEqual(_fewer(xs, ys), (xs, ys))
        self.assertEqual(_fewer([0.0, 1.0, 2.0, 3.0], [7.0] * 4), ([0.0, 3.0], [7.0, 7.0]))

    # -- pictures of it -----------------------------------------------------

    def test_a_saved_chart_has_the_same_lines(self) -> None:
        chart = self.chart(*self.index())
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "chart.png")
            self.assertTrue(chart.save_png(path))
            saved = QImage(path).convertToFormat(QImage.Format_RGB32)
        shown = self.ink(chart)
        lower = saved.copy(QRect(QPoint(0, saved.height() - shown.height()), shown.size()))
        for colour in ("#ff9f43", "#4da3ff", "#b57bee"):
            here, there = self.drawn(shown, colour), self.drawn(lower, colour)
            self.assertGreater(len(here), 300)
            self.assertLess(len(here ^ there), 0.02 * len(here))

    def test_the_buttons_samples_are_told_apart(self) -> None:
        for theme in ("dark", "light"):
            runs = []
            for dashes in SHOP_DASHES[:2]:
                view = mock.Mock(settings=mock.Mock(theme=theme))
                icon = Dashboard._line_icon(view, dashes)
                size = icon.availableSizes()[0]
                image = icon.pixmap(size).toImage()
                line = "".join("#" if any(image.pixelColor(x, y).alpha() > 128
                                          for y in range(image.height())) else " "
                               for x in range(image.width()))
                self.assertTrue(line.endswith("  "), "the sample touches the name")
                runs.append([len(run) for run in line.split()])
                thick = max(sum(image.pixelColor(x, y).alpha() for y in range(image.height()))
                            for x in range(image.width())) / 255
                self.assertAlmostEqual(thick, 2.2, delta=0.25)
            dots, dash_dot = runs
            self.assertEqual((len(dots), len(dash_dot)), (4, 2))
            self.assertLessEqual(max(dots), 5)
            self.assertGreater(dash_dot[0], 3 * dash_dot[1])


if __name__ == "__main__":
    unittest.main()
