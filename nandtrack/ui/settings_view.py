"""Settings: polling, appearance, notifications, data sources, active alerts."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QFormLayout, QFrame,
                               QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QLineEdit, QPushButton, QScrollArea,
                               QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget, QHeaderView)

from .. import countries, discovery, marketdata, scrape
from ..config import CURRENCIES, INDEX_URL, is_web_address
from ..paths import data_dir, sources_path
from ..sources import HttpSource
from .dialogs import MessageBox
from .theme import palette
from .widgets import DropDown, NumberBox, TickBox

SOURCES_TEMPLATE = {
    "retailer": "my-retailer",
    "timeout": 12,
    "products": {
        "nvme-sn850x-2tb": {
            "url": "https://example.com/wd-black-sn850x-2tb",
            "selector": "span.price",
            "regex": "([0-9][0-9.,]*)",
        }
    },
}


class SettingsView(QWidget):
    changed = Signal()
    theme_changed = Signal(str)
    notice = Signal(str)
    crawl_requested = Signal()
    delete_requested = Signal()
    _index_fetched = Signal(str, object)         # the address, a marketdata.Fetched

    def __init__(self, db, settings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self.settings = settings
        self._loading = False
        self._index_fetched.connect(self._on_index_fetched)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 12)
        outer.setSpacing(12)

        title = QLabel("Settings")
        title.setObjectName("Heading")
        outer.addWidget(title)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(14)
        layout.addWidget(self._updates_group())
        layout.addWidget(self._appearance_group())
        layout.addWidget(self._notifications_group())
        layout.addWidget(self._discovery_group())
        layout.addWidget(self._data_group())
        layout.addWidget(self._index_group())
        layout.addWidget(self._alerts_group())
        layout.addWidget(self._delete_group())
        layout.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

    # -- groups -----------------------------------------------------------
    def _updates_group(self) -> QGroupBox:
        box = QGroupBox("Updates")
        form = QFormLayout(box)
        form.setSpacing(9)

        self.interval = NumberBox()
        self.interval.setRange(1, 180)
        self.interval.setSuffix(" minutes")
        self.interval.setValue(self.settings.poll_minutes)
        self.interval.valueChanged.connect(self._save)
        form.addRow("Check for new prices every", self.interval)

        self.tray = TickBox("Close to the notification area instead of quitting")
        self.tray.setChecked(self.settings.minimise_to_tray)
        self.tray.toggled.connect(self._save)
        form.addRow("", self.tray)

        from .. import autostart
        self.autostart = TickBox("Start with Windows, minimised to the notification area")
        self.autostart.setToolTip(
            "Crawls only run while NANDTrack is open. With this on it opens at "
            "sign-in, in the notification area, and keeps collecting prices.")
        self.autostart.setChecked(self.settings.start_with_windows)
        self.autostart.toggled.connect(self._on_autostart)
        self.autostart.setVisible(autostart.supported())
        if autostart.scratch_folder():             # only the real data folder decides
            self.autostart.setEnabled(False)
            self.autostart.setToolTip("")
        form.addRow("", self.autostart)
        self.autostart_why = QLabel(
            "Can\u2019t be changed here: this copy runs on another data folder (NANDTRACK_HOME).\n"
            "Change it in the copy that runs on your own data.")
        self.autostart_why.setObjectName("SubHeading")
        self.autostart_why.setContentsMargins(24, 0, 0, 0)       # under the text, not the box
        self.autostart_why.setVisible(autostart.supported() and autostart.scratch_folder())
        form.addRow("", self.autostart_why)
        return box

    def _on_autostart(self, on: bool) -> None:
        from .. import autostart
        if self._loading or not autostart.applies():
            return
        if not autostart.sync(on):
            self.notice.emit("Windows start-up could not be changed - details in nandtrack.log")
        elif on and autostart.switched_off_in_task_manager():
            self.notice.emit("Task Manager has NANDTrack switched off under Startup, so "
                             "Windows won't start it until you switch it on there")
        self._save()

    def _appearance_group(self) -> QGroupBox:
        box = QGroupBox("Appearance")
        form = QFormLayout(box)
        form.setSpacing(9)

        self.theme = DropDown()
        self.theme.addItem("Dark", "dark")
        self.theme.addItem("Light", "light")
        self.theme.setCurrentIndex(0 if self.settings.theme == "dark" else 1)
        self.theme.currentIndexChanged.connect(self._on_theme)
        form.addRow("Theme", self.theme)

        self.currency = DropDown()
        for code in CURRENCIES:
            self.currency.addItem(code, code)
        index = self.currency.findData(self.settings.currency)
        self.currency.setCurrentIndex(max(index, 0))
        self.currency.currentIndexChanged.connect(self._save)
        form.addRow("Currency symbol", self.currency)

        note = QLabel("The symbol is cosmetic. Prices are stored in whatever currency "
                      "your sources quote.")
        note.setObjectName("CardFoot")
        note.setWordWrap(True)
        form.addRow("", note)

        self.chart_mode = DropDown()
        self.chart_mode.addItem("Price", "price")
        self.chart_mode.addItem("Change since start of view", "percent")
        self.chart_mode.setCurrentIndex(0 if self.settings.default_chart_mode == "price" else 1)
        self.chart_mode.currentIndexChanged.connect(self._save)
        form.addRow("Charts open in", self.chart_mode)
        return box

    def _notifications_group(self) -> QGroupBox:
        box = QGroupBox("Notifications")
        form = QFormLayout(box)
        form.setSpacing(9)

        self.notify = TickBox("Show a desktop notification when an alert fires")
        self.notify.setChecked(self.settings.notifications)
        self.notify.toggled.connect(self._save)
        form.addRow("", self.notify)

        self.threshold = NumberBox()
        self.threshold.setRange(1, 50)
        self.threshold.setSuffix(" %")
        self.threshold.setValue(int(self.settings.notify_threshold_pct))
        self.threshold.valueChanged.connect(self._save)
        self.threshold.setToolTip("What a new alert starts at; you can change it for each one")
        form.addRow("Default alert threshold", self.threshold)
        return box

    def _discovery_group(self) -> QGroupBox:
        box = QGroupBox("Shop discovery")
        layout = QVBoxLayout(box)
        layout.setSpacing(9)

        explain = QLabel(
            "Find what a shop sells from its own category pages, and record a real "
            "price for every product on each crawl. Shops are crawled one after another. "
            "Products you star also have their own page read at each check. Nothing is "
            "fetched from a shop until you switch it on; switching it off keeps what was "
            "recorded."
        )
        explain.setObjectName("CardFoot")
        explain.setWordWrap(True)
        layout.addWidget(explain)

        self.shop_boxes: Dict[str, TickBox] = {}
        self.shop_status: Dict[str, QLabel] = {}
        whose = ""
        for shop in sorted(scrape.offered(), key=lambda s: countries.every().index(s.country)):
            if shop.country != whose:
                whose = shop.country
                heading = QLabel(countries.get(whose).name)
                heading.setObjectName("GroupHeading")
                layout.addWidget(heading)
            tick = TickBox(f"Track what {shop.name} sells")
            tick.setChecked(self.settings.tracks(shop.key))
            tick.toggled.connect(self._save)
            layout.addWidget(tick)
            about = QLabel(f"Reads {shop.crawls}." if shop.crawls else "")
            status = QLabel()
            for label in (about, status):
                label.setObjectName("CardFoot")
                label.setWordWrap(True)
                label.setContentsMargins(24, 0, 0, 0)
                layout.addWidget(label)
            self.shop_boxes[shop.key], self.shop_status[shop.key] = tick, status
        self.discovery = next(iter(self.shop_boxes.values()))     # what a new user starts with

        self.delisting_note = QLabel()
        self.delisting_note.setObjectName("Warning")
        self.delisting_note.setWordWrap(True)
        layout.addWidget(self.delisting_note)

        row = QHBoxLayout()
        self.crawl_button = QPushButton("Crawl now")
        self.crawl_button.clicked.connect(self._crawl_now)
        row.addWidget(self.crawl_button)
        row.addStretch(1)
        layout.addLayout(row)

        self.refresh_crawl_status()
        return box

    def set_discovery(self, on: bool) -> None:
        """Switch the first shop on or off as if its box were ticked."""
        self.discovery.setChecked(on)
        self._save()

    def _crawl_now(self) -> None:
        self.crawl_requested.emit()
        self.notice.emit(f"Crawling {self.settings.shops_label()} - progress shows in the status bar")

    def refresh_crawl_status(self) -> None:
        if not hasattr(self, "crawl_button"):
            return
        self.crawl_button.setEnabled(any(b.isChecked() for b in self.shop_boxes.values()))
        self._refresh_delisting_note()
        for shop, label in self.shop_status.items():
            label.setText(self._last_crawl(shop))

    def _last_crawl(self, shop: str) -> str:
        rows = self.db.crawls(shop, limit=1)
        if not rows:
            return ("Not crawled yet: it starts with the next check, or with Crawl now."
                    if self.shop_boxes[shop].isChecked() else "Never crawled.")
        last = rows[0]
        when = datetime.fromisoformat(last["stamp"]).astimezone().strftime("%d %b %H:%M")
        state = {"running": "still running", "abandoned": "abandoned",
                 "done": "complete" if last["complete"] else "done, some lists incomplete"}
        return (f"Last crawl: {last['kind']}, started {when} - "
                f"{state.get(last['state'], last['state'])}.")

    def _refresh_delisting_note(self) -> None:
        lines = []
        for shop in self.settings.tracked_shops():
            count, why = discovery.delisting_paused(self.db, shop)
            if count:
                told = (f"The last full crawl {why}, so it can't tell what is gone."
                        if count == 1 else f"The last {count} full crawls couldn't tell what "
                        f"is gone: the latest {why}.")
                lines.append(f"Products that {scrape.shop_name(shop)} has stopped selling may "
                             f"still be listed here. {told} Prices are still recorded. This "
                             "ends by itself with the next full crawl that reads everything.")
        self.delisting_note.setText("\n".join(lines))
        self.delisting_note.setVisible(bool(lines))

    def _data_group(self) -> QGroupBox:
        box = QGroupBox("Price sources")
        layout = QVBoxLayout(box)
        layout.setSpacing(9)

        explain = QLabel(
            "Every price in the app is one a shop reported. Shop discovery covers what "
            "the shops above list; for a product they don't, write its page into a "
            "sources.json file and it is read at each check."
        )
        explain.setObjectName("CardFoot")
        explain.setWordWrap(True)
        layout.addWidget(explain)

        self.live = TickBox("Use sources.json for live prices")
        self.live.setChecked(self.settings.use_live_sources)
        self.live.toggled.connect(self._save)
        layout.addWidget(self.live)

        self.source_status = QLabel()
        self.source_status.setObjectName("CardFoot")
        self.source_status.setWordWrap(True)
        layout.addWidget(self.source_status)

        row = QHBoxLayout()
        create = QPushButton("Create a starter sources.json")
        create.clicked.connect(self._create_sources)
        open_folder = QPushButton("Open data folder")
        open_folder.setObjectName("Ghost")
        open_folder.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_dir()))))
        row.addWidget(create)
        row.addWidget(open_folder)
        row.addStretch(1)
        layout.addLayout(row)

        self._refresh_source_status()
        return box

    def _index_group(self) -> QGroupBox:
        box = QGroupBox("Monthly memory prices")
        layout = QVBoxLayout(box)
        layout.setSpacing(9)

        explain = QLabel(
            "Dashed lines behind the dashboard\u2019s chart: the cheapest DDR5, DDR4 and NVMe per "
            f"GB on Amazon each month, in dollars, from {marketdata.FEED_NAME}. They are context "
            "and never enter a price, a figure or an alert. SATA SSDs show NVMe as a stand-in; "
            "there are no graphics cards in it yet. Stanford\u2019s terms allow personal, "
            "non-commercial use."
        )
        explain.setObjectName("CardFoot")
        explain.setWordWrap(True)
        layout.addWidget(explain)

        form = QFormLayout()
        form.setSpacing(9)

        self.index_provider = DropDown()
        self.index_provider.addItem("Stanford memory prices", marketdata.FEED)
        self.index_provider.addItem("None", "off")
        index = self.index_provider.findData(self.settings.index_provider)
        self.index_provider.setCurrentIndex(index)
        self.index_provider.currentIndexChanged.connect(self._on_provider)
        form.addRow("Dashed lines", self.index_provider)

        # There to follow the file if it moves. It can't be left empty or hold
        # something that isn't an address: _on_index_url puts a working one back.
        self.index_url = QLineEdit(self.settings.index_url)
        self.index_url.setPlaceholderText(INDEX_URL)
        self.index_url.setCursorPosition(0)
        self.index_url.editingFinished.connect(self._on_index_url)
        form.addRow("File address", self.index_url)
        self.index_labels = [form.labelForField(self.index_url)]

        self.index_hours = NumberBox()
        self.index_hours.setRange(1, 168)
        self.index_hours.setSuffix(" hours")
        self.index_hours.setValue(self.settings.index_refresh_hours)
        self.index_hours.valueChanged.connect(self._save)
        form.addRow("Look for a new month every", self.index_hours)
        self.index_labels.append(form.labelForField(self.index_hours))
        layout.addLayout(form)

        row = QHBoxLayout()
        self.index_test = QPushButton("Fetch it now")
        self.index_test.clicked.connect(self._fetch_index)
        row.addWidget(self.index_test)
        row.addStretch(1)
        layout.addLayout(row)

        self.index_status = QLabel()
        self.index_status.setObjectName("CardFoot")
        self.index_status.setWordWrap(True)
        layout.addWidget(self.index_status)

        self._index_address = self.settings.index_url     # what the copy on file came from
        self._fetching_index = False
        self.refresh_index_status()
        return box

    def _on_provider(self) -> None:
        self._save()
        marketdata.load_into_chart(self.db, self.settings)     # shows or drops it at once
        self.refresh_index_status()
        if self.settings.index_provider != "off" and not all(
                self.db.index_series(c, marketdata.FEED) for c in marketdata.SERIES):
            self._fetch_index()

    def _on_index_url(self) -> None:
        """Done typing: keep a web address, and put the last good one back
        otherwise. Emptied, it goes back to Stanford's."""
        typed = self.index_url.text().strip()
        refused = bool(typed) and not is_web_address(typed)
        if not typed:
            self.settings.index_url = INDEX_URL
        self._save()
        self.index_url.setText(self.settings.index_url)
        self.index_url.setCursorPosition(0)
        if self.settings.index_url != self._index_address:
            self._fetch_index()
        elif refused:
            self.index_status.setText(
                f"\u201c{typed}\u201d is not a web address, so the last one was put back. "
                + marketdata.status(self.db, self.settings))

    def refresh_index_status(self) -> None:
        on = self.settings.index_provider != "off"
        for part in (self.index_url, self.index_hours, *self.index_labels):
            part.setEnabled(on)
        self.index_test.setEnabled(on and not self._fetching_index)
        self.index_status.setText("Fetching\u2026" if on and self._fetching_index
                                  else marketdata.status(self.db, self.settings))

    def _fetch_index(self) -> None:
        """Off this thread: a site that doesn't answer would hold the window."""
        self._save()
        if self._fetching_index or self.settings.index_provider == "off":
            return
        url = self._index_address = self.settings.index_url
        self._fetching_index = True
        self.refresh_index_status()

        def work() -> None:
            fetched = marketdata.fetch(url)
            try:
                self._index_fetched.emit(url, fetched)
            except RuntimeError:                 # the window closed meanwhile
                pass
        threading.Thread(target=work, name="monthly-prices", daemon=True).start()

    def _on_index_fetched(self, url: str, fetched) -> None:
        self._fetching_index = False
        if url != self.settings.index_url:       # changed while it was on its way
            self._fetch_index()
            self.refresh_index_status()
            return
        if marketdata.store(self.db, fetched):
            marketdata.load_into_chart(self.db, self.settings)
            self.notice.emit("Monthly prices updated")
        self.refresh_index_status()

    def _alerts_group(self) -> QGroupBox:
        box = QGroupBox("Active alerts")
        layout = QVBoxLayout(box)
        layout.setSpacing(9)

        self.alerts_table = QTableWidget(0, 4)
        self.alerts_table.setHorizontalHeaderLabels(
            ["Product", "Triggers at", "Measured from", ""])
        self.alerts_table.verticalHeader().setVisible(False)
        self.alerts_table.setShowGrid(False)
        self.alerts_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.alerts_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.alerts_table.setMaximumHeight(190)
        header = self.alerts_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.alerts_table.cellClicked.connect(self._maybe_delete_alert)
        layout.addWidget(self.alerts_table)

        self.alerts_note = QLabel()
        self.alerts_note.setObjectName("CardFoot")
        layout.addWidget(self.alerts_note)
        self.refresh_alerts()
        return box

    def _delete_group(self) -> QGroupBox:
        box = QGroupBox("Delete all data")
        layout = QVBoxLayout(box)
        layout.setSpacing(9)
        explain = QLabel(
            "Removes everything NANDTrack made on this computer - every recorded price, your "
            "stars, alerts, review decisions and settings - and closes it. You see exactly "
            "what goes, and can save a backup, before anything is deleted.")
        explain.setObjectName("CardFoot")
        explain.setWordWrap(True)
        layout.addWidget(explain)
        row = QHBoxLayout()
        self.delete_button = QPushButton("Delete all data\u2026")
        self.delete_button.clicked.connect(self.delete_requested)
        row.addWidget(self.delete_button)
        row.addStretch(1)
        layout.addLayout(row)
        return box

    # -- behaviour --------------------------------------------------------
    def refresh(self) -> None:
        """What this page reports. The settings themselves are only ever set here."""
        self.refresh_alerts()
        self.refresh_crawl_status()
        self.refresh_index_status()
        self._refresh_source_status()

    def refresh_alerts(self) -> None:
        rules = [(country, rule) for country in self.settings.shown_countries()
                 for rule in self.db.alerts(country, enabled_only=False)]
        self.alerts_table.setRowCount(len(rules))
        for r, (country, rule) in enumerate(rules):
            self.alerts_table.setItem(r, 0, QTableWidgetItem(rule["name"]))
            paused = rule["status"] == "delisted"
            trigger = QTableWidgetItem(f"\u00b1{float(rule['threshold']):.1f}%"
                                       + (" \u00b7 paused" if paused else ""))
            if paused:
                trigger.setToolTip("The shop no longer lists this product; the alert "
                                   "picks up again if it comes back")
            self.alerts_table.setItem(r, 1, trigger)
            self.alerts_table.setItem(
                r, 2, QTableWidgetItem(self.settings.money_for(country)(rule["reference"])))
            remove = QTableWidgetItem("Remove")
            remove.setData(Qt.UserRole, int(rule["id"]))
            remove.setForeground(QColor(palette(self.settings.theme)["danger_ink"]))
            self.alerts_table.setItem(r, 3, remove)
        self.alerts_note.setText(
            "Set an alert from any category view: select one product, then "
            "\u201cAlert me when this moves\u201d."
            if not rules else f"{len(rules)} alert(s) armed."
        )

    def _maybe_delete_alert(self, row: int, column: int) -> None:
        if column != 3:
            return
        item = self.alerts_table.item(row, column)
        if not item:
            return
        self.db.delete_alert(int(item.data(Qt.UserRole)))
        self.refresh_alerts()
        self.notice.emit("Alert removed")

    def _refresh_source_status(self) -> None:
        source = HttpSource()
        if source.available():
            count = len(source.config.get("products", {}))
            self.source_status.setText(
                f"sources.json found: {count} product(s) mapped to {source.name}.")
        else:
            self.source_status.setText(
                f"No live sources yet \u2014 {source.error or 'sources.json is empty'}.")

    def _create_sources(self) -> None:
        path = sources_path()
        if path.exists():
            answer = MessageBox.question(
                self, "Replace sources.json?",
                "A sources.json already exists. Replace it with the starter template?")
            if answer != QMessageBox.Yes:
                return
        try:
            path.write_text(json.dumps(SOURCES_TEMPLATE, indent=2), encoding="utf-8")
        except OSError as exc:
            MessageBox.warning(self, "Could not write the file", str(exc))
            return
        self._refresh_source_status()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        self.notice.emit(f"Starter template written to {path}")

    def _on_theme(self) -> None:
        if self._loading:                        # told of a switch, not asking for one
            return
        self._save()
        self.theme_changed.emit(self.theme.currentData())

    def _save(self) -> None:
        if self._loading:
            return
        s = self.settings
        s.poll_minutes = self.interval.value()
        s.minimise_to_tray = self.tray.isChecked()
        s.start_with_windows = self.autostart.isChecked()
        s.theme = self.theme.currentData()
        s.currency = self.currency.currentData()
        s.default_chart_mode = self.chart_mode.currentData()
        s.notifications = self.notify.isChecked()
        s.notify_threshold_pct = float(self.threshold.value())
        s.use_live_sources = self.live.isChecked()
        for shop, tick in getattr(self, "shop_boxes", {}).items():
            s.track(shop, tick.isChecked())
        if hasattr(self, "index_provider"):
            s.index_provider = self.index_provider.currentData()
            url = self.index_url.text().strip()
            if is_web_address(url):              # it may be half typed
                s.index_url = url
            s.index_refresh_hours = self.index_hours.value()
        s.save()
        self._refresh_source_status()
        self.refresh_crawl_status()
        self.changed.emit()

    def apply_theme(self, theme: str) -> None:
        self._loading = True
        self.theme.setCurrentIndex(0 if theme == "dark" else 1)
        self._loading = False
        self.refresh_alerts()
