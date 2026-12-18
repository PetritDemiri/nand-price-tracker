"""Dashboard: where every category's real index stands, and what moved this week."""

from __future__ import annotations

from typing import Dict

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
                               QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from .. import analytics
from ..catalog import CATEGORIES, CATEGORY_ORDER
from .charts import PriceChart, Series
from .theme import change_colour
from .widgets import CategoryCard, StatBlock, format_change, num_font


# The shop discovery crawls, and the meta key that remembers "Not now".
SHOP = "gjirafa50"
FIRST_RUN_DISMISSED = "first_run_dismissed"


class Dashboard(QWidget):
    open_category = Signal(str)
    open_product = Signal(int)
    start_tracking = Signal()

    def __init__(self, db, settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.settings = settings
        self._cards: Dict[str, CategoryCard] = {}
        self._crawl_progress = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 12)
        root.setSpacing(14)

        root.addLayout(self._build_header())
        root.addWidget(self._build_first_run())
        root.addLayout(self._build_cards())

        middle = QHBoxLayout()
        middle.setSpacing(14)
        middle.addWidget(self._build_index_panel(), 3)
        middle.addWidget(self._build_movers_panel(), 2)
        root.addLayout(middle, 1)

    # -- construction -----------------------------------------------------
    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(14)

        left = QVBoxLayout()
        left.setSpacing(2)
        title = QLabel("Where prices stand today")
        title.setObjectName("Heading")
        self.subtitle = QLabel()
        self.subtitle.setObjectName("SubHeading")
        left.addWidget(title)
        left.addWidget(self.subtitle)
        row.addLayout(left)
        row.addStretch(1)

        self.basket = StatBlock("A mid-range build's memory bill")
        self.basket.setMinimumWidth(270)
        row.addWidget(self.basket)
        return row

    def _build_first_run(self) -> QFrame:
        """Shown until the first crawl finishes: what tracking costs, and a way
        to start it. Nothing is fetched from the shop before you press Start."""
        self.first_run = QFrame()
        self.first_run.setObjectName("Panel")
        layout = QVBoxLayout(self.first_run)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(6)

        self.first_run_title = QLabel()
        self.first_run_title.setObjectName("Heading")
        self.first_run_title.setStyleSheet("font-size:15px;")
        self.first_run_text = QLabel()
        self.first_run_text.setObjectName("CardFoot")
        self.first_run_text.setWordWrap(True)
        layout.addWidget(self.first_run_title)
        layout.addWidget(self.first_run_text)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.start_button = QPushButton("Start tracking")
        self.start_button.setObjectName("Primary")
        self.start_button.clicked.connect(self.start_tracking)
        self.not_now = QPushButton("Not now")
        self.not_now.setObjectName("Ghost")
        self.not_now.clicked.connect(self._dismiss_first_run)
        row.addWidget(self.start_button)
        row.addWidget(self.not_now)
        row.addStretch(1)
        layout.addLayout(row)
        return self.first_run

    def _dismiss_first_run(self) -> None:
        self.db.set_meta(FIRST_RUN_DISMISSED, "1")
        self._update_first_run()

    def set_crawl_progress(self, text: str) -> None:
        self._crawl_progress = text
        self._update_first_run()

    def _update_first_run(self) -> None:
        crawled = bool(self.db.crawls(SHOP, state="done", limit=1))
        tracking = bool(getattr(self.settings, "discovery", False))
        dismissed = self.db.get_meta(FIRST_RUN_DISMISSED) == "1"
        if crawled or (dismissed and not tracking):
            self.first_run.hide()
            return
        self.first_run.show()
        if tracking:
            self.first_run_title.setText("The first crawl is under way")
            self.first_run_text.setText(
                (f"Now reading: {self._crawl_progress}. " if self._crawl_progress else
                 "It starts with the next check. ")
                + "The first crawl reads every listing page, about 260 page loads over "
                "15 minutes. Each category fills in as its list finishes; the price index "
                "begins once a crawl is complete, and its first change comes with the "
                "next one.")
            self.start_button.hide()
            self.not_now.hide()
            return
        self.first_run_title.setText("Track what Gjirafa50 sells")
        self.first_run_text.setText(
            "NANDTrack follows every memory module, graphics card and SSD in Gjirafa50's "
            "listings, with a real price for each on every crawl. Its price history starts "
            "with your first crawl: until then there is no price in the app, only the dashed "
            "curve below, which is a model. The first crawl reads every "
            "listing page: about 260 page loads over 15 minutes. After that, a daily crawl of "
            "the in-stock pages takes about 60 page loads and 3 minutes, and a weekly one "
            "rereads everything to learn what is out of stock or gone. Nothing is fetched "
            "until you start; you can stop it in Settings. The dashed lines below are the "
            "modelled curve from published contract pricing: context, not prices.")
        self.start_button.show()
        self.not_now.show()

    def _build_cards(self) -> QGridLayout:
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, key in enumerate(CATEGORY_ORDER):
            card = CategoryCard(key, self.settings.theme)
            card.clicked.connect(self.open_category)
            self._cards[key] = card
            grid.addWidget(card, 0, i)
            grid.setColumnStretch(i, 1)
        return grid

    def _build_index_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("Every category\u2019s price index")
        title.setObjectName("Heading")
        title.setStyleSheet("font-size:15px;")
        head.addWidget(title)
        head.addStretch(1)
        # "Real prices" - the crawls only, no modelled curve - is the default;
        # the longer ranges bring the modelled curve back as context.
        self._range = "real"
        self._range_buttons: Dict[str, QPushButton] = {}
        group = QButtonGroup(panel)
        group.setExclusive(True)
        for key, label, tip in (
                ("real", "Real prices", "Only the period the shop's crawls cover"),
                ("3m", "3M", "Three months, with the modelled curve as context"),
                ("1y", "1Y", "A year, with the modelled curve as context"),
                ("all", "All", "The whole modelled shortage, as context")):
            btn = QPushButton(label)
            btn.setObjectName("Range")
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.setMinimumWidth(46)
            btn.clicked.connect(lambda _=False, k=key: self.set_range(k))
            group.addButton(btn)
            self._range_buttons[key] = btn
            head.addWidget(btn)
        self._range_buttons["real"].setChecked(True)
        layout.addLayout(head)

        self.chart = PriceChart(self.settings.theme)
        self.chart.set_mode("price")
        self.chart.set_value_label("index (100 = first crawl)")
        layout.addWidget(self.chart, 1)

        self.legend_note = QLabel()
        self.legend_note.setObjectName("CardFoot")
        self.legend_note.setWordWrap(True)
        layout.addWidget(self.legend_note)
        return panel

    def _build_movers_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        title = QLabel("Moved most this week")
        title.setObjectName("Heading")
        title.setStyleSheet("font-size:15px;")
        layout.addWidget(title)

        self.movers = QTableWidget(0, 3)
        self.movers.setHorizontalHeaderLabels(["Product", "Now", "7 days"])
        self.movers.verticalHeader().setVisible(False)
        self.movers.setAlternatingRowColors(True)
        self.movers.setSelectionBehavior(QTableWidget.SelectRows)
        self.movers.setEditTriggers(QTableWidget.NoEditTriggers)
        self.movers.setShowGrid(False)
        header = self.movers.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.movers.cellDoubleClicked.connect(self._on_mover_activated)
        layout.addWidget(self.movers, 1)

        self.movers_empty = QLabel("Nothing to compare yet: a product\u2019s 7-day change "
                                   "needs shop prices a week apart.")
        self.movers_empty.setObjectName("CardFoot")
        self.movers_empty.setWordWrap(True)
        layout.addWidget(self.movers_empty)

        self.watch_note = QLabel()
        self.watch_note.setObjectName("CardFoot")
        self.watch_note.setWordWrap(True)
        layout.addWidget(self.watch_note)
        return panel

    # -- data -------------------------------------------------------------
    def refresh(self) -> None:
        money = self.settings.money
        cats = analytics.category_stats(self.db)
        for stat in cats:
            self._cards[stat.key].update_stat(stat, money)

        # Solid: the real index from the shop's crawls. Dashed, behind it: the
        # modelled curve, rebased to the same day, for the shortage's shape.
        series = [Series(stat.label, [(p.when, p.value) for p in stat.index], stat.colour,
                         backdrop=stat.modelled)
                  for stat in cats]
        self.chart.set_money_formatter(lambda v, d=1: f"{v:,.1f}")
        self.chart.set_series(series)
        self.set_range(self._range)

        self._fill_movers()
        self._fill_bill()
        self._update_provenance(cats)
        self._update_first_run()

        last = self.db.last_ts()
        listed = sum(c.listed for c in cats)
        in_stock = sum(c.in_stock for c in cats)
        self.subtitle.setText(
            f"{listed:,} products listed \u00b7 {in_stock:,} in stock \u00b7 "
            + (f"last shop price {last.astimezone().strftime('%d %b %H:%M')}" if last
               else "no shop prices yet")
        )

    def _fill_bill(self) -> None:
        bill = analytics.memory_bill(self.db)
        parts = " + ".join(line.part for line in bill.lines)
        if bill.total is None:
            missing = [line.part for line in bill.lines if line.price is None]
            self.basket.set("\u2014", f"{parts} \u00b7 nothing in stock yet for "
                            + ", ".join(missing))
            self.basket.setToolTip("The cheapest in-stock match for each part, from the "
                                   "latest complete crawl.")
            return
        money = self.settings.money
        colour = change_colour(self.settings.theme, bill.month) if bill.month is not None else None
        self.basket.set(money(bill.total, 0),
                        f"{format_change(bill.month, 1)} in 30 days \u00b7 {parts}", colour)
        self.basket.setToolTip(
            "The cheapest in-stock match for each part, from the crawl of "
            f"{bill.when.astimezone().strftime('%d %b %Y')}:\n"
            + "\n".join(f"{line.part}: {line.name} at {money(line.price)}"
                        for line in bill.lines))

    def set_range(self, key: str) -> None:
        """Real prices (default): the crawled period, modelled curve hidden.
        3M / 1Y / All: that span, with the modelled curve behind as context.
        With no real index yet, the modelled curve is all there is to show."""
        self._range = key
        self._range_buttons[key].setChecked(True)
        real_only = key == "real" and self.chart.has_data()
        self.chart.set_backdrop_visible(not real_only)
        if real_only:
            self.chart.zoom_to_data()
        elif key in ("3m", "1y"):
            self.chart.zoom_to_days(90 if key == "3m" else 365)
        else:
            self.chart.reset_view()
        if hasattr(self, "_provenance"):
            self.legend_note.setText(self._provenance())

    def _update_provenance(self, cats) -> None:
        """Say plainly where the lines on this chart came from."""
        from .. import market
        from ..marketdata import LAST_REPORTED
        started = [c.started for c in cats if c.started]
        if started:
            first = min(started).astimezone().strftime("%d %b %Y")
            real = (f"Solid lines are real price indexes from the shop\u2019s crawls: the same "
                    f"products compared crawl to crawl, 100 on the first ({first}).")
        else:
            real = ("No real index yet: it begins at 100 on the first complete crawl and "
                    "moves as later crawls price the same products.")
            if (not getattr(self.settings, "discovery", False)
                    and self.db.get_meta(FIRST_RUN_DISMISSED) == "1"):
                real += " Turn on shop discovery in Settings to start it."
        feed = self.db.get_meta("index_feed") if market.has_extension() else None
        source = (f"published contract pricing to {LAST_REPORTED.strftime('%d %B %Y')} "
                  f"and {feed} since" if feed else "published contract pricing")
        model = (f"Dashed lines are the modelled category curve from {source}, rebased to "
                 "the same day, to show the shortage\u2019s shape; they are context, not prices.")
        hidden = ("The modelled curve is hidden here: 3M, 1Y and All show it as context.")
        self._provenance = lambda: f"{real} " + (
            hidden if self._range == "real" and self.chart.has_data() else model)
        self.legend_note.setText(self._provenance())

    def _fill_movers(self) -> None:
        rows = analytics.movers(self.db, days=7, limit=10)
        self.movers.setRowCount(len(rows))
        self.movers_empty.setVisible(not rows)
        for r, (stat, change) in enumerate(rows):
            name = QTableWidgetItem(stat.name)
            name.setData(Qt.UserRole, stat.id)
            name.setToolTip(f"{stat.brand} \u00b7 {stat.interface}\nDouble-click to open the chart")
            dot = QColor(CATEGORIES[stat.category]["colour"])
            name.setForeground(QBrush(dot.lighter(120)))

            price = QTableWidgetItem(self.settings.money(stat.current))
            price.setFont(num_font(10))
            price.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

            pct = QTableWidgetItem(format_change(change))
            pct.setFont(num_font(10, QFont.DemiBold))
            pct.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            pct.setForeground(QBrush(QColor(change_colour(self.settings.theme, change))))

            self.movers.setItem(r, 0, name)
            self.movers.setItem(r, 1, price)
            self.movers.setItem(r, 2, pct)

        watched = analytics.product_stats(self.db, watched_only=True)
        if watched:
            names = ", ".join(w.name.split("(")[0].strip() for w in watched[:3])
            self.watch_note.setText(f"On your watchlist: {names}"
                                    + (f" and {len(watched) - 3} more" if len(watched) > 3 else ""))
        else:
            self.watch_note.setText("Nothing on your watchlist yet. Star a product in any "
                                    "category view to follow it here.")

    def _on_mover_activated(self, row: int, _column: int) -> None:
        item = self.movers.item(row, 0)
        if item:
            self.open_product.emit(int(item.data(Qt.UserRole)))

    # -- theming ----------------------------------------------------------
    def apply_theme(self, theme: str) -> None:
        for card in self._cards.values():
            card.set_theme(theme)
        self.chart.apply_theme(theme)
        self.refresh()
