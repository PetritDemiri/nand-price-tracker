"""The windows that open over the main one. None is taller than the screen has room for:
what doesn't fit scrolls, and the buttons stay in sight. At 175 % on a 1920x1080 screen
there is room for 536 pixels, and Add product, 597 high, had its buttons behind the taskbar.

Dialogs of the app's own build on FittingDialog. Its messages are MessageBox, not Qt's own
QMessageBox, which is as high as its text.
"""

from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtWidgets import (QDialog, QFrame, QLabel, QMessageBox, QScrollArea, QVBoxLayout,
                               QWidget)

from .place import fit, room

log = logging.getLogger("nandtrack.dialogs")

SCROLL_BAR = 10                             # as wide as in the pages (theme.py)


def around(window: QWidget) -> tuple:
    """The screen without the taskbar, and how high the window's title bar is."""
    window.winId()                              # there is no title bar before it has one
    return window.screen().availableGeometry(), window.windowHandle().frameMargins().top()


def keep_on_screen(window: QWidget) -> None:
    """Moved only as far as it sticks out."""
    where = fit(*around(window), window.size(), window.geometry().topLeft())
    if where.topLeft() != window.geometry().topLeft():
        window.setGeometry(where)


def _scrolling(inside: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setFrameShape(QFrame.NoFrame)
    area.setFocusPolicy(Qt.NoFocus)
    area.setWidget(inside)
    return area


class _Part(QWidget):
    """Tells its dialog when it needs another height."""

    def __init__(self, dialog: "FittingDialog") -> None:
        super().__init__()
        self._dialog = dialog

    def event(self, event) -> bool:
        done = super().event(event)
        if event.type() == QEvent.LayoutRequest and self._dialog.isVisible():
            self._dialog.fit()
        return done


class FittingDialog(QDialog):
    """As high as its contents, or as the screen allows: then `page` scrolls and `foot`,
    where the buttons go, stays below it. `resizable`: you may make it another size."""

    def __init__(self, parent: Optional[QWidget], width: int, margins: tuple, spacing: int,
                 resizable: bool = False) -> None:
        super().__init__(parent)
        self._resizable = resizable
        self.setMinimumWidth(width) if resizable else self.setFixedWidth(width)
        left, top, right, bottom = margins
        page, foot = _Part(self), _Part(self)
        self.page, self.foot = QVBoxLayout(page), QVBoxLayout(foot)
        self.page.setContentsMargins(left, top, right, 0)
        self.foot.setContentsMargins(left, spacing, right, bottom)
        self.page.setSpacing(spacing)
        self.foot.setSpacing(spacing)
        self.area = _scrolling(page)
        self.area.setWidgetResizable(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.area, 1)
        outer.addWidget(foot)

    def needed(self) -> int:
        """The height its wrapped lines need, at the width it has."""
        self.ensurePolished()
        high = 0
        for part in (self.page, self.foot):
            for widget in part.parentWidget().findChildren(QWidget):
                widget.ensurePolished()             # or it counts with another font
            part.activate()
            high += (part.totalHeightForWidth(self.width()) if part.hasHeightForWidth()
                     else part.totalSizeHint().height())
        return high

    def fit(self) -> None:
        need, most = self.needed(), room(*around(self)).height()
        high = min(need, most)
        # Nothing in a page of text takes the keyboard, so the page itself has to.
        self.area.setFocusPolicy(Qt.StrongFocus if need > most else Qt.NoFocus)
        if not self._resizable:
            self.setFixedHeight(high)
        elif not self.isVisible() or self.height() < high:
            self.resize(self.width(), high)
        if self.isVisible():
            keep_on_screen(self)

    def showEvent(self, event) -> None:  # noqa: N802
        if not event.spontaneous():
            self.fit()
        super().showEvent(event)                    # Qt puts it over its parent
        if not event.spontaneous():
            keep_on_screen(self)


class MessageBox(QMessageBox):
    """Every message in the app. A long one, such as a list of files, scrolls."""

    _scrolls = False

    def event(self, event) -> bool:
        if self._scrolls and event.type() == QEvent.LayoutRequest:
            return QDialog.event(self, event)       # QMessageBox makes it as high as its text
        return super().event(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)                    # which gives it its size and place
        if event.spontaneous():
            return
        most = room(*around(self)).height()
        if self.height() > most:
            self._scroll(most)
        keep_on_screen(self)

    def _scroll(self, most: int) -> None:
        """Its texts, as they are, into an area that scrolls, in the first one's place."""
        grid = self.layout()
        texts = [t for t in (self.findChild(QLabel, "qt_msgbox_label"),
                             self.findChild(QLabel, "qt_msgbox_informativelabel")) if t]
        places = [t.geometry() for t in texts]
        whole = QRect(places[0])
        for place in places[1:]:
            whole = whole.united(place)
        row, col, _, cols = grid.getItemPosition(grid.indexOf(texts[0]))
        inside = QWidget()
        inside.setFixedSize(whole.size())
        for text, place in zip(texts, places):
            grid.removeWidget(text)
            text.setParent(inside)
            text.setGeometry(place.translated(-whole.topLeft()))
            text.show()
        area = _scrolling(inside)
        area.setFocusPolicy(Qt.StrongFocus)
        area.setMinimumWidth(whole.width() + SCROLL_BAR)
        grid.addWidget(area, row, col, 1, cols)
        grid.setRowStretch(row, 1)
        self._scrolls = True
        self.setFixedSize(self.width() + SCROLL_BAR, most)

    # As QMessageBox's own, which would open one of Qt's. `sheet`: its look, where there is
    # no window to have it from. A message without its colours is better than none.
    @classmethod
    def _say(cls, icon, parent, title: str, text: str, buttons=QMessageBox.Ok, sheet: str = ""):
        box = cls(icon, title, text, buttons, parent)
        try:
            box.setStyleSheet(sheet)
        except Exception:                       # noqa: BLE001
            log.exception("the message keeps Windows' colours")
        try:
            return QMessageBox.StandardButton(box.exec())
        finally:
            box.deleteLater()

    @classmethod
    def question(cls, parent, title: str, text: str):  # noqa: D102
        return cls._say(QMessageBox.Question, parent, title, text,
                        QMessageBox.Yes | QMessageBox.No)

    @classmethod
    def information(cls, parent, title: str, text: str):  # noqa: D102
        return cls._say(QMessageBox.Information, parent, title, text)

    @classmethod
    def warning(cls, parent, title: str, text: str, sheet: str = ""):  # noqa: D102
        return cls._say(QMessageBox.Warning, parent, title, text, sheet=sheet)

    @classmethod
    def critical(cls, parent, title: str, text: str, sheet: str = ""):  # noqa: D102
        return cls._say(QMessageBox.Critical, parent, title, text, sheet=sheet)
