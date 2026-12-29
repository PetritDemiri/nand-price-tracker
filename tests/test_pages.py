"""Opening a page, frame by frame: one change, from the old page to the finished new
one with its button lit, and never an old number on it.

Needs Qt: runs offscreen, and skips if PySide6 is not installed.
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import json
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import HOME, KOSOVO  # noqa: F401  sets NANDTRACK_HOME before nandtrack loads
from tests.test_ui_views import NOW, QApplication, WindowTest

if QApplication is not None:
    from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QAbstractButton, QComboBox, QScrollArea, QWidget)
    from nandtrack.config import Settings
    from nandtrack.db import Database, iso
    from nandtrack.paths import config_path
    from nandtrack.ui import pages
    from nandtrack.ui.category import CategoryView
    from nandtrack.ui.charts import PriceChart

SMALL, DEFAULT = (1040, 640), (1360, 860)
NEVER = 10 ** 8


def asked(page) -> str:
    """The method that makes a page's figures, whether at once - refresh() goes through it
    too - or in parts."""
    return "refresh_in_parts" if hasattr(page, "refresh_in_parts") else "refresh"


if QApplication is not None:
    class Film(QObject):
        """Every frame a window draws, as it was drawn. Nothing is asked of the widgets
        but where they are: asking one for its size hint also styles it, which hid
        the very fault this is here to catch."""

        def __init__(self, window) -> None:
            super().__init__()
            self.window, self.frames, self._drew = window, [], False
            QApplication.instance().installEventFilter(self)

        def stop(self) -> None:
            QApplication.instance().removeEventFilter(self)

        def eventFilter(self, watched, event) -> bool:  # noqa: N802
            kind = event.type()
            if kind == QEvent.Type.Paint and isinstance(watched, QWidget) \
                    and watched.window() is self.window:
                self._drew = True
            elif kind == QEvent.Type.UpdateRequest and watched is self.window:
                self._drew = False
                self.window.event(event)
                if self._drew:
                    self.frames.append(self.picture())
                return True
            return False

        def picture(self):
            return self.window.backingStore().paintDevice().copy()


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class PagesTest(WindowTest):
    """A window with something on every page, and a background that never waits."""

    def setUp(self) -> None:
        super().setUp()
        if QApplication.mouseButtons():      # QTest leaves it down after a double-click,
            QTest.mouseRelease(QWidget(), Qt.LeftButton)     # and nothing is prepared then
        self.assertFalse(QApplication.mouseButtons())
        self.two_shops()
        now = datetime.now(timezone.utc)
        for i in range(60):
            pid = self.product(
                f"Memorie RAM Kingston FURY Beast 32GB (2x16GB) DDR5 {5200 + i}MHz CL40 RGB", "ram",
                shop=("gjirafa50", "foleja")[i % 2], brand="Kingston", capacity_gb=32,
                form_factor="DIMM", interface="DDR5")
            self.db.insert_prices([
                (pid, iso(now - timedelta(days=9)), 900.0 + 11 * i, "gjirafa50", True),
                (pid, iso(now - timedelta(hours=2)), 1040.0 + 9 * i, "gjirafa50", i % 7 > 0)])
        self.kit = pid                       # its prices need a wider axis than most
        self.price = 12900.6
        self.db.conn.execute("DELETE FROM prices WHERE product_id = ?", (pid,))
        self.db.conn.commit()
        self.db.insert_prices([
            (pid, iso(now - timedelta(days=9)), 12900.1, "gjirafa50", True),
            (pid, iso(now - timedelta(hours=2)), self.price, "gjirafa50", True)])
        self.product("Kartelë grafike e panjohur", "unclassified", 1.0, reason="no rule placed it")
        self.db.set_watched(pid, True)
        self.db.add_alert(pid, "both", 2.0, 1000.0)
        self.settings.save()
        self.wait(pages, "SOON_MS", 1)
        self.wait(pages, "BETWEEN_MS", 0)
        self.wait(pages, "datetime", mock.Mock(now=lambda tz: now))  # no hour ends meanwhile

    def wait(self, *setting) -> None:
        patch = mock.patch.object(*setting)
        patch.start()
        self.addCleanup(patch.stop)

    def open(self, size=DEFAULT):
        main = self.window()
        main.fetcher = mock.Mock()
        main.resize(*size)
        self.addCleanup(main.pages.stop)
        return main

    def idle(self, main) -> None:
        """Until every page is ready and nothing is left to draw."""
        end = time.monotonic() + 30
        quiet = 0
        self.assertFalse(QApplication.mouseButtons())
        while quiet < 4:
            self.app.processEvents()
            busy = main.pages.styling.isActive() or (
                main.pages.preparing.isActive() and main.pages.preparing.interval() < NEVER)
            quiet = 0 if busy else quiet + 1
            self.assertLess(time.monotonic(), end, "the background work never ends")

    def difference(self, a, b) -> str:
        """Where two pictures differ, in words."""
        if a.size() != b.size():
            return f"{a.size()} and {b.size()}"
        rows = [y for y in range(a.height()) if a.copy(0, y, a.width(), 1) != b.copy(0, y, a.width(), 1)]
        return f"rows {rows[0]} to {rows[-1]} ({len(rows)})" if rows else ""

    def click(self, main, key: str) -> None:
        """Open a page by its button. Only one frame may differ from the one before."""
        self.idle(main)
        film = Film(main)
        try:
            before = film.picture()
            QTest.mouseClick(main._buttons[key], Qt.LeftButton)
            self.idle(main)
        finally:
            film.stop()
        self.assertEqual(main.pages.current(), key)
        self.assertEqual([k for k, b in main._buttons.items() if b.isChecked()], [key])
        self.assertTrue(film.frames)
        done = film.frames[-1]
        self.assertNotEqual(done, before)
        new = next(i for i, frame in enumerate(film.frames) if frame != before)
        for i, frame in enumerate(film.frames[new:]):
            self.assertEqual(self.difference(frame, done), "",
                             f"frame {i} after the click is not the finished page")
        self.not_cut(main, key)

    def not_cut(self, main, key: str) -> None:
        """Every button, tick box and drop-down is whole, on a page that is where it
        should be."""
        page = main._views[key]
        self.assertEqual(page.size(), main.stack.size())
        for w in page.findChildren(QWidget):
            whole = isinstance(w, (QAbstractButton, QComboBox)) or w is getattr(page, "count", None)
            if whole and w.isVisible() and w.objectName() != "qt_toolbar_ext_button":
                need = w.minimumSizeHint()
                self.assertTrue(w.width() >= need.width() and w.height() >= need.height(),
                                f"{w} {w.size()} needs {need}")
        for area in page.findChildren(QScrollArea):
            self.assertLessEqual(area.widget().width(), area.viewport().width())

    def check_all(self, main) -> None:
        for key in [*main._views][1:] + ["dashboard"]:
            with self.subTest(page=key):
                self.click(main, key)


class OnePictureTests(PagesTest):
    """What a click on any page draws, in both themes and at both sizes."""

    def walk(self, theme: str, size) -> None:
        self.settings.theme = theme
        with mock.patch.object(pages, "SOON_MS", NEVER):         # nothing gets prepared
            main = self.open(size)
            main.pages.styling.stop()
            with self.subTest("before it could be prepared"):
                self.check_all(main)
        main.pages.prepare_soon()
        with self.subTest("prepared"):
            self.check_all(main)
        main.apply_theme("light" if theme == "dark" else "dark")
        with self.subTest("after a theme switch"):
            self.check_all(main)
        main.resize(size[0] + 170, size[1] + 90)
        with self.subTest("after resizing"):
            self.check_all(main)
        with mock.patch.object(pages, "SOON_MS", NEVER):
            main.resize(*size)
            with self.subTest("resized a moment ago"):
                self.check_all(main)

    def test_dark_default(self) -> None:
        self.walk("dark", DEFAULT)

    def test_dark_small(self) -> None:
        self.walk("dark", SMALL)

    def test_light_default(self) -> None:
        self.walk("light", DEFAULT)

    def test_light_small(self) -> None:
        self.walk("light", SMALL)

    def test_the_first_frame_of_the_window(self) -> None:
        from nandtrack.ui.main_window import MainWindow
        for size in (DEFAULT, SMALL):
            with self.subTest(size=size), mock.patch.object(MainWindow, "_start_fetching"), \
                    mock.patch.object(pages, "SOON_MS", NEVER):
                main = MainWindow(self.db, self.settings)
                self.addCleanup(main.pages.stop)
                main.tray.hide()
                main._clock.stop()
                main.resize(*size)
                film = Film(main)
                self.addCleanup(film.stop)
                main.show()
                for _ in range(20):
                    self.app.processEvents()
                film.stop()
                for frame in film.frames:
                    self.assertEqual(self.difference(frame, film.frames[-1]), "")
                self.not_cut(main, "dashboard")

    def test_a_mover_opens_its_product_in_one_go(self) -> None:
        for size in (DEFAULT, SMALL):
            main = self.open(size)
            self.idle(main)
            shown = main._views["ram"]._selected_ids()
            other = next(int(p["id"]) for p in self.db.products(KOSOVO, "ram") if int(p["id"]) not in shown)
            film = Film(main)
            before = film.picture()
            main.dashboard.open_product.emit(other)
            self.idle(main)
            film.stop()
            self.assertEqual(main._views["ram"]._selected_ids(), [other])
            self.assertGreater(len(film.frames), 0)
            for frame in film.frames:
                if frame != before:
                    self.assertEqual(self.difference(frame, film.frames[-1]), "")


class NothingOldTests(PagesTest):
    """A page is shown as it was only if a new one would look the same."""

    def like_new(self, main, but=()) -> None:
        """Every page, as it opens, is what a window made just now shows."""
        new = self.open((main.width(), main.height()))
        for key in main._views:
            if key in but:
                continue
            with self.subTest(page=key):
                for window in (main, new):
                    window.show_view(key)
                    self.idle(window)
                    # pyqtgraph lets an axis stay up to 10 px wider than its numbers
                    # need, by what it showed before. That is not what is asked here.
                    for chart in window._views[key].findChildren(PriceChart):
                        axis = chart.plot.getAxis("left")
                        axis.textWidth, axis.picture = 0, None
                        chart.settle()
                    self.idle(window)
                self.assertEqual(self.difference(main._views[key].grab().toImage(),
                                                 new._views[key].grab().toImage()), "")

    def everything_seen(self):
        main = self.open()
        for key in main._views:
            main.show_view(key)
        self.idle(main)
        return main

    def test_nothing_is_made_twice(self) -> None:
        main = self.everything_seen()
        for page in main._views.values():
            setattr(page, asked(page), mock.Mock(side_effect=AssertionError))
        for key in [*main._views] * 2:
            main.show_view(key)
            self.idle(main)

    def test_ready_before_the_first_click(self) -> None:
        main = self.open()
        self.idle(main)
        for page in main._views.values():
            setattr(page, asked(page), mock.Mock(side_effect=AssertionError))
        with mock.patch.object(pages, "settle", side_effect=AssertionError):
            for key in main._views:
                main.show_view(key)

    def test_one_small_step_at_a_time(self) -> None:
        with mock.patch.object(pages, "SOON_MS", NEVER), mock.patch.object(pages, "STEP_MS", 0):
            main = self.open()
            while main.pages.unstyled:
                self.app.processEvents()
            made = []
            for key, page in main._views.items():
                how = asked(page)
                setattr(page, how, mock.Mock(side_effect=lambda k=key, do=getattr(page, how):
                                             (made.append(k), do())[1]))
            steps = 0
            while main.pages._do_next():
                steps += 1
                self.assertLess(steps, 400)
                self.assertLessEqual(len(made), steps)
                if steps == 1:
                    self.assertEqual(made, ["ram"])
            self.assertEqual(sorted(made), sorted(set(main._views) - {"dashboard"}))
            self.assertGreaterEqual(steps, 10 * len(made), "read, filled, laid out and drawn in turns")

    def test_the_window_has_a_turn_between_two_steps(self) -> None:
        with mock.patch.object(pages, "SOON_MS", NEVER), mock.patch.object(pages, "BETWEEN_MS", 7):
            main = self.open()
            while main.pages.styling.isActive():
                self.app.processEvents()
            with mock.patch.object(main.pages, "_do_next", wraps=main.pages._do_next) as step, \
                    mock.patch.object(pages, "SOON_MS", 0):
                main.pages._step()
            self.assertEqual(step.call_count, 1)
            self.assertEqual((main.pages.preparing.isActive(), main.pages.preparing.interval()),
                             (True, 7))

    def test_it_waits_while_a_mouse_button_is_down(self) -> None:
        with mock.patch.object(pages, "SOON_MS", NEVER):
            main = self.open()
            while main.pages.styling.isActive():
                self.app.processEvents()
            with mock.patch.object(pages.QApplication, "mouseButtons",
                                   return_value=Qt.LeftButton), \
                 mock.patch.object(pages, "SOON_MS", 0), \
                 mock.patch.object(pages.Pages, "_do_next", side_effect=AssertionError):
                main.pages._step()
            self.assertTrue(main.pages.preparing.isActive())

    def test_it_waits_while_you_type_scroll_or_click(self) -> None:
        main = self.open()
        self.idle(main)
        while main.pages.styling.isActive():
            self.app.processEvents()
        window, at = main.windowHandle(), QPointF(5, 5)
        with mock.patch.object(pages, "SOON_MS", 60_000), \
                mock.patch.object(pages.QApplication, "mouseButtons", return_value=Qt.NoButton), \
                mock.patch.object(main.pages, "_do_next", return_value=False) as step:
            for event in (QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Shift, Qt.ShiftModifier),
                          QWheelEvent(at, at, QPoint(), QPoint(0, 120), Qt.NoButton,
                                      Qt.NoModifier, Qt.NoScrollPhase, False),
                          QMouseEvent(QEvent.Type.MouseButtonPress, at, at, Qt.LeftButton,
                                      Qt.LeftButton, Qt.NoModifier),
                          QMouseEvent(QEvent.Type.MouseButtonRelease, at, at, Qt.LeftButton,
                                      Qt.NoButton, Qt.NoModifier)):
                main.pages._last_input = time.monotonic() - 3600
                main.pages._step()
                self.assertEqual(step.call_count, 1, event.type())
                step.reset_mock()
                self.app.sendEvent(window, event)
                main.pages._step()
                step.assert_not_called()
                self.assertTrue(main.pages.preparing.isActive())        # but it comes back

    def test_it_waits_while_a_list_is_open(self) -> None:
        main = self.open()
        self.idle(main)
        with mock.patch.object(pages.QApplication, "activePopupWidget", return_value=main), \
                mock.patch.object(pages, "SOON_MS", 0), \
                mock.patch.object(main.pages, "_do_next") as step:
            main.pages._step()
        step.assert_not_called()

    def test_after_a_crawl(self) -> None:
        main = self.everything_seen()
        crawler = Database(self.db.path)
        self.addCleanup(crawler.close)
        for shop in ("gjirafa50", "foleja"):
            stamp = iso(datetime.now(timezone.utc))
            crawl = crawler.start_crawl(shop, "daily", stamp, "{}")
            crawler.insert_prices([(int(p["id"]), stamp, 777.0, shop, True)
                                   for p in crawler.products(KOSOVO) if p["shop"] == shop])
            crawler.end_crawl(crawl, "done", True, stamp, "{}")
        main._on_catalog_changed()
        self.like_new(main)

    def test_a_write_nobody_mentions(self) -> None:
        """The database itself says so, also between two signals of a crawl."""
        main = self.everything_seen()
        crawler = Database(self.db.path)
        self.addCleanup(crawler.close)
        with mock.patch.object(pages, "SOON_MS", NEVER):
            for hours, (db, price) in enumerate(((crawler, 4.0), (self.db, 2.0))):
                with self.subTest("another connection" if db is crawler else "its own"):
                    stamp = iso(datetime.now(timezone.utc) + timedelta(hours=hours))
                    db.insert_prices([(self.kit, stamp, price, "gjirafa50", True)])
                    main.show_view("ram")
                    self.assertIn(price, [s.current for s in main._views["ram"]._stats])
                    main.show_view("dashboard")
                    self.assertIn(f"\u20ac{price:.0f}\u00a0", main.dashboard._cards["ram"].foot.text())

    def test_a_setting_nobody_mentions(self) -> None:
        stamp = self.open().pages.stamp
        for name, value in (("currency", "USD"), ("default_chart_mode", "percent"),
                            ("log_scale", True), ("in_stock_only", True), ("index_provider", "x"),
                            ("discovery", not self.settings.discovery), ("shops", {})):
            before = stamp()
            setattr(self.settings, name, value)
            self.assertNotEqual(stamp(), before, name)

    def test_after_a_check_that_found_the_same_price(self) -> None:
        main = self.everything_seen()
        main.show_view("dashboard")
        said = main.dashboard.subtitle.text()
        self.db.insert_prices([(self.kit, iso(datetime.now(timezone.utc) + timedelta(hours=30)),
                                self.price, "gjirafa50", True)])
        main._on_cycle([], "", "")
        self.assertNotEqual(main.dashboard.subtitle.text(), said, "it is on screen")
        self.like_new(main)

    def test_after_a_review_decision(self) -> None:
        main = self.everything_seen()
        main.show_view("review")
        main.review.table.selectRow(0)
        main.review._assign()                               # to the first category
        self.like_new(main)
        self.assertEqual(main._views["ram"].model.rowCount(), 61)

    def test_after_a_theme_switch(self) -> None:
        for shown in ("dashboard", "settings"):
            main = self.everything_seen()
            main.show_view(shown)
            main.apply_theme("light" if self.settings.theme == "dark" else "dark")
            self.like_new(main)

    def test_after_settings_change(self) -> None:
        main = self.everything_seen()
        main.show_view("settings")
        view = main.settings_view
        view.currency.setCurrentIndex(view.currency.findData("GBP"))
        view.chart_mode.setCurrentIndex(view.chart_mode.findData("percent"))
        self.like_new(main)
        self.assertIn("\u00a3", main._views["ram"].summary.text())

    def test_a_choice_undone_on_another_page(self) -> None:
        """The settings are back to what they were, and the first page is not."""
        main = self.everything_seen()
        main.show_view("ram")
        main._views["ram"].in_stock.setChecked(True)
        main.show_view("gpu")
        main._views["gpu"].in_stock.setChecked(False)
        main.show_view("ram")
        self.assertFalse(main._views["ram"].in_stock.isChecked())
        main.show_view("gpu")
        main._views["gpu"].log_toggle.setChecked(True)
        main.show_view("ram")
        self.assertTrue(main._views["ram"].log_toggle.isChecked())
        self.like_new(main, but=("settings",))

    def test_stars_and_alerts_show_everywhere(self) -> None:
        main = self.everything_seen()
        main.show_view("ram")
        view = main._views["ram"]
        self.idle(main)
        with mock.patch.object(pages, "SOON_MS", NEVER - 1):
            main.pages.preparing.stop()
            view._on_cell_clicked(view.model.index(30, 0))
            self.assertTrue(main.pages.preparing.isActive(), "the others are made ready")
        view._select_rows([4])
        with mock.patch("nandtrack.ui.category.ask_number", return_value=(3.0, True)):
            view._create_alert()
        main.show_view("watchlist")
        self.assertEqual(main._views["watchlist"].model.rowCount(), 2)
        main.show_view("settings")
        self.assertEqual(main.settings_view.alerts_table.rowCount(), 2)

    def test_the_hour_moves_what_a_week_ago_means(self) -> None:
        main = self.everything_seen()
        self.assertEqual(main.pages.stamp(), main.pages.stamp())
        later = datetime.now(timezone.utc) + timedelta(hours=1)
        with mock.patch.object(pages, "datetime", mock.Mock(now=lambda tz: later)):
            self.assertNotEqual(main.pages.stamp(), main.pages._made["ram"])

    def test_back_from_the_tray_and_the_taskbar(self) -> None:
        main = self.everything_seen()
        for away, back in ((main.hide, main.restore), (main.showMinimized, main.restore)):
            main.show_view("ram")
            view = main._views["ram"]
            away()
            self.app.processEvents()
            price = 2.0 + len(self.db.export_rows([self.kit]))
            self.db.insert_prices([(self.kit, iso(datetime.now(timezone.utc) + timedelta(
                hours=price)), price, "gjirafa50", True)])
            with mock.patch.object(CategoryView, "refresh_in_parts", side_effect=AssertionError):
                main._on_catalog_changed()                  # nobody is looking
                self.app.processEvents()
            self.assertGreaterEqual(main.pages.preparing.interval(), pages.OUT_OF_SIGHT_MS)
            back()
            self.app.processEvents()
            self.assertEqual(main.pages.current(), "ram", "it is where you left it")
            self.assertIn(price, [s.current for s in view._stats])
            self.assertLess(main.pages.preparing.interval(), pages.OUT_OF_SIGHT_MS)

    def test_after_quitting_it_leaves_the_database_alone(self) -> None:
        main = self.everything_seen()
        main._quitting = True
        main.close()
        main.pages.touched()
        self.assertFalse(main.pages.preparing.isActive() or main.pages.styling.isActive())
        for _ in range(10):
            self.app.processEvents()
        self.assertIsNone(self.db._local.conn)


class StartPageTests(PagesTest):
    def test_it_always_starts_on_the_dashboard(self) -> None:
        main = self.open()
        self.assertEqual(main.pages.current(), "dashboard")
        for key in ("nvme_ssd", "settings"):
            main.show_view(key)
            main.settings.save()
            self.settings = Settings.load()
            again = self.open()
            self.assertEqual(again.pages.current(), "dashboard")
            self.assertTrue(again._buttons["dashboard"].isChecked())

    def test_a_page_an_earlier_version_kept_is_not_opened(self) -> None:
        kept = json.loads(config_path().read_text(encoding="utf-8"))
        config_path().write_text(json.dumps({**kept, "last_view": "nvme_ssd", "currency": "USD"}),
                                 encoding="utf-8")
        self.settings = Settings.load()
        self.assertEqual(self.settings.currency, "USD")
        self.assertEqual(self.open().pages.current(), "dashboard")
        self.settings.save()
        self.assertNotIn("last_view", json.loads(config_path().read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
