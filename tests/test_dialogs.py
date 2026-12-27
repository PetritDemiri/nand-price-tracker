"""No window over the main one is taller than the screen has room for. What doesn't fit
scrolls, all of it can be reached, and the buttons stay in sight.

Needs Qt: runs offscreen, and skips if PySide6 is not installed.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest import mock

from tests.test_ui_views import WindowTest

try:
    from PySide6.QtCore import QEvent, QPoint, QRect, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QApplication, QInputDialog, QLabel, QMessageBox,
                                   QPushButton, QScrollArea, QWidget)
    from nandtrack.ui import delete_data, dialogs, widgets
    from nandtrack.ui.add_product import AddProductDialog
    from nandtrack.ui.dialogs import MessageBox
    from nandtrack.ui.place import room
    from nandtrack.ui.theme import stylesheet
    from tests.test_place import outside, screen
except ImportError:                              # pragma: no cover
    QApplication = None

SMALL = (((1920, 1080), 1.75), ((1366, 768), 1.25), ((1366, 768), 1.5), ((1280, 720), 1.5))
P = r"C:\Users\Someone\AppData\Roaming\NANDTrack"


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class FittingTests(WindowTest):
    def setUp(self) -> None:
        super().setUp()
        self.host = QWidget()
        self.host.setStyleSheet(stylesheet("dark"))
        self.addCleanup(self.host.deleteLater)
        self.on(screen(1920, 1080, 1.0))

    def on(self, told: tuple) -> None:
        # Not at 0, 0: there, Qt's offscreen platform moves windows itself.
        self.told = told[0].translated(100, 100), told[1]
        if getattr(self, "patch", None):
            self.patch.stop()
        else:
            self.addCleanup(lambda: self.patch.stop())
        self.patch = mock.patch.object(dialogs, "around", lambda _window: self.told)
        self.patch.start()

    def settle(self) -> None:
        for _ in range(5):
            self.app.processEvents()

    def show(self, dialog):
        dialog.show()
        self.addCleanup(dialog.deleteLater)
        self.settle()
        return dialog

    def add(self):
        return self.show(AddProductDialog(self.db, self.settings, "gpu", self.host))

    def delete(self):
        with mock.patch.object(delete_data, "lost_lines", return_value=[
                (f"Kind {i}", "615 prices of 41 products, recorded since 15 December 2026 " * 2)
                for i in range(8)]):
            return self.show(delete_data.DeleteDataDialog(self.db, Path(P), self.host))

    def message(self, text: str = "", more: str = ""):
        long = "\n".join(f"{P}\\backups\\prices-{i}.db\n    it is used by another program"
                         for i in range(40))
        box = MessageBox(QMessageBox.Warning, "NANDTrack", text or long, QMessageBox.Ok, self.host)
        if more:
            box.setInformativeText(more)
        return self.show(box)

    def reachable(self, dialog, scrolls: bool = True) -> None:
        """All of it on the screen, its buttons in sight, every line within reach."""
        self.assertEqual(outside(dialog.geometry(), self.told[0]), [0, 0, 0, 0], dialog.geometry())
        area = dialog.findChild(QScrollArea)
        if area is None:
            self.assertFalse(scrolls)
        else:
            bar = area.verticalScrollBar()
            self.assertEqual(bar.maximum() > 0, scrolls)
            self.assertEqual(area.horizontalScrollBar().maximum(), 0)
        buttons = [b for b in dialog.findChildren(QPushButton) if b.isVisible()]
        self.assertTrue(buttons)
        for at_end in (False, True):
            if area is not None:
                bar.setValue(bar.maximum() if at_end else 0)
            for button in buttons:               # whole, and not under anything
                self.assertEqual(button.visibleRegion().boundingRect(), button.rect(), button.text())
                self.assertGreaterEqual(button.height(), button.minimumSizeHint().height())
        for text in dialog.findChildren(QLabel):
            if not text.isVisible() or not text.text() or text.pixmap():
                continue
            need = text.heightForWidth(text.width()) if text.wordWrap() else text.sizeHint().height()
            self.assertGreaterEqual(text.height(), need, text.text()[:60])
            if area is not None and area.isAncestorOf(text):
                top = text.mapTo(area.widget(), QPoint())
                self.assertTrue(area.widget().rect().contains(QRect(top, text.size())))
                area.ensureVisible(top.x(), top.y() + text.height() - 1, 0, 1)
                self.assertFalse(text.visibleRegion().isEmpty(), text.text()[:60])

    def test_with_room_nothing_scrolls_and_each_is_as_high_as_it_needs(self) -> None:
        for make in (self.add, self.delete, lambda: self.message("Not saved.", "No room left.")):
            dialog = make()
            self.reachable(dialog, scrolls=False)
            if hasattr(dialog, "needed"):
                self.assertEqual(dialog.height(), dialog.needed())
                self.assertEqual(dialog.area.focusPolicy(), Qt.NoFocus)

    def test_on_a_small_screen_they_scroll_and_keep_their_buttons(self) -> None:
        for size, scale in SMALL:
            self.on(screen(*size, scale))
            for name, make in (("add", self.add), ("delete", self.delete),
                               ("message", self.message),
                               ("two texts", lambda: self.message("Some could not be deleted",
                                                                  "Still there:\n" * 60)),
                               ("two long texts", lambda: self.message("One\n" * 40,
                                                                       "Other\n" * 40))):
                with self.subTest(size=size, scale=scale, window=name):
                    dialog = make()
                    self.reachable(dialog)
                    self.assertEqual(dialog.height(), room(*self.told).height())
                    dialog.close()

    def test_a_long_message_stays_that_high(self) -> None:
        """Qt gives a message the height of its text again whenever its layout changes."""
        self.on(screen(1920, 1080, 1.75))
        box = self.message()
        size = box.size()
        QApplication.sendEvent(box, QEvent(QEvent.LayoutRequest))
        self.settle()
        self.assertEqual(box.size(), size)
        QTest.keyClick(box, Qt.Key_Return)       # and its button still has the keyboard
        self.assertEqual((box.isVisible(), box.result()), (False, QMessageBox.Ok))

    def test_add_product_grows_with_its_text_but_not_past_the_screen(self) -> None:
        for told, grows in ((screen(1920, 1080, 1.0), True), (screen(1920, 1080, 1.75), False)):
            self.on(told)
            dialog = self.add()
            dialog.move(dialog.x(), self.told[0].bottom() - dialog.height())     # at the taskbar
            before = dialog.height()
            dialog.name.setText("Samsung 9100 PRO 2TB")                 # a longer line below
            self.settle()
            self.assertEqual(dialog.height() > before, grows)
            self.reachable(dialog, scrolls=not grows)
            self.assertTrue(dialog._ok.isEnabled())

    def test_the_keyboard_reaches_every_box_of_add_product(self) -> None:
        self.on(screen(1920, 1080, 1.75))
        dialog = self.add()
        dialog.activateWindow()
        self.settle()
        self.assertTrue(dialog.name.hasFocus())
        seen = set()
        for _ in range(20):
            QTest.keyClick(dialog.focusWidget(), Qt.Key_Tab)
            self.settle()
            now = dialog.focusWidget()
            if dialog.page.parentWidget().isAncestorOf(now):
                self.assertFalse(now.visibleRegion().isEmpty(), now)
            seen.add(now)
        self.assertTrue({dialog.url, dialog.selector, dialog.watch} <= seen)

    def test_the_backup_s_answer_makes_the_question_higher(self) -> None:
        for told, scrolls in ((screen(1920, 1080, 1.0), False), (screen(1920, 1080, 1.75), True)):
            self.on(told)
            dialog = self.delete()
            before = dialog.height()
            dialog._note("The backup could not be made: " + "C:\\a long folder" * 12, wrong=True)
            self.settle()
            self.assertEqual(dialog.height() > before, not scrolls)
            self.reachable(dialog, scrolls)

    def test_messages_answer_as_qt_s_do(self) -> None:
        for press, answer in ((Qt.Key_Escape, QMessageBox.No), (Qt.Key_Return, QMessageBox.Yes)):
            def act(box, press=press):
                box.show()
                QTest.keyClick(box, press)
                return box.result()
            with mock.patch.object(MessageBox, "exec", act):
                self.assertEqual(MessageBox.question(self.host, "Remove?", "Really?"), answer)
        shown = []
        with mock.patch.object(MessageBox, "exec", lambda box: shown.append(
                (box.icon(), box.windowTitle(), box.text(), box.parent())) or QMessageBox.Ok):
            for name in ("information", "warning", "critical"):
                getattr(MessageBox, name)(self.host, name, "text")
        self.assertEqual(shown, [(icon, name, "text", self.host) for icon, name in (
            (QMessageBox.Information, "information"), (QMessageBox.Warning, "warning"),
            (QMessageBox.Critical, "critical"))])

    def test_a_long_name_does_not_make_the_alert_question_wider_than_the_screen(self) -> None:
        got = []
        with mock.patch.object(QInputDialog, "exec", lambda d: (d.show(), self.settle(), got.append(
                (d.width(), d.findChild(QLabel).height(),
                 d.findChild(QLabel).heightForWidth(d.findChild(QLabel).width()))), 0)[-1]):
            for name in ("RTX 5070", "GIGABYTE GeForce RTX 5070 Ti AERO OC SFF 16G GDDR7 " * 5):
                widgets.ask_number(self.host, "Alert me", f"{name}\nNotify when:", 5, .5, 90, 1)
        (short, _, _), (long, high, need) = got
        self.assertLess(short, long)
        self.assertLessEqual(long, widgets.ASK_WIDTH)
        self.assertGreaterEqual(high, need)

    def test_the_app_opens_no_window_that_does_not_do_this(self) -> None:
        source = Path(dialogs.__file__).parent.parent
        for path in (source / "app.py", *(source / "ui").glob("*.py")):
            if path.name == "dialogs.py":
                continue
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"QMessageBox(\.(question|information|warning|critical))?\(",
                                path.name)
            self.assertNotRegex(text, r"class \w+\(Q(Dialog|MessageBox)\)", path.name)
            made = len(re.findall(r"= QDialog\(", text))      # "Stopping the crawl": one line
            self.assertEqual(made, 1 if path.name == "delete_data.py" else 0, path.name)


if __name__ == "__main__":
    unittest.main()
