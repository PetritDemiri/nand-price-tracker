"""The window is whole on the screen: when it opens, and when it comes back from the tray,
whatever the screen's size and scaling. On a screen too small for the pages, they scroll,
and the status line with Check now stays in sight.

Needs Qt: runs offscreen, and skips if PySide6 is not installed.
"""

from __future__ import annotations

import unittest
from unittest import mock

from tests.test_ui_views import WindowTest

try:
    from PySide6.QtCore import QPoint, QRect, QSize, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QPushButton, QScrollArea,
                                   QWidget)
    from nandtrack.ui.place import SMALLEST, WANTED, fit, room, smallest
except ImportError:                              # pragma: no cover
    QApplication = None

SCALES = (1.0, 1.25, 1.5, 1.75, 2.0)
SIZES = ((1366, 768), (1600, 900), (1920, 1080), (1920, 1200), (2560, 1440), (3840, 2160))
TITLE, TASKBAR = 31, 48


def screen(width: int, height: int, scale: float, taskbar: str = "bottom") -> tuple:
    """What the window is told of a screen: its free area, the title bar, the scaling."""
    w, h = round(width / scale), round(height / scale)
    free = {"bottom": (0, 0, w, h - TASKBAR), "top": (0, TASKBAR, w, h - TASKBAR),
            "left": (TASKBAR, 0, w - TASKBAR, h), "hidden": (0, 0, w, h),
            "second": (w, -100, w, h - TASKBAR)}[taskbar]
    return QRect(*free), TITLE, scale


def outside(window: "QRect", free: "QRect") -> list:
    """How far a window with its title bar and outline sticks out, on each side."""
    whole = window.adjusted(-1, -TITLE, 1, 1)
    return [max(0, d) for d in (free.left() - whole.left(), free.top() - whole.top(),
                                whole.right() - free.right(), whole.bottom() - free.bottom())]


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class FitTests(unittest.TestCase):
    def test_it_opens_whole_and_centred_on_any_screen(self) -> None:
        for size in SIZES:
            for scale in SCALES:
                for taskbar in ("bottom", "top", "left", "hidden", "second"):
                    with self.subTest(size=size, scale=scale, taskbar=taskbar):
                        free, title, _ = screen(*size, scale, taskbar)
                        got = fit(free, title, WANTED)
                        self.assertEqual(outside(got, free), [0, 0, 0, 0])
                        space = room(free, title)
                        self.assertEqual(got.size(), WANTED.boundedTo(space.size()))
                        for a, b in ((got.left() - space.left(), space.right() - got.right()),
                                     (got.top() - space.top(), space.bottom() - got.bottom())):
                            self.assertLessEqual(abs(a - b), 1)
                        low = smallest(free, title)
                        self.assertEqual(low, SMALLEST.boundedTo(got.size()))

    def test_where_it_fits_it_is_1360_by_860(self) -> None:
        for size, scale in (((1920, 1080), 1.0), ((2560, 1440), 1.5), ((3840, 2160), 2.0)):
            free, title, _ = screen(*size, scale)
            self.assertEqual(fit(free, title, WANTED).size(), QSize(1360, 860))
        free, title, _ = screen(1920, 1080, 1.25)               # 1536x864: too low
        self.assertEqual(fit(free, title, WANTED).width(), 1360)
        self.assertLess(fit(free, title, WANTED).height(), 860)

    def test_one_that_has_a_place_moves_only_as_far_as_it_sticks_out(self) -> None:
        free, title, _ = screen(1920, 1080, 1.0)
        for at, to in (((300, 100), (300, 100)), ((-50, 100), (1, 100)), ((300, 5), (300, 31)),
                       ((900, 100), (559, 100)), ((300, 700), (300, 171)), ((0, 100), (0, 100)),
                       ((-1920, 100), (1, 100))):
            self.assertEqual(fit(free, title, WANTED, QPoint(*at)).topLeft(), QPoint(*to), at)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class WindowFitTests(WindowTest):
    def setUp(self) -> None:
        super().setUp()
        self.two_shops()
        for i in range(30):
            self.product(f"Memorie e panjohur {i}", "unclassified", 5.0 + i, reason="no rule")
        self.on(screen(1920, 1080, 1.0))

    def on(self, told: tuple) -> None:
        """Put the window on another screen, or the same with another scaling."""
        from nandtrack.ui.main_window import MainWindow
        if getattr(self, "patch", None):
            self.patch.stop()
        else:
            self.addCleanup(lambda: self.patch.stop())
        # Not at 0, 0: there, Qt's offscreen platform moves windows itself, for its own frame.
        told = self.told = told[0].translated(100, 100), *told[1:]
        self.patch = mock.patch.object(MainWindow, "_room", lambda _window: told)
        self.patch.start()

    def settle(self) -> None:
        for _ in range(8):
            self.app.processEvents()

    def whole(self, main) -> None:
        """All of it is on the screen, down to the status line and its button."""
        self.settle()
        self.assertEqual(outside(main.geometry(), self.told[0]), [0, 0, 0, 0], main.geometry())
        self.assertTrue(QRect(QPoint(), room(*self.told[:2]).size()).contains(
            QRect(QPoint(), main.minimumSize())), main.minimumSize())
        check = next(b for b in main.status_strip.findChildren(QPushButton)
                     if b.text() == "Check now")
        for part in (main.status_strip, check):
            at = QRect(part.mapTo(main, QPoint()), part.size())
            self.assertTrue(part.isVisible() and main.rect().contains(at), (part, at))
            self.assertGreaterEqual(part.height(), part.minimumSizeHint().height())

    def test_it_opens_whole_on_every_screen(self) -> None:
        for size, scale in (((1920, 1080), 1.0), ((1920, 1080), 1.25), ((1920, 1080), 1.5),
                            ((1920, 1080), 1.75), ((1366, 768), 1.0), ((1366, 768), 1.25)):
            with self.subTest(size=size, scale=scale):
                self.on(screen(*size, scale))
                main = self.window()
                self.whole(main)
                self.assertEqual(main.geometry(), fit(*self.told[:2], WANTED))
                main.close()

    def test_on_the_real_screen_of_the_tests(self) -> None:
        """Not told anything: what Qt itself says of the screen."""
        self.patch.stop()
        main = self.window()
        self.patch.start()
        free, title = main.screen().availableGeometry(), main.windowHandle().frameMargins().top()
        self.assertEqual(free, QRect(0, 0, 1920, 1032))
        self.assertEqual(main.geometry(), fit(free, title, WANTED))
        self.assertEqual(main.geometry().center().x(), free.center().x())

    def test_every_page_can_be_reached_and_read_on_a_small_screen(self) -> None:
        for size, scale, across in (((1920, 1080), 1.75, True), ((1366, 768), 1.25, True),
                                    ((1366, 768), 1.5, False)):
            self.on(screen(*size, scale))
            main = self.window()
            for key, page in main._views.items():
                with self.subTest(size=size, scale=scale, page=key):
                    button = main._buttons[key]
                    rail = button.parentWidget().parentWidget().parentWidget()
                    self.assertIsInstance(rail, QScrollArea)
                    rail.ensureWidgetVisible(button)
                    self.assertTrue(button.visibleRegion().contains(button.rect().center()))
                    main.show_view(key)
                    self.settle()
                    self.whole(main)
                    self.assertEqual(page.size(), main.stack.size())
                    area = page.findChild(QScrollArea)
                    inside, view = area.widget(), area.viewport()
                    self.assertGreaterEqual(inside.height(), inside.minimumSizeHint().height())
                    self.assertEqual(area.verticalScrollBar().maximum(),
                                     max(0, inside.height() - view.height()))
                    if across:                   # no need to scroll sideways
                        self.assertLessEqual(inside.width(), view.width())
                    for w in inside.findChildren(QWidget):
                        if isinstance(w, (QAbstractButton, QComboBox)) and w.isVisible():
                            need = w.minimumSizeHint()
                            self.assertTrue(w.width() >= need.width()
                                            and w.height() >= need.height(), w)
            main.close()

    def test_nothing_scrolls_at_the_usual_sizes(self) -> None:
        main = self.window()
        for size in ((1360, 860), (1040, 640)):
            main.resize(*size)
            for key in ("ram", "gpu", "watchlist", "review"):
                main.show_view(key)
                self.settle()
                area = main._views[key].scroll
                for bar in (area.verticalScrollBar(), area.horizontalScrollBar()):
                    self.assertEqual(bar.maximum(), 0, (size, key))

    def test_back_from_the_tray_it_fits_the_screen_of_now(self) -> None:
        main = self.window()
        self.whole(main)
        for told in (screen(1920, 1080, 1.5), screen(1366, 768, 1.25), screen(1920, 1080, 1.75),
                     screen(1920, 1080, 1.0, "second")):
            main.hide()
            self.on(told)
            main.restore()
            self.whole(main)
            self.assertEqual(main.geometry(), fit(*self.told[:2], WANTED))     # its own size
        self.assertEqual((main.size(), main.minimumSize()), (WANTED, SMALLEST))

    def test_what_windows_made_of_its_size_for_new_scaling_is_not_your_choice(self) -> None:
        main = self.window()
        for in_sight in (False, True):
            with self.subTest(in_sight=in_sight):
                main.setVisible(in_sight)
                self.on(screen(1920, 1080, 1.5))
                main.setMinimumSize(100, 100)
                main.resize(907, 573)            # 1360x860 pixels at 150 %
                main.hide()
                main.restore()
                self.whole(main)
                main.hide()
                self.on(screen(1920, 1080, 1.0))
                main.restore()
                self.assertEqual(main.geometry(), fit(*self.told[:2], WANTED))

    def test_scaling_windows_tells_it_of_only_as_it_shows(self) -> None:
        """Its title bar grew after it was fitted, and the status line went behind the taskbar."""
        for title, shrunk in ((20, 0), (TITLE, 13)):   # an old title bar; a size of Windows' own
            main = self.window()
            main.hide()
            free, _, scale = screen(1920, 1080, 1.75)
            self.on((free, title, scale))
            main.restore()
            self.told = self.told[0], TITLE, scale
            self.assertEqual(sum(outside(main.geometry(), self.told[0])) > 0, title != TITLE)
            main.setMinimumSize(100, 100)
            main.resize(main.width() - shrunk, main.height())
            self.patch.stop()
            told = self.told
            self.patch = mock.patch.object(type(main), "_room", lambda _window: told)
            self.patch.start()
            self.whole(main)
            self.assertEqual(main.geometry(), fit(*self.told[:2], WANTED))
            main.hide()
            self.on(screen(1920, 1080, 1.0))         # and that is not taken for your choice
            main.restore()
            self.assertEqual(main.geometry(), fit(*self.told[:2], WANTED))
            main.close()

    def test_a_size_you_give_it_as_it_opens_stays(self) -> None:
        main = self.window()
        for _ in range(2):                           # opened, then back from the tray
            main.resize(1200, 700)
            QTest.qWait(400)
            self.assertEqual(main.size(), QSize(1200, 700))
            main.hide()
            main.restore()

    def test_the_status_line_has_all_the_room_there_is(self) -> None:
        """Only as wide as its text, it cut it off once other scaling made the text wider."""
        main = self.window()
        self.settle()
        text, check = main.status_text, main.flash_text
        self.assertGreater(text.width(), text.sizeHint().width() + 300)
        main.flash("Saved")
        self.settle()
        self.assertEqual(check.width(), check.sizeHint().width())
        self.assertLessEqual(text.geometry().right(), check.geometry().left())

    def test_the_dashboard_never_scrolls_sideways_for_a_few_pixels(self) -> None:
        """At 150 % the two panels side by side needed 9 pixels more than there were."""
        main = self.window()
        main.setMinimumSize(100, 100)
        area, seen = main.dashboard.scroll, set()
        for width in range(1090, 1364, 7):
            main.resize(width, 650)
            self.settle()
            self.assertEqual(area.horizontalScrollBar().maximum(), 0, width)
            seen.add(main.dashboard.middle.direction())
        self.assertEqual(len(seen), 2)               # both ways were tried

    def test_your_own_size_and_place_come_back(self) -> None:
        main = self.window()
        main.setGeometry(150, 140, 1500, 700)
        main.hide()
        main.restore()
        self.assertEqual(main.geometry(), QRect(150, 140, 1500, 700))
        main.hide()
        self.on(screen(1920, 1080, 1.75))        # too small for it
        main.restore()
        self.whole(main)
        main.hide()
        self.on(screen(1920, 1080, 1.0))
        main.restore()
        self.assertEqual(main.size(), QSize(1500, 700))
        self.whole(main)

    def test_put_partly_off_the_screen_it_comes_back_whole(self) -> None:
        main = self.window()
        main.move(1500, 600)
        main.hide()
        main.restore()
        self.whole(main)
        self.assertEqual(main.size(), WANTED)

    def test_maximised_it_is_left_to_windows(self) -> None:
        main = self.window()
        main.showMaximized()
        self.settle()
        main.hide()
        self.on(screen(1366, 768, 1.25))
        with mock.patch.object(main, "setGeometry") as moved:
            main.restore()
            self.settle()
            self.assertTrue(main.isMaximized())
        moved.assert_not_called()
        # A window's minimum is Windows' for a maximised one too: it would stick out.
        self.assertEqual(main.minimumSize(), smallest(*self.told[:2]))
        main.showNormal()                        # and then it needs a place on this screen
        self.whole(main)

    def test_from_the_taskbar_it_moves_only_for_another_screen(self) -> None:
        main = self.window()
        main.move(1200, 300)                     # you put it there, partly off the screen
        self.assertGreater(outside(main.geometry(), self.told[0])[2], 400)
        for _ in range(2):
            main.showMinimized()
            self.settle()
            main.showNormal()
            self.settle()
            self.assertGreater(outside(main.geometry(), self.told[0])[2], 400)
        main.showMinimized()
        self.on(screen(1920, 1080, 1.5))
        main.showNormal()
        self.whole(main)

    def test_a_screen_that_gets_smaller_lowers_the_minimum_at_once(self) -> None:
        main = self.window()
        self.assertEqual(main.minimumSize(), SMALLEST)
        self.on(screen(1920, 1080, 1.75))
        main.screen().availableGeometryChanged.emit(self.told[0])
        self.assertEqual(main.minimumSize(), smallest(*self.told[:2]))

    def test_the_banner_leaves_the_status_line_in_sight(self) -> None:
        self.on(screen(1920, 1080, 1.75))
        main = self.window()
        main.banner.show()
        main.show_view("gpu")
        self.whole(main)
        self.assertGreater(main._views["gpu"].scroll.verticalScrollBar().maximum(), 0)


if __name__ == "__main__":
    unittest.main()
