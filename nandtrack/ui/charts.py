"""The chart surface.

pyqtgraph rather than QtCharts: it draws a year of daily points for a dozen
overlaid SKUs without dropping frames, and pan/zoom come for free. Wheel zooms,
drag pans, right-drag scales one axis, and the crosshair reads out the exact
date and price of the nearest sample.

A series has up to three layers. Its points are the data - real prices, or a
real index - drawn solid with a marker on each one. Its backdrop is context -
monthly prices from outside, on the dashboard - drawn thin, dashed and faded
behind them, kept out of the legend, and read out with a "~" - and can be
hidden altogether (set_backdrop_visible), as the dashboard does by default so
the real lines are the subject. It has a ring on each month, which is all there is:
the dashes only join them, and the readout names the month, and gives nothing further
than half a month from one. Where those prices are another product's, standing in, the
months are diamonds instead, large enough to show around the rings of the line they
repeat. Its dots are extra observations shown as points only. A series can be bold: a
main line, drawn heavier than what lies behind and beside it, whether anything does or
not. Or it can be thin: a detail beside the main lines - one shop's own index - drawn
fine, in a pattern that is never the backdrop's dashes, and left out of the legend. One that isn't shown keeps its room on the axes, so
showing it (show_series) moves nothing.

The legend sits above the plot (_Key), where it can cover no line and no line can
run through a name. It takes four rows at most and counts the names that are left;
the saved picture has them all. A name too long for the chart is cut, there and in
the readout, so that no two look the same (see names.py); the pointer on a cut one
in the legend shows it whole.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from typing import Callable, Dict, List, Optional, Sequence, Tuple, Union

import pyqtgraph as pg
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, QSizeF, Qt, Signal
from PySide6.QtGui import (QColor, QFontMetricsF, QPainter, QPen, QPixmap, QPolygonF,
                           QRegion, QTransform)
from PySide6.QtWidgets import (QGraphicsView, QLabel, QMenu, QSizePolicy, QVBoxLayout,
                               QWidget)

from ..market import BASELINE_DATE
from ..parts import Parts, whole
from .names import Label, shorten
from .theme import NUM_FONT, palette
from .widgets import num_font, set_sheet, without_shadow

pg.setConfigOption("antialias", True)

SERIES_COLOURS = [
    "#F2994A", "#3ECFB0", "#6C8CFF", "#B47DE8", "#E85D75",
    "#4EA8FF", "#E8C547", "#59C36A", "#FF8FA3", "#7FD3E8",
]


def epoch(dt: datetime) -> float:
    return dt.replace(tzinfo=dt.tzinfo or timezone.utc).timestamp()


# Within this distance of the cursor a real price is read out; further away
# the readout falls back to the backdrop and marks it as an estimate.
READOUT_REACH_SECONDS = 3 * 86400
# A monthly backdrop answers within its month: half of one, either side.
MONTH_REACH_SECONDS = 16 * 86400
# Draw a marker on every real price while there are few enough to see.
MARKER_LIMIT = 250
SHOP_DOTS = 45                    # ... on a shop's line: closer together they hide its pattern
# Most lines in the readout: five categories, each with two shops' own lines. And the most
# of the plot it covers: with less room, it lists those nearest to the pointer.
READOUT_LINES, READOUT_SHARE = 15, 0.5
# Under the plot, for the dates.
DATES_HEIGHT = 24
# A name in the readout, in letters, beside its shop: never more, or the box would
# cover the lines it reads; and never less, however long its price.
READOUT_NAME_MOST, READOUT_NAME_LEAST = 34, 8
# The legend above the plot: the height of a row, the most rows there are, and the gap
# between two names in one row.
KEY_ROW, KEY_ROWS, KEY_GAP = 20, 4, 14
# Empty space pyqtgraph's axis title has around its text.
TITLE_MARGIN = 4
# The narrowest date range the chart shows.
MIN_SPAN_SECONDS = 7 * 86400
# The smallest range of values the chart fits itself to, as a share of their level: 5 %
# either side of a price that never moved, and the same in percent. An index has its own.
SMALLEST_RANGE = 0.10


@dataclass
class Series:
    label: str
    points: Sequence[tuple] = ()                                # (when, value[, in_stock])
    colour: Optional[str] = None
    backdrop: Sequence[Tuple[datetime, float]] = ()             # context: one price a month
    backdrop_source: str = ""                                   # ... said in the readout
    backdrop_stand_in: bool = False                             # ... for something else
    baseline: Optional[float] = None                            # percent mode's zero
    dots: Sequence[Tuple[datetime, float]] = ()                 # points-only extras
    bold: bool = False                                          # what the chart is about
    thin: Optional[Sequence[float]] = None                      # a thin line's dash pattern
    shown: bool = True                                          # see show_series
    lead: str = ""                                              # before the label, never cut
    money: Optional[Callable[..., str]] = None                  # else set_money_formatter's


@dataclass
class _Prepared:
    label: Label
    xs: List[float]
    ys: List[float]
    colour: str
    stock: List[Optional[bool]]
    bx: List[float] = field(default_factory=list)
    by: List[float] = field(default_factory=list)
    source: str = ""
    stand_in: bool = False
    dx: List[float] = field(default_factory=list)
    dy: List[float] = field(default_factory=list)
    baseline: Optional[float] = None
    bold: bool = False
    thin: Optional[Sequence[float]] = None
    shown: bool = True
    money: Optional[Callable[..., str]] = None

    def reference(self) -> Optional[float]:
        """What percent mode measures from: the baseline, else the first value."""
        if self.baseline:
            return self.baseline
        first = self.ys[0] if self.ys else (self.by[0] if self.by else None)
        return first or None


@lru_cache(maxsize=64)
def _in_letters(labels: Tuple[Label, ...], rooms: Tuple[int, ...]) -> List[str]:
    """Each label within its number of letters. The pointer asks at every move."""
    return shorten(labels, lambda i, text: len(text) <= rooms[i])


def place_readout(cursor: QPointF, size: QSizeF, area: QRectF) -> QPointF:
    """Top-left corner for the readout, in pixels: on the side of the cursor with more
    room, and inside the area."""
    x = cursor.x() - (size.width() if cursor.x() >= area.center().x() else 0.0)
    y = cursor.y() - (size.height() if cursor.y() >= area.center().y() else 0.0)
    return QPointF(max(area.left(), min(x, area.right() - size.width())),
                   max(area.top(), min(y, area.bottom() - size.height())))


class _Key(QWidget):
    """The names of the lines, above the plot: beside one another while they fit, on
    `rows` rows at most. Where there are more, the last row ends in how many, and the
    pointer on that lists them. The row is there without any name too, so the plot
    stays where it is when another product is picked."""

    def __init__(self, parent: QWidget, rows: int = KEY_ROWS) -> None:
        super().__init__(parent)
        policy = QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._rows = rows
        self._lines: List[Tuple[Label, str]] = []       # name, colour
        self._plans: Dict[tuple, tuple] = {}
        self.names: List[QLabel] = []                   # those there is room for
        self.more = QLabel(self)
        self.more.setObjectName("CardNote")
        self.more.hide()

    def lines(self) -> List[Tuple[Label, str]]:
        return self._lines

    def show_lines(self, lines: List[Tuple[Label, str]]) -> None:
        if lines != self._lines:
            self._lines = lines
            self._plans.clear()
            self._arrange()
            self.updateGeometry()

    # -- room ---------------------------------------------------------------
    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, self._row())

    minimumSizeHint = sizeHint                          # noqa: N815: never holds the chart wide

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._row() * (1 + max((row for _, row, _ in self._plan(width)[1]), default=0))

    def _row(self) -> int:
        return max(KEY_ROW, math.ceil(self._metrics().height()))

    def _metrics(self) -> QFontMetricsF:
        self.more.ensurePolished()
        return QFontMetricsF(self.more.font())

    def _plan(self, width: int) -> Tuple[List[str], List[Tuple[int, int, int]], int]:
        """The names cut to this width; (x, row, width) of each that is shown, and of
        the count after them if there is one; and how many names are only counted."""
        across = self._metrics().horizontalAdvance
        key = (width, self.more.font().key())
        if key not in self._plans:
            if len(self._plans) > 50:                   # a window drawn wider and narrower
                self._plans.clear()
            dot = across("\u25cf ")
            texts = shorten([label for label, _ in self._lines],
                            lambda _, text: math.ceil(dot + across(text)) + 2 <= width)
            wide = [math.ceil(dot + across(text)) + 2 for text in texts]
            for left in range(len(texts) + 1):
                spots, x, row = [], 0, 0
                more = [math.ceil(across(f"+{left} more")) + 2] if left else []
                for w in wide[:len(wide) - left] + more:
                    if x and x + w > width:
                        x, row = 0, row + 1
                    spots.append((x, row, w))
                    x += w + KEY_GAP
                if row < self._rows:
                    break
            self._plans[key] = texts, spots, left
        return self._plans[key]

    def _arrange(self) -> None:
        texts, spots, left = self._plan(self.width())
        high, shown = self._row(), len(texts) - left
        while len(self.names) < shown:
            entry = QLabel(self)
            entry.setObjectName("CardFoot")
            self.names.append(entry)
        for entry, (label, colour), text, (x, row, wide) in zip(
                self.names, self._lines, texts, spots[:shown]):
            entry.setText(f'<span style="color:{colour}">\u25cf</span> {html.escape(text)}')
            entry.setToolTip("" if text == str(label) else str(label))
            entry.setGeometry(x, row * high, wide, high)
            entry.show()
        for entry in self.names[shown:]:
            entry.hide()
        self.more.setVisible(left > 0)
        if left:
            x, row, wide = spots[-1]
            self.more.setGeometry(x, row * high, wide, high)
            self.more.setText(f"+{left} more")
            self.more.setToolTip("<table cellspacing=0 cellpadding=1>" + "".join(
                f'<tr><td style="color:{colour}">\u25cf&nbsp;</td><td>{html.escape(str(label))}</td>'
                "</tr>" for label, colour in self._lines[shown:]) + "</table>")

    def event(self, event) -> bool:
        # Its width, or the letters' size: that is known once the style sheet has reached them.
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest, QEvent.Show):
            self._arrange()
        return super().event(event)


class _ClearLabels:
    """An axis whose labels never touch. pyqtgraph places each level of ticks by
    itself - months, then every fifth day counted from 1970 - so a day could land
    on the month beside it. Labels come coarsest first, and one that would touch
    one already there is left out; its tick stays."""

    LABEL_GAP = (6.0, 1.0)                        # pixels kept clear beside and above

    def generateDrawSpecs(self, p):  # noqa: N802
        specs = super().generateDrawSpecs(p)
        if not specs:
            return specs
        axis, ticks, texts = specs
        beside, above = self.LABEL_GAP
        kept: list = []
        for rect, flags, text in texts:
            room = rect.adjusted(-beside, -above, beside, above)
            if rect.left() >= self._title_edge() and not any(
                    room.intersects(other) for other, *_ in kept):
                kept.append((rect, flags, text))
        return axis, ticks, kept

    def _title_edge(self) -> float:
        """Where the axis' own title ends: the value axis widens for a longer label
        only after it has been painted with it, so once it would be drawn over it."""
        if self.orientation != "left" or not self.label.isVisible():
            return -math.inf
        return self.label.mapRectToParent(self.label.boundingRect()).right() - TITLE_MARGIN


class _DateAxis(_ClearLabels, pg.DateAxisItem):
    pass


class _ValueAxis(_ClearLabels, pg.AxisItem):
    """The values as they are. Left to itself, pyqtgraph writes those under 1 a thousand
    times too large and says so in the title: 0.4 % read 400, "(x0.001)"."""

    def __init__(self, orientation: str) -> None:
        super().__init__(orientation)
        self.enableAutoSIPrefix(False)

    def logTickValues(self, minVal, maxVal, size, stdTicks):  # noqa: N802, N803
        """On a log scale pyqtgraph marks 1, 2, 3 ... 9 times a power of ten only. Close
        up that is one number or none, and then the axis is marked as a plain one is."""
        ticks = super().logTickValues(minVal, maxVal, size, stdTicks)
        if sum(minVal <= v <= maxVal for _, values in ticks for v in values) >= 3 \
                or maxVal - minVal > 1:
            return ticks
        self.logMode = False
        try:
            plain = self.tickValues(10.0 ** minVal, 10.0 ** maxVal, size)
        finally:
            self.logMode = True
        return [(None, [math.log10(v) for v in values if v > 0]) for _, values in plain]

    def logTickStrings(self, values, scale, spacing):  # noqa: N802
        """200, not 2·10²; only what no price reaches is left in powers of ten."""
        if all(-3 <= v <= 6 for v in values):
            return [f"{10.0 ** v * scale:.7g}" for v in values]
        return super().logTickStrings(values, scale, spacing)


class _View(pg.ViewBox):
    """Fits the values, but never closer than `least` says. Only the fitting: by hand
    you can zoom in as far as you like."""

    def __init__(self, least: Callable[[float, float], float]) -> None:
        super().__init__()
        self._least = least

    def childrenBounds(self, *args, **kwargs):  # noqa: N802
        dates, values = super().childrenBounds(*args, **kwargs)
        if values is not None:
            low, high = values
            short = self._least(low, high) - (high - low)
            if short > 0:
                values = [low - short / 2, high + short / 2]
        return [dates, values]


class _Plot(pg.PlotWidget):
    """Asks for its minimum height only, and grows into what is left. The stock hint
    is 480 px, which would make a page that could fit the window scroll.

    A double-click on the plot asks for everything to be fitted back into view.
    Taken here, from Qt: pyqtgraph's own click events turn the second press of a
    double-click into a single click."""

    fit_requested = Signal()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(super().sizeHint().width(), self.minimumHeight())

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.getPlotItem().sceneBoundingRect() \
                .contains(self.mapToScene(event.position().toPoint())):
            event.accept()
            self.fit_requested.emit()
            return
        super().mouseDoubleClickEvent(event)


def _fewer(xs: List[float], ys: List[float], share: float = 0.001
           ) -> Tuple[List[float], List[float]]:
    """The same line of fewer points: none of those left out is further from it than this
    share of its height. An index has one for each day and seldom turns sharply."""
    if len(xs) < 3:
        return xs, ys
    near = share * (max(ys) - min(ys))
    keep, low, high = [0], -math.inf, math.inf        # the slopes that pass all since the last
    for i in range(1, len(xs)):
        across, up = xs[i] - xs[keep[-1]], ys[i] - ys[keep[-1]]
        if across and not low <= up / across <= high:
            keep.append(i - 1)
            across, up, low, high = xs[i] - xs[i - 1], ys[i] - ys[i - 1], -math.inf, math.inf
        if across:
            low, high = max(low, (up - near) / across), min(high, (up + near) / across)
        else:                                         # straight up
            keep.append(i)
    keep = list(dict.fromkeys(keep + [len(xs) - 1]))
    return [xs[i] for i in keep], [ys[i] for i in keep]


class _Line(pg.PlotCurveItem):
    """The same line, drawn in the plot's pixels and not in its dates and prices. There Qt
    has a quick way with straight pieces, dashed ones too: a quarter of the time for the
    dashboard's. The pieces meet under the markers. Far zoomed in, or with more points than
    `MOST`, it is drawn as ever."""

    MOST = MARKER_LIMIT
    FAR = 20_000                                  # pixels: every dash on the way is drawn
    _ys = _ends = None                            # the points, and both ends of every piece

    def paint(self, painter, option, widget) -> None:
        xs, ys = self.getData()
        pen, ends = self.opts["pen"], None
        if xs is not None and len(xs) > 1 and pen.widthF() > 1:
            if self._ys is not ys:
                points = [QPointF(x, y) for x, y in zip(*_fewer(xs.tolist(), ys.tolist()))]
                self._ys, self._ends = ys, QPolygonF(
                    [end for piece in zip(points, points[1:]) for end in piece]
                    if len(points) <= self.MOST else [])
            if self._ends:
                ends = painter.worldTransform().map(self._ends)
        if ends is not None:
            box = ends.boundingRect()
            if not max(-box.left(), -box.top(), box.right(), box.bottom()) < self.FAR:
                ends = None
        if ends is None:
            super().paint(painter, option, widget)
            return
        pen = QPen(pen)
        pen.setCosmetic(False)                    # its width counts in these pixels now
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setWorldTransform(QTransform())
        painter.setPen(pen)
        if pen.style() != Qt.CustomDashLine:
            painter.drawLines(ends)
        else:                    # a shop's pattern runs on: days close together would hide it
            gone, width = 0.0, pen.widthF()
            ends = list(ends)
            for start, end in zip(ends[::2], ends[1::2]):
                pen.setDashOffset(gone / width)
                painter.setPen(pen)
                painter.drawLine(start, end)
                gone += math.hypot(end.x() - start.x(), end.y() - start.y())
        painter.restore()


class _Marks(pg.ScatterPlotItem):
    """The same markers, faster: their frame is worked out when it changes, as pyqtgraph does
    for its lines, and not twice for every picture; and no point is looked for outside the
    view, which cuts it off anyway."""

    _box = None

    def prepareGeometryChange(self) -> None:  # noqa: N802
        self._box = None
        super().prepareGeometryChange()

    def boundingRect(self) -> QRectF:  # noqa: N802
        if self._box is None:
            self._box = super().boundingRect()
        return self._box

    def _maskAt(self, where):  # noqa: N802
        return self.data["visible"] if isinstance(where, QRectF) else super()._maskAt(where)


class _Lines(pg.PlotDataItem):
    """A PlotDataItem made of these two: they take the place of its own line and markers as it
    makes them, before it does anything with those."""

    curve = property(lambda self: self._line, lambda self, _: setattr(self, "_line", _Line()))
    scatter = property(lambda self: self._marks, lambda self, _: setattr(self, "_marks", _Marks()))


class PriceChart(QWidget):
    """Overlay chart with price / percent-change modes and a crosshair readout."""

    hovered = Signal(str)

    def __init__(self, theme: str = "dark", parent: Optional[QWidget] = None,
                 smallest: float = SMALLEST_RANGE) -> None:
        super().__init__(parent)
        self._theme = theme
        self._smallest = smallest     # see SMALLEST_RANGE
        self._mode = "price"          # price | percent
        self._log = False             # what was asked for
        self._log_applied = False     # what the plot is in now
        self._series: Dict[str, _Prepared] = {}
        self._finished = True                   # what it shows is all of them
        self._curves: Dict[str, pg.PlotDataItem] = {}
        self._money = lambda v, d=2: f"{v:,.2f}"
        self._value_label = "price"
        self._backdrop_visible = True

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self._key = _Key(self)
        layout.addWidget(self._key)

        self.plot = _Plot(axisItems={"bottom": _DateAxis(orientation="bottom"),
                                     "left": _ValueAxis(orientation="left")},
                          viewBox=_View(self._least_range))
        # Widens for a long label but never narrows again: it is measured while
        # painting, so each change drew the plot once and then moved it sideways.
        self.plot.getAxis("left").setStyle(autoReduceTextSpace=False)
        # pyqtgraph's own menu stays off (built for every chart, opened by nobody);
        # a right-click offers View All instead. Its "A" button, which overlapped
        # the axis, gives way to a double-click anywhere on the plot.
        self.plot.setMenuEnabled(False)
        self.plot.getPlotItem().hideButtons()
        self._menu: Optional[QMenu] = None
        self.plot.setFocusPolicy(Qt.NoFocus)         # it has no use for keys
        # pyqtgraph keeps a picture of the one-coloured background. At 125 and 175 % it can be
        # a pixel wider than what Qt paints of it: a white line down the chart's right edge.
        self.plot.setCacheMode(QGraphicsView.CacheNone)
        self.plot.showGrid(x=True, y=True, alpha=0.18)
        self.plot.setMouseEnabled(x=True, y=True)
        self.plot.getPlotItem().setClipToView(True)
        self.plot.getPlotItem().setDownsampling(auto=True, mode="peak")
        layout.addWidget(self.plot, 1)

        self.vline = pg.InfiniteLine(angle=90, movable=False)
        self.vline.setZValue(20)
        self.vline.hide()
        self.plot.addItem(self.vline, ignoreBounds=True)

        self.readout = pg.TextItem(anchor=(0, 0))
        self.readout.setZValue(30)
        self.readout.hide()
        self.plot.addItem(self.readout, ignoreBounds=True)

        # The same box, for a plot too low for it: it may lie over the names, which it
        # has too, and over the dates.
        self.tall_readout = QLabel(self)
        self.tall_readout.setTextFormat(Qt.PlainText)
        self.tall_readout.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.tall_readout.hide()

        self.surge_line = pg.InfiniteLine(
            pos=epoch(datetime(2025, 10, 15, tzinfo=timezone.utc)),
            angle=90, movable=False,
            label="shortage begins", labelOpts={"position": 0.04, "movable": False,
                                                "fill": (0, 0, 0, 0)},
        )
        self.plot.addItem(self.surge_line, ignoreBounds=True)

        self.plot.scene().sigMouseMoved.connect(self._on_move)
        self.plot.scene().sigMouseClicked.connect(self._on_click)
        self.plot.fit_requested.connect(self.reset_view)
        self.apply_theme(theme)

    # -- configuration ----------------------------------------------------
    def keep_plot(self, height: int) -> None:
        """Never let the plot itself, between its axes and under the names, be lower."""
        self.plot.setMinimumHeight(height + DATES_HEIGHT)

    def set_money_formatter(self, fn) -> None:
        self._money = fn

    def apply_theme(self, theme: str) -> None:
        self._theme = theme
        c = palette(theme)
        self.plot.setBackground(QColor(c["panel"]))
        for side in ("left", "bottom"):
            ax = self.plot.getAxis(side)
            ax.setPen(pg.mkPen(c["line"]))
            ax.setTextPen(pg.mkPen(c["ink_dim"]))
        self.vline.setPen(pg.mkPen(c["focus"], width=1, style=Qt.DashLine))
        self.surge_line.setPen(pg.mkPen(c["surge"], width=1, style=Qt.DotLine))
        self.surge_line.label.setColor(QColor(c["surge"]))
        self.readout.setColor(QColor(c["ink"]))
        self.readout.fill = pg.mkBrush(QColor(c["panel_hi"]))
        self.readout.border = pg.mkPen(QColor(c["line"]))
        self.readout.setFont(num_font(9))
        set_sheet(self.tall_readout, f"color: {c['ink']}; background: {c['panel_hi']};"
                                     f"border: 1px solid {c['line']}; padding: 3px;"
                                     f"font-family: {NUM_FONT}; font-size: 9pt;")
        self._relabel_axis()
        if self._series:
            self._rebuild()                     # hollow markers are filled with the panel colour

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self._rebuild()

    def set_log(self, enabled: bool) -> None:
        self._log = enabled
        self._rebuild()
        self.reset_view()

    def _least_range(self, low: float, high: float) -> float:
        """The smallest range to fit, in what the value axis counts in now."""
        if self._mode == "percent":
            return self._smallest * 100.0
        if self._log_applied:                         # powers of ten
            return math.log10(1.0 + self._smallest)
        return self._smallest * abs(low + high) / 2

    def _y_bounds(self) -> Optional[Tuple[float, float]]:
        """Lowest and highest value as drawn now (after percent scaling)."""
        values: List[float] = []
        for s in self._series.values():
            ref = s.reference()
            behind = self._scaled(s.by, ref) if self._backdrop_visible else []
            values += self._scaled(s.ys, ref) + behind + self._scaled(s.dy, ref)
        return (min(values), max(values)) if values else None

    def _apply_log(self, wanted: bool) -> None:
        """Switch the y axis to or from log without ever reading a price as an exponent.

        In log mode pyqtgraph treats the view range as powers of ten, so a view
        still showing 600-1100 becomes 10**1100 and overflows. Turning log on,
        set the range in log units first and then switch; turning it off,
        switch first and then set the range in prices.
        """
        if wanted == self._log_applied:
            return
        bounds = self._y_bounds()
        if bounds and bounds[0] > 0:
            # Never none at all: pyqtgraph would keep the range it had, now as exponents.
            short = max(0.0, self._smallest * sum(bounds) / 2 - (bounds[1] - bounds[0]))
            bounds = bounds[0] - short / 2, bounds[1] + short / 2
        if wanted and bounds and bounds[0] > 0:
            self.plot.setYRange(math.log10(bounds[0]), math.log10(bounds[1]), padding=0.05)
        elif wanted:
            self.plot.setYRange(0.0, 1.0, padding=0)         # anything a power of ten can hold
        self.plot.setLogMode(x=False, y=wanted)
        self._log_applied = wanted
        if not wanted and bounds:
            self.plot.setYRange(bounds[0], bounds[1], padding=0.05)

    def set_value_label(self, text: str) -> None:
        """What the y axis measures in price mode (an index, on the dashboard)."""
        if text != self._value_label:
            self._value_label = text
            self._relabel_axis()

    def _relabel_axis(self) -> None:
        c = palette(self._theme)
        label = "change since the first price (%)" if self._mode == "percent" \
            else self._value_label
        self.plot.setLabel("left", label, color=c["ink_dim"], size="9pt")
        self.plot.getAxis("left").resizeEvent()     # which centres it, and else comes later

    def axis_width(self) -> float:
        return self.plot.getAxis("left").width()

    def settle(self) -> None:
        """Draw it, unseen, until the value axis has the width its labels need: that
        is measured as they are drawn, and moves the whole plot."""
        for _ in range(3):
            before = self.axis_width()
            self.plot.grab()
            if self.axis_width() == before:
                break

    # -- data -------------------------------------------------------------
    def renew(self, series: Sequence[Series]) -> bool:
        """set_series, unless that is what it shows already: then nothing is drawn
        again and nothing moves, not even where you have zoomed to."""
        return whole(self.renew_in_parts(series))

    def renew_in_parts(self, series: Sequence[Series]) -> Parts[bool]:
        prepared = self._prepare(series)
        if self._finished and prepared == self._series:
            return False
        self._finished = False                  # nor is it, if this is broken off half-way
        self._series = prepared
        yield from self._rebuild_in_parts()
        self._finished = True
        return True

    def set_series(self, series: Sequence[Union[Series, tuple]]) -> None:
        """Each item is a Series, or a (label, points, colour) tuple.

        Points are (datetime, price) or (datetime, price, in_stock). Points with
        in_stock False stay on the line and get a hollow marker.
        """
        self._series = self._prepare(series)
        self._rebuild()
        self._finished = True

    @staticmethod
    def _prepare(series: Sequence[Union[Series, tuple]]) -> Dict[str, _Prepared]:
        prepared: Dict[str, _Prepared] = {}
        for i, item in enumerate(series):
            s = item if isinstance(item, Series) else Series(*item)
            if not s.points and not s.backdrop:
                continue
            # Two sellers can list the same product under the same name.
            label, n = Label(s.lead, s.label), 2
            while str(label) in prepared:
                label, n = Label(s.lead, s.label, f" ({n})"), n + 1
            prepared[str(label)] = _Prepared(
                label=label,
                xs=[epoch(p[0]) for p in s.points],
                ys=[p[1] for p in s.points],
                colour=s.colour or SERIES_COLOURS[i % len(SERIES_COLOURS)],
                stock=[p[2] if len(p) > 2 else None for p in s.points],
                bx=[epoch(p[0]) for p in s.backdrop],
                by=[p[1] for p in s.backdrop],
                source=s.backdrop_source,
                stand_in=s.backdrop_stand_in,
                dx=[epoch(p[0]) for p in s.dots],
                dy=[p[1] for p in s.dots],
                baseline=s.baseline,
                bold=s.bold,
                thin=s.thin,
                shown=s.shown,
                money=s.money,
            )
        return prepared

    def show_series(self, label: str, shown: bool) -> None:
        """Show or hide one line and touch nothing else: not the other lines, the
        legend or the range, which has had room for it all along."""
        s = self._series.get(label)
        if s is None or s.shown == shown:
            return
        s.shown = shown
        self._hide_crosshair()                  # it reads out what was drawn before
        self._curves[label].setOpacity(1.0 if shown else 0.0)

    def clear(self) -> None:
        self._series.clear()
        self._rebuild()
        self._finished = True

    def _scaled(self, values: List[float], ref: Optional[float]) -> List[float]:
        if self._mode == "percent" and ref:
            return [(v - ref) / ref * 100.0 for v in values]
        return values

    def _rebuild(self) -> None:
        whole(self._rebuild_in_parts())

    def _rebuild_in_parts(self) -> Parts[None]:
        self._hide_crosshair()                  # it reads out what was drawn before
        for curve in self._curves.values():
            self.plot.removeItem(curve)
        self._curves.clear()
        self._key.show_lines([(self._series[name].label, self._series[name].colour)
                              for name in self.legend_names()])

        ds, auto, method = self.plot.getPlotItem().downsampleMode()

        def draw(xs: List[float], ys: List[float], **how) -> pg.PlotDataItem:
            # What the plot would set as it takes the line, each time working it all out again.
            item = _Lines(xs, ys, **{**how, "downsample": ds, "autoDownsample": auto,
                                     "downsampleMethod": method})
            self.plot.addItem(item)
            return item

        panel = palette(self._theme)["panel"]
        for label, s in self._series.items():
            yield
            ref = s.reference()

            if s.bx:
                # Context only: unnamed so it stays out of the legend, faded and
                # dashed so it never reads as data, and underneath everything.
                faded = QColor(s.colour)
                faded.setAlpha(125)
                ring = QColor(s.colour)
                ring.setAlpha(215)
                backdrop = draw(
                    s.bx, self._scaled(s.by, ref),
                    pen=pg.mkPen(faded, width=2.0, style=Qt.DashLine),
                    symbol="d" if s.stand_in else "o",
                    symbolSize=17 if s.stand_in else 9,
                    symbolPen=pg.mkPen(ring, width=2.0), symbolBrush=pg.mkBrush(panel),
                    autoDownsample=False,
                )
                backdrop.setZValue(-6 if s.stand_in else -5)     # never over the real match
                backdrop.setVisible(self._backdrop_visible)   # hidden: out of autorange too
                self._curves[f"__behind__{label}"] = backdrop

            values = self._scaled(s.ys, ref)
            few = len(s.xs) <= (SHOP_DOTS if s.thin else MARKER_LIMIT)
            if s.thin:
                fine = QColor(s.colour)
                fine.setAlpha(225)
                pen = pg.mkPen(fine, width=2.0)
                pen.setDashPattern([float(d) for d in s.thin])
                curve = draw(
                    s.xs, values, pen=pen, symbol="o" if few else None, symbolSize=5,
                    symbolPen=pg.mkPen(fine), symbolBrush=pg.mkBrush(fine),
                    autoDownsample=not few)
                curve.setZValue(-1)
                # Not setVisible: the automatic range leaves out what isn't visible.
                curve.setOpacity(1.0 if s.shown else 0.0)
                self._curves[label] = curve
                continue

            curve = (draw if s.bold else self.plot.plot)(
                s.xs, values,
                pen=pg.mkPen(s.colour, width=3.2 if s.bold else 1.8),
                symbol="o" if few else None, symbolSize=8 if s.bold else 5,
                symbolPen=pg.mkPen(s.colour), symbolBrush=pg.mkBrush(s.colour),
                autoDownsample=not few,
            )
            self._curves[label] = curve

            out = [i for i, flag in enumerate(s.stock) if flag is False]
            if out:
                # No name: markers stay out of the legend; the note under the
                # chart explains them.
                marks = self.plot.plot(
                    [s.xs[i] for i in out], [values[i] for i in out],
                    pen=None, symbol="o", symbolSize=8,
                    symbolPen=pg.mkPen(s.colour, width=1.5),
                    symbolBrush=pg.mkBrush(panel),
                )
                marks.setZValue(10)
                self._curves[f"__out__{label}"] = marks

            if s.dx:
                dots = self.plot.plot(
                    s.dx, self._scaled(s.dy, ref),
                    pen=None, symbol="o", symbolSize=6,
                    symbolPen=pg.mkPen(panel, width=1), symbolBrush=pg.mkBrush(s.colour),
                )
                dots.setZValue(12)
                self._curves[f"__dots__{label}"] = dots

        yield
        if self._mode == "percent":
            zero = pg.InfiniteLine(pos=0, angle=0, movable=False,
                                   pen=pg.mkPen(palette(self._theme)["line"], width=1))
            self.plot.addItem(zero, ignoreBounds=True)
            self._curves["__zero__"] = zero
        self._apply_log(self._log and self._mode == "price")
        self._relabel_axis()
        for side in ("left", "bottom"):         # with nothing drawn, its numbers mean nothing
            self.plot.getAxis(side).setStyle(showValues=bool(self._series))
        if self._series:
            self.plot.enableAutoRange()
            self._widen_short_span()

    def legend_names(self) -> List[str]:
        """What the legend lists: every line but the thin ones."""
        return [label for label, s in self._series.items() if not s.thin]

    def _widen_short_span(self) -> None:
        """A single price (or a few within a day) would zoom the date axis into
        seconds; show at least a week around them instead.

        The value axis is left to pyqtgraph, as its "A" button did, down to the
        smallest range (_View)."""
        xs = [x for s in self._series.values()
              for x in s.xs + (s.bx if self._backdrop_visible else []) + s.dx]
        if xs and max(xs) - min(xs) < 2 * 86400:
            middle = (max(xs) + min(xs)) / 2.0
            self.plot.setXRange(middle - MIN_SPAN_SECONDS / 2, middle + MIN_SPAN_SECONDS / 2,
                                padding=0)

    def reset_view(self) -> None:
        self.plot.enableAutoRange()
        self._widen_short_span()

    def zoom_to_days(self, days: Optional[int]) -> None:
        if not self._series:
            return
        if days is None:
            self.reset_view()
            return
        now = datetime.now(timezone.utc).timestamp()
        self.plot.setXRange(now - days * 86400, now, padding=0.02)
        self.plot.enableAutoRange(axis="y")

    def set_backdrop_visible(self, visible: bool) -> None:
        """Show or hide every series' backdrop. Hidden, it neither
        draws, sets the axis range, nor answers the crosshair."""
        self._backdrop_visible = bool(visible)
        for key, curve in self._curves.items():
            if key.startswith("__behind__"):
                curve.setVisible(self._backdrop_visible)

    def has_data(self) -> bool:
        """True when any series has real points (not just a backdrop)."""
        return any(s.xs for s in self._series.values())

    def zoom_to_data(self) -> bool:
        """Fit the real points - from the first real value to the latest - and
        nothing else; at least a week wide. False when there are none."""
        xs = [x for s in self._series.values() for x in s.xs + s.dx]
        if not xs:
            return False
        start, end = min(xs), max(xs)
        if end - start < MIN_SPAN_SECONDS:
            middle = (start + end) / 2.0
            start, end = middle - MIN_SPAN_SECONDS / 2, middle + MIN_SPAN_SECONDS / 2
        self.plot.setXRange(start, end, padding=0.04)
        self.plot.enableAutoRange(axis="y")             # as closely as the rest
        return True

    def zoom_to_baseline(self) -> None:
        start = datetime(BASELINE_DATE.year, BASELINE_DATE.month, BASELINE_DATE.day,
                         tzinfo=timezone.utc).timestamp()
        self.plot.setXRange(start, datetime.now(timezone.utc).timestamp(), padding=0.02)
        self.plot.enableAutoRange(axis="y")

    # -- clicks -----------------------------------------------------------
    def _on_click(self, event) -> None:
        """Right-click offers View All, and says double-click does the same."""
        if not self.plot.getPlotItem().sceneBoundingRect().contains(event.scenePos()):
            return
        if event.button() == Qt.RightButton and not event.double():
            event.accept()
            self.menu().popup(event.screenPos().toPoint())

    def menu(self) -> QMenu:
        """Made when first asked for, so a theme switch has none to restyle."""
        if self._menu is None:
            self._menu = without_shadow(QMenu(self))
            self._menu.addAction("View all (double-click)", self.reset_view)
        return self._menu

    # -- crosshair --------------------------------------------------------
    def _hide_crosshair(self) -> None:
        self.vline.hide()
        self._hide_readout()

    def _hide_readout(self) -> None:
        self.readout.hide()
        self.tall_readout.hide()

    def leaveEvent(self, event) -> None:
        self._hide_crosshair()
        super().leaveEvent(event)

    def _on_move(self, pos) -> None:
        if not self._series or not self.plot.sceneBoundingRect().contains(pos):
            self._hide_crosshair()
            return
        view = self.plot.getPlotItem().vb
        point = view.mapSceneToView(pos)
        x = point.x()
        self.vline.setPos(x)
        self.vline.show()

        # The box is as wide as its longest line, and the font is fixed-width: a
        # name is cut to what its own line has left, so the box stays in the plot.
        item = self.readout.textItem
        across = int((view.sceneBoundingRect().width() - 2 * item.document().documentMargin())
                     / QFontMetricsF(item.font()).horizontalAdvance("0"))
        names: List[Label] = []
        values: List[str] = []
        away: List[float] = []                       # from the pointer, up or down
        stamp = month = ""
        for s in self._series.values():
            if not s.shown:
                continue
            ref = s.reference()
            idx = min(range(len(s.xs)), key=lambda i: abs(s.xs[i] - x)) if s.xs else None
            behind = s.bx if self._backdrop_visible else []
            near = idx is not None and (not behind or
                                        abs(s.xs[idx] - x) <= READOUT_REACH_SECONDS)
            if near:
                at, value, prefix = s.xs[idx], s.ys[idx], ""
            elif behind:
                b = min(range(len(s.bx)), key=lambda i: abs(s.bx[i] - x))
                if abs(s.bx[b] - x) > MONTH_REACH_SECONDS:
                    continue                                     # no price for that month
                at, value, prefix = s.bx[b], s.by[b], "~"        # context, marked
            else:
                continue
            drawn = self._scaled([value], ref)[0]
            if self._log_applied:
                drawn = math.log10(drawn) if drawn > 0 else -math.inf
            away.append(abs(drawn - point.y()))
            if self._mode == "percent" and ref:
                shown = prefix + f"{(value - ref) / ref * 100.0:+.1f}%"
            else:
                shown = prefix + (s.money or self._money)(value)
            if near and s.stock[idx] is False:
                shown += "  out of stock"
            if not near:
                about = [s.source + (" standing in" if s.stand_in else "")] if s.source else []
                month = datetime.fromtimestamp(at, tz=timezone.utc).strftime("%b %Y")
                shown += f"  ({', '.join(about + [month])})"
            names.append(s.label)
            values.append(shown)
            if near:                             # stamped to the minute
                stamp = datetime.fromtimestamp(at, tz=timezone.utc).strftime("%d %b %Y, %H:%M")
        if not names:
            self._hide_readout()
            return
        rooms = []
        for (lead, _, tail), shown in zip(names, values):
            around = len(lead) + len(tail)
            rooms.append(around + max(READOUT_NAME_LEAST, min(
                READOUT_NAME_MOST, across - len(shown) - 2 - around)))
        lines = [f"{name}  {shown}" for name, shown in
                 zip(_in_letters(tuple(names), tuple(rooms)), values)]
        text = self._that_fit([stamp or month], lines, away)
        self.readout.setText(text)

        # In pixels: the box keeps its size whatever the zoom.
        size, area = self.readout.textItem.boundingRect().size(), view.sceneBoundingRect()
        tall = size.height() > area.height()
        if tall:
            self.tall_readout.setText(text)
            self.tall_readout.resize(self.tall_readout.sizeHint())
            at = QPointF(self.plot.mapTo(self, self.plot.mapFromScene(pos)))
            self.tall_readout.move(place_readout(
                at, QSizeF(self.tall_readout.size()), QRectF(self.rect())).toPoint())
            self.tall_readout.raise_()
        else:
            self.readout.setPos(view.mapSceneToView(place_readout(pos, size, area)))
        self.readout.setVisible(not tall)
        self.tall_readout.setVisible(tall)
        self.hovered.emit(stamp)

    def _that_fit(self, head: List[str], lines: List[str], away: List[float]) -> str:
        """The readout's text: every line, or as many as cover no more than their share of
        the plot. Those are the nearest to the pointer, in their usual order."""
        item, area = self.readout.textItem, self.plot.getPlotItem().vb.sceneBoundingRect()
        font, edges = QFontMetricsF(item.font()), 2 * item.document().documentMargin()
        line = math.ceil(font.ascent()) + math.ceil(font.descent())
        nearest = sorted(range(len(lines)), key=away.__getitem__)
        for count in range(min(len(lines), READOUT_LINES), 0, -1):
            left = len(lines) - count
            said = head + [lines[i] for i in sorted(nearest[:count])] \
                + ([f"+{left} more"] if left else [])
            wide = max(map(len, said)) * font.horizontalAdvance("0") + edges
            high = min(len(said) * line + edges, area.height())      # over it, it hides names
            if wide * high <= READOUT_SHARE * area.width() * area.height():
                break
        return "\n".join(said)

    # -- export -----------------------------------------------------------
    def save_png(self, path: str) -> bool:
        """The chart as drawn, on the panel's colour, under all of its names: a picture
        has no pointer to ask for the ones only counted here."""
        try:
            key = _Key(self, rows=len(self._series) + 1)
            key.show_lines(self._key.lines())
            high = key.heightForWidth(self._key.width())
            key.setGeometry(0, 0, self._key.width(), high)
            key._arrange()
            top = high + self.layout().spacing()
            ratio = self.devicePixelRatioF()
            image = QPixmap(QSize(self.width(), top + self.plot.height()) * ratio)
            image.setDevicePixelRatio(ratio)
            image.fill(QColor(palette(self._theme)["panel"]))
            for part, y in ((key, 0), (self.plot, top)):
                QWidget.render(part, image, QPoint(0, y), QRegion(),
                               QWidget.RenderFlag.DrawChildren)
            key.deleteLater()
            return bool(image.save(path, "PNG"))
        except Exception:                       # noqa: BLE001
            return False
