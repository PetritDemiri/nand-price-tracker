"""The application shell."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from PySide6.QtCore import QCoreApplication, QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QDialog, QFrame, QHBoxLayout,
                               QLabel, QMainWindow, QMenu, QPushButton,
                               QStackedWidget, QSystemTrayIcon, QVBoxLayout,
                               QWidget)

from .. import (APP_NAME, APP_TAGLINE, VERSION, alerts, countries, decisions, discovery,
                scrape)
from ..catalog import CATEGORIES, CATEGORY_ORDER
from ..config import Settings
from ..db import SHIPPED_NOTICE_META_KEY, Database, parse_iso
from ..fetcher import OFFLINE_RETRY_SECONDS, FetchController, spell
from ..paths import data_dir
from .banner import NoticeBar, OfflineBanner, moment
from .category import CategoryView
from .country import CountrySwitch
from .dashboard import Dashboard
from .delete_data import DeleteDataDialog, link_refused
from .dialogs import MessageBox
from .focus import FocusRing, focus_by_tab
from .icon import app_icon
from .pages import NavButton, Pages
from .place import SMALLEST, WANTED, fit, smallest
from .review import ReviewView
from .settings_view import SettingsView
from .theme import palette, stylesheet
from .widgets import ElidedLabel, NoteLabel, paint_dot, scrolling_page, without_shadow


log = logging.getLogger(__name__)

# A drop shorter than this shows no banner; a longer one than the other is told in
# a notification, if the window is out of sight all that time.
BANNER_AFTER_MS = 10_000
NOTIFY_AFTER_MS = 5 * 60_000


class Backdrop(QWidget):
    """The window's background. Painted, because a stylesheet on the window would
    restyle every view in it at once."""

    colour = QColor()

    def set_colour(self, colour: str) -> None:
        self.colour = QColor(colour)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(event.rect(), self.colour)
        painter.end()


class MainWindow(QMainWindow):
    themed = Signal(str)

    def __init__(self, db: Database, settings: Settings, at_logon: bool = False) -> None:
        super().__init__()
        self._at_logon = at_logon
        self.db = db
        self.settings = settings
        self._buttons: Dict[str, QPushButton] = {}
        self._last_poll: Optional[datetime] = self._last_price()
        self._read = self._last_poll     # the latest price the page on screen can know of
        self._quitting = False
        self.delete_data = False         # once closed: app.py then deletes everything
        self._offline_since: Optional[datetime] = None
        self._notified = False           # of this outage
        self._banner_wait = self._after(BANNER_AFTER_MS, self._show_offline)
        self._notify_wait = self._after(NOTIFY_AFTER_MS, self._notify_offline)
        self._crawl_progress = ""
        self._crawling = ""              # the shop being crawled, by name
        self._delisting_note = ""        # shops where nothing is delisted any more

        self.setWindowIcon(app_icon())
        self._wanted = WANTED            # its size, where the screen has the room
        self._given = WANTED             # what it got, the last time it was fitted
        self._fitted: Optional[tuple] = None     # to which screen: _room(), then
        self.resize(WANTED)
        self.setMinimumSize(SMALLEST)

        self._focus_ring = FocusRing(self)
        self._build_ui()
        focus_by_tab(self)
        self._build_tray()
        self.apply_theme(settings.theme)
        self.show_view("dashboard")      # always, whatever was open last time
        self._update_review_count()
        self._show_notice()
        self._check_delisting()
        self._start_fetching()

        self._clock = QTimer(self)
        self._clock.timeout.connect(self._on_clock)
        self._clock.start(20_000)

    def _after(self, ms: int, slot) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(ms)
        timer.timeout.connect(slot)
        return timer

    # -- construction -----------------------------------------------------
    def _build_ui(self) -> None:
        self.backdrop = central = Backdrop()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.banner = OfflineBanner()
        self.banner.retry.connect(self._manual_poll)
        outer.addWidget(self.banner)
        self.notice_bar = NoticeBar()
        self.notice_bar.read.connect(self._notice_read)
        outer.addWidget(self.notice_bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.nav = self._build_nav()
        body.addWidget(self.nav)

        self.stack = QStackedWidget()
        self.pages = Pages(self.stack, self._buttons, self.db, self.settings, self)
        self._views = self.pages.built
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)
        self.status_strip = self._build_status()
        outer.addWidget(self.status_strip)

        self.dashboards: Dict[str, Dashboard] = {}       # one for each country, once built
        for name in self._add_pages(self.settings.country_shown()):
            self.pages.page(name)                        # the others can wait
        self.pages.page(self.pages.add("watchlist", lambda: self._new_category_view(None)))

        self.review = ReviewView(self.db, self.settings)
        self.review.changed.connect(self._on_reviewed)
        self.review.notice.connect(self.flash)
        self.pages.page(self.pages.add("review", lambda: self.review))

        self.settings_view = SettingsView(self.db, self.settings)
        self.settings_view.changed.connect(self._on_settings_changed)
        self.settings_view.theme_changed.connect(self.apply_theme)
        self.settings_view.notice.connect(self.flash)
        self.settings_view.crawl_requested.connect(self._crawl_now)
        self.settings_view.delete_requested.connect(self._delete_all_data)
        self.pages.page(self.pages.add("settings", lambda: self.settings_view))
        self._follow_countries()

        self.setCentralWidget(central)

    @property
    def dashboard(self) -> Dashboard:
        """The one the button opens."""
        return self.pages.page(self.pages.name("dashboard"))

    def _add_pages(self, country: str) -> List[str]:
        """The dashboard and the categories of a country, each built when its turn comes;
        what they are called."""
        return [self.pages.add("dashboard", lambda: self._new_dashboard(country), country)] + [
            self.pages.add(key, lambda key=key: self._new_category_view(key, country), country)
            for key in CATEGORY_ORDER]

    def _new_dashboard(self, country: str) -> Dashboard:
        board = self.dashboards[country] = Dashboard(self.db, self.settings, country)
        board.open_category.connect(self.show_view)
        board.open_product.connect(self._open_product)
        board.start_tracking.connect(self._start_tracking)
        board.saved.connect(self.flash)
        self._tell_progress(board)
        return self._by_tab(board)

    def _tell_progress(self, board: Dashboard) -> None:
        mine = self._crawling in (s.name for s in scrape.shops(board.country))
        board.set_crawl_progress(self._crawl_progress if mine else "")

    def _by_tab(self, page: QWidget) -> QWidget:
        """The window is gone through as a whole once it is built; one that comes later, here."""
        if self.centralWidget():
            focus_by_tab(page)
        return page

    def _new_category_view(self, category: Optional[str], country: str = "") -> CategoryView:
        view = CategoryView(self.db, self.settings, category, country)
        view.alert_created.connect(self.flash)
        view.recategorised.connect(self._on_reviewed)
        view.touched.connect(self.pages.touched)
        return self._by_tab(view)

    # -- countries --------------------------------------------------------
    def _follow_countries(self) -> None:
        """The sidebar and the pages for the countries shown now: which those are follows
        from the shops switched on. One that is new gets its pages here, not built yet."""
        shown, chosen = self.settings.shown_countries(), self.settings.country_shown()
        for country in shown:
            if not self.pages.has(country):
                self._add_pages(country)
        self.pages.choose(chosen, shown)
        self.switch.offer(shown)
        self.switch.show_chosen(chosen, self.settings.show_in_euro)
        self._name_shops()

    def show_country(self, code: str) -> None:
        """Show this one's dashboard and categories. The page and all that the sidebar says
        of it change together; a page that is of every country stays."""
        if code == self.settings.country_shown():
            return
        self.settings.country = code
        self.settings.save()
        self.pages.choose(code, self.settings.shown_countries())
        button = self.pages.button()
        if self.pages.name(button) != self.pages.current():
            self.pages.show(button)
        self.switch.show_chosen(code, self.settings.show_in_euro)
        self._name_shops()
        for kind in (QEvent.Type.LayoutRequest, QEvent.Type.UpdateLater):
            QCoreApplication.sendPostedEvents(None, kind)   # or the tick box is a frame late

    def _show_in_euro(self, on: bool) -> None:
        self.settings.show_in_euro = on
        self.settings.save()
        self.pages.finish(self.pages.current())
        self.pages.prepare_soon()

    def _build_nav(self) -> QWidget:
        rail = QFrame()
        rail.setObjectName("NavRail")
        rail.setFixedWidth(224)
        # On a screen lower than all the buttons, they scroll.
        area = scrolling_page(rail)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout = QVBoxLayout(area.widget())
        layout.setContentsMargins(0, 18, 0, 12)
        layout.setSpacing(0)

        brand = QVBoxLayout()
        brand.setContentsMargins(17, 0, 14, 14)
        brand.setSpacing(1)
        mark = QLabel(APP_NAME)
        mark.setObjectName("WordMark")
        self.shops_text = NoteLabel()                # takes turns, like its countries
        self.shops_text.setObjectName("WordMarkSub")
        self.switch = CountrySwitch()
        self.switch.chosen.connect(self.show_country)
        self.switch.euro.connect(self._show_in_euro)
        brand.addWidget(mark)
        brand.addWidget(self.shops_text)
        brand.addWidget(self.switch)
        layout.addLayout(brand)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        layout.addWidget(self._nav_button("dashboard", "Dashboard"))
        layout.addWidget(self._nav_label("Categories"))
        for key in CATEGORY_ORDER:
            layout.addWidget(self._nav_button(key, CATEGORIES[key]["label"],
                                              CATEGORIES[key]["colour"]))
        layout.addWidget(self._nav_label("Yours"))
        layout.addWidget(self._nav_button("watchlist", "Watchlist"))
        layout.addWidget(self._nav_button("review", "To review"))
        layout.addStretch(1)
        layout.addWidget(self._nav_button("settings", "Settings"))

        version = QLabel(f"version {VERSION}")
        version.setObjectName("CardFoot")
        version.setContentsMargins(17, 8, 0, 0)
        layout.addWidget(version)
        return rail

    def _name_shops(self) -> None:
        """The window and the sidebar name the shops switched on, in the country shown."""
        def said(country: str) -> str:
            return f"real prices from {self.settings.shops_label(country)}"
        chosen = self.settings.country_shown()
        self.setWindowTitle(f"{APP_NAME} \u2014 {APP_TAGLINE} from "
                            f"{self.settings.shops_label(chosen)}")
        self.shops_text.keep_room_for([said(c) for c in self.settings.shown_countries()])
        self.shops_text.setText(said(chosen))

    def _nav_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("NavGroup")
        return label

    def _nav_button(self, key: str, text: str, colour: Optional[str] = None) -> QPushButton:
        button = NavButton(text)
        button.setCheckable(True)
        button.setCursor(Qt.PointingHandCursor)
        if colour:
            dot = QPixmap(10, 10)
            dot.fill(Qt.transparent)
            painter = QPainter(dot)
            paint_dot(painter, 1, 1, colour)
            painter.end()
            button.setIcon(QIcon(dot))
            button.setIconSize(QSize(10, 10))
        button.clicked.connect(lambda: self.show_view(key))
        self._group.addButton(button)
        self._buttons[key] = button
        return button

    def _build_status(self) -> QWidget:
        strip = QFrame()
        strip.setObjectName("StatusStrip")
        strip.setFixedHeight(42)                     # Check now sits in it, with room
        layout = QHBoxLayout(strip)
        layout.setContentsMargins(16, 0, 14, 0)
        layout.setSpacing(8)

        self.status_dot = QLabel("\u25cf")
        self.status_dot.setObjectName("StatusDot")
        self.status_text = ElidedLabel()
        self.status_text.setObjectName("StatusText")
        layout.addWidget(self.status_dot)
        # All the room there is: Qt does not measure it again when the scaling changes, and
        # one only as wide as it was before cut its own text off.
        layout.addWidget(self.status_text, 1)

        self.flash_text = ElidedLabel()
        self.flash_text.setObjectName("StatusText")
        layout.addWidget(self.flash_text)

        refresh = QPushButton("Check now")
        refresh.setObjectName("Ghost")
        refresh.clicked.connect(self._manual_poll)
        layout.addWidget(refresh)
        return strip

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(APP_NAME)
        menu = without_shadow(QMenu())
        show = QAction("Open NANDTrack", self)
        show.triggered.connect(self.restore)
        check = QAction("Check prices now", self)
        check.triggered.connect(self._manual_poll)
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(self._really_quit)
        menu.addAction(show)
        menu.addAction(check)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self.restore()
            if reason == QSystemTrayIcon.Trigger else None)
        self.tray.messageClicked.connect(self.restore)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    # -- navigation -------------------------------------------------------
    def show_view(self, key: str) -> None:
        if key in self._buttons:
            self.pages.show(key)

    def _open_product(self, product_id: int) -> None:
        row = self.db.product(product_id)
        if not row:
            return
        view = self.pages.page(self.pages.name(row["category"]))
        if isinstance(view, CategoryView):
            self.pages.show(row["category"], lambda: view.select_product(product_id))

    # -- polling ----------------------------------------------------------
    def _start_fetching(self) -> None:
        self.fetcher = FetchController(
            self.db.path, self.settings.poll_seconds, self.settings.use_live_sources,
            self.settings, self, first_round_ms=60_000 if self._at_logon else 1200)
        self.fetcher.cycle_started.connect(lambda: self._set_status("checking"))
        self.fetcher.cycle_finished.connect(self._on_cycle)
        self.fetcher.catalog_changed.connect(self._on_catalog_changed)
        self.fetcher.crawl_progress.connect(self._on_crawl_progress)
        self.fetcher.connection_changed.connect(self._on_connection)
        self.fetcher.start()

    def _crawl_now(self) -> None:
        self._show_trying()
        self._set_status("checking")
        self.fetcher.crawl_now()

    def _start_tracking(self) -> None:
        """The first-run panel's Start: switch discovery on and crawl now."""
        self.settings_view.set_discovery(True)
        for board in self.dashboards.values():
            board.refresh()
        self._crawl_now()
        if self._offline_since is None:
            self.flash(f"Crawling {self.settings.shops_label()} - progress shows in the "
                       "status bar")

    def _on_crawl_progress(self, shop: str, text: str) -> None:
        self._crawling = shop
        self._crawl_progress = text
        for board in self.dashboards.values():
            self._tell_progress(board)
        self._update_status()

    def _on_connection(self, lost_at: str) -> None:
        """The connection went (when, as ISO) or is back ("")."""
        before, self._offline_since = (
            self._offline_since, datetime.fromisoformat(lost_at) if lost_at else None)
        if self._offline_since is not None:
            self._notified = False
            self.banner.start()
            self._banner_wait.start()
        else:
            self._banner_wait.stop()
            if not self.banner.isHidden():       # one never shown needs no all-clear
                self.banner.hide()
                away = (datetime.now(timezone.utc) - before).total_seconds()
                self.flash(f"Connected again after {spell(away)} - checking prices now")
            self.tray.setIcon(app_icon())
            self.tray.setToolTip(APP_NAME)
        self._watch_from_afar()
        self._update_status()

    def _show_offline(self) -> None:
        """The outage is no blip: the banner, and the tray's own icon and tooltip."""
        if self._offline_since is None:
            return
        self._describe_outage()
        self.banner.show()
        self.tray.setIcon(app_icon(offline=True))

    def _describe_outage(self) -> None:
        self.banner.describe(self._offline_since, self._price_age())
        self.tray.setToolTip(f"{APP_NAME} - no internet connection since "
                             f"{moment(self._offline_since)}")

    def _last_price(self) -> Optional[datetime]:
        """When a shop of any country shown last reported a price."""
        return max(filter(None, map(self.db.last_ts, self.settings.shown_countries())),
                   default=None)

    def _price_age(self) -> str:
        """How old the prices on screen are: when each shop's latest crawl read them."""
        now, read = datetime.now(timezone.utc), {}
        for shop in self.settings.tracked_shops():
            stamp = discovery.covered_since(self.db, shop)
            if stamp:
                read[scrape.shop_name(shop)] = parse_iso(stamp)
        if not read:
            last = self._last_price()
            if last is None:
                return "No prices have been read yet."
            read[""] = last

        def old(when: datetime) -> str:
            return f"{spell(max(60, (now - when).total_seconds()))} old"
        first = min(read.values())
        if max(read.values()) - first < timedelta(hours=1):                 # one round
            source = "" if "" in read else "the crawl at "
            return f"The prices on screen are from {source}{moment(first)}, {old(first)}."
        return "Prices on screen: " + ", ".join(f"{shop}'s {old(when)}"
                                                for shop, when in read.items()) + "."

    def _show_trying(self) -> None:
        """You asked for a try: the banner shows it, also before its time."""
        if self._offline_since is not None:
            self._banner_wait.stop()
            self._show_offline()
            self.banner.trying()

    def _out_of_sight(self) -> bool:
        return not self.isVisible() or self.isMinimized()

    def _watch_from_afar(self) -> None:
        """Time the notification: an outage, and nobody who could see the banner."""
        if self._offline_since is None or self._notified or not self._out_of_sight():
            self._notify_wait.stop()
        elif not self._notify_wait.isActive():
            self._notify_wait.start()

    def _notify_offline(self) -> None:
        if self._offline_since is None or self._notified or not self._out_of_sight():
            return
        self._notified = True
        if self.settings.notifications and QSystemTrayIcon.supportsMessages():
            self.tray.showMessage(
                "No internet connection", f"Since {moment(self._offline_since)}. {self._price_age()} "
                f"{APP_NAME} checks them as soon as it is back.",
                app_icon(offline=True), 8000)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not event.spontaneous():              # opened, or back from the tray
            was = self._fitted[2] if self._fitted else None
            self._fit_to_screen()
            for after in (0, 250):
                QTimer.singleShot(after, self, lambda: self._settle(was))
        self.pages.back_in_sight()
        self._watch_from_afar()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        if not event.spontaneous():
            self._keep_size()
        self._watch_from_afar()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:         # to the taskbar, or back
            self._watch_from_afar()
            QTimer.singleShot(0, self, self._back_to_its_own_size)   # once it has it

    def _on_catalog_changed(self) -> None:
        self.refresh_all()
        self.settings_view.refresh_crawl_status()
        self.settings_view.refresh_index_status()
        self._update_review_count()
        self._show_notice()
        self._check_delisting()

    def _check_delisting(self) -> None:
        """One full crawl that counts no absences can be chance; two in a row
        means delisting has stopped. Settings says why, from the first on."""
        paused = [scrape.shop_name(s) for s in self.settings.tracked_shops()
                  if discovery.delisting_paused(self.db, s)[0] >= 2]
        self._delisting_note = (f"Products no longer sold at {' and '.join(paused)} may still be "
                                "listed - see Settings"
                                if paused else "")
        self._update_status()

    def _show_notice(self) -> None:
        """What the shipped decisions changed, until you have read it."""
        self.notice_bar.say(decisions.notice(self.db))

    def _notice_read(self) -> None:
        self.db.set_meta(SHIPPED_NOTICE_META_KEY, "0 0")
        self._show_notice()

    def _on_reviewed(self) -> None:
        self._update_review_count()
        self.pages.touched()                     # the figures it changed

    def _update_review_count(self) -> None:
        waiting = sum(map(self.db.review_count, self.settings.shown_countries()))
        button = self._buttons.get("review")
        if button:
            button.setText(f"To review ({waiting:,})" if waiting else "To review")

    def _manual_poll(self) -> None:
        """Check now and Retry. Without a connection both are a real try at one."""
        self._show_trying()
        self._set_status("checking")
        self.fetcher.poll_now()

    def _on_cycle(self, movements: List, source_label: str, error: str) -> None:
        if self._offline_since is None:              # nothing was checked without one
            self._last_poll = datetime.now(timezone.utc)
        else:
            self.banner.failed(datetime.now(timezone.utc))
        self._crawl_progress = ""
        for board in self.dashboards.values():
            board.set_crawl_progress("")
        self._source_label = source_label
        self._set_status("error" if error else "ok", error)
        self.settings_view.refresh_index_status()    # a failed fetch shows there
        read, self._read = self._read, self._last_price()
        if movements or read != self._read:          # the same price again is news too
            self.refresh_all()
        if movements:
            biggest = max(movements, key=lambda m: abs(m.change_pct))
            self.flash(f"{len(movements)} price(s) moved \u00b7 biggest: "
                       f"{biggest.name} {biggest.change_pct:+.1f}%")
        self._check_alerts()

    def _check_alerts(self) -> None:
        for hit in [hit for country in self.settings.shown_countries()
                    for hit in alerts.evaluate(self.db, country)]:
            message = hit.body(self.settings.money_for(hit.country))
            self.flash(message)
            if self.settings.notifications and QSystemTrayIcon.supportsMessages():
                self.tray.showMessage(hit.title(), message, app_icon(), 8000)
        self.settings_view.refresh_alerts()
        self.pages.prepare_soon()

    # -- status -----------------------------------------------------------
    def _on_clock(self) -> None:
        self._update_status()
        if not self._crawl_progress and not self.pages.preparing.isActive():
            self.pages.prepare_soon()            # an hour has passed, or something was missed

    def _set_status(self, state: str, detail: str = "") -> None:
        c = palette(self.settings.theme)
        colour = {"ok": c["fall"], "checking": c["focus"], "error": c["rise"]}.get(state, c["flat"])
        self.status_dot.setStyleSheet(f"color:{colour};")
        self._status_state = state
        self._status_detail = detail
        self._update_status()

    def _update_status(self) -> None:
        state = getattr(self, "_status_state", "ok")
        detail = getattr(self, "_status_detail", "")
        if state == "checking" and (self._offline_since is None or self._crawl_progress):
            self.status_text.setText(f"Crawling {self._crawling} \u2014 {self._crawl_progress}"
                                     if self._crawl_progress else "Checking prices\u2026")
            return
        if self._last_poll:
            ago = (datetime.now(timezone.utc) - self._last_poll).total_seconds()
            checked = "last checked " + ("just now" if ago < 90 else (
                f"{int(ago // 60)} min ago" if ago < 5400 else
                self._last_poll.astimezone().strftime("%d %b %H:%M")))
        else:
            checked = "not checked yet"
        if self._offline_since is not None:          # the banner has the rest
            retry = min(self.settings.poll_seconds, OFFLINE_RETRY_SECONDS) // 60
            text = "Offline \u00b7 " + ("trying now\u2026" if state == "checking" else
                                       f"trying again every {retry} min")
            if not self.banner.isHidden():
                self._describe_outage()              # the prices get older
        else:
            text = f"{self._tracking()} \u00b7 {checked} \u00b7 "
            text += (detail if state == "error" and detail else
                     f"checks every {self.settings.poll_minutes} min")
        if self._delisting_note:
            text += f" \u00b7 {self._delisting_note}"
        self.status_text.setText(text)
        last_round = getattr(self, "_source_label", "")
        self.status_text.setToolTip(text + (f"\nLast check: {last_round}" if last_round else ""))

    def _tracking(self) -> str:
        """What is being followed - not what the last check happened to read."""
        if self.settings.tracked_shops():
            return f"Tracking {self.settings.shops_label()}"
        return ("Reading your sources.json" if self.settings.use_live_sources
                else "No shop is being tracked")

    def flash(self, message: str) -> None:
        self.flash_text.setText(message)
        QTimer.singleShot(9000, lambda: self.flash_text.setText(""))

    # -- refresh ----------------------------------------------------------
    def refresh_all(self) -> None:
        """There is new data. In the tray nobody sees it: showEvent takes it up."""
        if self._out_of_sight():
            self.pages.touched()
        else:
            self.pages.changed()

    def _on_settings_changed(self) -> None:
        self.fetcher.apply_settings(self.settings.poll_seconds, self.settings.use_live_sources)
        self.pages.touched()
        self._follow_countries()
        self._update_review_count()
        self._check_delisting()

    # -- theming ----------------------------------------------------------
    def apply_theme(self, theme: str) -> None:
        """Switch what is on screen at once, and the hidden views after it, one at
        a time, so the window keeps answering.

        Each part has its own stylesheet. One on the application restyles every
        widget in the process in a single go, including some 300 that pyqtgraph
        makes for context menus nobody opens."""
        self.settings.theme = theme
        self.settings.save()
        self._sheet = stylesheet(theme)
        self.backdrop.set_colour(palette(theme)["bg"])
        for part in (self.banner, self.notice_bar, self.nav, self.status_strip,
                     self.tray.contextMenu()):
            part.setStyleSheet(self._sheet)
        self._focus_ring.set_colour(palette(theme)["focus"])
        self.pages.set_style(self._sheet)
        self._set_status(getattr(self, "_status_state", "ok"),
                         getattr(self, "_status_detail", ""))
        self.themed.emit(theme)

    # -- its place on the screen ------------------------------------------
    def _room(self) -> tuple:
        """The screen without the taskbar, how high the title bar is, and the scaling."""
        return (self.screen().availableGeometry(), self.windowHandle().frameMargins().top(),
                self.devicePixelRatioF())

    def _at_its_own_size(self) -> bool:
        return not self.windowState() & (Qt.WindowMinimized | Qt.WindowMaximized
                                         | Qt.WindowFullScreen)

    def _fit_to_screen(self) -> None:
        """Whole on the screen: as it opens, and as it comes back from the tray, when the
        screen or its scaling may be another. Maximised, Windows sees to its size."""
        if self._fitted is None:
            self.windowHandle().screenChanged.connect(self._follow_screen)
            self._follow_screen()
        free, title, _ = now = self._room()
        # Its place counts only with its size: one the screen cut down is centred again.
        at = (self.geometry().topLeft() if self._fitted and self.size() == self._wanted
              else None)
        self.setMinimumSize(smallest(free, title))
        if not self._at_its_own_size():
            return
        where = fit(free, title, self._wanted, at)
        if where != self.geometry():
            self.setGeometry(where)
        self._fitted, self._given = now, where.size()

    def _back_to_its_own_size(self) -> None:
        """From the taskbar, or from maximised: only a screen that is another by now is a
        reason to move it."""
        if self.isVisible() and self._at_its_own_size() and self._fitted != self._room():
            self._fit_to_screen()

    def _settle(self, was: Optional[float]) -> None:
        """Once it shows. Windows tells a hidden window of new scaling only then: its title
        bar grew after it was fitted, and pushed the status line behind the taskbar. `was`:
        the scaling before. With the same, a new size by now is one you gave it."""
        now = self._room()
        resized = was not in (None, now[2]) and self.size() != self._given
        if self.isVisible() and self._at_its_own_size() and (resized or self._fitted != now):
            self._fit_to_screen()

    def _keep_size(self) -> None:
        """Remember the size you gave it. Not one that Windows gave it for new scaling."""
        if (self._fitted is not None and self._at_its_own_size() and self.size() != self._given
                and self._fitted == self._room()):
            self._wanted = self._given = self.size()

    def _follow_screen(self, *_which) -> None:
        """Also called for a screen it is no longer on: that changes nothing."""
        self.screen().availableGeometryChanged.connect(self._lower_minimum)
        self._lower_minimum()

    def _lower_minimum(self, *_which) -> None:
        """The screen got smaller with the window on it. It keeps its place, but must be
        able to get as small as the screen now is, or it can't even be maximised on it."""
        free, title, _ = self._room()
        self.setMinimumSize(self.minimumSize().boundedTo(smallest(free, title)))

    # -- window lifecycle -------------------------------------------------
    def restore(self) -> None:
        """Bring the window up from the tray or the taskbar, maximised if it was."""
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def _really_quit(self) -> None:
        self._quitting = True
        self.close()                                 # closeEvent ends the app

    def sheet(self) -> str:
        return self._sheet

    def _delete_all_data(self) -> None:
        folder = data_dir()
        why = link_refused(folder)
        if why:
            MessageBox.warning(self.settings_view, "Nothing was deleted", why)
            return
        if DeleteDataDialog(self.db, folder, self.settings_view).exec() == QDialog.Accepted:
            self.delete_data = True
            self._really_quit()

    def _go_quiet(self) -> None:
        """Before all data is deleted: nothing that is still on its way - a timer, a
        page the worker just read, the monthly prices - may reach the database again."""
        self.fetcher.blockSignals(True)
        self.settings_view.blockSignals(True)
        for timer in self.findChildren(QTimer):
            timer.stop()

    def closeEvent(self, event) -> None:  # noqa: N802
        """Hide in the tray, or close for real and end the app with it. Qt is told not to
        end when the last window closes (app.main), as a hidden one is no reason to. So a
        real close has to: without it the app ran on unseen, collecting nothing."""
        if (not self._quitting and self.settings.minimise_to_tray
                and QSystemTrayIcon.isSystemTrayAvailable() and self.tray.isVisible()):
            event.ignore()
            self.hide()
            if QSystemTrayIcon.supportsMessages():
                self.tray.showMessage(
                    APP_NAME,
                    "Still watching prices in the background. Right-click here to quit.",
                    app_icon(), 4000)
            return
        try:
            try:
                self.fetcher.shutdown()
            except Exception:                 # noqa: BLE001
                pass
            if self.delete_data:
                self._go_quiet()
            else:
                self.settings.save()
            self._clock.stop()
            self.pages.stop()                        # or it would open the database again
            self.db.close(for_good=self.delete_data)
        except Exception:                         # noqa: BLE001
            # Said here: Qt passes it on only once the window is closed, and by then, with
            # the app ending, it sometimes got lost.
            log.exception("something went wrong on the way out")
        finally:                                     # whatever went wrong, never half closed
            self.tray.hide()                         # or Windows shows it until you point at it
            event.accept()
            QApplication.instance().quit()
