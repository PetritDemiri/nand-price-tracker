"""Opening a page: it appears finished, in the same frame as its button lights up.

Qt lays a page out once it is on screen, in as many rounds as it takes, and may draw
it between two of them: buttons cut off, then the panel growing and pushing the rest
down. So a page is finished here while it is still hidden - its style, its figures, its
layout, the width of its chart's axis - and only then shown.

And a page is made again only if something changed since it was last made. That is
never a guess: stamp() moves with every write to the database, from whatever thread,
and with every setting a page follows, and it is compared at every opening. What is out
of date is made again in the background, one small step at a time, so that a click
finds the page ready; one that comes sooner makes it then, and shows it a little later,
but still in one go.

The dashboard and the categories are one country's. Each country shown has pages of its
own, made ahead like any other, so choosing one in the sidebar brings up a page that is
ready, where you left it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QTimer
from PySide6.QtGui import QPixmap, QRegion
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QPushButton, QStackedWidget,
                               QWidget)

from .. import countries
from .charts import PriceChart

SOON_MS = 250              # after a change: a few in a row are taken up once
OUT_OF_SIGHT_MS = 60_000   # nobody is waiting, and a crawl changes something every minute
BETWEEN_MS = 15            # steps, for whatever the window has to do meanwhile
ROUNDS = 8                 # of layout; two or three are enough


class NavButton(QPushButton):
    """A sidebar button. A click asks for the page and lights nothing up: Qt draws a
    clicked button before it tells anyone, so the highlight was there well before the
    page. Pages.show() lights it, together with the page."""

    def nextCheckState(self) -> None:  # noqa: N802
        if self.isChecked():                 # not a click: another one is lit instead
            super().nextCheckState()


def _layout(page: QWidget) -> list:
    """Where everything in a page is. Asks for no size hint, which would change it."""
    return ([(w.geometry().getRect(), w.isHidden()) for w in page.findChildren(QWidget)]
            + [chart.axis_width() for chart in page.findChildren(PriceChart)])


def _lay_out(page: QWidget) -> list:
    """Do now what Qt would do in the next rounds of the event loop."""
    if page.isVisible():
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
    else:
        # A hidden widget is laid out only to be drawn. One pixel of it will do.
        page.render(QPixmap(1, 1), QPoint(), QRegion(0, 0, 1, 1))
    return _layout(page)


def settle(page: QWidget) -> list:
    """Lay a page out until nothing moves any more; where everything ended up."""
    last = _lay_out(page)
    for _ in range(ROUNDS):
        if hasattr(page, "arrange"):
            page.arrange()                          # by what it needs now that it has a style
        for table in page.findChildren(QAbstractItemView):
            if not table.isHidden():
                table.doItemsLayout()               # its scroll bars, which it puts off too
        for chart in page.findChildren(PriceChart):
            chart.settle()
        now = _lay_out(page)
        if now == last:
            break
        last = now
    return last


class Pages(QObject):
    """The pages of the window, each made when it needs to be."""

    def __init__(self, stack: QStackedWidget, buttons: Dict[str, QPushButton], db, settings,
                 parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._stack, self._buttons = stack, buttons
        self._db, self._settings = db, settings
        self._pages: Dict[str, QWidget] = {}
        self._of: Dict[str, Tuple[str, str]] = {}      # page -> its button, its country or ""
        self._country, self._shown = "", ()            # chosen; with pages to keep ready
        self._sheet = ""
        self._changes = 0
        self._stopped = False
        self._made: Dict[str, tuple] = {}       # the stamp each page's figures are of
        self._laid: Dict[str, list] = {}        # where everything in it is, once settled
        self._drawn: set = set()                # drawn once: fonts and names are looked up
        self.unstyled: List[str] = []           # still in the theme before this one
        self.styling = QTimer(self)             # works them off, one per turn of the event loop
        self.styling.setInterval(0)
        self.styling.timeout.connect(self._style_next)
        self.preparing = QTimer(self)
        self.preparing.setSingleShot(True)
        self.preparing.timeout.connect(self._step)
        stack.installEventFilter(self)

    def add(self, key: str, page: QWidget, country: str = "") -> str:
        """A page behind a button, of one country or, with none, of all; what it is called
        here: by its button alone if it is the first there."""
        name = f"{key}@{country}" if key in self._pages else key
        self._pages[name], self._of[name] = page, (key, country)
        self._stack.addWidget(page)
        if self._sheet:                                # made after the others
            self.unstyled.append(name)
            self.styling.start()
        return name

    def choose(self, country: str, shown: Sequence[str]) -> None:
        """Whose pages the buttons open from now on, and whose are kept ready."""
        self._country, self._shown = country, tuple(shown)

    def name(self, key: str) -> str:
        """The page a button opens now."""
        return next((name for name, of in self._of.items() if of == (key, self._country)), key)

    def of(self, country: str) -> List[QWidget]:
        return [self._pages[name] for name, (_, whose) in self._of.items() if whose == country]

    def button(self) -> str:
        """The button that is lit: the one of the page on screen."""
        return self._of.get(self.current(), ("dashboard", ""))[0]

    def current(self) -> str:
        shown = self._stack.currentWidget()
        return next((key for key, page in self._pages.items() if page is shown), "")

    # -- what a page is made of -------------------------------------------
    def stamp(self, name: str = "") -> tuple:
        """Different whenever a page would say something else. The hour is in it as
        "7 days" and "30 days" are counted from now. "Show in euro" changes only the pages
        that have a price it is for."""
        s, country = self._settings, self._of.get(name, ("", ""))[1]
        euro = s.show_in_euro and not (country and not countries.get(country).currency.per_euro)
        return (euro, self._db.changes(), self._changes, s.currency, s.default_chart_mode,
                s.log_scale, s.in_stock_only, s.index_provider, s.discovery, tuple(sorted(s.shops.items())),
                datetime.now(timezone.utc).strftime("%Y%m%d%H"))

    def set_style(self, sheet: str) -> None:
        """The page on screen now, the others one at a time, so the window keeps
        answering."""
        self._sheet = sheet
        self.unstyled = list(self._pages)
        current = self.current()
        if current:
            self._style(current)
            if self._pages[current].isVisible():
                self._laid[current] = settle(self._pages[current])
        self.styling.start()

    def _style(self, key: str) -> None:
        if key not in self.unstyled:
            return
        self.unstyled.remove(key)
        page = self._pages[key]
        page.setStyleSheet(self._sheet)
        for part in page.findChildren(QWidget):
            part.ensurePolished()               # Qt leaves out what is inside a scroll area,
                                                # and it was measured in another font
        if hasattr(page, "apply_theme"):
            page.apply_theme(self._settings.theme)
        self._laid.pop(key, None)
        self._drawn.discard(key)

    def _style_next(self) -> None:
        if self.unstyled:
            self._style(self.unstyled[0])
        else:
            self.styling.stop()
            self.prepare_soon()

    def _make(self, key: str) -> None:
        page, stamp = self._pages[key], self.stamp(key)     # before reading: a write that
        page.refresh()                                   # comes meanwhile shows next time
        self._made[key] = stamp
        self._laid.pop(key, None)
        self._drawn.discard(key)

    def _fit(self, key: str) -> None:
        page = self._pages[key]
        if page.size() != self._stack.size():
            page.resize(self._stack.size())              # the stack does so only for the one
            self._laid.pop(key, None)                    # on screen
            self._drawn.discard(key)

    def finish(self, key: str) -> None:
        """Whatever a page still lacks, now."""
        self._style(key)
        self._fit(key)
        if self._made.get(key) != self.stamp(key):
            self._make(key)
        page = self._pages[key]
        if not self._stack.window().isVisible():
            return                               # it has no size yet; showing it asks again
        if key not in self._laid or _lay_out(page) != self._laid[key]:
            self._laid[key] = settle(page)

    # -- showing one ------------------------------------------------------
    def show(self, key: str, then: Optional[Callable[[], None]] = None) -> None:
        """Bring the page of a button up, finished. `then` is done to it first: pick a
        product, say."""
        button, key = self._buttons[key], self.name(key)
        self.finish(key)
        if then is not None:
            then()
            self._laid[key] = settle(self._pages[key])
        self._stack.setCurrentWidget(self._pages[key])
        button.setChecked(True)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        self.prepare_soon()                              # the one left may have changed things

    def changed(self) -> None:
        """New data: the page on screen shows it now, the others before they are."""
        self.touched()
        self.finish(self.current())

    def touched(self) -> None:
        """Something changed that the page on screen shows already, or need not. It is
        counted, not only compared: a setting put back to what it was elsewhere would
        make the page it was changed on look up to date."""
        self._changes += 1
        self.prepare_soon()

    def back_in_sight(self) -> None:
        """The window is about to be drawn again. Its page may be from hours ago, and
        the first time it has a size only now."""
        self.finish(self.current())
        self.prepare_soon()

    def stop(self) -> None:
        self._stopped = True
        self.styling.stop()
        self.preparing.stop()

    # -- the others, meanwhile --------------------------------------------
    def out_of_sight(self) -> bool:
        window = self._stack.window()
        return not window.isVisible() or window.isMinimized()

    def prepare_soon(self) -> None:
        if not self._stopped:
            self.preparing.start(OUT_OF_SIGHT_MS if self.out_of_sight() else SOON_MS)

    def _step(self) -> None:
        """The next small part of what isn't ready. Not while a mouse button is down:
        something may be being dragged."""
        if QApplication.mouseButtons():
            self.preparing.start(SOON_MS)
        elif self._do_next():
            self.preparing.start(BETWEEN_MS)

    def _do_next(self) -> bool:
        """False when every page is ready."""
        current = self.current()
        for key, page in self._pages.items():
            country, stamp = self._of[key][1], self.stamp(key)
            if key == current or (country and country not in self._shown):
                continue
            if key in self.unstyled:
                self._style(key)
                return True
            self._fit(key)
            if self._made.get(key) != stamp:
                self._make(key)
            elif key not in self._laid:
                self._laid[key] = settle(page)
            elif key not in self._drawn:
                page.grab()
                self._drawn.add(key)
                if _lay_out(page) != self._laid[key]:    # a spin box knows its height only
                    self._laid[key] = settle(page)       # once it was drawn
            else:
                continue
            return True
        return False

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._stack and event.type() == QEvent.Type.Resize:
            self.prepare_soon()
        return False
