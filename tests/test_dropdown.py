"""How a drop-down's list opens: out of sight until it is painted, then faded in and slid
into its place, and ready for clicks, keys and the wheel all the while.

Offscreen there is nothing to see: that no frame flashes was recorded on a real screen."""

from __future__ import annotations

import os
import time
import unittest
from unittest import mock

from tests import HOME as _HOME  # noqa: F401  (sets NANDTRACK_HOME)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
    from PySide6.QtGui import QCursor, QGuiApplication, QMouseEvent, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget
    from nandtrack.ui import widgets
    from nandtrack.ui.theme import stylesheet, use_own_style
    from nandtrack.ui.widgets import DropDown
except ImportError:                              # pragma: no cover
    QApplication, QObject = None, object


class Seen(QObject):
    """What the list is like each time it is shown or painted."""

    def __init__(self, popup) -> None:
        super().__init__(popup)
        self.popup, self.at = popup, []
        popup.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if event.type() in (QEvent.Show, QEvent.Paint):
            self.at.append((event.type(), self.popup.windowOpacity()))
        return False


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class DropDownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        use_own_style(self.app)
        self.moving = self.patched(widgets, "animations_on", return_value=True)
        self.mouse = self.patched(QCursor, "pos", return_value=QPoint(3, 3))
        self.page = QWidget()
        self.page.setStyleSheet(stylesheet("dark"))
        self.page.resize(400, 300)
        self.box = DropDown(self.page)
        self.box.addItems([f"entry {i}" for i in range(40)])
        self.box.setMaxVisibleItems(6)
        self.box.setCurrentIndex(2)
        self.box.setGeometry(20, 20, 160, 31)
        self.page.show()
        self.app.processEvents()
        self.popup, self.view = self.box.view().window(), self.box.view()
        self.clock = self.box._opening._clock
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.box.hidePopup)

    def patched(self, where, name: str, **how):
        patch = mock.patch.object(where, name, **how)
        self.addCleanup(patch.stop)
        return patch.start()

    def home(self) -> "QPoint":
        return self.box.mapToGlobal(QPoint(0, self.box.height() - 1))

    def wait(self, done) -> None:
        end = time.monotonic() + 5
        while not done() and time.monotonic() < end:
            self.app.processEvents()
        self.assertTrue(done())

    def whole(self) -> bool:
        return self.popup.windowOpacity() > 0.99 and self.clock.state() == self.clock.State.Stopped

    def held(self) -> None:
        """Opened, with its clock stopped by hand at the start."""
        self.box.showPopup()
        self.wait(lambda: self.clock.state() == self.clock.State.Running)
        self.clock.pause()

    def at(self, ms: int) -> tuple:
        self.clock.setCurrentTime(ms)
        return self.popup.windowOpacity(), self.popup.y() - self.home().y()

    # -- what it looks like -------------------------------------------------

    def test_it_is_out_of_sight_until_it_is_painted(self) -> None:
        for turn in range(2):                            # the second is on show as it was left
            with self.subTest(turn=turn):
                seen = Seen(self.popup)
                self.box.showPopup()
                self.assertTrue(self.popup.isVisible())
                self.assertEqual(self.popup.windowOpacity(), 0)
                self.assertEqual(self.clock.state(), self.clock.State.Stopped)
                self.wait(lambda: self.clock.state() == self.clock.State.Running)
                self.assertEqual([kind for kind, _ in seen.at[:2]], [QEvent.Show, QEvent.Paint])
                self.assertEqual([opacity for _, opacity in seen.at[:2]], [0, 0])
                self.wait(self.whole)
                self.box.hidePopup()

    def test_it_fades_in_and_slides_down_and_slows_down(self) -> None:
        self.held()
        self.assertEqual(self.clock.duration(), 150)
        self.assertEqual(self.at(0), (0, -10))
        self.assertAlmostEqual(self.at(37)[0], 0.5, delta=0.02)
        self.assertGreater(self.at(75)[0], 0.99)
        ways = [self.at(ms)[1] for ms in range(0, 151, 5)]
        self.assertEqual(ways, sorted(ways))
        self.assertGreater(ways[len(ways) // 2] - ways[0], 8)      # most of it in the first half
        self.assertEqual((ways[0], ways[-1]), (-10, 0))

    def test_opening_upwards_it_slides_upwards(self) -> None:
        screen = self.page.screen().availableGeometry()
        self.page.move(screen.left() + 50, screen.bottom() - 60)
        self.app.processEvents()
        self.held()
        top = self.box.mapToGlobal(QPoint()).y()
        ways = [self.at(ms)[1] + self.home().y() + self.popup.height() - top
                for ms in range(0, 151, 5)]
        self.assertEqual(ways, sorted(ways, reverse=True))
        self.assertEqual(ways[0] - ways[-1], 10)
        self.assertLessEqual(abs(ways[-1]), 1)                     # its foot on the box

    def test_it_never_stays_unseen(self) -> None:
        self.box.showPopup()
        self.box._opening._painted = True                          # as if nothing were
        self.wait(self.whole)

    def test_closed_in_the_middle_the_next_one_is_right(self) -> None:
        for ms in (None, 0, 30, 100):                              # None: before it began
            with self.subTest(ms=ms):
                if ms is None:
                    self.box.showPopup()
                else:
                    self.held()
                    self.at(ms)
                self.box.hidePopup()
                self.assertFalse(self.popup.isVisible())           # at once
                self.assertFalse(self.box._opening.running())
                self.box.showPopup()
                self.assertEqual(self.popup.windowOpacity(), 0)
                self.wait(self.whole)
                self.assertEqual(self.popup.pos(), self.home())
                self.box.hidePopup()
                self.held()                                        # and then without
                self.at(30)
                self.box.hidePopup()
                self.moving.return_value = False
                self.box.showPopup()
                self.assertEqual((self.popup.windowOpacity(), self.popup.pos()), (1, self.home()))
                self.box.hidePopup()
                self.moving.return_value = True

    def test_without_animations_it_is_there_at_once(self) -> None:
        self.moving.return_value = False
        self.box.showPopup()
        for _ in range(3):
            self.assertEqual((self.popup.windowOpacity(), self.popup.pos()), (1, self.home()))
            self.assertFalse(self.box._opening.running())
            self.app.processEvents()

    def test_windows_is_asked_each_time(self) -> None:
        mock.patch.stopall()
        off = set()

        def answer(what, _zero, out, _flags) -> int:
            out._obj.value = what not in off
            return 1
        windows = mock.Mock()
        windows.user32.SystemParametersInfoW.side_effect = answer
        ask = type(self).real_animations_on
        with mock.patch.object(widgets.ctypes, "windll", windows, create=True), \
                mock.patch.object(QGuiApplication, "platformName", return_value="windows"):
            self.assertTrue(ask())
            for effect in (0x103E, 0x1042, 0x1004):
                off.add(effect)
                self.assertFalse(ask(), hex(effect))
                off.clear()
            self.assertTrue(ask())

    # -- what it does --------------------------------------------------------

    def middle(self, row: int) -> "QPoint":
        return self.view.visualRect(self.box.model().index(row, 0)).center()

    def test_an_entry_can_be_clicked_from_the_first_moment(self) -> None:
        for begun in (False, True):
            with self.subTest(begun=begun):
                self.box.setCurrentIndex(2)
                self.held() if begun else self.box.showPopup()
                # Out of the box's reach: the mouse comes from the box, over the first entries.
                for row in (3, 4):
                    QTest.mouseMove(self.view.viewport(), self.middle(row))
                QTest.mouseClick(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, self.middle(4))
                self.assertEqual(self.box.currentIndex(), 4)
                self.assertFalse(self.popup.isVisible())

    def test_the_keys_work_from_the_first_moment(self) -> None:
        self.box.showPopup()
        for key in (Qt.Key_Down, Qt.Key_Down, Qt.Key_Return):
            QTest.keyClick(self.view, key)
        self.assertEqual(self.box.currentIndex(), 4)
        self.assertFalse(self.popup.isVisible())
        self.box.showPopup()
        QTest.keyClick(self.view, Qt.Key_Up)
        QTest.keyClick(self.view, Qt.Key_Escape)
        self.assertEqual(self.box.currentIndex(), 4)
        self.assertFalse(self.popup.isVisible())

    def test_the_wheel_scrolls_it_from_the_first_moment(self) -> None:
        self.box.showPopup()
        bar, middle = self.view.verticalScrollBar(), QPointF(self.view.viewport().rect().center())
        start = bar.value()
        self.app.sendEvent(self.view.viewport(), QWheelEvent(
            middle, QPointF(self.view.viewport().mapToGlobal(middle.toPoint())), QPoint(),
            QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
        self.assertGreater(bar.value(), start)

    def mouse_at(self, kind, spot: "QPoint") -> None:
        """What Windows sends the list for the mouse at this spot of the screen."""
        button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
        port = self.view.viewport()
        self.app.sendEvent(port, QMouseEvent(
            kind, QPointF(port.mapFromGlobal(spot)), QPointF(spot), button,
            Qt.NoButton if kind == QEvent.MouseButtonRelease else button, Qt.NoModifier))

    def test_a_mouse_at_rest_picks_nothing_as_the_list_moves_under_it(self) -> None:
        spot = self.home() + QPoint(40, 60)
        self.mouse.return_value = spot
        self.held()
        for ms in (0, 30, 150):                          # Windows tells of it at every step
            self.at(ms)
            self.mouse_at(QEvent.MouseMove, spot)
            self.assertEqual(self.view.currentIndex().row(), 2)
        self.mouse_at(QEvent.MouseMove, spot + QPoint(0, 9))         # but moved, it does
        self.assertNotEqual(self.view.currentIndex().row(), 2)

    def test_on_the_box_the_mouse_does_what_it_does_on_the_box(self) -> None:
        spot = self.home() - QPoint(-40, 4)               # under the list for its first frames
        self.held()
        self.at(5)
        self.assertTrue(self.popup.geometry().contains(spot))
        for kind in (QEvent.MouseMove, QEvent.MouseButtonRelease):    # let go after opening it
            self.mouse_at(kind, spot)
            self.assertEqual(self.view.currentIndex().row(), 2)
            self.assertTrue(self.popup.isVisible())
        self.mouse_at(QEvent.MouseButtonPress, spot)      # a second press closes it
        self.assertFalse(self.popup.isVisible())
        self.assertEqual(self.box.currentIndex(), 2)


if QApplication is not None:
    DropDownTests.real_animations_on = staticmethod(widgets.animations_on)


if __name__ == "__main__":
    unittest.main()
