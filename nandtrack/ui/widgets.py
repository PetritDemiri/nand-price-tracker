"""Small custom widgets: sparkline, category card, change pill."""

from __future__ import annotations

import ctypes
import math
from functools import lru_cache
from typing import Callable, Iterable, List, Optional, Sequence, Tuple, Union

from PySide6.QtCore import (Property, QEasingCurve, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize,
                            Qt, QTimer, QUrl, QVariantAnimation, Signal)
from PySide6.QtGui import (QColor, QCursor, QDesktopServices, QFont, QGuiApplication, QPainter, QPainterPath, QPalette,
                           QPen, QPixmap, QPolygonF)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFrame, QGroupBox,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLayout, QPushButton, QScrollArea,
                               QSizePolicy, QSpinBox, QStyle, QStyleOptionButton, QStyleOptionComboBox,
                               QStyleOptionGroupBox, QStyleOptionViewItem, QTableView,
                               QVBoxLayout, QWidget)

from .. import countries, scrape
from .focus import Cells
from .names import GAP, Label, brief, shorten
from .theme import NUM_FAMILIES, change_colour, palette


DOT_SIZE = 8                                    # a category's dot
DOT_ROLE = Qt.UserRole + 20                     # its colour, for DottedNames


def num_font(size: int = 13, weight: int = QFont.Normal) -> QFont:
    """The numbers' font, for cells and chart text. The whole list goes to Qt,
    which takes the first that is installed: asked for one that isn't, Windows
    picks a stand-in of its own (it was Courier New for the missing Cascadia
    Mono, and Tahoma, not even fixed-width, in the chart's hover box)."""
    font = QFont()
    font.setFamilies(list(NUM_FAMILIES))
    font.setPointSize(size)
    font.setWeight(QFont.Weight(weight) if isinstance(weight, int) else weight)
    font.setStyleHint(QFont.Monospace)
    return font


def format_change(value: Optional[float], decimals: int = 1) -> str:
    if value is None:
        return "\u2014"
    sign = "+" if value > 0 else ("\u2212" if value < 0 else "")
    return f"{sign}{abs(value):.{decimals}f}%"


def set_sheet(widget: QWidget, sheet: str) -> None:
    """Setting a stylesheet styles the widget again, even with the same one."""
    if widget.styleSheet() != sheet:
        widget.setStyleSheet(sheet)


def open_shop_page(url: str) -> bool:
    """The product's page at its shop, in the browser. False when there is none."""
    if not url:
        return False
    return bool(QDesktopServices.openUrl(QUrl(url)))


# -- marks drawn, not typed -------------------------------------------------
# The characters they were (U+2298, U+2605, U+2606) are in neither Segoe UI nor
# the number font, so Windows borrowed MS UI Gothic's: the out-of-stock mark was
# a 6-pixel ring with a one-pixel stroke and the slash inside it, no telling what
# it was. Drawn in the screen's own pixels they are the same at any scaling.
STOCK_MARK_SIZE = 12                     # logical pixels, a little over a digit's height
STAR_SIZE = 16                           # more, to leave the empty one a hollow


def _paint_drawn(painter: QPainter, draw: Callable[[int, int], QPixmap], left: float,
                 centre_y: float, colour, size: int) -> None:
    """What `draw(rgba, pixels)` makes, `size` logical pixels square, its left edge
    at `left`, centred on `centre_y`, at the device's resolution. A pixmap of the
    device's own ratio is put on whole pixels as it is (measured at 100-200% with
    smooth scaling on), so it is never resampled."""
    scale = painter.deviceTransform().m11() or 1.0
    pixels = max(9, round(size * scale))
    image = QPixmap(draw(QColor(colour).rgba(), pixels))
    image.setDevicePixelRatio(scale)
    painter.drawPixmap(QPointF(left, centre_y - pixels / scale / 2), image)


@lru_cache(maxsize=32)
def _star(rgba: int, pixels: int, filled: bool) -> QPixmap:
    """A five-pointed star, filled or hollow, with the same outline either way."""
    image = QPixmap(pixels, pixels)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    colour = QColor.fromRgba(rgba)
    stroke = max(1.5, pixels / 11)       # 16 px: 1.5, 24 px (150%): 2.2
    outer = (pixels - stroke) / 2
    # Its points reach further up than down: lower the centre to even that out.
    centre = QPointF(pixels / 2, pixels / 2 + outer * (1 - math.cos(math.pi / 5)) / 2)
    star = QPolygonF()
    for i in range(10):                  # a little fuller than the pentagram's 0.38
        reach, angle = outer * (0.46 if i % 2 else 1.0), math.pi * (i / 5 - 0.5)
        star.append(centre + QPointF(math.cos(angle), math.sin(angle)) * reach)
    painter.setPen(QPen(colour, stroke, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(colour if filled else Qt.NoBrush)
    painter.drawPolygon(star)
    painter.end()
    return image


def paint_star(painter: QPainter, left: float, centre_y: float, colour, filled: bool,
               size: int = STAR_SIZE) -> None:
    """The watchlist star: filled for a product you follow, hollow for the rest."""
    _paint_drawn(painter, lambda rgba, pixels: _star(rgba, pixels, filled), left, centre_y,
                 colour, size)


@lru_cache(maxsize=32)
def _stock_mark(rgba: int, pixels: int) -> QPixmap:
    """The ring and slash at `pixels` square, drawn in those pixels."""
    image = QPixmap(pixels, pixels)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    stroke = max(2, round(pixels / 6))   # 12 px: 2, 18 px (150%): 3, 24 px: 4
    pen = QPen(QColor.fromRgba(rgba))
    pen.setWidthF(stroke)
    pen.setCapStyle(Qt.FlatCap)
    painter.setPen(pen)
    centre = pixels / 2
    radius = centre - stroke / 2         # the ring's outer edge on the square's edge
    painter.drawEllipse(QPointF(centre, centre), radius, radius)
    reach = radius * 0.7071              # the slash ends on the ring, lower left to upper right
    painter.drawLine(QPointF(centre - reach, centre + reach),
                     QPointF(centre + reach, centre - reach))
    painter.end()
    return image


def paint_stock_mark(painter: QPainter, left: float, centre_y: float, colour,
                     size: int = STOCK_MARK_SIZE) -> None:
    """The out-of-stock mark: a ring with a slash through it."""
    _paint_drawn(painter, _stock_mark, left, centre_y, colour, size)


class StockMark(QWidget):
    """The mark on its own, for a legend: in the ink of the label beside it."""

    def __init__(self, ink_of: QWidget, parent=None) -> None:
        super().__init__(parent)
        self._ink_of = ink_of
        self.setFixedSize(STOCK_MARK_SIZE + 2, STOCK_MARK_SIZE + 4)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        paint_stock_mark(painter, 1, self.height() / 2,
                         self._ink_of.palette().color(QPalette.WindowText))
        painter.end()


def paint_dot(painter: QPainter, x: float, y: float, colour: str) -> None:
    """A category's dot, with its corner at x, y: in the sidebar and in a table."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(colour))
    painter.drawEllipse(QRectF(x, y, DOT_SIZE, DOT_SIZE))
    painter.restore()


def file_mark(country: str) -> str:
    """What the name of a file with this country's data ends in: nothing for the first."""
    return "" if country in ("", countries.first()) else f"-{country.lower()}"


def at_shop(price: str, shop: str) -> str:
    """"\u20ac36 \u00b7 Foleja": a price and who asks it; just the price for no shop."""
    name = scrape.shop_name(shop)
    return f"{price} \u00b7 {name}" if name else price


def fit_columns(table: QTableView, columns: Sequence[int],
                texts: Optional[Callable[[int], Iterable[str]]] = None) -> None:
    """Size columns to their contents once, from the longest text in each.
    `texts` gives a column's, row by row; by default they are read from the cells.

    Not QHeaderView.ResizeToContents: that measures up to a thousand rows per
    column again whenever the style changes, which took seconds per table."""
    header, model = table.horizontalHeader(), table.model()
    texts = texts or (lambda col: (model.index(r, col).data() or ""
                                   for r in range(model.rowCount())))
    for col in columns:
        width = header.sectionSizeHint(col)
        longest = max(((len(text), -row) for row, text in enumerate(texts(col))), default=None)
        if longest is not None:
            index = model.index(-longest[1], col)
            width = max(width, table.sizeHintForIndex(index).width())
        header.resizeSection(col, width)


def scrolling_page(view: QWidget, by_key: bool = False) -> QScrollArea:
    """Fill a view with a page that scrolls where the window is too small for it. What
    the view shows goes into the area's widget(). `by_key`: a click in it gives it the
    arrow keys. Not on a page with a table, which keeps them when you click a button."""
    outer = QVBoxLayout(view)
    outer.setContentsMargins(0, 0, 0, 0)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    if not by_key:
        area.setFocusPolicy(Qt.NoFocus)
    area.setWidget(QWidget())
    outer.addWidget(area)
    return area


class NumberBox(QSpinBox):
    """Every number box in the app. The wheel goes past it and scrolls the page: it used to
    change, and save, whatever setting the pointer came across, and the page stopped there."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)         # Tab or a click; Qt's takes the wheel too

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()


class _WheelGoesPast(QObject):
    """The same, for a box that Qt makes itself."""

    def eventFilter(self, box, event) -> bool:  # noqa: N802
        if event.type() != QEvent.Wheel:
            return False
        event.ignore()
        return True


ASK_WIDTH = 600


def ask_number(parent: QWidget, title: str, text: str, value: float, least: float, most: float,
               decimals: int) -> Tuple[float, bool]:
    """QInputDialog.getDouble, with a number box the wheel leaves alone."""
    dialog = QInputDialog(parent)
    dialog.setInputMode(QInputDialog.DoubleInput)
    dialog.setWindowTitle(title)
    dialog.setLabelText(text)
    if dialog.sizeHint().width() > ASK_WIDTH:       # a long name: it could pass the screen
        dialog.findChild(QLabel).setWordWrap(True)
        dialog.setFixedWidth(ASK_WIDTH)
    dialog.setDoubleDecimals(decimals)
    dialog.setDoubleRange(least, most)
    dialog.setDoubleValue(value)
    box = dialog.findChild(QDoubleSpinBox)
    box.setFocusPolicy(Qt.StrongFocus)
    box.installEventFilter(_WheelGoesPast(dialog))
    accepted = dialog.exec() == QDialog.Accepted
    dialog.deleteLater()
    return dialog.doubleValue(), accepted


def animations_on() -> bool:
    """Whether Windows shows animations, asked anew each time: the switch is "Show animations
    in Windows" in its settings, or one of the effects for drop-downs in its older ones."""
    if QGuiApplication.platformName() != "windows":
        return False
    ask, on = ctypes.windll.user32.SystemParametersInfoW, ctypes.c_int(0)
    return all(ask(what, 0, ctypes.byref(on), 0) and on.value
               for what in (0x103E, 0x1042, 0x1004))    # all effects, animations, drop-downs


class _Opening(QObject):
    """A drop-down's list fades in and slides into its place, away from its box. The list is
    the real one all the while, so what is clicked, typed or scrolled reaches it from the
    start. (Qt's own slide shows a picture first, see use_own_style.)"""

    LASTS, FADES, WAY = 150, 75, 10                 # ms, ms, pixels
    # 255 of 255 for Windows. At 1 Qt makes it a window that can't be see-through, which
    # Windows wants painted again: in the middle of the slide, for nothing.
    WHOLE = 0.999

    def __init__(self, box: QComboBox) -> None:
        super().__init__(box)
        self._box, self._list = box, box.view().window()
        self._place = self._from = QPoint()
        self._still: Optional[QPoint] = None        # the mouse, until it moves
        self._painted = True
        self._clock = QVariantAnimation(self)
        self._clock.setStartValue(0.0)
        self._clock.setEndValue(1.0)
        self._clock.setDuration(self.LASTS)
        self._clock.valueChanged.connect(self._draw)
        self._start = QTimer(self)
        self._start.setSingleShot(True)
        self._start.timeout.connect(self._begin)
        self._list.installEventFilter(self)
        box.view().viewport().installEventFilter(self)

    def before(self) -> None:
        """Out of sight before Windows has it at all."""
        self._list.setWindowOpacity(0.0)

    def after(self) -> None:
        """Qt has put it in its place."""
        self._place = self._list.pos()
        above = self._list.geometry().center().y() < self._box.mapToGlobal(
            self._box.rect().center()).y()
        self._from = self._place + QPoint(0, self.WAY if above else -self.WAY)
        self._still, self._painted = QCursor.pos(), False
        self._list.move(self._from)
        self._start.start(100)                      # painted or not: never leave it unseen

    def at_once(self) -> None:
        self._still = None
        self._list.setWindowOpacity(1.0)

    def running(self) -> bool:
        return self._start.isActive() or self._clock.state() != QVariantAnimation.Stopped

    def _begin(self) -> None:
        if self._list.isVisible():
            self._clock.start()

    def _draw(self, gone: float) -> None:
        slid = QEasingCurve(QEasingCurve.OutCubic).valueForProgress(gone)
        self._list.move(self._from + QPoint(0, round((self._place - self._from).y() * slid)))
        self._list.setWindowOpacity(min(gone * self.LASTS / self.FADES, 1.0) * self.WHOLE)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        kind = event.type()
        if kind == QEvent.Hide and watched is self._list:
            self._start.stop()                      # closed, in whatever way
            self._clock.stop()
            self._still = None
        elif kind == QEvent.Paint and not self._painted:
            self._painted = True
            self._start.start(0)                    # once it is on its way to the screen
        elif kind in (QEvent.MouseMove, QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
            return self._not_meant(kind, event)
        return False

    def _not_meant(self, kind, event) -> bool:
        """The list moves under the mouse, and lies over the edge of its box at first. A mouse
        at rest picks nothing there, and on the box it does what it does on the box."""
        at = event.globalPosition().toPoint()
        if kind == QEvent.MouseMove and self._still is not None and (
                at - self._still).manhattanLength() <= 2:        # rounded, at 150 %
            return True
        self._still = None
        if not (self.running() and self._box.rect().contains(self._box.mapFromGlobal(at))):
            return False
        if kind == QEvent.MouseButtonPress:
            self._box.hidePopup()
        return True


class DropDown(QComboBox):
    """Every drop-down in the app. Its list shows up to 20 entries, fewer where the screen
    is too low, and has a scroll bar when there are more. As wide as its longest entry and
    the arrow need, also when a crawl brings a longer one. The wheel scrolls its list while
    that is open, and otherwise the page, as on a NumberBox. The list opens as _Opening says,
    at once where Windows' animations are off, and always closes at once."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMaxVisibleItems(20)
        # Qt settles this as it makes the list, by the style of that moment. The first
        # entry makes it, before the page has its stylesheet, and Fusion's lists have none.
        self.view().setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        without_shadow(self.view().window())
        self._opening = _Opening(self)
        for changed in (self.model().rowsInserted, self.model().rowsRemoved,
                        self.model().modelReset):
            changed.connect(self._on_entries)

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()

    def showPopup(self) -> None:  # noqa: N802
        opens, moving = not self.view().window().isVisible(), animations_on()
        if opens and moving:
            self._opening.before()
        elif opens:
            self._opening.at_once()
        super().showPopup()
        if opens and moving:
            self._opening.after()

    def _on_entries(self, *_which) -> None:
        self.updateGeometry()

    def sizeHint(self) -> QSize:  # noqa: N802
        """For the entries there are now. Qt keeps the width of those at the first show, or
        else (AdjustToContents) resizes the box itself, over the head of its layout."""
        height = super().sizeHint().height()        # which gives it its style first
        option, across = QStyleOptionComboBox(), self.fontMetrics().horizontalAdvance
        super().initStyleOption(option)
        widest = max((across(self.itemText(i)) for i in range(self.count())), default=0)
        size = self.style().sizeFromContents(QStyle.CT_ComboBox, option, QSize(widest, height), self)
        return QSize(size.width(), height)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def initStyleOption(self, option) -> None:  # noqa: N802
        """Without the room, what it says ends in an ellipsis, clear of the arrow."""
        super().initStyleOption(option)
        room = self.style().subControlRect(QStyle.CC_ComboBox, option,
                                           QStyle.SC_ComboBoxEditField, self).width()
        option.currentText = self.fontMetrics().elidedText(option.currentText, Qt.ElideRight, room)


@lru_cache(maxsize=8)
def _drawing(path: str) -> QSvgRenderer:
    return QSvgRenderer(path)


def _paint_tick(box: QWidget, path: str, at: QRect) -> None:
    """The stylesheet's picture in a ticked box, drawn from its lines at any scale."""
    painter = QPainter(box)
    painter.setRenderHint(QPainter.Antialiasing)
    _drawing(path).render(painter, QRectF(at.adjusted(1, 1, -1, -1)))    # inside the border
    painter.end()


class TickBox(QCheckBox):
    """Every tick box in the app. `tick` is the picture's path, from the stylesheet."""

    _path = ""

    def _set_tick(self, path: str) -> None:
        self._path = path
        self.update()

    tick = Property(str, lambda self: self._path, _set_tick)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self.isChecked() and self._path:
            option = QStyleOptionButton()
            self.initStyleOption(option)
            _paint_tick(self, self._path,
                        self.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, self))


class TickGroup(QGroupBox):
    """A group with a tick box that switches it on and off."""

    _path = ""

    def __init__(self, title: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(title, parent)
        self.setCheckable(True)

    def _set_tick(self, path: str) -> None:
        self._path = path
        self.update()

    tick = Property(str, lambda self: self._path, _set_tick)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self.isChecked() and self._path:
            option = QStyleOptionGroupBox()
            self.initStyleOption(option)
            _paint_tick(self, self._path, self.style().subControlRect(
                QStyle.CC_GroupBox, option, QStyle.SC_GroupBoxCheckBox, self))


def without_shadow(popup: QWidget) -> QWidget:
    """Windows draws a pop-up's shadow at once and its contents a frame or more later, so
    the shadow of nothing flashed first. The pop-up's own border sets it off instead."""
    popup.setWindowFlag(Qt.NoDropShadowWindowHint)
    return popup


class SortHeader(QHeaderView):
    """A table's header that draws the sort arrow itself, small and above the title. Qt's
    own takes 19 pixels from every column, sorted by or not, and those are the names'.
    None on a column without a title: over the stars it looked like a stray mark."""

    def __init__(self, table: QTableView) -> None:
        super().__init__(Qt.Horizontal, table)
        self.setSectionsClickable(True)             # what a table's own header has
        self.setHighlightSections(True)
        table.setHorizontalHeader(self)

    def switch_on(self) -> None:
        """Sort when a title is clicked. Again after every setSortingEnabled(False)."""
        self.parentWidget().setSortingEnabled(True)
        self.setSortIndicatorShown(False)

    def arrow_over(self) -> int:
        """The column that shows the arrow, or -1."""
        col, model = self.sortIndicatorSection(), self.model()
        return col if model and model.headerData(col, Qt.Horizontal) else -1

    def paintSection(self, painter, rect, col) -> None:  # noqa: N802
        painter.save()
        super().paintSection(painter, rect, col)
        painter.restore()
        if col != self.arrow_over():
            return
        colour = self.palette().color(QPalette.WindowText)
        colour.setAlpha(150)
        way = 1 if self.sortIndicatorOrder() == Qt.DescendingOrder else -1
        x, y = rect.center().x() + 0.5, rect.top() + 6.5
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(colour, 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPolyline(QPolygonF([QPointF(x - 3.5, y - 1.75 * way), QPointF(x, y + 1.75 * way),
                                        QPointF(x + 3.5, y - 1.75 * way)]))
        painter.restore()


class ToggleButton(QPushButton):
    """A button that stays selected, `at_least` so wide and never less than its label
    needs in the style it has.

    Not setMinimumWidth: that replaces the button's own minimum even when it is
    smaller, and Qt cuts a label off at the padding, so one a pixel short loses the
    edge of its first and last letters. The stylesheet must not change the font of
    a selected button: Qt measures the label in the unselected one's."""

    def __init__(self, text: str, at_least: int = 0) -> None:
        super().__init__(text)
        self._at_least = at_least
        self.setObjectName("Range")
        self.setCheckable(True)

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(max(hint.width(), self._at_least), hint.height())


class ButtonRow(QWidget):
    """Buttons side by side, some of them hidden at times: always the size of all of them,
    so that hiding one moves nothing around it. Those that are shown stand at the right."""

    def __init__(self, spacing: int) -> None:
        super().__init__()
        self._buttons: list = []
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(spacing)
        self._row.setAlignment(Qt.AlignRight)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def add(self, button: QWidget) -> None:
        self._buttons.append(button)
        self._row.addWidget(button)

    def sizeHint(self) -> QSize:  # noqa: N802
        hints = [b.sizeHint() for b in self._buttons]
        return QSize(sum(h.width() for h in hints) + self._row.spacing() * (len(hints) - 1),
                     max(h.height() for h in hints))

    minimumSizeHint = sizeHint


class NoteLabel(QLabel):
    """Wrapped text that takes turns: always as tall as the tallest of them needs,
    so that showing another moves nothing around it."""

    def __init__(self) -> None:
        super().__init__()
        self._texts: Sequence[str] = ()
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)

    def keep_room_for(self, texts: Sequence[str]) -> None:
        self._texts = tuple(texts)
        self.updateGeometry()

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        metrics, room = self.fontMetrics(), QRect(0, 0, width, 10_000)
        return max([super().heightForWidth(width)]
                   + [metrics.boundingRect(room, Qt.TextWordWrap, text).height()
                      for text in self._texts])


class LinkLine(QWidget):
    """One line of small text that ends in a link, and never wraps. It takes turns, like
    NoteLabel: always as wide as the widest of `turns` needs, so that pressing the link
    moves nothing around it. The link is a button: Tab stops at it, and both Space and
    Enter press it."""

    pressed = Signal()
    DOT = " \u00b7 "

    def __init__(self) -> None:
        super().__init__()
        self._turns: Sequence[Tuple[str, str]] = ()
        self.text, self.link = QLabel(), QPushButton()
        self.text.setObjectName("CardFoot")
        self.link.setObjectName("Link")
        self.link.setAutoDefault(True)              # Enter, too
        self.link.setCursor(Qt.PointingHandCursor)
        self.link.clicked.connect(self.pressed)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.text)
        row.addWidget(self.link)
        row.addStretch(1)

    def show_turn(self, turns: Sequence[Tuple[str, str]], turn: int) -> None:
        """`turns`: (text, link) of each."""
        self._turns = tuple(turns)
        text, link = turns[turn]
        self.text.setText(text + self.DOT)
        self.link.setText(link)
        self.updateGeometry()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        size = super().minimumSizeHint()
        text, link = (part.fontMetrics().horizontalAdvance for part in (self.text, self.link))
        return QSize(max([size.width()] + [text(a + self.DOT) + link(b)
                                           for a, b in self._turns]), size.height())

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSizeHint()


class FlowLayout(QLayout):
    """Left to right, and on to the next line when the width runs out. With `fill`, what is
    left of a line goes to its items, the same to each."""

    def __init__(self, spacing: int = 6, fill: bool = False) -> None:
        super().__init__()
        self._items: list = []
        self._fill = fill
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._flow(QRect(0, 0, width, 0), place=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._flow(rect, place=True)

    def sizeHint(self) -> QSize:  # noqa: N802
        hints = [item.sizeHint() for item in self._items if not item.isEmpty()]
        return QSize(sum(h.width() for h in hints) + self.spacing() * max(len(hints) - 1, 0),
                     max((h.height() for h in hints), default=0))

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        return size

    def _flow(self, rect: QRect, place: bool) -> int:
        """Set every item in its line, centred in the line's height; the height used."""
        lines, x = [[]], 0
        for item in self._items:
            if item.isEmpty():
                continue
            width = item.sizeHint().width()
            if lines[-1] and x + width > rect.width():
                lines.append([])
                x = 0
            lines[-1].append((x, item))
            x += width + self.spacing()
        y = rect.y()
        for line in lines:
            height = max((item.sizeHint().height() for _, item in line), default=0)
            over = rect.width() - sum(item.sizeHint().width() for _, item in line) \
                - self.spacing() * (len(line) - 1)
            for i, (x, item) in enumerate(line if place else ()):
                size = item.sizeHint()
                if self._fill and over > 0:
                    x += over * i // len(line)
                    size.setWidth(size.width() + over * (i + 1) // len(line)
                                  - over * i // len(line))
                item.setGeometry(QRect(QPoint(rect.x() + x, y + (height - size.height()) // 2),
                                       size))
            y += height + self.spacing()
        return y - self.spacing() - rect.y()


class ElidedLabel(QLabel):
    """One line that ends in an ellipsis where it has no room, not mid-letter."""

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width())
        self.style().drawItemText(painter, self.rect(), int(self.alignment()), self.palette(),
                                  self.isEnabled(), text, QPalette.WindowText)
        painter.end()


class NameDelegate(Cells):
    """A table's product names, each cut to its column by itself (names.brief). Done
    as a cell is drawn, so only for the rows in view, and once for each width. The
    table goes on holding the full name: to sort, search, export and read aloud."""

    KEPT = 4000                                 # texts, before starting over
    ENDS = True                                 # "\u2026" where a name's start or end is missing

    def __init__(self, table: QTableView) -> None:
        super().__init__(table)
        self._texts: dict = {}

    def initStyleOption(self, option, index) -> None:  # noqa: N802
        super().initStyleOption(option, index)
        self.make_room(option)
        name, width = option.text, option.rect.width()
        if not name or width <= 0:              # measured, not drawn
            return
        key = (name, width, option.font.key())
        text = self._texts.get(key)
        if text is None:
            style = option.widget.style() if option.widget else QApplication.style()
            margin = style.pixelMetric(QStyle.PM_FocusFrameHMargin, None, option.widget) + 1
            room = (style.subElementRect(QStyle.SE_ItemViewItemText, option, option.widget).width()
                    - 2 * margin)
            across = option.fontMetrics.horizontalAdvance
            text = brief(name, lambda part: across(part) <= room, self.ENDS)
            if len(self._texts) >= self.KEPT:
                self._texts.clear()
            self._texts[key] = text
        option.text = text

    def make_room(self, option) -> None:
        """For what is drawn beside the name."""


class DottedNames(NameDelegate):
    """The names after a dot in their category's colour, the sidebar's dot and the
    chart legend's: DOT_ROLE of the cell. The name itself is in the text's own colour,
    and does without the "\u2026" at its ends, to make up for the dot's room."""

    ENDS = False
    SPACE = 7                                   # between the dot and the name

    def make_room(self, option) -> None:
        # Qt keeps the room of a picture there and draws none; its margins come on top.
        option.features |= QStyleOptionViewItem.HasDecoration
        option.decorationSize = QSize(DOT_SIZE + self.SPACE - self._margin(option), DOT_SIZE)

    @staticmethod
    def _margin(option) -> int:
        style = option.widget.style() if option.widget else QApplication.style()
        return style.pixelMetric(QStyle.PM_FocusFrameHMargin, None, option.widget) + 1

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)
        colour = index.data(DOT_ROLE)
        if not colour:
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style() if opt.widget else QApplication.style()
        text = style.subElementRect(QStyle.SE_ItemViewItemText, opt, opt.widget)
        paint_dot(painter, text.left() + self._margin(opt) - self.SPACE - DOT_SIZE,
                  text.top() + (text.height() - DOT_SIZE) / 2, colour)


class NameLabel(QLabel):
    """A line of text over one that holds a product's name. Without the room for it
    the name is cut, and shown whole on hover; the text around it never is."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._first = ""
        self._line: Union[Label, str] = ""

    def show_lines(self, first: str, line: Union[Label, str] = "") -> None:
        self._first, self._line = first, line
        self.updateGeometry()
        self._fit()

    def _across(self, text: str) -> int:
        return self.fontMetrics().horizontalAdvance(text)

    def _fit(self) -> None:
        line, whole = self._line, str(self._line)
        if isinstance(line, Label):
            room = self.contentsRect().width()
            line = shorten([line], lambda _, text: self._across(text) <= room)[0]
        self.setToolTip("" if line == whole else self._line.name)
        text = self._first + ("\n" + line if line else "")
        if text != self.text():
            self.setText(text)

    def sizeHint(self) -> QSize:  # noqa: N802
        """For the whole name, whatever is shown now."""
        return self._size_for(str(self._line))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        line = self._line
        return self._size_for(f"{line.lead}{GAP}{line.tail}" if isinstance(line, Label) else line)

    def _size_for(self, line: str) -> QSize:
        self.ensurePolished()
        width = max(self._across(self._first), self._across(line))
        edges = self.width() - self.contentsRect().width()
        return QSize(width + edges, super().sizeHint().height())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._fit()


class Sparkline(QWidget):
    """A bare trend line - no axes, no labels, just the shape of the move."""

    def __init__(self, theme: str = "dark", colour: Optional[str] = None,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._values: List[float] = []
        self._theme = theme
        self._colour = colour
        self.setMinimumHeight(38)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(160, 42)

    def set_values(self, values: Sequence[float]) -> None:
        # thin long series so painting stays cheap on a 400-point year
        values = list(values)
        if len(values) > 220:
            step = len(values) / 220.0
            values = [values[int(i * step)] for i in range(220)]
        self._values = values
        self.update()

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if len(self._values) < 2:
            return
        c = palette(self._theme)
        colour = QColor(self._colour or c["rise"])
        w, h = self.width(), self.height()
        pad = 3.0
        lo, hi = min(self._values), max(self._values)
        span = (hi - lo) or 1.0
        n = len(self._values)
        points = [
            QPointF(pad + (w - 2 * pad) * i / (n - 1),
                    h - pad - (h - 2 * pad) * (v - lo) / span)
            for i, v in enumerate(self._values)
        ]

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        fill = QPainterPath(QPointF(points[0].x(), h))
        for p in points:
            fill.lineTo(p)
        fill.lineTo(points[-1].x(), h)
        fill.closeSubpath()
        wash = QColor(colour)
        wash.setAlpha(34)
        painter.fillPath(fill, wash)

        line = QPainterPath(points[0])
        for p in points[1:]:
            line.lineTo(p)
        painter.setPen(QPen(colour, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(line)

        painter.setPen(Qt.NoPen)
        painter.setBrush(colour)
        painter.drawEllipse(points[-1], 2.6, 2.6)
        painter.end()


class ChangePill(QLabel):
    """Coloured percentage badge."""

    def __init__(self, theme: str = "dark", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.setFont(num_font(10))
        self.setAlignment(Qt.AlignCenter)
        self._suffix = ""
        self.set_value(None)

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self.set_value(self._value, self._suffix)

    def set_value(self, value: Optional[float], suffix: str = "") -> None:
        self._value, self._suffix = value, suffix
        colour = change_colour(self._theme, value)
        self.setText(format_change(value) + suffix)
        tint = QColor(colour)
        tint.setAlpha(38)
        set_sheet(
            self, f"color:{colour}; background: rgba({tint.red()},{tint.green()},{tint.blue()},0.16);"
            f" border:1px solid {colour}; border-radius:5px; padding:2px 7px;"
        )


class CategoryCard(QFrame):
    """Headline numbers for one tracked category. Clicking opens that category."""

    clicked = Signal(str)

    def __init__(self, key: str, theme: str = "dark", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.key = key
        self._theme = theme
        self._colour = "#F2994A"
        self.setObjectName("Card")
        self.setCursor(Qt.PointingHandCursor)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.bar = QFrame()
        self.bar.setFixedWidth(3)
        outer.addWidget(self.bar)

        body = QVBoxLayout()
        body.setContentsMargins(14, 12, 14, 12)
        body.setSpacing(4)
        outer.addLayout(body)

        self.title = QLabel()
        self.title.setObjectName("CardTitle")
        self.value = QLabel("\u2014")
        self.value.setObjectName("CardValue")

        row = FlowLayout(spacing=6)
        self.pill = ChangePill(theme)
        self.since = QLabel()
        self.since.setObjectName("CardFoot")
        row.addWidget(self.pill)
        row.addWidget(self.since)
        self.waiting = QLabel()              # in place of the figures until there are some
        self.waiting.setObjectName("CardNote")
        self.waiting.setContentsMargins(0, 2, 0, 4)
        self.waiting.setWordWrap(True)

        self.spark = Sparkline(theme)
        self.foot = QLabel()
        self.foot.setObjectName("CardFoot")
        self.foot.setWordWrap(True)

        body.addWidget(self.title)
        body.addWidget(self.value)
        body.addLayout(row)
        body.addWidget(self.waiting)
        body.addWidget(self.spark)
        body.addWidget(self.foot)

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self.pill.set_theme(theme)
        self.spark.set_theme(theme)

    def set_compact(self, compact: bool) -> None:
        """Without the trend line, where height is short: the chart draws the same one."""
        self.spark.setHidden(compact)

    def update_stat(self, stat, money) -> None:
        """Real figures only: the category's index, and what is listed now."""
        self._colour = stat.colour
        set_sheet(
            self.bar, f"background:{stat.colour}; border-top-left-radius:8px; border-bottom-left-radius:8px;"
        )
        self.title.setText(stat.label)
        points, compared = len(stat.index), stat.since_start is not None
        started = stat.started.astimezone().strftime("%d %b %Y") if stat.started else ""
        self.value.setText(format_change(stat.since_start, 1))
        self.since.setText(f"since {started}")
        self.waiting.setText(
            "" if compared else
            "First prices saved. Changes appear after the next crawl." if points else
            (f"At most {stat.too_few} in stock at one shop, an index needs {stat.needs}."
             if stat.at_shops > 1 else f"{stat.too_few} in stock, an index needs {stat.needs}.")
            if stat.too_few is not None else
            "Prices saved. Changes appear once two crawls are complete." if stat.priced else
            "No prices yet.")
        for figure in (self.value, self.since):
            figure.setVisible(compared)
        self.pill.setVisible(compared and stat.week is not None)
        self.waiting.setVisible(not compared)
        self.pill.set_value(stat.week, " 7d")
        self.pill.setToolTip("Change in the index over the last 7 days" if stat.week is not None
                             else "The 7-day change needs crawls a week apart")
        self.spark.set_values([p.value for p in stat.index] if compared else [])
        self.spark._colour = stat.colour
        cheapest = (f"cheapest {at_shop(money(stat.lowest, 0), stat.lowest_shop)}"
                    if stat.lowest else "none in stock")
        # The dots hold on to the word before them, so no line begins with one.
        self.foot.setText(f"{stat.listed:,} listed \u00b7 {stat.in_stock:,} in stock \u00b7 "
                          f"{cheapest}".replace(" \u00b7", "\u00a0\u00b7"))
        self.foot.setToolTip(f"Cheapest available: {stat.lowest_name} at "
                             f"{at_shop(money(stat.lowest), stat.lowest_shop)}"
                             if stat.lowest else "Nothing here was in stock at the last check")
        about = ("The category's price index: each crawl compared with the one before on "
                 "the same products, 100 on the first.")
        if len(stat.by_shop) > 1:
            names = ", ".join(scrape.shop_name(s) for s in stat.by_shop)
            about += f"\nEach shop weighs the same: {names}."
        if compared:
            tip = f"{about}\nThe last step matched {stat.index[-1].matched} products."
        elif points:
            tip = f"{about}\nIt began on {started}; the first change comes with the next crawl."
        else:
            least = stat.needs
            tip = (f"{about}\nIt begins with the first complete crawl that prices at least "
                   f"{ {5: 'five', 10: 'ten'}.get(least, least)} products here.")
        self.value.setToolTip(tip)
        self.waiting.setToolTip(tip)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.key)
        super().mouseReleaseEvent(event)


class StatBlock(QFrame):
    """A single labelled number, used across the dashboard header."""

    def __init__(self, title: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 11, 14, 11)
        layout.setSpacing(2)
        self.title = QLabel(title)
        self.title.setObjectName("CardTitle")
        self.value = QLabel("\u2014")
        self.value.setObjectName("CardValue")
        self.foot = QLabel("")
        self.foot.setObjectName("CardFoot")
        self.foot.setWordWrap(True)
        layout.addWidget(self.title)
        layout.addWidget(self.value)
        layout.addWidget(self.foot)

    def set(self, value: str, foot: str = "", colour: Optional[str] = None) -> None:
        self.value.setText(value)
        self.foot.setText(foot)
        set_sheet(self.value, f"color:{colour};" if colour else "")
