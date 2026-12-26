"""Where the keyboard is.

Tab shows a ring around the control it reaches; a click never does. Buttons, tick
boxes and drop-downs take focus from Tab only. What is typed into, and tables, whose
arrow keys follow the row you clicked, take it from a click too, without the ring.

Qt's own dotted rectangle is off (see theme.py): it was drawn in a colour of
Windows' choosing, black on the dark theme's tick boxes and white on the light
theme's buttons, so half the time Tab led nowhere you could see.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QButtonGroup,
                               QCheckBox, QComboBox, QGroupBox, QScrollArea, QSplitter, QStyle,
                               QStyledItemDelegate, QStyleOptionGroupBox, QTableView, QWidget)

# Qt's own note, per window, that focus last moved by key. Qt sets it on Tab.
BY_KEY = Qt.WA_KeyboardFocusChange
_MODIFIERS = (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_AltGr, Qt.Key_Meta)


def focus_by_tab(root: QWidget) -> None:
    """Set how everything in `root` takes focus. Call it once root is built."""
    for control in (*root.findChildren(QAbstractButton), *root.findChildren(QComboBox),
                    *root.findChildren(QGroupBox)):
        typed_into = isinstance(control, QComboBox) and control.isEditable()
        if control.focusPolicy() & Qt.ClickFocus and not typed_into:
            control.setFocusPolicy(Qt.TabFocus)
    for group in root.findChildren(QButtonGroup):
        if group.exclusive():
            for button in group.buttons():
                _stop_if_selected(button, button.isChecked())
            group.buttonToggled.connect(_stop_if_selected)
    for area in root.findChildren(QScrollArea):     # still scrolls by key after a click in it
        if area.focusPolicy() != Qt.NoFocus:
            area.setFocusPolicy(Qt.ClickFocus)
    for table in root.findChildren(QTableView):
        table.setTabKeyNavigation(False)            # or Tab goes round its cells for ever
        table.setItemDelegate(Cells(table))


def _stop_if_selected(button: QAbstractButton, selected: bool) -> None:
    """Tab stops at a group's selected button, and the arrow keys move on from it. Qt
    does this only when a button takes focus, which a click no longer gives it."""
    button.setFocusPolicy(Qt.TabFocus if selected else Qt.NoFocus)


class Cells(QStyledItemDelegate):
    """Outlines a table's current cell only while the keyboard is in use. A column
    with a delegate of its own builds on this one, or it would lose that."""

    def initStyleOption(self, option, index) -> None:  # noqa: N802
        super().initStyleOption(option, index)
        table = self.parent()                   # only its current cell can have focus
        if index == table.currentIndex() and not table.window().testAttribute(BY_KEY):
            option.state &= ~QStyle.State_HasFocus


class _Ring(QWidget):
    def __init__(self, parent: QWidget, colour: QColor) -> None:
        super().__init__(parent)
        self.colour = colour
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(self.colour, 2))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 7, 7)
        painter.end()


class FocusRing(QObject):
    """Draws the ring, in every window of the app, for as long as keys are used."""

    GAP = 3                                         # so it stands off a blue button

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._colour = QColor()
        self._target: Optional[QWidget] = None      # what Tab reached
        self._ring: Optional[_Ring] = None
        QApplication.instance().focusChanged.connect(self._on_focus)

    def set_colour(self, colour: str) -> None:
        self._colour = QColor(colour)
        if self._ring:
            self._ring.colour = self._colour
            self._ring.update()

    def _on_focus(self, _old: Optional[QWidget], new: Optional[QWidget]) -> None:
        self._hide()
        app = QApplication.instance()
        app.removeEventFilter(self)                 # listens to the app only when needed
        self._target = new if new is not None and new.window().testAttribute(BY_KEY) else None
        if self._target is not None:
            app.installEventFilter(self)
            self._show()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        kind, target = event.type(), self._target
        if target is None:
            return False
        if kind == QEvent.MouseButtonPress:
            if self._ring:
                self._by_key(False)
        elif kind == QEvent.KeyPress:
            # The control still has focus and is about to get this key: say which it is.
            if not self._ring and event.key() not in _MODIFIERS:
                self._by_key(True)
        elif kind in (QEvent.Move, QEvent.Resize) and self._ring:
            if watched is target or (isinstance(watched, QWidget)
                                     and watched.isAncestorOf(target)):
                self._place()
        return False

    def _by_key(self, on: bool) -> None:
        self._target.window().setAttribute(BY_KEY, on)
        self._show() if on else self._hide()
        if isinstance(self._target, QAbstractItemView):
            self._target.viewport().update()

    def _show(self) -> None:
        target = self._target
        if target.isWindow():
            return
        parent = target.parentWidget()
        while parent is not None:
            # Qt does not, coming from outside the page, and of a table shows one cell.
            if isinstance(parent, QScrollArea) and parent.widget().isAncestorOf(target):
                box = self._box()
                middle = target.parentWidget().mapTo(parent.widget(), box.center())
                parent.ensureVisible(middle.x(), middle.y(),
                                     box.width() // 2 + 1, box.height() // 2 + 1)
            parent = parent.parentWidget()
        self._ring = _Ring(self._room_for(self._box()), self._colour)
        self._ring.destroyed.connect(self._gone)            # with the dialog it was in
        self._place()
        self._ring.show()

    def _hide(self) -> None:
        if self._ring:
            ring, self._ring = self._ring, None
            ring.destroyed.disconnect(self._gone)
            ring.hide()
            ring.deleteLater()

    def _gone(self) -> None:
        self._ring = None

    def _room_for(self, box: QRect) -> QWidget:
        """The nearest thing around the target that the whole ring fits in; a ring cut
        back to a blue button's own edge would not be seen. Failing that (the sidebar
        reaches the window's edge), what the target is in."""
        own = around = self._target.parentWidget()
        while not around.rect().contains(QRect(own.mapTo(around, box.topLeft()), box.size())):
            above = around.parentWidget()
            if above is None or around.isWindow() or isinstance(above.parentWidget(), QScrollArea):
                return own
            around = above
        while isinstance(around, QSplitter):        # would take the ring for a pane
            around = around.parentWidget()
        return around

    def _place(self) -> None:
        own, around = self._target.parentWidget(), self._ring.parentWidget()
        box = self._box()
        self._ring.setGeometry(QRect(own.mapTo(around, box.topLeft()), box.size())
                               .intersected(around.rect()))
        self._ring.raise_()

    def _box(self) -> QRect:
        """Where the ring goes, as its target's parent counts."""
        target = self._target
        box = QRect(target.geometry())
        if isinstance(target, QCheckBox):           # a form stretches them far past the text
            box.setWidth(min(box.width(), target.sizeHint().width()))
        elif isinstance(target, QGroupBox):         # its tick box and title
            option = QStyleOptionGroupBox()
            target.initStyleOption(option)
            parts = [target.style().subControlRect(QStyle.CC_GroupBox, option, part, target)
                     for part in (QStyle.SC_GroupBoxCheckBox, QStyle.SC_GroupBoxLabel)]
            box = parts[0].united(parts[1]).translated(box.topLeft())
        gap = self.GAP
        return box.adjusted(-gap, -gap, gap, gap)
