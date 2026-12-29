"""Dashboard: where every category's real index stands, and what moved this week.

It fits the window it is given: too narrow for the chart and the movers side by
side, they go one under the other and the cards drop their trend lines; too low
for everything, the page scrolls. Nothing is squeezed below what it needs.
"""

from __future__ import annotations

import csv
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import analytics, countries, marketdata, scrape
from ..parts import Parts, whole
from ..paths import exports_dir
from ..catalog import CATEGORIES, CATEGORY_ORDER
from .charts import PriceChart, Series
from .dialogs import MessageBox
from .names import Label, shorten
from .theme import change_colour, palette
from .widgets import (DOT_ROLE, ButtonRow, CategoryCard, DottedNames, LinkLine, NoteLabel,
                      StatBlock, ToggleButton, at_shop, file_mark, format_change, num_font,
                      open_shop_page, scrolling_page, set_sheet)


# The meta key that remembers "Not now".
FIRST_RUN_DISMISSED = "first_run_dismissed"
# How each shop's own index lines are drawn, in the shops' order: dots, then
# dash-dot. Never plain dashes, which are the monthly prices.
SHOP_DASHES = ((1, 3), (7, 3, 1, 3), (1, 2, 1, 6), (10, 3, 1, 3, 1, 3))
# The least that reads: a plot its y-axis label fits beside, and a movers table
# with room for a product's name.
CHART_MIN_HEIGHT = 160
# One point on an index of 100. Half a point is a move the index is there to show.
INDEX_SMALLEST_RANGE = 0.01
MOVERS_MIN_WIDTH = 300
# The table under the cards shows one of two lists: (its title, its last column).
MOVED, BACK = ("Moved most this week", "7 days"), ("Back in stock this week", "Change")
WATCH_NAME_MOST = 48                    # letters of each of the three names under the movers
MARGIN, GAP, SCROLL_BAR = 20, 14, 10
RANGE_WIDTH = 83                        # the short ones too: easy to hit, in one rhythm
RANGE_DAYS = {"3m": 90, "1y": 365}      # the ranges that end today


def _names(names) -> str:
    names = list(names)
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


def _dearer(change: float) -> str:
    whole = round(change)
    return (f"{abs(whole):,}% {'dearer' if whole > 0 else 'cheaper'}" if whole
            else "about the same price")


def _drawn_as(stats) -> str:
    """The monthly prices these categories are drawn with, and how many of their listings
    they fit: "DDR5 for Desktop RAM (60% of its listings) and Laptop RAM (56%)"."""
    by_source: Dict[str, list] = {}
    said = False                             # what the share is of, once
    for stat in stats:
        share = stat.shares.get(stat.context_source)
        of = "" if share is None else f" ({share:.0%}{'' if said else ' of its listings'})"
        said = said or share is not None
        by_source.setdefault(stat.context_source, []).append(stat.label + of)
    return ", ".join(f"{source} for {_names(some)}" for source, some in by_source.items())


class Dashboard(QWidget):
    open_category = Signal(str)
    open_product = Signal(int)
    start_tracking = Signal()
    saved = Signal(str)                    # what was written where, for the status bar

    def __init__(self, db, settings, country: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.settings = settings
        self.country = country or countries.first()      # whose figures: never another's
        self._cards: Dict[str, CategoryCard] = {}
        self._crawl_progress = ""
        self._notes: tuple = ()          # under the chart: real prices only, with the dashes
        self._cats: list = []
        self._indexed: list = []         # shops with an index of their own, by key
        self._moved: list = []           # the two lists of the movers' table ...
        self._returns: list = []
        self._show_back = False          # ... which it shows; never remembered ...
        self._shown: tuple = ()          # ... and what it says: (title, rows)
        self._bill_change = None         # the memory bill's, in 30 days, which colours it

        self.scroll = scrolling_page(self, by_key=True)
        root = QVBoxLayout(self.scroll.widget())
        root.setContentsMargins(MARGIN, 14, MARGIN, 8)
        root.setSpacing(GAP)

        root.addLayout(self._build_header())
        root.addWidget(self._build_first_run())
        root.addLayout(self._build_cards())

        self.middle = QHBoxLayout()
        self.middle.setSpacing(GAP)
        self.index_panel = self._build_index_panel()
        self.middle.addWidget(self.index_panel, 3)
        self.movers_panel = self._build_movers_panel()
        self.middle.addWidget(self.movers_panel, 2)
        root.addLayout(self.middle, 1)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.arrange()

    def arrange(self) -> None:
        """Side by side while both panels fit, else one under the other. Also asked
        while the page is settled: at its first size its text has no font yet, and
        seems to need less room than it does."""
        room = self.width() - 2 * MARGIN - SCROLL_BAR
        movers = max(MOVERS_MIN_WIDTH, self.movers_panel.minimumSizeHint().width())
        narrow = self.index_panel.minimumSizeHint().width() + GAP + movers > room
        self.middle.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight)
        for card in self._cards.values():
            card.set_compact(narrow)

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
        row.addLayout(left, 1)

        self.basket = StatBlock("A mid-range build's memory bill")
        self.basket.setMinimumWidth(320)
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
        crawled = any(self.db.crawls(s.key, state="done", limit=1) for s in self._shops())
        tracking = any(self.settings.tracks(s.key) for s in self._shops())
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
                + f"The first crawl reads every listing page: {self._first_crawls()}. "
                "Each category fills in as its list finishes; the price index "
                "begins once a crawl is complete, and its first change comes with the "
                "next one.")
            self.start_button.hide()
            self.not_now.hide()
            return
        shops = self.settings.shops_label(self.country)
        self.first_run_title.setText(f"Track what {shops} sells")
        self.first_run_text.setText(
            f"NANDTrack follows every memory module, graphics card and SSD in {shops}'s "
            "listings, with a real price for each on every crawl. Its price history starts "
            "with your first crawl: until then there is no price in the app. The first crawl reads every "
            f"listing page: {self._first_crawls()}. After that, a daily crawl of "
            "the in-stock pages takes 60 to 90 page loads and 3 to 5 minutes, and a weekly one "
            "rereads everything to learn what is out of stock or gone. Nothing is fetched "
            "until you start; you can stop it in Settings.")
        self.start_button.show()
        self.not_now.show()

    def _shops(self) -> list:
        """The shops of the country this page shows."""
        return scrape.offered(self.country)

    def _first_crawls(self) -> str:
        """What the first crawl costs at the shops switched on (the first, if none)."""
        shops = self._shops()
        on = [s for s in shops if self.settings.tracks(s.key)] or shops[:1]
        return on[0].first_crawl if len(on) == 1 else _names(
            f"{s.name} {s.first_crawl}" for s in on)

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
        self.index_title = QLabel()
        self.index_title.setObjectName("Heading")
        self.index_title.setStyleSheet("font-size:15px;")
        head.addWidget(self.index_title)
        head.addStretch(1)
        # One per shop, shown once two shops have an index: that shop's own lines.
        self.shop_row = QWidget()
        shop_row = QHBoxLayout(self.shop_row)
        shop_row.setContentsMargins(0, 0, 0, 0)
        shop_row.setSpacing(6)
        shop_label = QLabel("Add one shop\u2019s own index")
        shop_label.setObjectName("CardFoot")
        shop_row.addWidget(shop_label)
        self._shop_buttons: Dict[str, QPushButton] = {}
        for shop in self._shops():
            btn = ToggleButton(shop.name)
            btn.setIconSize(QSize(34, 10))
            btn.setToolTip(f"{shop.name}'s own index in each category: a thin line in the "
                           "category's colour, 100 on its own first crawl")
            btn.toggled.connect(lambda on, k=shop.key: self._show_shop(k, on))
            btn.hide()
            self._shop_buttons[shop.key] = btn
            shop_row.addWidget(btn)
        shop_row.addStretch(1)
        self.shop_row.hide()
        # "Real prices" - the crawls only - is the default; the longer ranges have the
        # monthly prices behind, if there are any. Each is there only while it has more to
        # show than Real prices: see _ranges().
        self._range = "real"
        self._range_buttons: Dict[str, QPushButton] = {}
        group = QButtonGroup(panel)
        group.setExclusive(True)
        self.range_row = ButtonRow(layout.spacing())
        for key, label, tip in (
                ("real", "Real prices", "Only the period the crawls cover"),
                ("3m", "3M", "The last three months, with any monthly prices behind"),
                ("1y", "1Y", "The last year, with any monthly prices behind"),
                ("all", "All", "Everything on file, with any monthly prices since September 2025")):
            btn = ToggleButton(label, at_least=RANGE_WIDTH)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _=False, k=key: self.set_range(k))
            group.addButton(btn)
            self._range_buttons[key] = btn
            self.range_row.add(btn)
        head.addWidget(self.range_row)
        self._range_buttons["real"].setChecked(True)
        layout.addLayout(head)
        layout.addWidget(self.shop_row)

        self.chart = PriceChart(self.settings.theme, smallest=INDEX_SMALLEST_RANGE)
        self.chart.plot.setMinimumHeight(CHART_MIN_HEIGHT)
        self.chart.set_mode("price")
        self.chart.set_value_label("index (100 = first crawl)")
        layout.addWidget(self.chart, 1)

        # As in the categories. Export data is the real index alone. An export
        # holds only what comes from prices a shop showed: never the outside
        # prices drawn behind it.
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch(1)
        self.export_btn = QPushButton("Export data")
        self.export_btn.setObjectName("Ghost")
        self.export_btn.setToolTip("Every category's real index, across the shops and each "
                                   "shop's own, as CSV - not the dashed lines")
        self.export_btn.clicked.connect(self._export_csv)
        png_btn = QPushButton("Save chart")
        png_btn.setObjectName("Ghost")
        png_btn.setToolTip("The chart as it is drawn now, with its legend, as PNG")
        png_btn.clicked.connect(self._export_png)
        actions.addWidget(self.export_btn)
        actions.addWidget(png_btn)
        layout.addLayout(actions)

        self.legend_note = NoteLabel()
        self.legend_note.setObjectName("CardFoot")
        layout.addWidget(self.legend_note)
        return panel

    def _build_movers_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)             # ten rows and all three lines fit at the first size

        self.movers_title = QLabel(MOVED[0])
        self.movers_title.setObjectName("Heading")
        self.movers_title.setStyleSheet("font-size:15px;")
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(self.movers_title)
        head.addStretch(1)
        # As in the review list and the categories. Double-click still opens the
        # product in its category, as it always has.
        self.mover_page_btn = QPushButton("Open shop page")
        self.mover_page_btn.setObjectName("Ghost")
        self.mover_page_btn.setToolTip("The selected product's page at its shop, in your "
                                       "browser. Double-click a row to see it in its category.")
        self.mover_page_btn.setEnabled(False)
        self.mover_page_btn.clicked.connect(self._open_mover_page)
        head.addWidget(self.mover_page_btn)
        layout.addLayout(head)

        self.movers = QTableWidget(0, 3)
        self.movers.setObjectName("Movers")
        self.movers.setHorizontalHeaderLabels(["Product", "Now", MOVED[1]])
        self.movers.setItemDelegateForColumn(0, DottedNames(self.movers))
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
        self.movers.itemSelectionChanged.connect(self._sync_mover_page)
        layout.addWidget(self.movers, 1)

        self.movers_empty = QLabel("Nothing to compare yet: a product\u2019s 7-day change "
                                   "needs shop prices a week apart.")
        self.movers_empty.setObjectName("CardFoot")
        self.movers_empty.setWordWrap(True)
        layout.addWidget(self.movers_empty)

        self.back_line = LinkLine()
        self.back_line.pressed.connect(self._switch_list)
        self.back_line.hide()
        layout.addWidget(self.back_line)

        self.watch_note = QLabel()
        self.watch_note.setObjectName("CardFoot")
        self.watch_note.setWordWrap(True)
        layout.addWidget(self.watch_note)
        return panel

    # -- data -------------------------------------------------------------
    def refresh(self) -> None:
        whole(self.refresh_in_parts())

    def refresh_in_parts(self) -> Parts[None]:
        country = self.country
        money = self.settings.shown_money(country)
        products = yield from analytics.product_stats_in_parts(self.db, country)   # once for all
        yield from analytics.link_in_parts(self.db, country)
        yield
        cats = analytics.category_stats(self.db, country, products)
        for stat in cats:
            self._cards[stat.key].update_stat(stat, money)

        self._cats = cats
        self._indexed = [s.key for s in self._shops() if any(s.key in c.by_shop for c in cats)]
        several = len(self._indexed) > 1
        self.index_title.setText(f"Price index across {countries.get(country).name}")
        self.shop_row.setVisible(several)
        for key, btn in self._shop_buttons.items():
            btn.setVisible(several and key in self._indexed)
        self._draw_line_icons()
        self.chart.set_money_formatter(lambda v, d=1: f"{v:,.1f}")
        self._update_provenance(cats)
        yield
        yield from self._draw_index_in_parts()
        self.export_btn.setEnabled(bool(self.index_rows()))

        yield
        self._moved = analytics.movers(self.db, country, limit=10, products=products)
        self._returns = analytics.came_back(self.db, country, products)
        self._show_back = self._show_back and bool(self._returns)
        self._fill_movers(self._place())
        self._sync_mover_page()                 # its product may have a page only now
        self._fill_watch_note()
        yield
        self._fill_bill((yield from analytics.memory_bill_in_parts(self.db, country)))
        yield
        self._update_first_run()
        self.arrange()                          # the shop buttons change what fits

        last = self.db.last_ts(country)
        listed = sum(c.listed for c in cats)
        in_stock = sum(c.in_stock for c in cats)
        self.subtitle.setText(
            f"{listed:,} products listed \u00b7 {in_stock:,} in stock \u00b7 "
            + (f"last shop price {last.astimezone().strftime('%d %b %H:%M')}" if last
               else "no shop prices yet")
        )

    def _draw_index(self) -> None:
        whole(self._draw_index_in_parts())

    def _draw_index_in_parts(self) -> Parts[None]:
        """Solid: each category's real index, across the shops. Thin, when asked
        for: each shop's own, always in the chart so that asking moves nothing.
        Dashed, behind: the context - outside prices by the month, where there are
        any - rebased to when the index starts."""
        series = [Series(stat.label, [(p.when, p.value) for p in stat.index], stat.colour,
                         bold=True, backdrop=stat.context, backdrop_source=stat.context_source,
                         backdrop_stand_in=stat.key in marketdata.STAND_INS)
                  for stat in self._cats]
        for i, (key, btn) in enumerate(self._shop_buttons.items()):
            if len(self._indexed) > 1:
                series += [Series(self._shop_line(stat, key),
                                  [(p.when, p.value) for p in stat.by_shop[key]], stat.colour,
                                  thin=SHOP_DASHES[i % len(SHOP_DASHES)], shown=btn.isChecked())
                           for stat in self._cats if key in stat.by_shop]
        ranges = self._ranges()
        for key, btn in self._range_buttons.items():
            btn.setVisible(key in ranges)
        gone = self._range not in ranges and self._range != "real"
        if (yield from self.chart.renew_in_parts(series)) or gone:
            self.set_range("real" if gone else self._range)

    def _ranges(self) -> tuple:
        """The range buttons with something to choose: all of them with monthly prices
        behind. Without, 3M and 1Y once the real prices are longer than that and still
        reach into it. All would be Real prices again, and Real prices alone no choice."""
        if any(stat.context for stat in self._cats):
            return tuple(self._range_buttons)
        when = [p.when for stat in self._cats for p in stat.index]
        if not when:
            return ()
        first, last, now = min(when), max(when), datetime.now(timezone.utc)
        longer = [key for key, days in RANGE_DAYS.items()
                  if last - first > timedelta(days=days) and last > now - timedelta(days=days)]
        return ("real", *longer) if longer else ()

    def index_rows(self) -> List[list]:
        """The real index, as Export data writes it: each category across the
        shops, then each shop's own. Nothing from `context`, the dashed lines."""
        rows = []
        for stat in getattr(self, "_cats", []):
            lines = [("all shops", stat.index)] + [
                (scrape.shop_name(key), stat.by_shop[key])
                for key in (s.key for s in self._shops()) if key in stat.by_shop]
            for index, points in lines:
                rows += [[stat.label, index, p.when.astimezone(timezone.utc).isoformat(),
                          round(p.value, 4)] for p in points]
        return rows

    def _export_csv(self) -> None:
        rows = self.index_rows()
        if not rows:
            return
        default = exports_dir() / f"nandtrack-index{file_mark(self.country)}.csv"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export the price index", str(default), "CSV files (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["category", "index", "timestamp_utc", "value_100_at_first_crawl"])
                writer.writerows(rows)
        except OSError as exc:
            MessageBox.warning(self, "Export failed", f"That file could not be written.\n\n{exc}")
            return
        self.saved.emit(f"Saved the price index ({len(rows)} values) to {path}")

    def _export_png(self) -> None:
        default = exports_dir() / f"nandtrack-index{file_mark(self.country)}.png"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save chart", str(default), "PNG image (*.png)")
        if not path:
            return
        if self.chart.save_png(path):
            self.saved.emit(f"Chart saved to {path}")
        else:
            MessageBox.warning(self, "Save failed", "The chart image could not be written.")

    @staticmethod
    def _shop_line(stat, shop: str) -> str:
        return f"{stat.label}, {scrape.shop_name(shop)}"

    def _show_shop(self, shop: str, on: bool) -> None:
        for stat in self._cats:
            self.chart.show_series(self._shop_line(stat, shop), on)

    def _draw_line_icons(self) -> None:
        for i, btn in enumerate(self._shop_buttons.values()):
            btn.setIcon(self._line_icon(SHOP_DASHES[i % len(SHOP_DASHES)]))

    def _line_icon(self, dashes) -> QIcon:
        pixmap = QPixmap(34, 10)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        pen = QPen(QColor(palette(self.settings.theme)["ink"]), 2.2)
        pen.setDashPattern([float(d) for d in dashes])
        painter.setPen(pen)
        painter.drawLine(1, 5, 30, 5)      # one whole pattern of each
        painter.end()
        return QIcon(pixmap)

    def _fill_bill(self, bill: analytics.Bill) -> None:
        self._bill_change = bill.month if bill.total is not None else None
        parts = " + ".join(line.part for line in bill.lines)
        if bill.total is None:
            missing = [line.part for line in bill.lines if line.price is None]
            self.basket.set("\u2014", f"{parts} \u00b7 nothing in stock yet for "
                            + ", ".join(missing))
            self.basket.setToolTip("The cheapest in-stock match for each part, from the "
                                   "latest complete crawl.")
            return
        money = self.settings.shown_money(self.country)
        self.basket.set(money(bill.total, 0),
                        parts if bill.month is None else
                        f"{format_change(bill.month, 1)} in 30 days \u00b7 {parts}",
                        self._bill_colour())
        self.basket.setToolTip(
            "The cheapest in-stock match for each part, from the crawl of "
            f"{bill.when.astimezone().strftime('%d %b %Y')}:\n"
            + "\n".join(f"{line.part}: {line.name} at "
                        f"{at_shop(money(line.price), line.shop)}" for line in bill.lines))

    def _bill_colour(self):
        return (None if self._bill_change is None
                else change_colour(self.settings.theme, self._bill_change))

    def set_range(self, key: str) -> None:
        """Real prices (default): the crawled period, context hidden.
        3M / 1Y / All: that span, with the context behind, if there is any."""
        self._range = key
        self._range_buttons[key].setChecked(True)
        real_only = key == "real" and self.chart.has_data()
        self.chart.set_backdrop_visible(not real_only)
        if real_only:
            self.chart.zoom_to_data()
        elif key in RANGE_DAYS:
            self.chart.zoom_to_days(RANGE_DAYS[key])
        else:
            self.chart.reset_view()
        if self._notes:
            self._show_note()

    def _update_provenance(self, cats) -> None:
        """Say plainly where the lines on this chart came from."""
        started = [c.started for c in cats if c.started]
        if started:
            first = min(started).astimezone().strftime("%d %b %Y")
            real = ("Solid lines are real price indexes of what is in stock, 100 at the start "
                    f"({first}).")
            if len(self._indexed) > 1:
                real += (f" They combine {_names(map(scrape.shop_name, self._indexed))}, each "
                         "weighing the same; the shop buttons add each one\u2019s own.")
        else:
            real = ("No real index yet: it begins at 100 on the first complete crawl and "
                    "moves as later crawls price the same products.")
            if (not any(self.settings.tracks(s.key) for s in self._shops())
                    and self.db.get_meta(FIRST_RUN_DISMISSED) == "1"):
                real += " Turn on shop discovery in Settings to start it."
        behind = f"{real} {self._context_note(cats)}"
        self._notes = ((f"{real} 3M, 1Y and All add monthly prices from Amazon as dashed lines."
                        if any(c.context for c in cats) else behind), behind)
        self.legend_note.keep_room_for(self._notes)
        self._show_note()

    def _context_note(self, cats) -> str:
        """Where the dashed lines come from, which prices each category is drawn with, how
        many of its listings those are, and which only stand in. Short: at 125 % scaling
        a line more makes the page scroll."""
        drawn = [c for c in cats if c.context]
        if not drawn:
            if self.settings.index_provider == "off":
                return "Settings can add monthly memory prices as dashed lines."
            return ("The monthly prices haven\u2019t been read yet"
                    + (": Settings says why." if self.db.get_meta("index_problem") else "."))
        last = max(c.context[-1][0] for c in drawn)
        own = [c for c in drawn if c.key not in marketdata.STAND_INS]
        stand_ins = [c for c in drawn if c.key in marketdata.STAND_INS]
        note = ("Dashed, as context: the cheapest price per GB on Amazon each month, in dollars, "
                f"to {last:%b %Y}, from {marketdata.FEED_NAME}.")
        if own:
            note += f" Rings: {_drawn_as(own)}."
        if stand_ins:
            note += f" Diamonds, a stand-in: {_drawn_as(stand_ins)}."
        if len(drawn) < len(cats):
            note += f" None for {_names(c.label for c in cats if not c.context)} yet."
        return note

    def _show_note(self) -> None:
        alone, behind = self._notes
        self.legend_note.setText(alone if self._range == "real" and self.chart.has_data()
                                 else behind)

    @contextmanager
    def _columns_still(self):
        """Fit the columns to what is in them once, not after every cell: with a hundred
        rows and more, each cell measured them all again."""
        header = self.movers.horizontalHeader()
        for column in (1, 2):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
        try:
            yield
        finally:
            for column in (1, 2):
                header.setSectionResizeMode(column, QHeaderView.ResizeToContents)

    def _fill_movers(self, place: Optional[tuple] = None) -> None:
        """The list that is chosen, from what refresh() read, back at `place`. One that
        would say what the table says already is left as it is."""
        title, last = BACK if self._show_back else MOVED
        self.movers_title.setText(title)
        chosen = ([(r.stat, r.change, self._was(r)) for r in self._returns] if self._show_back
                  else [(stat, change, "") for stat, change in self._moved])
        # Beside the other list it leaves its room empty, so that the table stays as it is.
        policy = self.movers_empty.sizePolicy()
        policy.setRetainSizeWhenHidden(not self._moved)
        self.movers_empty.setSizePolicy(policy)
        self.movers_empty.setVisible(not chosen)
        self._show_back_line()

        money = self.settings.shown_money(self.country)
        rows = [(stat.id, stat.name, stat.category,
                 f"{stat.name}\n{CATEGORIES[stat.category]['label']} \u00b7 "
                 f"{at_shop(stat.brand, stat.shop)} \u00b7 {stat.interface}\n"
                 f"{was}Double-click to open the chart",
                 money(stat.current), change)
                for stat, change, was in chosen]
        if (title, rows) == self._shown:
            return
        self._shown = (title, rows)
        plain, bold = num_font(10), num_font(10, QFont.DemiBold)
        with self._columns_still():
            self.movers.horizontalHeaderItem(2).setText(last)
            self.movers.setRowCount(len(rows))
            for r, (pid, text, category, tip, now, change) in enumerate(rows):
                name = QTableWidgetItem(text)
                name.setData(Qt.UserRole, pid)
                name.setToolTip(tip)
                name.setData(DOT_ROLE, CATEGORIES[category]["colour"])

                price = QTableWidgetItem(now)
                price.setFont(plain)
                price.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

                pct = QTableWidgetItem(format_change(change))
                pct.setData(Qt.UserRole, change)
                pct.setFont(bold)
                pct.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                pct.setForeground(QBrush(QColor(change_colour(self.settings.theme, change))))

                self.movers.setItem(r, 0, name)
                self.movers.setItem(r, 1, price)
                self.movers.setItem(r, 2, pct)
        self._go_to(place)

    def _was(self, item) -> str:
        """The tooltip's line on what a product cost before it was gone."""
        seen, back = (f"{when.astimezone():%d %b %Y}" for when in (item.old_seen, item.back))
        money = self.settings.shown_money(self.country)
        return (f"Old price {money(item.old_price)}, last seen {seen} "
                f"\u00b7 back in stock {back}\n")

    def _show_back_line(self) -> None:
        returns = self._returns
        self.back_line.setVisible(bool(returns))
        if not returns:
            return
        average = _dearer(analytics.average_change(returns))
        self.back_line.show_turn((
            (f"{len(returns):,} back in stock, {'on average ' if len(returns) > 1 else ''}{average}",
             "Show them"),
            ("Compared with their old price", "Show moved most")), int(self._show_back))
        by_kind = {key: [r for r in returns if r.stat.category == key] for key in CATEGORY_ORDER}
        self.back_line.setToolTip("Back in stock this week, against the last price before:\n"
                                  + "\n".join(
                                      f"{CATEGORIES[key]['label']}: {len(some):,}, "
                                      f"{_dearer(analytics.average_change(some))}"
                                      for key, some in by_kind.items() if some))

    def _switch_list(self) -> None:
        self._show_back = not self._show_back
        self._fill_movers()

    def _place(self) -> tuple:
        """(the product selected, its column, the products from the top one in view on),
        by what they are, not by row: new data puts others in their rows."""
        top = self.movers.verticalScrollBar().value()
        picked = self._selected_mover()
        if not top and picked is None:
            return None, 0, []                      # at the start, where the newest come in
        return picked, max(0, self.movers.currentColumn()), [
            self.movers.item(row, 0).data(Qt.UserRole)
            for row in range(top, self.movers.rowCount())]

    def _go_to(self, place: Optional[tuple]) -> None:
        picked, column, below = place or (None, 0, [])
        rows = {self.movers.item(row, 0).data(Qt.UserRole): row
                for row in range(self.movers.rowCount())}
        if picked in rows:
            self.movers.setCurrentCell(rows[picked], column)
        else:
            self.movers.selectionModel().clear()
        top = next((rows[pid] for pid in below if pid in rows), 0)
        if rows:
            self.movers.scrollToItem(self.movers.item(top, 0), QTableWidget.PositionAtTop)

    def _fill_watch_note(self) -> None:
        watched = self.db.products(self.country, watched_only=True)
        if watched:
            first = [w["name"] for w in watched[:3]]
            # The same product at two shops: the shop tells which is which.
            names = [Label("", w["name"], f" ({scrape.shop_name(w['shop'])})"
                           if w["shop"] and first.count(w["name"]) > 1 else "")
                     for w in watched[:3]]
            texts = shorten(names, lambda _, text: len(text) <= WATCH_NAME_MOST)
            self.watch_note.setText("On your watchlist: " + ", ".join(texts)
                                    + (f" and {len(watched) - 3} more" if len(watched) > 3 else ""))
            self.watch_note.setToolTip("" if texts == [str(name) for name in names]
                                       else "\n".join(map(str, names)))
        else:
            self.watch_note.setToolTip("")
            whose = (f" from {countries.get(self.country).name}"
                     if len(self.settings.shown_countries()) > 1 else "")
            self.watch_note.setText(f"Nothing{whose} on your watchlist yet. Star a product in any "
                                    "category view to follow it here.")

    def _selected_mover(self):
        rows = {i.row() for i in self.movers.selectedIndexes()}
        item = self.movers.item(rows.pop(), 0) if len(rows) == 1 else None
        return int(item.data(Qt.UserRole)) if item else None

    def _mover_url(self) -> str:
        pid = self._selected_mover()
        row = self.db.product(pid) if pid is not None else None
        return (row["url"] or "") if row else ""

    def _sync_mover_page(self) -> None:
        self.mover_page_btn.setEnabled(bool(self._mover_url()))

    def _open_mover_page(self) -> None:
        open_shop_page(self._mover_url())

    def _on_mover_activated(self, row: int, _column: int) -> None:
        item = self.movers.item(row, 0)
        if item:
            self.open_product.emit(int(item.data(Qt.UserRole)))

    # -- theming ----------------------------------------------------------
    def apply_theme(self, theme: str) -> None:
        """Recolour what is shown; nothing is read from the database again."""
        for card in self._cards.values():
            card.set_theme(theme)
        self.chart.apply_theme(theme)
        self.set_range(self._range)              # drawing it anew fitted it its own way
        self._draw_line_icons()
        colour = self._bill_colour()
        set_sheet(self.basket.value, f"color:{colour};" if colour else "")
        with self._columns_still():
            for row in range(self.movers.rowCount()):
                pct = self.movers.item(row, 2)
                pct.setForeground(QBrush(QColor(change_colour(theme, pct.data(Qt.UserRole)))))
