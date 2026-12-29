"""One category in detail: filter the table, select rows, overlay the charts."""

from __future__ import annotations

import csv
import re
from functools import cmp_to_key, lru_cache
from typing import Dict, Iterable, List, Optional

from PySide6.QtCore import (QAbstractTableModel, QCollator, QEvent, QItemSelection,
                            QItemSelectionModel, QModelIndex, QSize, Qt, QTimer, Signal)
from PySide6.QtGui import QBrush, QColor, QFont, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QBoxLayout, QDialog,
                               QMenu, QFrame,
                               QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QSplitter, QStyle,
                               QStyleOptionViewItem,
                               QTableView, QVBoxLayout, QWidget, QFileDialog)

from .. import analytics, classify, countries, review, scrape
from ..analytics import ProductStat
from ..catalog import CATEGORIES
from ..parts import Parts, whole
from ..paths import exports_dir
from .add_product import AddProductDialog
from .charts import SERIES_COLOURS, PriceChart, Series
from .dialogs import MessageBox
from .focus import Cells
from .names import Label
from .theme import change_colour, palette
from .widgets import (STAR_SIZE, STOCK_MARK_SIZE, DropDown, ElidedLabel, NameDelegate,
                      NameLabel, SortHeader, StockMark, TickBox, ask_number, at_shop, file_mark,
                      fit_columns, format_change, num_font, open_shop_page, paint_star,
                      paint_stock_mark, scrolling_page, without_shadow)

OUT_OF_STOCK_ROLE = int(Qt.UserRole) + 2      # the price cell: out of stock at the last check
WATCHED_ROLE = int(Qt.UserRole) + 3           # the star's cell: on your watchlist
# What ProductModel.data() answers.
_TEXT, _INK, _FONT, _ALIGN, _TIP, _ID, _SPOKEN = map(int, (
    Qt.DisplayRole, Qt.ForegroundRole, Qt.FontRole, Qt.TextAlignmentRole, Qt.ToolTipRole,
    Qt.UserRole, Qt.AccessibleTextRole))
_ANSWERED = frozenset((_TEXT, _INK, _FONT, _ALIGN, _TIP, _ID, _SPOKEN, OUT_OF_STOCK_ROLE,
                       WATCHED_ROLE))
_CENTRED, _RIGHT = Qt.AlignCenter, Qt.AlignRight | Qt.AlignVCenter
PRICE_COLUMN = 4
STAR_WIDTH = 32                          # the whole cell takes the click, not just the star

COLUMNS = ["", "Product", "Shop", "Capacity", "Now", "Since first seen", "7 days", "Peak"]
# What the two changes compare: the tooltips of their headings.
COMPARES = {5: "From the first price seen to the latest one, as the shop listed them, in stock "
               "or not",
            6: "Only for a product that was in stock both now and a week ago, as in \u201cMoved "
               "most this week\u201d"}
# What each column shows of a ProductStat.
_FIELDS = ("watched", "name", "shop", "capacity_gb", "current", "since_first", "week", "peak")
NAME_MIN_WIDTH = 180
PANELS_MIN_HEIGHT = 320                  # table and chart; in a lower window the page scrolls
MARGIN = 20                              # beside the page; its scroll bar goes in there
PLOT_MIN_HEIGHT = 180                    # ... also for this, under however many names
NAME_GOOD_WIDTH = 260                    # nineteen names in twenty keep model, size and speed

# The third filter: whatever splits a category best, read from the product.
_DDR = re.compile(r"^(DDR\d)", re.I)
KIND_PLACEHOLDER = {"ram": "Any generation", "ram_sodimm": "Any generation",
                    "gpu": "Any chip", "nvme_ssd": "Any form factor",
                    "sata_ssd": "Any form factor", None: "Any category"}


def kind_of(stat: ProductStat, gpu_models: dict) -> str:
    """DDR generation for memory, the chip for a graphics card, the form
    factor for a drive, and the category on the watchlist."""
    if stat.category in ("ram", "ram_sodimm"):
        m = _DDR.match(stat.interface or "")
        return m.group(1).upper() if m else ""
    if stat.category == "gpu":
        return gpu_models.get(stat.id, "")
    return stat.form_factor


def capacity_label(gb: int) -> str:
    """"512 GB", "1.92 TB": decimal, as drives are sold. 1,020 and 1,024 GB are one
    size in two shops' spelling, and both read 1.02 TB."""
    return f"{gb} GB" if gb < 1000 else f"{round(gb / 1000, 2):g} TB"


def no_week(s: ProductStat) -> str:
    """Why a product has no 7-day change, in words."""
    if s.current is None:
        return "No shop price yet"
    if s.week_ago is None:
        return "No price from a week ago to compare with"
    why = []
    if not s.week_ago_stock:
        why.append(f"wasn\u2019t {'known to be ' * (s.week_ago_stock is None)}in stock a week ago")
    if s.out_of_stock:
        why.append("isn\u2019t in stock now")
    elif s.week_ago_stock:
        why.append("isn\u2019t known to be in stock now")
    return f"No 7-day change: it {' and '.join(why)}, and only prices in stock are compared"


@lru_cache(maxsize=32)
def _brush(ink: str) -> QBrush:
    return QBrush(QColor(ink))


class CategoryView(QWidget):
    """Used for the four categories and, with category=None, for the watchlist."""

    alert_created = Signal(str)
    recategorised = Signal()          # products left (or joined) a category
    touched = Signal()                # something other pages show too: a star, a setting

    def __init__(self, db, settings, category: Optional[str], country: str = "",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # Whose products a category has: never another's. The watchlist has every country's.
        self.country = "" if category is None else country or countries.first()
        self.db = db
        self.settings = settings
        self.category = category
        self._stats: List[ProductStat] = []
        self._visible: List[ProductStat] = []
        self._custom_ids: set[int] = set()
        self._kinds: dict = {}
        self._loading = True   # suppress filter callbacks until the table exists
        self._filling = False  # ... and selection ones while the rows are replaced

        self.scroll = scrolling_page(self)
        root = QVBoxLayout(self.scroll.widget())
        root.setContentsMargins(20, 18, MARGIN, 12)
        root.setSpacing(12)
        root.addLayout(self._build_header())
        root.addWidget(self._build_filters())

        self._panels = splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self._build_table())
        self._chart_panel = self._build_chart_panel()
        splitter.addWidget(self._chart_panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([640, 600])
        splitter.setMinimumHeight(PANELS_MIN_HEIGHT)
        root.addWidget(splitter, 1)
        for resized in (self._filter_bar, self.scroll.viewport(), self.table.viewport(),
                        self._chart_panel):
            resized.installEventFilter(self)
        self._loading = False

    # -- construction -----------------------------------------------------
    def _build_header(self) -> QHBoxLayout:
        meta = CATEGORIES.get(self.category or "", {})
        row = QHBoxLayout()
        column = QVBoxLayout()
        column.setSpacing(2)
        self.title = QLabel(meta.get("label", "Watchlist"))
        self.title.setObjectName("Heading")
        self.subtitle = QLabel(meta.get("blurb", "Products you follow"))
        self.subtitle.setObjectName("SubHeading")
        column.addWidget(self.title)
        column.addWidget(self.subtitle)
        row.addLayout(column)

        self.summary = NameLabel()
        self.summary.setObjectName("SubHeading")
        self.summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.summary, 1)          # all that is free, whatever it says now
        return row

    def _build_filters(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("Panel")
        rows = QVBoxLayout(bar)
        rows.setContentsMargins(12, 9, 12, 9)
        rows.setSpacing(8)
        # What to show, in two parts, and what to do. The last two share a row where
        # there is the width for both (_fit_filters).
        layout, self._ticks, actions = QHBoxLayout(), QHBoxLayout(), QHBoxLayout()
        self._second_row = QBoxLayout(QBoxLayout.LeftToRight)
        self._actions = actions
        for row in (layout, self._ticks, actions, self._second_row):
            row.setSpacing(9)
        rows.addLayout(layout)
        rows.addLayout(self._second_row)
        self._second_row.addLayout(self._ticks)
        self._second_row.addLayout(actions)
        ticks = self._ticks

        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(110)         # what is left beside the longest chips
        # Filter once typing pauses, not on every key: a category can hold 2,000 rows.
        self._search_pause = QTimer(self)
        self._search_pause.setSingleShot(True)
        self._search_pause.setInterval(250)
        self._search_pause.timeout.connect(self._apply_filters)
        self.search.textChanged.connect(self._search_pause.start)

        self.shop = DropDown()
        self.brand = DropDown()
        self.capacity = DropDown()
        self.form = DropDown()
        for combo, label in ((self.shop, "All shops"),
                             (self.brand, "All brands"),
                             (self.capacity, "Any capacity"),
                             (self.form, KIND_PLACEHOLDER.get(self.category, "Any kind"))):
            combo.addItem(label, None)
            combo.currentIndexChanged.connect(self._apply_filters)

        self.watch_only = TickBox("Watchlist only")
        self.watch_only.toggled.connect(self._apply_filters)
        self.show_gone = TickBox("No longer listed")
        self.show_gone.setToolTip("Also show products the shop has stopped listing")
        self.show_gone.toggled.connect(lambda: self.refresh())

        # One choice for every category, kept in the settings. The watchlist has none.
        self.in_stock = TickBox("In stock only")
        self.in_stock.setToolTip("Hide what was out of stock at the last check. One choice for "
                                 "every category; no figure or index follows it.")
        self.in_stock.toggled.connect(self._on_in_stock)
        self.count = QLabel()
        self.count.setObjectName("SubHeading")
        self.count.setToolTip("Products in the table, of all in this category")

        layout.addWidget(self.search, 1)
        layout.addWidget(self.shop)
        layout.addWidget(self.brand)
        layout.addWidget(self.capacity)
        layout.addWidget(self.form)
        for widget in (self.watch_only, self.show_gone, self.in_stock, self.count):
            ticks.addWidget(widget)
        ticks.addStretch(1)
        actions.addStretch(1)

        reset = QPushButton("Clear filters")
        reset.setObjectName("Ghost")
        reset.clicked.connect(self._clear_filters)
        layout.addWidget(reset)

        self.add_btn = QPushButton("Add product")
        self.add_btn.setObjectName("Primary")
        self.add_btn.clicked.connect(self._add_product)
        actions.addWidget(self.add_btn)

        # Change your mind about a product's category: your decision, kept for good.
        self.move_btn = QPushButton("Move to\u2026")
        self.move_btn.setObjectName("Ghost")
        self.move_btn.setToolTip("Put the selected products in another category, or set them "
                                 "aside. Your choice is kept: crawls never move them back.")
        self.move_btn.setEnabled(False)
        self.move_btn.clicked.connect(self._show_move_menu)
        actions.addWidget(self.move_btn)

        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setObjectName("Ghost")
        self.remove_btn.setToolTip("Removes a product you added yourself")
        self.remove_btn.setEnabled(False)
        self.remove_btn.clicked.connect(self._remove_product)
        actions.addWidget(self.remove_btn)

        # As in the review list: the shop's own page, for the one product selected.
        self.open_btn = QPushButton("Open shop page")
        self.open_btn.setObjectName("Ghost")
        self.open_btn.setToolTip("The selected product's page at its shop, in your browser "
                                 "(or double-click its row)")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self._open_page)
        actions.addWidget(self.open_btn)
        if self.category is None:
            self.watch_only.setChecked(True)
            self.watch_only.setVisible(False)
            self.show_gone.setVisible(False)          # the watchlist keeps them anyway
            self.in_stock.setVisible(False)
            self.count.setVisible(False)
        self._filter_bar = bar
        return bar

    def _fit_filters(self) -> None:
        """The buttons go under the ticks where the two would cut each other's words."""
        need = (self._ticks.sizeHint().width() + self._actions.sizeHint().width()
                + self._second_row.spacing())
        # What the window has room for: the bar itself is never narrower than its words.
        margins = self.scroll.widget().layout().contentsMargins()
        room = min(self._filter_bar.width(), self.scroll.viewport().width() - margins.left()
                   - margins.right()) - 24 - 2           # the bar's own margins and border
        way = QBoxLayout.TopToBottom if need > room else QBoxLayout.LeftToRight
        if way != self._second_row.direction():
            self._second_row.setDirection(way)

    def _build_table(self) -> QWidget:
        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.table = QTableView()
        self.model = ProductModel(self.settings, self.table)
        self.table.setModel(self.model)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        SortHeader(self.table).switch_on()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.selectionModel().selectionChanged.connect(self._on_selection)
        self.table.clicked.connect(self._on_cell_clicked)
        self.table.doubleClicked.connect(self._on_double_click)
        self.table.setItemDelegateForColumn(PRICE_COLUMN, PriceDelegate(self.table))
        self.table.setItemDelegateForColumn(0, StarDelegate(self.table))
        self.table.setItemDelegateForColumn(1, NameDelegate(self.table))

        # The numbers are sized when the table is filled (fit_columns), and the
        # names get the room they leave (_fit_name_column).
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setStretchLastSection(False)
        self.table.setColumnWidth(0, STAR_WIDTH)
        layout.addWidget(self.table, 1)
        # Over the rows' place, not in it: what is in the viewport scrolls with them.
        self.nothing = QLabel(self.table)
        self.nothing.setObjectName("SubHeading")
        self.nothing.setAlignment(Qt.AlignCenter)
        self.nothing.setWordWrap(True)
        self.nothing.setMargin(16)
        self.nothing.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.nothing.hide()

        hint = QLabel("Select several rows to overlay them; double-click one for its shop "
                      "page. The star follows a product on the dashboard. Greyed italic: a "
                      "product the shop no longer lists.")
        hint.setObjectName("CardFoot")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        legend = QHBoxLayout()
        legend.setContentsMargins(0, 0, 0, 0)
        legend.setSpacing(5)
        words = QLabel("a price that was out of stock at the last check")
        words.setObjectName("CardFoot")
        self.stock_legend = StockMark(words)
        legend.addWidget(self.stock_legend)
        legend.addWidget(words, 1)
        layout.addLayout(legend)
        return wrapper

    def _build_chart_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.mode = DropDown()
        self.mode.addItem("Price", "price")
        self.mode.addItem("Change since first price", "percent")
        self._opens_in = self.settings.default_chart_mode
        self.mode.setCurrentIndex(max(self.mode.findData(self._opens_in), 0))
        self._mode = self.mode.currentData()     # yours; "percent" stands in while _apart
        self._apart = False                      # what is drawn is in different currencies
        self.mode.currentIndexChanged.connect(self._on_mode)
        controls.addWidget(self.mode)

        self.log_toggle = TickBox("Log scale")
        self.log_toggle.setChecked(self.settings.log_scale)
        controls.addWidget(self.log_toggle)
        controls.addStretch(1)

        for label, days in (("3M", 90), ("6M", 180), ("All", None)):
            btn = QPushButton(label)
            btn.setObjectName("Ghost")
            btn.setMinimumWidth(46)
            btn.clicked.connect(lambda _=False, d=days: self.chart.zoom_to_days(d))
            controls.addWidget(btn)
        layout.addLayout(controls)

        self.chart = PriceChart(self.settings.theme)
        self.chart.set_mode(self.mode.currentData())
        self.chart.set_log(self.log_toggle.isChecked())
        self.chart.keep_plot(PLOT_MIN_HEIGHT)
        self.log_toggle.toggled.connect(self._on_log)
        layout.addWidget(self.chart, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.alert_btn = QPushButton("Alert me when this moves")
        self.alert_btn.clicked.connect(self._create_alert)
        csv_btn = QPushButton("Export data")
        csv_btn.setObjectName("Ghost")
        csv_btn.clicked.connect(self._export_csv)
        png_btn = QPushButton("Save chart")
        png_btn.setObjectName("Ghost")
        png_btn.clicked.connect(self._export_png)
        actions.addWidget(self.alert_btn)
        actions.addStretch(1)
        actions.addWidget(csv_btn)
        actions.addWidget(png_btn)
        layout.addLayout(actions)

        self.empty_note = ElidedLabel("Pick a product on the left to draw its history.")
        self.empty_note.setObjectName("CardFoot")
        layout.addWidget(self.empty_note)
        return panel

    # -- data -------------------------------------------------------------
    def _on_mode(self) -> None:
        self._mode = self.mode.currentData()
        self.chart.set_mode(self._mode)

    def _draw_apart(self, apart: bool) -> None:
        """Prices in different currencies have no axis in common, but their changes do. So
        the chart is in percent as long as such are chosen, and in your own mode after."""
        self._apart = apart
        wanted = "percent" if apart else self._mode
        self.mode.setEnabled(not apart)
        self.mode.setToolTip("Prices in different currencies are only drawn as changes"
                             if apart else "")
        if self.mode.currentData() != wanted:
            self.mode.blockSignals(True)
            self.mode.setCurrentIndex(self.mode.findData(wanted))
            self.mode.blockSignals(False)
            self.chart.set_mode(wanted)

    def _on_log(self, on: bool) -> None:
        self.chart.set_log(on)
        if on != self.settings.log_scale:
            self.settings.log_scale = on
            self.settings.save()
            self.touched.emit()

    def _on_in_stock(self, on: bool) -> None:
        if on != self.settings.in_stock_only:
            self.settings.in_stock_only = on
            self.settings.save()
            self.touched.emit()
        self._apply_filters()

    def _follow_settings(self) -> None:
        """Take up what changed elsewhere since this view was last shown: "In stock
        only" is one choice for every category, the log scale one for every chart, and "Charts open in" replaces the
        mode picked here only when that setting itself changes."""
        if self._opens_in != self.settings.default_chart_mode:
            self._opens_in = self.settings.default_chart_mode
            self._draw_apart(False)              # _on_selection has the last word
            self.mode.setCurrentIndex(max(self.mode.findData(self._opens_in), 0))
        self.log_toggle.setChecked(self.settings.log_scale)
        if self.category is not None:
            self.in_stock.blockSignals(True)          # refresh() filters once, at its end
            self.in_stock.setChecked(self.settings.in_stock_only)
            self.in_stock.blockSignals(False)

    def refresh(self, keep_selection: bool = True) -> None:
        whole(self.refresh_in_parts(keep_selection))

    def refresh_in_parts(self, keep_selection: bool = True) -> Parts[None]:
        self._follow_settings()
        selected = self._selected_ids() if keep_selection else []
        gone = self.show_gone.isChecked()
        # A category is one country's; the watchlist has what you starred in any shown.
        stats: List[analytics.ProductStat] = []
        for country in (self.settings.shown_countries() if self.category is None
                        else (self.country,)):
            stats += yield from analytics.product_stats_in_parts(
                self.db, country, category=self.category,
                watched_only=(self.category is None), include_delisted=gone)
            yield
        models: Dict[int, str] = {}
        for s in stats:
            if s.category == "gpu":
                models[s.id] = classify.specs(s.name, "gpu").model
                if len(models) % 50 == 0:            # the first time, each name has to be read
                    yield
        yield
        self._stats = stats
        self._custom_ids = {s.id for s in self._stats if s.custom}
        self._kinds = {s.id: kind_of(s, models) for s in self._stats}
        if self.category is None:
            self._kinds = {s.id: CATEGORIES.get(s.category, {}).get("label", s.category)
                           for s in self._stats}
        self._refill_filter_options()
        yield
        self._apply_filters(restore=selected)
        yield
        self._update_summary()

    def _refill_filter_options(self) -> None:
        self._loading = True
        for combo, key in ((self.shop, "shop"), (self.brand, "brand"),
                           (self.capacity, "capacity_gb"),
                           (self.form, "kind")):
            current = combo.currentData()
            placeholder = combo.itemText(0)
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(placeholder, None)
            found = (self._kinds.values() if key == "kind"
                     else (getattr(s, key) for s in self._stats))
            values = sorted({v for v in found if v},
                            key=lambda v: (isinstance(v, str), v))
            if key == "capacity_gb":             # by label: smallest first, each once
                values = list(dict.fromkeys(map(capacity_label, values)))
            for value in values:
                combo.addItem(scrape.shop_name(value) if key == "shop" else str(value), value)
            index = combo.findData(current)
            combo.setCurrentIndex(index if index >= 0 else 0)
            combo.blockSignals(False)
        self._loading = False

    def _apply_filters(self, *_args, restore: Optional[List[int]] = None) -> None:
        if self._loading:
            return
        text = self.search.text().strip().lower()
        shop = self.shop.currentData()
        brand = self.brand.currentData()
        capacity = self.capacity.currentData()
        form = self.form.currentData()
        watch_only = self.watch_only.isChecked()

        matching = [
            s for s in self._stats
            if (not text or text in s.name.lower() or text in s.interface.lower())
            and (shop is None or s.shop == shop)
            and (brand is None or s.brand == brand)
            and (capacity is None or
                 (s.capacity_gb and capacity_label(s.capacity_gb) == capacity))
            and (form is None or self._kinds.get(s.id) == form)
            and (not watch_only or s.watched)
        ]
        self._visible = ([s for s in matching if not s.out_of_stock]
                         if self.in_stock.isChecked() else matching)
        self._fill_table(restore or self._selected_ids())
        self._say_how_many(len(matching) - len(self._visible))

    def _say_how_many(self, out_of_stock: int) -> None:
        """How much of the category the table shows, and why when that is nothing."""
        if self.category is None:
            return
        self.count.setText(f"{len(self._visible):,} of {len(self._stats):,}")
        self._fit_filters()
        why = ""
        if not self._stats:
            why = "No products here yet."
        elif not self._visible:
            why = "No product matches these filters."
            if out_of_stock:
                why = (f"Nothing in stock matches.\n{out_of_stock:,} "
                       f"{'product is' if out_of_stock == 1 else 'products are'} hidden as "
                       "out of stock.")
        self.nothing.setText(why)
        self.nothing.setGeometry(self.table.viewport().geometry())
        self.nothing.setVisible(bool(why))

    def _fill_table(self, reselect: List[int]) -> None:
        self._filling = True
        self.model.show(self._visible)
        self._filling = False
        fit_columns(self.table, range(2, len(COLUMNS)), self.model.texts)
        self._fit_name_column()

        if reselect:
            self._select_ids(reselect)
        elif self._visible:
            self._select_rows([0])
        else:
            self._on_selection()

    def _fit_name_column(self) -> None:
        """Give the names whatever the numbers leave, but never less than a name.

        A stretched name column shrinks to nothing once the number columns
        widen. Below NAME_MIN_WIDTH the table scrolls sideways instead; and up to
        NAME_GOOD_WIDTH as long as the price of today stays in view.
        """
        header = self.table.horizontalHeader()
        room = self.table.viewport().width()
        others = [header.sectionSize(c) for c in range(len(COLUMNS)) if c != 1]
        width = max(NAME_MIN_WIDTH, room - sum(others),
                    min(NAME_GOOD_WIDTH, room - sum(others[:PRICE_COLUMN])))
        if header.sectionSize(1) != width:
            self.table.setColumnWidth(1, width)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self.table.viewport() and event.type() == QEvent.Resize:
            self._fit_name_column()
            self.nothing.setGeometry(self.table.viewport().geometry())
        elif watched is self._chart_panel:
            if event.type() in (QEvent.Resize, QEvent.LayoutRequest):
                self._fit_panels()
        elif event.type() == QEvent.Resize:
            if watched is self.scroll.viewport():       # the same width with its bar or without
                margins = self.scroll.widget().layout().contentsMargins()
                margins.setRight(MARGIN - (self.scroll.width() - watched.width()))
                self.scroll.widget().layout().setContentsMargins(margins)
            self._fit_filters()
        return super().eventFilter(watched, event)

    def _fit_panels(self) -> None:
        """As high as the chart needs with the names it has now, and the page scrolls. The
        splitter doesn't see it: how many rows they take depends on the panel's width."""
        needed = self._chart_panel.layout().totalMinimumHeightForWidth(self._chart_panel.width())
        self._panels.setMinimumHeight(max(PANELS_MIN_HEIGHT, needed))

    def _update_summary(self) -> None:
        listed = [s for s in self._stats if s.listed]
        if not listed:
            self.summary.show_lines("Nothing tracked here yet")
            return
        priced = [s for s in listed if s.current]
        in_stock = sum(1 for s in priced if s.in_stock is True)
        # Prices of two countries can't be compared: each has a cheapest of its own.
        cheapest = [found for country in dict.fromkeys(s.country for s in priced) if
                    (found := analytics.cheapest_available(
                        [s for s in priced if s.country == country]))]
        if len(cheapest) > 1:
            line = "cheapest available: " + " and ".join(
                at_shop(self.settings.shown_money(s.country)(s.current), s.shop) for s in cheapest)
        elif cheapest:
            [found] = cheapest
            price = at_shop(self.settings.shown_money(found.country)(found.current), found.shop)
            line = Label("cheapest available: ", found.name, f" at {price}")
        elif priced:
            line = "nothing here is in stock right now"
        else:
            line = "no shop prices yet"
        self.summary.show_lines(
            f"{len(listed):,} products \u00b7 {len(priced):,} priced \u00b7 "
            f"{in_stock:,} in stock", line)

    # -- selection --------------------------------------------------------
    def _selected_ids(self) -> List[int]:
        return [self.model.rows[index.row()].id
                for index in self.table.selectionModel().selectedRows()]

    def _select_ids(self, ids: List[int]) -> None:
        wanted = set(ids)
        rows = [r for r, s in enumerate(self.model.rows) if s.id in wanted]
        self._select_rows(rows or [0] * bool(self.model.rows))

    def _select_rows(self, rows: List[int]) -> None:
        """Select exactly these, and draw them once."""
        chosen = QItemSelection()
        for r in rows:
            chosen.select(self.model.index(r, 0), self.model.index(r, 0))
        picked = self.table.selectionModel()
        self._filling = True
        picked.clearSelection()
        if rows:
            picked.setCurrentIndex(self.model.index(rows[-1], 0), QItemSelectionModel.NoUpdate)
            picked.select(chosen, QItemSelectionModel.Select | QItemSelectionModel.Rows)
        self._filling = False
        self._on_selection()

    def select_product(self, product_id: int) -> None:
        """Show this one, taking off the filters if they hide it: "In stock only" by
        itself when that is enough. The first row would pass for it otherwise."""
        stat = next((s for s in self._stats if s.id == product_id), None)
        if stat is not None and stat not in self._visible:
            if stat.out_of_stock and self.in_stock.isChecked():
                self.in_stock.setChecked(False)
                said = "\u201cIn stock only\u201d is off, to show a product that is out of stock"
            if stat not in self._visible:
                self._clear_filters()
                self._search_pause.stop()
                self._apply_filters()
                said = "Filters cleared, to show the product you opened"
            self.alert_created.emit(said)
        self._select_ids([product_id])

    def _on_selection(self, *_changed) -> None:
        if self._filling:                        # drawn once, when it is done
            return
        ids = self._selected_ids()
        self._sync_remove_button(ids)
        if not ids:
            self._draw_apart(False)
            self.chart.clear()
            self.empty_note.setText("Pick a product on the left to draw its history.")
            self.alert_btn.setEnabled(False)
            return
        self.alert_btn.setEnabled(len(ids) == 1)
        money_of = {s.id: self.settings.shown_money(s.country) for s in self._stats
                    if s.id in ids[:10]}
        series: List[Series] = []
        shop_of = {s.id: s.shop for s in self._stats}
        several = len({shop_of.get(pid) for pid in ids[:10]}) > 1
        for i, pid in enumerate(ids[:10]):
            layers = analytics.chart_layers(self.db, pid)
            if layers and pid in money_of:
                money = money_of[pid]
                series.append(Series(
                    label=layers.name,
                    lead=(f"{scrape.shop_name(shop_of.get(pid)) or 'Yours'}: "
                          if several else ""),
                    points=[(when, money.drawn(price), stock)
                            for when, price, stock in layers.observed],
                    money=money.of_drawn(),
                    colour=SERIES_COLOURS[i % len(SERIES_COLOURS)],
                ))
        units = {s.money.unit for s in series if s.points}
        self._draw_apart(len(units) > 1)
        self.chart.set_value_label("price in euro"
                                   if any(m.rate for m in money_of.values()) else "price")
        self.chart.renew(series)

        real = [p for s in series for p in s.points]
        notes = []
        if self._apart:
            notes.append("In percent: mixed currencies")
        if len(ids) > 10:
            notes.append("Showing the first 10 selected products")
        if real:
            oldest = min(p[0] for p in real)
            notes.append(f"{len(real)} shop price(s) since "
                         f"{oldest.astimezone().strftime('%d %b %Y')}")
        else:
            notes.append("No shop prices yet")
        if any(p[2] is False for p in real):
            notes.append("hollow markers: out of stock")
        self.empty_note.setText(" · ".join(notes))
        self.empty_note.setToolTip(self.empty_note.text() if self._apart else "")    # may be cut

    def _on_cell_clicked(self, index: QModelIndex) -> None:
        if index.column() != 0:
            return
        stat = self.model.rows[index.row()]
        self.db.set_watched(stat.id, not stat.watched)
        stat.watched = not stat.watched
        self.model.resort(0)
        self.touched.emit()

    def _clear_filters(self) -> None:
        self.search.clear()
        for combo in (self.shop, self.brand, self.capacity, self.form):
            combo.setCurrentIndex(0)
        if self.category is not None:
            self.watch_only.setChecked(False)
            self.show_gone.setChecked(False)
            self.in_stock.setChecked(False)

    # -- actions ----------------------------------------------------------
    def _sync_remove_button(self, ids: List[int]) -> None:
        custom = [pid for pid in ids if pid in self._custom_ids]
        self.remove_btn.setEnabled(len(ids) == 1 and len(custom) == 1)
        self.move_btn.setEnabled(bool(ids))
        self.open_btn.setEnabled(len(ids) == 1 and bool(self._url(ids[0])))

    def _url(self, product_id: int) -> str:
        row = self.db.product(product_id)
        return (row["url"] or "") if row else ""

    def _open_page(self) -> None:
        ids = self._selected_ids()
        if len(ids) == 1:
            open_shop_page(self._url(ids[0]))

    def _on_double_click(self, index: QModelIndex) -> None:
        if index.column() != 0:                  # the star's column toggles the star
            open_shop_page(self._url(self.model.rows[index.row()].id))

    def _show_move_menu(self) -> None:
        menu = without_shadow(QMenu(self))
        for key, spec in CATEGORIES.items():
            if key == self.category:
                continue
            action = menu.addAction(spec["label"])
            action.triggered.connect(lambda _=False, k=key: self.move_selected(k))
        menu.addSeparator()
        aside = menu.addAction("Set aside (not one of ours)")
        aside.triggered.connect(lambda: self.move_selected(review.SET_ASIDE))
        menu.exec(self.move_btn.mapToGlobal(self.move_btn.rect().bottomLeft()))

    def move_selected(self, target: str) -> int:
        ids = self._selected_ids()
        if not ids:
            return 0
        moved = review.recategorise(self.db, ids, target)
        where = ("set aside" if target == review.SET_ASIDE
                 else f"moved to {CATEGORIES[target]['label']}")
        self.refresh(keep_selection=False)
        self.recategorised.emit()
        self.alert_created.emit(f"{moved} product(s) {where}; kept as your decision")
        return moved

    def _add_product(self) -> None:
        dialog = AddProductDialog(self.db, self.settings, self.category, self,
                                  country=self.country)
        if dialog.exec() != QDialog.Accepted or dialog.created_id is None:
            return
        row = self.db.product(dialog.created_id)
        self.refresh(keep_selection=False)
        if row and row["category"] == self.category:
            self.select_product(dialog.created_id)
        name = row["name"] if row else "the product"
        where = CATEGORIES.get(row["category"], {}).get("label", "") if row else ""
        self.alert_created.emit(
            f"Added {name}" + (f" to {where}" if where and row and
                               row["category"] != self.category else "")
        )

    def _remove_product(self) -> None:
        ids = [pid for pid in self._selected_ids() if pid in self._custom_ids]
        if len(ids) != 1:
            return
        stat = next((s for s in self._stats if s.id == ids[0]), None)
        if not stat:
            return
        answer = MessageBox.question(
            self, "Remove this product?",
            f"{stat.name} and its whole price history will be deleted.\n\n"
            "Products that shipped with the app cannot be removed, only ones you added.")
        if answer != QMessageBox.Yes:
            return
        self.db.delete_product(stat.id)
        self.refresh(keep_selection=False)
        self.alert_created.emit(f"Removed {stat.name}")

    def _create_alert(self) -> None:
        ids = self._selected_ids()
        if len(ids) != 1:
            return
        stat = next((s for s in self._stats if s.id == ids[0]), None)
        if not stat:
            return
        if not stat.current:
            MessageBox.information(
                self, "No shop prices yet",
                f"{stat.name} has no price from a shop yet, and an alert measures "
                "from one. Set it once a price arrives.")
            return
        price = self.settings.money_for(stat.country)(stat.current)
        value, ok = ask_number(
            self, "Alert me when this moves",
            f"{stat.name}\nNotify when the price moves this far from {price}:",
            self.settings.notify_threshold_pct, 0.5, 90.0, 1,
        )
        if not ok:
            return
        self.db.add_alert(stat.id, "both", float(value), stat.current)
        self.touched.emit()
        self.alert_created.emit(
            f"Watching {stat.name} for a {value:.1f}% move from {price}"
        )

    def _export_csv(self) -> None:
        ids = self._selected_ids() or [s.id for s in self._visible]
        if not ids:
            return
        default = exports_dir() / (f"nandtrack-{self.category or 'watchlist'}"
                                   f"{file_mark(self.country)}.csv")
        path, _ = QFileDialog.getSaveFileName(
            self, "Export price history", str(default), "CSV files (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8") as handle:
                header, rows = analytics.price_table(self.db, ids, self.settings.currency_of,
                                                     self.country)
                writer = csv.writer(handle)
                writer.writerow(header)
                writer.writerows(rows)
        except OSError as exc:
            MessageBox.warning(self, "Export failed", f"That file could not be written.\n\n{exc}")
            return
        self.alert_created.emit(f"Saved {len(ids)} product(s) to {path}")

    def _export_png(self) -> None:
        default = exports_dir() / (f"nandtrack-{self.category or 'watchlist'}"
                                   f"{file_mark(self.country)}.png")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save chart", str(default), "PNG image (*.png)")
        if not path:
            return
        if self.chart.save_png(path):
            self.alert_created.emit(f"Chart saved to {path}")
        else:
            MessageBox.warning(self, "Save failed", "The chart image could not be written.")

    # -- theming ----------------------------------------------------------
    def apply_theme(self, theme: str) -> None:
        """Recolour what is shown; nothing is read from the database again."""
        self.chart.apply_theme(theme)
        self.table.viewport().update()


class StarDelegate(Cells):
    """The watchlist star, drawn in the middle of its cell. In its own colour on
    a selected row too, so that filled and hollow never lose the gold and grey."""

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(STAR_SIZE + 4, STAR_SIZE + 4)

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)
        cell = option.rect
        painter.save()
        paint_star(painter, cell.left() + (cell.width() - STAR_SIZE) / 2,
                   cell.top() + cell.height() / 2, index.data(Qt.ForegroundRole).color(),
                   index.data(WATCHED_ROLE))
        painter.restore()


class PriceDelegate(Cells):
    """The price cell, with the out-of-stock mark drawn just left of the price,
    in the price's own ink. Room for the mark is kept in every row, so a column
    sized to its longest price never cuts one off for want of it."""

    GAP = 4

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        hint = super().sizeHint(option, index)
        return QSize(hint.width() + STOCK_MARK_SIZE + self.GAP,
                     max(hint.height(), STOCK_MARK_SIZE + 2))

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)
        if not index.data(OUT_OF_STOCK_ROLE):
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        style = widget.style() if widget else QApplication.style()
        text = style.subElementRect(QStyle.SE_ItemViewItemText, opt, widget)
        margin = style.pixelMetric(QStyle.PM_FocusFrameHMargin, None, widget) + 1
        price_left = text.right() + 1 - margin - opt.fontMetrics.horizontalAdvance(opt.text)
        ink = opt.palette.color(QPalette.HighlightedText if opt.state & QStyle.State_Selected
                                else QPalette.Text)
        painter.save()
        paint_stock_mark(painter, price_left - self.GAP - STOCK_MARK_SIZE,
                         text.top() + text.height() / 2, ink)
        painter.restore()


class ProductModel(QAbstractTableModel):
    """The table's rows. A cell is worked out when it is drawn, so 2,000 products
    cost what the twenty on screen do; as 15,000 ready-made items they took over
    a second to put in place, at every open and every filter."""

    def __init__(self, settings, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.rows: List[ProductStat] = []
        self._money: Dict[str, countries.Money] = {}         # country -> how it writes one
        self._own: Dict[str, countries.Money] = {}           # ... and without "Show in euro"
        self._order = (0, Qt.DescendingOrder)        # the header's own starting point
        self._num_font = num_font(10)

    def show(self, rows: List[ProductStat]) -> None:
        self.beginResetModel()
        found = {s.country for s in rows}
        self._money = {c: self.settings.shown_money(c) for c in found}
        self._own = {c: self.settings.money_for(c) for c in found}
        self.rows = self._sorted(rows)
        self.endResetModel()

    # -- what a cell says ---------------------------------------------------
    def text(self, s: ProductStat, col: int) -> str:
        if col == 0:
            return ""                                # StarDelegate draws it
        if col == 1:
            return s.name
        if col == 2:
            return scrape.shop_name(s.shop) or "\u2014"
        if col == 3:
            return capacity_label(s.capacity_gb) if s.capacity_gb else "\u2014"
        if col == PRICE_COLUMN:
            # Out of stock: kept and shown, never hidden, just not buyable right now.
            # PriceDelegate draws the mark beside it.
            return self._money[s.country](s.current)
        if col == 7:
            return self._money[s.country](s.peak)
        return format_change(s.since_first if col == 5 else s.week)

    def texts(self, col: int) -> Iterable[str]:
        """What a column says, row by row; the same value is put in words once."""
        field, said = _FIELDS[col], {}
        for s in self.rows:
            value = (getattr(s, field), s.country)       # 100 is EUR 100 or 100 den
            text = said.get(value)
            if text is None:
                text = said[value] = self.text(s, col)
            yield text

    def _tip(self, s: ProductStat, col: int) -> Optional[str]:
        money = self._money[s.country]
        if col == 0:
            return "Follow this product on the dashboard"
        if col == 1:
            return (f"{s.name}\n{s.brand} \u00b7 {s.interface or s.form_factor}\n"
                    + (f"First seen {s.first_seen.astimezone().strftime('%d %b %Y')} at "
                       f"{money(s.first)}\n" if s.first_seen else "")
                    + (f"Last shop price {s.updated.astimezone().strftime('%d %b %Y, %H:%M')}"
                       if s.updated else "No shop price yet")
                    + ("" if s.listed else "\nNo longer listed by the shop: in no figure, "
                       "and its alerts are paused"))
        if col == 2 and not s.shop:
            return "Added by you"
        if col == PRICE_COLUMN:
            said = [f"{self._own[s.country](s.current)} at the shop"] if money.rate and s.current \
                else []
            if s.out_of_stock:
                said.append("Out of stock at the last check - left out of "
                            "\u201ccheapest available\u201d")
            return "\n".join(said) or None
        if col == 5:
            return COMPARES[5]
        if col == 6 and s.week is None:
            return no_week(s)
        return None

    def _ink(self, s: ProductStat, col: int) -> Optional[str]:
        if col == 0:
            dark = self.settings.theme == "dark"
            return ("#E8C547" if dark else "#B07A00") if s.watched else \
                ("#7F8B9B" if dark else "#6B7888")
        if (col == 1 and not s.listed) or (col == 4 and s.out_of_stock):
            return palette(self.settings.theme)["ink_faint"]
        if col in (5, 6):                            # by direction, in the theme's colours
            return change_colour(self.settings.theme, s.since_first if col == 5 else s.week)
        return None

    def _font(self, s: ProductStat, col: int) -> Optional[QFont]:
        if col >= 4:
            return self._num_font
        if col == 1 and not s.listed:
            font = QFont()
            font.setItalic(True)
            return font
        return None

    # -- what Qt asks -------------------------------------------------------
    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802, B008
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802, B008
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section]
        if orientation == Qt.Horizontal and role == Qt.ToolTipRole:
            return COMPARES.get(section)
        return super().headerData(section, orientation, role)

    def data(self, index, role=Qt.DisplayRole):
        """Asked some 800 times to draw the table once, so the roles are plain numbers
        looked up beforehand: naming them here took half of the drawing's time."""
        role = int(role)
        if role not in _ANSWERED:
            return None
        s, col = self.rows[index.row()], index.column()
        if role == _TEXT:
            return self.text(s, col)
        if role == _INK:
            ink = self._ink(s, col)
            return _brush(ink) if ink else None
        if role == _FONT:
            return self._font(s, col)
        if role == _ALIGN:
            return _CENTRED if col == 0 else _RIGHT if col >= 3 else None
        if role == _TIP:
            return self._tip(s, col)
        if role == _ID and col < 2:
            return s.id
        if role == OUT_OF_STOCK_ROLE and col == PRICE_COLUMN:
            return s.out_of_stock
        if col == 0 and role == WATCHED_ROLE:
            return s.watched
        if col == 0 and role == _SPOKEN:
            return "On your watchlist" if s.watched else "Not on your watchlist"
        return None

    # -- order --------------------------------------------------------------
    def _sorted(self, rows: List[ProductStat]) -> List[ProductStat]:
        """Sizes, prices and changes by number; the rest by what the cell says,
        compared as Windows sorts names: whatever the case, "ë" beside "e".
        A change not known yet is no 0%: it goes below the rest either way."""
        col, order = self._order
        number = None if col in (1, 2) else _FIELDS[col]
        if col in (PRICE_COLUMN, 7):                 # denars and euros by what they are worth
            worth = {c: money.currency.per_euro or 1.0 for c, money in self._own.items()}

            def key(s):
                return (getattr(s, number) or 0) / worth[s.country]
        elif number:
            def key(s):
                return getattr(s, number) or 0
        else:
            compare = QCollator().compare
            rank, last = {}, None
            for text in sorted({self.text(s, col) for s in rows}, key=cmp_to_key(compare)):
                alike = last is not None and compare(last, text) == 0
                rank[text] = rank[last] if alike else len(rank)
                last = text

            def key(s):
                return rank[self.text(s, col)]
        rows = sorted(rows, key=key, reverse=order == Qt.DescendingOrder)
        if col in (5, 6):
            rows.sort(key=lambda s: getattr(s, number) is None)
        return rows

    def sort(self, column: int, order=Qt.AscendingOrder) -> None:
        self._order = (column, order)
        self._reorder()

    def resort(self, column: int) -> None:
        """A cell in this column changed."""
        if self._order[0] == column:
            self._reorder()
        elif self.rows:
            self.dataChanged.emit(self.index(0, column), self.index(len(self.rows) - 1, column))

    def _reorder(self) -> None:
        self.layoutAboutToBeChanged.emit()
        held = self.persistentIndexList()            # the selection, kept on its products
        ids = [self.rows[i.row()].id for i in held]
        self.rows = self._sorted(self.rows)
        at = {s.id: r for r, s in enumerate(self.rows)}
        self.changePersistentIndexList(
            held, [self.index(at[pid], i.column()) for pid, i in zip(ids, held)])
        self.layoutChanged.emit()
