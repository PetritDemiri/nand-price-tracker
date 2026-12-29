"""The switch between countries, "Show in euro", and what they must leave alone.

Two countries' shops are switched on, one of them made up (tests/test_countries.py), in a
window nobody sees. That a page comes up finished, in one frame, is measured as in
test_pages.py.

Offline. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import re
import tempfile
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import analytics, countries, scrape  # noqa: E402
from nandtrack.catalog import CATEGORY_ORDER  # noqa: E402
from nandtrack.config import Settings  # noqa: E402
from tests.test_countries import NOW, SKOPJE, TwoCountries, _all_items  # noqa: E402
from tests.test_ui_views import QApplication, WindowTest  # noqa: E402

if QApplication is not None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLabel, QPushButton, QWidget

    from nandtrack.ui import pages
    from nandtrack.ui.category import PRICE_COLUMN
    from nandtrack.ui.theme import palette
    from tests.test_pages import DEFAULT, NEVER, Film

FIRST, OTHER = "XK", "MK"
SHOPS = ("gjirafa50", "foleja", SKOPJE)


class ChosenTests(TwoCountries):
    """What Settings makes of it."""

    def settings(self, *shops, **more) -> Settings:
        settings = Settings(**more)
        for shop in shops:
            settings.track(shop, True)
        return settings

    def test_a_country_is_shown_while_one_of_its_shops_is_on(self) -> None:
        for shops, shown in (((), (FIRST,)), (("foleja",), (FIRST,)), ((SKOPJE,), (OTHER,)),
                             ((SKOPJE, "gjirafa50"), (FIRST, OTHER))):
            self.assertEqual(self.settings(*shops).shown_countries(), shown, shops)

    def test_the_choice_counts_while_it_can(self) -> None:
        settings = self.settings(*SHOPS)
        self.assertEqual(settings.country_shown(), FIRST)
        for chosen, shown in ((OTHER, OTHER), (FIRST, FIRST), ("?", FIRST), (None, FIRST)):
            settings.country = chosen
            self.assertEqual(settings.country_shown(), shown)
        settings.country = OTHER
        settings.track(SKOPJE, False)
        self.assertEqual(settings.country_shown(), FIRST)
        settings.track(SKOPJE, True)                 # on again, as you left it
        self.assertEqual(settings.country_shown(), OTHER)

    def test_money_in_euro_is_only_for_show(self) -> None:
        settings = self.settings(*SHOPS)
        denars, euros = settings.shown_money(OTHER), settings.shown_money(FIRST)
        self.assertEqual((denars(20980.0), euros(100.0)), ("20,980 den", "\u20ac100.00"))
        settings.show_in_euro = True
        settings.currency = "CHF"                    # a euro is a euro all the same
        shown = settings.shown_money(OTHER)
        self.assertEqual([shown(20980.0), shown(20980.0, 0), shown(61.5 * 1234), shown(None)],
                         ["\u2248\u00a0\u20ac341", "\u2248\u00a0\u20ac341",
                          "\u2248\u00a0\u20ac1,234", "\u2014"])
        self.assertEqual(shown.of_drawn()(shown.drawn(6150.0)), "\u2248\u00a0\u20ac100")
        self.assertEqual((settings.money_for(OTHER)(20980.0), settings.currency_of(OTHER)),
                         ("20,980 den", "MKD"))
        self.assertEqual(settings.shown_money(FIRST)(100.0), "CHF 100.00")
        self.assertEqual(shown.unit, settings.shown_money(FIRST).unit)
        settings.show_in_euro = False
        self.assertNotEqual(settings.shown_money(OTHER).unit, settings.shown_money(FIRST).unit)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class SwitchCase(TwoCountries, WindowTest):
    def setUp(self) -> None:
        WindowTest.setUp(self)
        self.db.close()
        TwoCountries.setUp(self)
        if QApplication.mouseButtons():
            QTest.mouseRelease(QWidget(), Qt.LeftButton)
        for shop in SHOPS:
            self.settings.track(shop, True)
        self.fill("foleja", 1.0)
        self.fill(SKOPJE, 60.0)
        for name, value in (("SOON_MS", 1), ("BETWEEN_MS", 0)):
            patch = mock.patch.object(pages, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def start(self):
        main = self.window()
        main.fetcher = mock.Mock()
        main.resize(*DEFAULT)
        self.idle(main)
        return main

    def delete_widgets(self) -> None:
        for main in QApplication.topLevelWidgets():
            if hasattr(main, "pages"):
                main.pages.stop()
        WindowTest.delete_widgets()

    def idle(self, main) -> None:
        quiet = 0
        end = time.monotonic() + 30
        while time.monotonic() < end:
            self.app.processEvents()
            busy = main.pages.styling.isActive() or (
                main.pages.preparing.isActive() and main.pages.preparing.interval() < NEVER)
            quiet = 0 if busy else quiet + 1
            if quiet > 4:
                return
        self.fail("the background work never ends")

    def press(self, main, country: str) -> None:
        QTest.mouseClick(main.switch.buttons[country], Qt.LeftButton)
        self.idle(main)

    def page(self, main):
        return main.stack.currentWidget()


class SidebarTests(SwitchCase):
    def places(self, main) -> dict:
        """Where everything in the sidebar is, but for the switch's own parts."""
        rail = main.findChild(QWidget, "NavRail")
        return {id(w): w.geometry() for w in rail.findChildren(QWidget)
                if isinstance(w, (QPushButton, QLabel)) and w.isVisible()}

    def test_only_with_shops_of_both(self) -> None:
        self.settings.track(SKOPJE, False)
        main = self.start()
        alone = self.places(main)
        self.assertTrue(main.switch.isHidden())
        self.assertEqual(main.shops_text.text(), "real prices from Gjirafa50 and Foleja")
        self.assertEqual(list(main.dashboards), [FIRST])          # nothing made for nobody
        main.show_view("settings")
        box = main.settings_view.shop_boxes[SKOPJE]
        box.setChecked(True)
        self.idle(main)
        self.assertTrue(main.switch.isVisible())
        self.assertEqual(list(main.dashboards), [FIRST, OTHER])
        self.assertEqual(main.pages.current(), "settings")
        box.setChecked(False)
        self.idle(main)
        self.assertTrue(main.switch.isHidden())
        self.assertEqual(self.places(main), alone)

    def test_where_it_is_and_how_it_looks(self) -> None:
        for theme in ("dark", "light"):
            self.settings.theme = theme
            main = self.start()
            here, there = (main.switch.buttons[c] for c in (FIRST, OTHER))
            self.assertEqual((here.text(), there.text()), ("Kosovo", "North Macedonia"))

            def top(w) -> int:
                return w.mapTo(main, w.rect().topLeft()).y()
            self.assertLess(top(main.shops_text), top(here))
            self.assertEqual(top(here), top(there))                     # side by side
            self.assertGreater(there.mapTo(main, there.rect().topLeft()).x(),
                               here.mapTo(main, here.rect().topRight()).x())
            self.assertLess(top(there), top(main.switch.in_euro))
            self.assertLess(top(main.switch.in_euro), top(main._buttons["dashboard"]))
            for button in (here, there):
                self.assertEqual((button.font().pixelSize(), button.font().bold()), (12, False))
                self.assertGreaterEqual(button.width(), button.minimumSizeHint().width())
            colours, image = palette(theme), main.grab().toImage()
            for button, fill in ((here, "select"), (there, "bg")):
                corner = button.mapTo(main, button.rect().topLeft())
                self.assertEqual(image.pixelColor(corner.x() + 5, corner.y() + 5).name(),
                                 colours[fill].lower())
                self.assertEqual(
                    image.pixelColor(corner.x() + button.width() // 2, corner.y()).name(),
                    colours["focus" if fill == "select" else "bg"].lower())
            self.delete_widgets()

    def test_nothing_moves(self) -> None:
        # One country's line takes two rows here, the other's one.
        for shop in scrape.offered(OTHER):
            if shop.key != SKOPJE:
                self.settings.track(shop.key, True)
        with mock.patch.object(Settings, "shops_label", lambda self, *c: "Gjirafa50 and Foleja" + (
                " and one more with a long name" if c == (OTHER,) else "")):
            main = self.start()
            before = self.places(main)
            self.press(main, OTHER)
            self.assertIn("one more", main.shops_text.text())
            self.assertEqual(self.places(main), before)
            self.assertTrue(main.switch.in_euro.isVisible())
            main.switch.in_euro.click()
            self.idle(main)
            self.assertEqual(self.places(main), before)
            self.press(main, FIRST)
            self.assertFalse(main.switch.in_euro.isVisible())            # it has the euro
            self.assertEqual(self.places(main), before)

    def test_the_line_above_names_the_shops_of_the_one_shown(self) -> None:
        main = self.start()
        self.assertEqual(main.shops_text.text(), "real prices from Gjirafa50 and Foleja")
        self.press(main, OTHER)
        self.assertEqual(main.shops_text.text(), "real prices from Skopje")
        self.assertTrue(main.windowTitle().endswith("from Skopje"))

    def test_by_keyboard(self) -> None:
        main = self.start()
        here, there = (main.switch.buttons[c] for c in (FIRST, OTHER))
        main.activateWindow()
        here.setFocus(Qt.TabFocusReason)
        for key, wanted in ((Qt.Key_Right, there), (Qt.Key_Left, here), (Qt.Key_Right, there)):
            QTest.keyClick(main.focusWidget(), key)
            self.idle(main)
            self.assertIs(main.focusWidget(), wanted)
            self.assertTrue(wanted.isChecked())
            self.assertEqual(self.page(main).country, OTHER if wanted is there else FIRST)
        QTest.keyClick(there, Qt.Key_Tab)
        self.assertIs(main.focusWidget(), main.switch.in_euro)
        QTest.keyClick(main.switch.in_euro, Qt.Key_Space)
        self.assertTrue(self.settings.show_in_euro)
        QTest.keyClick(main.switch.in_euro, Qt.Key_Tab)
        self.assertIs(main.focusWidget(), main._buttons["dashboard"])

    def test_a_third_country_gets_a_line_of_its_own(self) -> None:
        main = self.start()
        height = main.switch.height()
        third = QPushButton("Ruritania")
        third.setObjectName("Country")
        main.switch.buttons[FIRST].parentWidget().layout().itemAt(0).layout().addWidget(third)
        self.idle(main)
        self.assertGreater(third.y(), main.switch.buttons[FIRST].y())
        self.assertGreater(main.switch.height(), height)
        self.assertGreaterEqual(third.parentWidget().height(), third.geometry().bottom())


class SwitchingTests(SwitchCase):
    def test_the_table_is_beside_the_chart_in_both(self) -> None:
        self.monthly_prices()                        # every range has its button
        main = self.start()
        self.assertEqual(main.width(), 1360)
        where = []
        for country in (FIRST, OTHER):
            self.press(main, country)
            board = self.page(main)
            title = board.index_title
            self.assertEqual(title.text(),
                             f"Price index across {countries.get(country).name}")
            self.assertGreaterEqual(title.width(), title.sizeHint().width())        # not cut
            chart, table = (w.mapTo(main, w.rect().topLeft()) for w in (board.chart, board.movers))
            self.assertGreater(table.x(), chart.x() + board.chart.width())
            self.assertLess(table.y(), chart.y() + board.chart.height())
            where.append((chart.x(), board.chart.width(), table.x()))
        self.assertEqual(*where)

    def test_in_one_picture_like_any_other_page(self) -> None:
        main = self.start()
        for key in ("dashboard", "gpu", "ram_sodimm"):
            main.show_view(key)
            self.idle(main)
            for country in (OTHER, FIRST):
                film = Film(main)
                before = film.picture()
                self.press(main, country)
                film.stop()
                changed = [frame for frame in film.frames if frame != before]
                self.assertTrue(changed)
                for frame in changed:
                    self.assertEqual(frame, film.frames[-1], (key, country))
                self.assertEqual((main.pages.button(), self.page(main).country), (key, country))
                self.assertTrue(main._buttons[key].isChecked())

    def test_the_page_is_ready_before_you_ask(self) -> None:
        main = self.start()
        for key in ("dashboard", *CATEGORY_ORDER):
            main.show_view(key)
            self.idle(main)
            twin = main._views[f"{key}@{OTHER}"]
            with mock.patch.object(twin, "refresh_in_parts") as again:
                self.press(main, OTHER)
            again.assert_not_called()
            self.assertIs(self.page(main), twin)
            self.press(main, FIRST)

    def test_pages_of_a_country_no_longer_shown_are_left_alone(self) -> None:
        main = self.start()
        self.settings.track(SKOPJE, False)
        main._on_settings_changed()
        with mock.patch.object(main.dashboards[OTHER], "refresh_in_parts") as for_nobody:
            main.pages.touched()
            self.idle(main)
        for_nobody.assert_not_called()

    def test_your_own_lists_stay_and_the_rest_follows(self) -> None:
        main = self.start()
        for key in ("watchlist", "review", "settings"):
            main.show_view(key)
            page = self.page(main)
            self.press(main, OTHER)
            self.assertIs(self.page(main), page)
            self.press(main, FIRST)
        self.press(main, OTHER)
        for key in ("dashboard", *CATEGORY_ORDER):
            main.show_view(key)
            said = "\n".join(_all_items(self.page(main)))
            self.assertNotRegex(said, "\u20ac|Foleja", key)
        self.press(main, FIRST)
        for key in ("dashboard", *CATEGORY_ORDER):
            main.show_view(key)
            self.assertNotRegex("\n".join(_all_items(self.page(main))), r"\d den\b|Skopje", key)

    def test_it_is_remembered(self) -> None:
        main = self.start()
        self.press(main, OTHER)
        self.assertEqual(Settings.load().country, OTHER)
        main.switch.in_euro.click()
        self.assertTrue(Settings.load().show_in_euro)
        self.delete_widgets()
        self.settings = Settings.load()
        main = self.start()
        self.assertEqual((main.pages.current(), self.page(main).country),
                         (f"dashboard@{OTHER}", OTHER))
        self.assertTrue(main.switch.buttons[OTHER].isChecked())
        self.assertTrue(main.switch.in_euro.isChecked())
        self.assertRegex("\n".join(_all_items(self.page(main))), "\u2248\u00a0\u20ac\\d")

    def test_a_crawl_is_told_where_its_shop_is(self) -> None:
        main = self.start()
        there, here = main.dashboards[OTHER], main.dashboards[FIRST]
        with mock.patch.object(here, "set_crawl_progress") as one, \
                mock.patch.object(there, "set_crawl_progress") as other:
            main._on_crawl_progress("Skopje", "page 4 of 10")
        self.assertEqual(one.call_args.args, ("",))
        self.assertEqual(other.call_args.args, ("page 4 of 10",))

    def test_a_product_opens_among_its_own(self) -> None:
        main = self.start()
        self.press(main, OTHER)
        pid = int(self.db.products(OTHER, "gpu")[3]["id"])
        main._open_product(pid)
        self.assertEqual((self.page(main).country, self.page(main)._selected_ids()), (OTHER, [pid]))


class LaterTests(SwitchCase):
    """The other country's pages come after the window: when, and that it changes nothing."""

    KEYS = ("dashboard", *CATEGORY_ORDER)

    def named(self, country: str) -> set:
        return {key if country == FIRST else f"{key}@{country}" for key in self.KEYS}

    def quiet(self):
        """A window that prepares nothing by itself; main.pages._do_next() does one part."""
        for name, value in (("SOON_MS", NEVER), ("STEP_MS", 0)):
            patch = mock.patch.object(pages, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        main = self.window()
        main.fetcher = mock.Mock()
        main.resize(*DEFAULT)
        while main.pages.styling.isActive():
            self.app.processEvents()
        return main

    def look(self, main, country: str, key: str) -> tuple:
        """All that a page says and shows once it was opened."""
        main.show_country(country)
        main.show_view(key)
        for _ in range(5):
            self.app.processEvents()
        page = self.page(main)
        self.assertEqual((page.country, main.pages.button()), (country, key))
        lines = page.chart._series
        self.assertEqual({name for name in page.chart._curves if name[:2] != "__"},
                         set(lines), "every line is drawn")
        return (_all_items(page), repr(lines), page.chart.plot.viewRange(),
                page.grab().toImage())

    def said(self, main) -> dict:
        return {(country, key): self.look(main, country, key)
                for country in (OTHER, FIRST) for key in self.KEYS}

    def same(self, got: dict, wanted: dict, when: str) -> None:
        self.assertEqual(got.keys(), wanted.keys())
        for page in wanted:
            for what, a, b in zip(("texts", "lines", "range", "picture"), got[page], wanted[page]):
                self.assertTrue(a == b, f"{what} of {page}, {when}")

    def test_the_window_opens_with_the_country_shown_last(self) -> None:
        yours = {"watchlist", "review", "settings"}
        for country, other in ((FIRST, OTHER), (OTHER, FIRST)):
            self.settings.country = country
            main = self.quiet()
            self.assertEqual(set(main._views), self.named(country) | yours)
            self.assertEqual(self.page(main).country, country)
            order = []
            while main.pages._do_next():
                order += [name for name in main.pages._work_of[:1] if name not in order]
                whole = [name for name in self.named(other) & set(main._views)
                         if name not in main.pages._drawn]
                self.assertLessEqual(len(whole), 1, "one page at a time")
            self.assertEqual(set(main._views), self.named(country) | self.named(other) | yours)
            self.assertEqual(set(order[-6:]), self.named(other), "the others' come last")
            self.delete_widgets()

    def test_nothing_extra_with_one_country(self) -> None:
        self.settings.track(SKOPJE, False)
        main = self.start()
        self.assertEqual(set(main._views), self.named(FIRST) | {"watchlist", "review", "settings"})
        self.assertFalse(main.pages._makers)
        self.assertFalse(main.pages.preparing.isActive())

    def test_a_click_that_comes_first_makes_that_page_alone(self) -> None:
        main = self.quiet()
        for key in ("gpu", "dashboard", "ram"):
            main.show_view(key)
            self.app.processEvents()
            before = set(main._views)
            film = Film(main)
            was = film.picture()
            QTest.mouseClick(main.switch.buttons[OTHER], Qt.LeftButton)
            for _ in range(5):
                self.app.processEvents()
            film.stop()
            self.assertEqual(set(main._views) - before, {f"{key}@{OTHER}"})
            changed = [frame for frame in film.frames if frame != was]
            self.assertTrue(changed)
            for frame in changed:
                self.assertEqual(frame, film.frames[-1], key)
            main.show_country(FIRST)

    def test_early_or_late_it_is_the_same(self) -> None:
        main = self.quiet()
        while main.pages._do_next():
            pass
        ready = self.said(main)
        self.assertIn("\u20ac", "".join(ready[FIRST, "dashboard"][0]))
        self.assertIn(" den", "".join(ready[OTHER, "dashboard"][0]))
        self.delete_widgets()
        self.same(self.said(self.quiet()), ready, "each made when it was opened")

    def test_broken_off_anywhere_it_is_the_same(self) -> None:
        main = self.quiet()
        wanted = self.said(main)
        self.delete_widgets()
        for name in (f"dashboard@{OTHER}", f"gpu@{OTHER}"):
            key, parts, ended = name.split("@")[0], 0, False
            while not ended:
                main = self.quiet()
                with mock.patch.object(main.pages, "_next", return_value=name):
                    for _ in range(parts):
                        main.pages._do_next()
                    ended = name in main.pages._drawn
                got = self.look(main, OTHER, key)
                self.same({name: got}, {name: wanted[OTHER, key]}, f"after {parts} parts")
                self.settings.country = FIRST
                self.delete_widgets()
                parts += 4
            self.assertGreater(parts, 20)

    def test_a_price_that_comes_meanwhile_is_in_all_of_it(self) -> None:
        kits = [int(p["id"]) for p in self.db.products(OTHER, "ram")]
        name = f"dashboard@{OTHER}"
        main = self.quiet()
        with mock.patch.object(main.pages, "_next",
                               side_effect=lambda: "" if name in main.pages._drawn else name):
            parts = 0
            while main.pages._do_next():
                parts += 1
                if parts == 12:
                    self.assertTrue(main.pages._work)
                    self.crawl(SKOPJE, NOW + timedelta(minutes=1), {
                        **{int(p["id"]): 8000.0 for p in self.db.products(OTHER)},
                        **dict.fromkeys(kits, 4321.0)})
        got = _all_items(main._views[name])
        self.assertIn("4,321 den", "".join(got))
        self.delete_widgets()
        self.settings.country = OTHER
        self.assertEqual(got, _all_items(self.page(self.quiet())))

    def test_closing_at_any_moment(self) -> None:
        for parts in (*range(0, 40, 3), 60, 100, 150):
            main = self.quiet()
            for _ in range(parts):
                main.pages._do_next()
            built, main._quitting = set(main._views), True
            with self.assertNoLogs(level="WARNING"):
                main.close()
                for timer in (main.pages.preparing, main.pages.styling):
                    self.assertFalse(timer.isActive())
                self.assertIsNone(main.pages._work)
                main.pages.touched()
                self.assertFalse(main.pages.preparing.isActive())
                for _ in range(5):
                    self.app.processEvents()
            self.assertEqual(set(main._views), built, "nothing more is made")
            self.assertIsNone(self.db._local.conn)
            self.delete_widgets()

    def test_a_late_page_is_like_the_others(self) -> None:
        main = self.quiet()
        main.apply_theme("light")
        main._on_crawl_progress("Skopje", "page 4 of 10")
        main.show_country(OTHER)
        late, early = main.dashboards[OTHER], main.dashboards[FIRST]
        self.assertEqual(late.styleSheet(), early.styleSheet())
        self.assertIn("page 4 of 10", late._crawl_progress)
        self.assertEqual(early._crawl_progress, "")
        for a, b in zip(early.findChildren(QPushButton), late.findChildren(QPushButton)):
            self.assertEqual(a.focusPolicy(), b.focusPolicy(), a.text())
        pid = int(self.db.products(FIRST, "gpu")[3]["id"])
        main._open_product(pid)                      # from a list of both countries
        self.assertEqual(main.pages.button(), "gpu")


class EuroTests(SwitchCase):
    def setUp(self) -> None:
        super().setUp()
        self.settings.country = OTHER

    def test_what_it_changes(self) -> None:
        main = self.start()
        for on in (True, False):
            main.show_view("dashboard")
            main.switch.in_euro.click()
            for key in ("dashboard", "ram", "watchlist", "review"):
                main.show_view(key)
                self.idle(main)
                said = "\n".join(t for t in _all_items(self.page(main)) if "at the shop" not in t)
                if on:
                    self.assertNotRegex(said, r"\d den\b", key)
                    self.assertRegex(said, "\u2248\u00a0\u20ac[\\d,]+(?![\\d.])", key)
                else:
                    self.assertRegex(said, r"\d den\b", key)
                    self.assertNotIn("\u2248", said, key)

    def test_the_page_in_front_changes_at_once(self) -> None:
        main = self.start()
        film = Film(main)
        before = film.picture()
        main.switch.in_euro.click()
        self.assertIn("\u2248", main.dashboards[OTHER].basket.value.text())
        self.idle(main)
        film.stop()
        self.assertNotEqual(film.frames[-1], before)

    def test_a_country_with_the_euro_is_left_alone(self) -> None:
        """Its pages are not even made again."""
        main = self.start()
        with mock.patch.object(main.dashboards[FIRST], "refresh_in_parts") as again:
            main.switch.in_euro.click()
            self.idle(main)
        again.assert_not_called()

    def test_the_shops_own_price_is_still_told(self) -> None:
        self.settings.show_in_euro = True
        main = self.start()
        main.show_view("ram")
        self.assertIn("7,800 den at the shop", _all_items(self.page(main)))

    def test_what_is_kept_exported_and_alerted_stays_in_denars(self) -> None:
        main = self.start()

        def files() -> list:
            made = []
            for key in ("ram", "watchlist"):
                main.show_view(key)
                view = self.page(main)
                target = Path(tempfile.mkdtemp(dir=_HOME)) / "out.csv"
                view._select_rows([0])
                with mock.patch("nandtrack.ui.category.QFileDialog.getSaveFileName",
                                return_value=(str(target), "")) as asked:
                    view._export_csv()
                made.append((Path(asked.call_args.args[2]).name, target.read_bytes()))
            return made
        kept = [tuple(r) for r in self.db.conn.execute("SELECT * FROM prices ORDER BY ts, product_id")]
        denars = files()
        self.assertIn(b"price_MKD", denars[0][1])
        self.assertEqual(denars[0][0], "nandtrack-ram-mk.csv")
        main.switch.in_euro.click()
        self.assertEqual(files(), denars)
        with mock.patch.object(main, "flash") as flash:
            main._check_alerts()
        self.assertRegex(" ".join(c.args[0] for c in flash.call_args_list), "at 7,800 den")
        main.show_view("ram")
        view = self.page(main)
        view._select_rows([0])
        with mock.patch("nandtrack.ui.category.ask_number", return_value=(5.0, True)) as asked:
            view._create_alert()
        self.assertRegex(asked.call_args.args[2], r"from [\d,]+ den:")
        main.show_view("settings")
        self.assertRegex("\n".join(_all_items(main.settings_view)), r"\d den\b")
        self.assertEqual([tuple(r) for r in self.db.conn.execute(
            "SELECT * FROM prices ORDER BY ts, product_id")], kept)

    def test_by_price_a_denar_is_a_denar(self) -> None:
        main = self.start()
        main.show_view("watchlist")
        view = self.page(main)
        for order, whose in ((Qt.AscendingOrder, [OTHER, FIRST]),        # 126.8 and 130
                             (Qt.DescendingOrder, [FIRST, OTHER])):
            view.model.sort(PRICE_COLUMN, order)
            self.assertEqual([s.country for s in view.model.rows], whose)


class ChartTests(SwitchCase):
    def setUp(self) -> None:
        super().setUp()
        self.view = self.watchlist()

    def watchlist(self):
        self.main = self.start()
        self.main.show_view("watchlist")
        view = self.page(self.main)
        self.rows = {s.country: i for i, s in enumerate(view.model.rows)}
        return view

    def select(self, *whose) -> None:
        with mock.patch.object(self.view, "_selected_ids", return_value=[
                self.view.model.rows[self.rows[c]].id for c in whose]):
            self.view._on_selection()

    def test_two_currencies_are_drawn_as_changes(self) -> None:
        view = self.view
        for whose, mode, enabled in (((FIRST,), "price", True), ((FIRST, OTHER), "percent", False),
                                     ((OTHER,), "price", True), ((OTHER, FIRST), "percent", False)):
            self.select(*whose)
            self.assertEqual((view.mode.currentData(), view.chart._mode, view.mode.isEnabled()),
                             (mode, mode, enabled), whose)
            self.assertEqual("mixed currencies" in view.empty_note.text(), not enabled)
            self.assertEqual(len(view.chart._series), len(whose))
        self.idle(self.main)
        self.assertAlmostEqual(view.chart.plot.getViewBox().viewRange()[1][1], 30.0, delta=6)
        self.select()
        self.assertEqual((view.mode.currentData(), view.mode.isEnabled()), ("price", True))

    def test_the_note_takes_nothing_from_the_table(self) -> None:
        self.select(FIRST)
        self.idle(self.main)
        note, before = self.view.empty_note, self.view.table.width()
        self.select(FIRST, OTHER)
        self.idle(self.main)
        self.assertEqual(self.view.table.width(), before)
        self.assertTrue(note.text().startswith("In percent: mixed currencies"))
        self.assertEqual(note.minimumSizeHint().width(), 0)     # a longer one is cut instead
        self.assertLessEqual(note.sizeHint().width(), note.width(), note.text())

    def test_your_own_mode_comes_back(self) -> None:
        view = self.view
        for mine in ("percent", "price"):
            self.select(FIRST)
            view.mode.setCurrentIndex(view.mode.findData(mine))
            self.select(FIRST, OTHER)
            self.select(OTHER)
            self.assertEqual((view.mode.currentData(), view.chart._mode), (mine, mine))

    def test_in_euro_they_share_one(self) -> None:
        self.settings.show_in_euro = True
        self.settings.country = OTHER
        self.view = self.watchlist()
        self.select(FIRST, OTHER)
        self.assertEqual((self.view.chart._mode, self.view.mode.isEnabled()), ("price", True))
        self.assertNotIn("mixed currencies", self.view.empty_note.text())
        lines = {name: (round(s.ys[-1], 1), s.money(s.ys[-1]))
                 for name, s in self.view.chart._series.items()}
        self.assertEqual(sorted(lines.values()), [
            (126.8, "\u2248\u00a0\u20ac127"), (130.0, "\u20ac130.00")])


class FewInStockTests(SwitchCase):
    """A category nobody can have an index of yet says why, with the number."""

    def note(self, country: str, category: str = "sata_ssd") -> str:
        from nandtrack.ui.widgets import CategoryCard
        stat = next(s for s in analytics.category_stats(self.db, country) if s.key == category)
        card = CategoryCard(category)
        self.addCleanup(card.deleteLater)
        card.update_stat(stat, self.settings.shown_money(country))
        return card.waiting.text()

    def drives(self, shop: str, count: int, sold_out: int = 0) -> None:
        ids = [self.product(shop, 700 + n, f"SSD {n}", "sata_ssd") for n in range(count)]
        self.crawl(shop, NOW + timedelta(minutes=1), dict.fromkeys(ids, 50.0),
                   sold_out=frozenset(ids[:sold_out]))

    def test_with_the_number(self) -> None:
        self.assertEqual(self.note(OTHER, "gpu"), "")                    # has one
        self.drives(SKOPJE, 11, sold_out=2)
        self.assertEqual(self.note(OTHER), "9 in stock, an index needs 10.")
        self.drives("foleja", 3)
        self.assertEqual(self.note(FIRST), "3 in stock, an index needs 10.")
        self.drives("gjirafa50", 6)
        self.assertEqual(self.note(FIRST), "At most 6 in stock at one shop, an index needs 10.")

    def test_with_enough_it_is_only_a_matter_of_time(self) -> None:
        self.drives(SKOPJE, 10)
        self.assertRegex(self.note(OTHER), "after the next crawl")


class ReviewTests(SwitchCase):
    def test_it_names_the_country_while_there_are_two(self) -> None:
        from nandtrack.ui.review import COUNTRY
        main = self.start()
        main.show_view("review")
        view = self.page(main)
        table = view.table
        self.assertFalse(table.isColumnHidden(COUNTRY))
        self.assertEqual(sorted((table.item(r, 1).text(), table.item(r, COUNTRY).text())
                                for r in range(table.rowCount())),
                         [("Foleja", "Kosovo"), ("Skopje", "North Macedonia")])
        self.assertEqual(table.horizontalHeader().visualIndex(COUNTRY), 2)      # by the shop
        view.search.setText("macedonia")
        self.assertEqual([table.item(r, 1).text() for r in range(table.rowCount())
                          if not table.isRowHidden(r)], ["Skopje"])
        view.search.clear()
        self.settings.track(SKOPJE, False)
        main._on_settings_changed()
        main.show_view("review")
        self.assertTrue(table.isColumnHidden(COUNTRY))
        self.assertEqual(table.rowCount(), 1)
        view.search.setText("kosovo")                # what isn't shown isn't searched
        self.assertEqual([r for r in range(table.rowCount()) if not table.isRowHidden(r)], [])


class OfferedTests(SwitchCase):
    def test_settings_groups_the_shops_by_country(self) -> None:
        main = self.start()
        box = main.settings_view.discovery.parentWidget()
        said = [w.text() for i in range(box.layout().count())
                if (w := box.layout().itemAt(i).widget()) is not None
                and (w.objectName() == "GroupHeading" or w in main.settings_view.shop_boxes.values())]
        self.assertEqual(said, ["Kosovo", "Track what Gjirafa50 sells", "Track what Foleja sells",
                                "North Macedonia", "Track what Anhoch sells",
                                "Track what Skopje sells"])
        self.assertFalse(main.settings_view.shop_boxes["anhoch"].isChecked())

    def test_adding_one_of_the_other_countrys_products(self) -> None:
        from nandtrack.ui.add_product import AddProductDialog
        self.settings.track("anhoch", True)
        page = "https://www.anhoch.com/products/dimm-16gb-0527"
        dialog = AddProductDialog(self.db, self.settings, "ram")
        self.addCleanup(dialog.deleteLater)
        dialog.name.setText("DIMM 16GB DDR5")
        dialog.url.setText(page)
        self.assertTrue(dialog._ok.isEnabled())
        with mock.patch("nandtrack.ui.add_product.write_rule"):
            dialog._accept()
        self.assertEqual([(r["country"], r["active"]) for r in self.db.products(OTHER, "ram")
                          if r["name"] == "DIMM 16GB DDR5"], [(OTHER, 2)])
        self.settings.track("anhoch", False)
        self.settings.track(SKOPJE, False)
        dialog = AddProductDialog(self.db, self.settings, "ram")
        self.addCleanup(dialog.deleteLater)
        dialog.name.setText("Another")
        dialog.url.setText(page)
        self.assertFalse(dialog._ok.isEnabled())
        self.assertIn("Turn on Anhoch or Skopje in Settings", dialog.preview.text())


if __name__ == "__main__":
    unittest.main()
