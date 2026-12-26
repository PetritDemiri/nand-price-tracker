"""The mouse wheel never changes a closed drop-down or a number box: it scrolls the page
that lies under them. It used to change, and save, whatever setting the pointer came
across, and the page stopped there.

Needs Qt: runs offscreen, and skips if PySide6 is not installed.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from tests.test_ui_views import WindowTest

try:
    from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QDoubleSpinBox,
                                   QLineEdit, QScrollArea, QStyle,
                                   QStyleOptionSpinBox, QVBoxLayout, QWidget)
    from nandtrack.ui.add_product import AddProductDialog
    from nandtrack.ui.theme import stylesheet
    from nandtrack.ui.widgets import DropDown, NumberBox, ask_number, scrolling_page
except ImportError:                              # pragma: no cover
    QApplication = None

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class WheelTest(WindowTest):
    def settle(self) -> None:
        for _ in range(5):
            self.app.processEvents()

    def turn(self, over: "QWidget", notches: int = -1, at=None) -> None:
        """The wheel, as Windows sends it: to the window, at the pointer."""
        window = over.window()
        where = over.mapTo(window, at or over.rect().center())
        QTest.wheelEvent(window.windowHandle(), QPointF(where), QPoint(0, 120 * notches))
        self.app.processEvents()

    @staticmethod
    def holds(box) -> object:
        return ((box.currentIndex(), box.currentText()) if isinstance(box, QComboBox)
                else (box.value(), box.text()))

    def page(self) -> "QScrollArea":
        """A low page with one of each, all with something to go to either way."""
        view = QWidget()
        area = scrolling_page(view)
        layout = QVBoxLayout(area.widget())
        self.plain, self.typed, self.number = DropDown(), DropDown(), NumberBox()
        for box in (self.plain, self.typed):
            box.addItems([f"entry {i}" for i in range(40)])
            box.setCurrentIndex(5)
        self.typed.setEditable(True)
        self.number.setRange(0, 99), self.number.setValue(50)
        self.boxes = (self.plain, self.typed, self.number)
        for box in self.boxes:
            box.setFixedHeight(31)
            layout.addWidget(box)
        filler = QWidget()
        filler.setFixedHeight(3000)
        layout.addWidget(filler)
        view.setStyleSheet(stylesheet("dark"))
        view.resize(300, 300)
        view.show()
        self.addCleanup(view.deleteLater)
        self.settle()
        return area


class PageTests(WheelTest):
    def test_it_scrolls_the_page_and_changes_nothing(self) -> None:
        area = self.page()
        bar = area.verticalScrollBar()
        before = [self.holds(b) for b in self.boxes]
        for box in self.boxes:
            for clicked in (False, True):
                with self.subTest(box=type(box).__name__, typed=box is self.typed, clicked=clicked):
                    bar.setValue(0)
                    if clicked:
                        box.setFocus(Qt.MouseFocusReason)
                        self.assertTrue(box.hasFocus() or box.focusWidget())
                    self.turn(box)
                    down = bar.value()
                    self.assertGreater(down, 0)
                    bar.setValue(20)
                    self.turn(box, +1)
                    self.assertLess(bar.value(), 20)
                    bar.setValue(0)
                    # Its words and its arrow are parts of it that could take it themselves.
                    for x in (6, box.width() - 8):
                        bar.setValue(0)
                        self.turn(box, at=QPoint(x, 9))
                        self.assertEqual(bar.value(), down)
                    self.assertEqual([self.holds(b) for b in self.boxes], before)

    def test_a_click_first_changes_nothing_about_it(self) -> None:
        area = self.page()
        bar = area.verticalScrollBar()
        QTest.mouseClick(self.number.findChild(QLineEdit), Qt.LeftButton)
        self.assertTrue(self.number.hasFocus())
        self.turn(self.number)
        self.assertEqual(self.number.value(), 50)
        self.assertGreater(bar.value(), 0)
        bar.setValue(0)
        self.plain.showPopup()
        self.plain.hidePopup()                                   # opened, and closed again
        self.settle()
        self.turn(self.plain)
        self.assertEqual(self.plain.currentIndex(), 5)
        self.assertGreater(bar.value(), 0)

    def test_it_still_scrolls_an_open_list(self) -> None:
        self.page()
        self.plain.showPopup()
        self.addCleanup(self.plain.hidePopup)
        self.settle()
        view = self.plain.view()
        bar = view.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        start = bar.value()
        self.turn(view.viewport())
        self.assertGreater(bar.value(), start)
        self.assertTrue(view.isVisible())
        self.assertEqual(self.plain.currentIndex(), 5)

    def test_keys_and_the_small_arrows_still_work(self) -> None:
        self.page()
        QTest.keyClick(self.plain, Qt.Key_Down)
        self.assertEqual(self.plain.currentIndex(), 6)
        QTest.keyClick(self.plain, Qt.Key_Up)
        self.assertEqual(self.plain.currentIndex(), 5)
        QTest.keyClick(self.number, Qt.Key_Up)
        self.assertEqual(self.number.value(), 51)
        option = QStyleOptionSpinBox()
        self.number.initStyleOption(option)
        for part, gets in ((QStyle.SC_SpinBoxDown, 50), (QStyle.SC_SpinBoxUp, 51)):
            arrow = self.number.style().subControlRect(QStyle.CC_SpinBox, option, part, self.number)
            QTest.mouseClick(self.number, Qt.LeftButton, Qt.NoModifier, arrow.center())
            self.assertEqual(self.number.value(), gets)
        line = self.number.findChild(QLineEdit)
        line.selectAll()
        QTest.keyClicks(line, "73")
        QTest.keyClick(line, Qt.Key_Return)
        self.assertEqual(self.number.value(), 73)
        self.typed.lineEdit().selectAll()
        QTest.keyClicks(self.typed.lineEdit(), "SO-DIMM")
        self.assertEqual(self.typed.currentText(), "SO-DIMM")


class WholeAppTests(WheelTest):
    def controls(self, root) -> list:
        return [*root.findChildren(QComboBox), *root.findChildren(QAbstractSpinBox)]

    def test_no_control_in_the_window_takes_it(self) -> None:
        self.two_shops()
        self.product("Memorie RAM Kingston FURY Beast 16GB DDR5 DIMM", "ram", 90.0, brand="Kingston")
        self.settings.save()
        main = self.window()
        seen = 0
        for key, page in main._views.items():
            main.show_view(key)
            self.settle()
            controls = self.controls(page)
            for box in controls:
                with self.subTest(page=key, box=box.objectName() or type(box).__name__):
                    if isinstance(box, QComboBox) and box.count() == 1:
                        box.addItem("another")               # something it could go to
                    area = next(a for a in page.findChildren(QScrollArea)
                                if a.widget().isAncestorOf(box))
                    for notches in (-1, 1):
                        area.ensureWidgetVisible(box)
                        for focus in (False, True):
                            box.setFocus() if focus else box.clearFocus()
                            before = self.holds(box), repr(self.settings)
                            self.turn(box, notches)
                            self.assertEqual(before[0], self.holds(box))
                            self.assertEqual(before[1], repr(self.settings))
                    seen += 1
        self.assertGreaterEqual(seen, 5 * 5 + 5 + 2 + 7)         # and none was left out

    def test_the_settings_page_scrolls_past_all_of_them(self) -> None:
        """The pointer stays where it is and the wheel turns, from top to bottom and back:
        every box comes under it, and the page never stops."""
        main = self.window()
        main.show_view("settings")
        self.settle()
        area = main.settings_view.findChild(QScrollArea)
        bar, view = area.verticalScrollBar(), area.viewport()
        before = repr(self.settings)
        boxes = self.controls(main.settings_view)
        held = [self.holds(b) for b in boxes]
        crossed = set()
        for notches in (-1, 1):
            for y in range(60, view.height() - 60, 90):
                end = bar.maximum() if notches < 0 else 0
                bar.setValue(bar.maximum() - end)
                for _ in range(200):
                    if bar.value() == end:
                        break
                    was, at = bar.value(), QPoint(view.width() // 2, y)
                    crossed |= {i for i, b in enumerate(boxes) if b.isVisible() and b.rect().contains(
                        b.mapFrom(view, at))}
                    self.turn(view, notches, at)
                    self.assertGreater((was - bar.value()) * notches, 0, f"stopped at {was}")
        self.assertEqual(crossed, {i for i, b in enumerate(boxes) if b.isVisible()})
        self.assertEqual([self.holds(b) for b in boxes], held)
        self.assertEqual(repr(self.settings), before)

    def test_nor_in_the_dialogs(self) -> None:
        main = self.window()
        dialog = AddProductDialog(self.db, self.settings, "ram", main)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.settle()
        dialog.capacity.setValue(512)
        dialog.form_factor.setCurrentIndex(2)
        boxes = self.controls(dialog)
        self.assertEqual(len(boxes), 3)
        for box in boxes:
            before = self.holds(box)
            for focus in (False, True):
                if focus:
                    box.setFocus()
                self.turn(box), self.turn(box, 1), self.turn(box, 1)
                self.assertEqual(self.holds(box), before)

    def ask(self, act) -> tuple:
        """Open the alert's question, do that to its number box, and what comes back."""
        main = self.window()
        problems = []

        def meanwhile() -> None:
            dialog = QApplication.activeModalWidget()
            try:
                act(dialog, dialog.findChild(QDoubleSpinBox))
            except Exception as exc:             # it would vanish in the event loop
                problems.append(exc)
                dialog.reject()
        QTimer.singleShot(0, meanwhile)
        got = ask_number(main, "Alert me when this moves", "Notify at:", 5.0, 0.5, 90.0, 1)
        if problems:
            raise problems[0]
        return got

    def test_nor_in_the_question_an_alert_asks(self) -> None:
        def act(dialog, box) -> None:
            self.assertEqual((box.value(), box.minimum(), box.maximum(), box.decimals()),
                             (5.0, 0.5, 90.0, 1))
            for over in (box, box.findChild(QLineEdit)):
                for notches in (-1, 1, 1):
                    self.turn(over, notches)
            self.assertEqual(box.value(), 5.0)
            QTest.keyClick(box, Qt.Key_Up)
            dialog.accept()
        self.assertEqual(self.ask(act), (6.0, True))
        self.assertFalse(self.ask(lambda dialog, box: dialog.reject())[1])

    def test_every_such_control_is_one_of_these(self) -> None:
        for path in (ROOT / "nandtrack").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for kind in ("QSpinBox", "QDoubleSpinBox", "QDateEdit", "QTimeEdit", "QDateTimeEdit",
                         "QSlider", "QDial", "QTabBar", "QTabWidget", "QFontComboBox"):
                self.assertNotRegex(text, rf"\b{kind}\((?!\):)", f"{kind} in {path.name}")
            self.assertNotRegex(text, r"QInputDialog\.get\w+\(", path.name)
            if path.name != "widgets.py":
                self.assertNotIn("QInputDialog", text, path.name)


if __name__ == "__main__":
    unittest.main()
