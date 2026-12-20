"""One category in detail: filter the table, select rows, overlay the charts."""

from __future__ import annotations

import csv
import re
from typing import List, Optional

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QMenu,
                               QFrame,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget, QFileDialog)

from .. import analytics, classify, review, scrape
from ..analytics import ProductStat
from ..catalog import CATEGORIES
from ..paths import exports_dir
from .add_product import AddProductDialog
from .charts import SERIES_COLOURS, PriceChart, Series
from .theme import change_colour
from .widgets import at_shop, fit_columns, format_change, num_font

STAR_ON = "\u2605"
STAR_OFF = "\u2606"
OUT_OF_STOCK_MARK = "\u2298"          # circled slash, matches the chart's hollow marker
DIM_INK = "#8996A8"

COLUMNS = ["", "Product", "Shop", "Capacity", "Now", "Since first seen", "7 days", "Peak"]
CHANGE_COLUMNS = (5, 6)               # coloured by direction, in the theme's colours
NAME_MIN_WIDTH = 180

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


class CategoryView(QWidget):
    """Used for the four categories and, with category=None, for the watchlist."""

    watch_changed = Signal()
    alert_created = Signal(str)
    recategorised = Signal()          # products left (or joined) a category

    def __init__(self, db, settings, category: Optional[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.settings = settings
        self.category = category
        self._stats: List[ProductStat] = []
        self._visible: List[ProductStat] = []
        self._custom_ids: set[int] = set()
        self._kinds: dict = {}
        self._loading = True   # suppress filter callbacks until the table exists

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 12)
        root.setSpacing(12)
        root.addLayout(self._build_header())
        root.addWidget(self._build_filters())

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self._build_table())
        splitter.addWidget(self._build_chart_panel())
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([640, 600])
        root.addWidget(splitter, 1)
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
        row.addStretch(1)

        self.summary = QLabel()
        self.summary.setObjectName("SubHeading")
        self.summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.summary)
        return row

    def _build_filters(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("Panel")
        rows = QVBoxLayout(bar)
        rows.setContentsMargins(12, 9, 12, 9)
        rows.setSpacing(8)
        layout, actions = QHBoxLayout(), QHBoxLayout()      # what to show; what to do
        for row in (layout, actions):
            row.setSpacing(9)
            rows.addLayout(row)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(130)
        # Filter once typing pauses, not on every key: a category can hold 2,000 rows.
        self._search_pause = QTimer(self)
        self._search_pause.setSingleShot(True)
        self._search_pause.setInterval(250)
        self._search_pause.timeout.connect(self._apply_filters)
        self.search.textChanged.connect(self._search_pause.start)

        self.shop = QComboBox()
        self.brand = QComboBox()
        self.capacity = QComboBox()
        self.form = QComboBox()
        for combo, label in ((self.shop, "All shops"),
                             (self.brand, "All brands"),
                             (self.capacity, "Any capacity"),
                             (self.form, KIND_PLACEHOLDER.get(self.category, "Any kind"))):
            combo.addItem(label, None)
            combo.setMinimumWidth(124 if combo in (self.capacity, self.form) else 112)
            combo.currentIndexChanged.connect(self._apply_filters)

        self.watch_only = QCheckBox("Watchlist only")
        self.watch_only.toggled.connect(self._apply_filters)
        self.show_gone = QCheckBox("No longer listed")
        self.show_gone.setToolTip("Also show products the shop has stopped listing")
        self.show_gone.toggled.connect(lambda: self.refresh())

        layout.addWidget(self.search, 1)
        layout.addWidget(self.shop)
        layout.addWidget(self.brand)
        layout.addWidget(self.capacity)
        layout.addWidget(self.form)
        actions.addWidget(self.watch_only)
        actions.addWidget(self.show_gone)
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
        if self.category is None:
            self.watch_only.setChecked(True)
            self.watch_only.setVisible(False)
            self.show_gone.setVisible(False)          # the watchlist keeps them anyway
        return bar

    def _build_table(self) -> QWidget:
        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSortingEnabled(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.cellClicked.connect(self._on_cell_clicked)

        # The numbers are sized when the table is filled (fit_columns), and the
        # names get the room they leave (_fit_name_column).
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setStretchLastSection(False)
        self.table.setColumnWidth(0, 30)
        self.table.viewport().installEventFilter(self)
        layout.addWidget(self.table, 1)

        hint = QLabel("Select several rows to overlay them. The star follows a product "
                      "on the dashboard. \u2298 marks a price that was out of stock at "
                      "the last check; greyed italic, a product the shop no longer lists.")
        hint.setObjectName("CardFoot")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return wrapper

    def _build_chart_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.mode = QComboBox()
        self.mode.addItem("Price", "price")
        self.mode.addItem("Change since first price", "percent")
        self._opens_in = self.settings.default_chart_mode
        self.mode.setCurrentIndex(max(self.mode.findData(self._opens_in), 0))
        self.mode.currentIndexChanged.connect(
            lambda: self.chart.set_mode(self.mode.currentData()))
        controls.addWidget(self.mode)

        self.log_toggle = QCheckBox("Log scale")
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
        self.chart.set_money_formatter(self.settings.money)
        self.chart.set_mode(self.mode.currentData())
        self.chart.set_log(self.log_toggle.isChecked())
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

        self.empty_note = QLabel("Pick a product on the left to draw its history.")
        self.empty_note.setObjectName("CardFoot")
        layout.addWidget(self.empty_note)
        return panel

    # -- data -------------------------------------------------------------
    def _on_log(self, on: bool) -> None:
        self.chart.set_log(on)
        if on != self.settings.log_scale:
            self.settings.log_scale = on
            self.settings.save()

    def _follow_chart_settings(self) -> None:
        """Take up what changed elsewhere since this view was last shown: the log
        scale is one choice for every chart, and "Charts open in" replaces the
        mode picked here only when that setting itself changes."""
        if self._opens_in != self.settings.default_chart_mode:
            self._opens_in = self.settings.default_chart_mode
            self.mode.setCurrentIndex(max(self.mode.findData(self._opens_in), 0))
        self.log_toggle.setChecked(self.settings.log_scale)

    def refresh(self, keep_selection: bool = True) -> None:
        self._follow_chart_settings()
        selected = self._selected_ids() if keep_selection else []
        gone = self.show_gone.isChecked()
        self._stats = analytics.product_stats(
            self.db, category=self.category, watched_only=(self.category is None),
            include_delisted=gone)
        rows = self.db.products(category=self.category, include_delisted=gone)
        self._custom_ids = {int(r["id"]) for r in rows if r["custom"]}
        models = {s.id: classify.specs(s.name, "gpu").model
                  for s in self._stats if s.category == "gpu"}
        self._kinds = {s.id: kind_of(s, models) for s in self._stats}
        if self.category is None:
            self._kinds = {s.id: CATEGORIES.get(s.category, {}).get("label", s.category)
                           for s in self._stats}
        self._refill_filter_options()
        self._apply_filters(restore=selected)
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
            for value in values:
                label = f"{value // 1000} TB" if key == "capacity_gb" and value >= 1000 else \
                    (f"{value} GB" if key == "capacity_gb" else
                     scrape.shop_name(value) if key == "shop" else str(value))
                combo.addItem(label, value)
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

        self._visible = [
            s for s in self._stats
            if (not text or text in s.name.lower() or text in s.interface.lower())
            and (shop is None or s.shop == shop)
            and (brand is None or s.brand == brand)
            and (capacity is None or s.capacity_gb == capacity)
            and (form is None or self._kinds.get(s.id) == form)
            and (not watch_only or s.watched)
        ]
        self._fill_table(restore or self._selected_ids())

    def _fill_table(self, reselect: List[int]) -> None:
        self.table.setSortingEnabled(False)
        self.table.blockSignals(True)
        # Empty it first: replacing cells one by one in a filled table costs a
        # relayout per cell, which froze a 500-row category for minutes.
        self.table.setRowCount(0)
        self.table.setRowCount(len(self._visible))
        money = self.settings.money
        font = num_font(10)
        for r, s in enumerate(self._visible):
            star = QTableWidgetItem(STAR_ON if s.watched else STAR_OFF)
            star.setTextAlignment(Qt.AlignCenter)
            star.setForeground(QBrush(QColor("#E8C547" if s.watched else "#6B7787")))
            star.setToolTip("Follow this product on the dashboard")
            star.setData(Qt.UserRole, s.id)

            name = QTableWidgetItem(s.name)
            name.setData(Qt.UserRole, s.id)
            name.setToolTip(
                f"{s.brand} \u00b7 {s.interface or s.form_factor}\n"
                + (f"First seen {s.first_seen.astimezone().strftime('%d %b %Y')} at "
                   f"{money(s.first)}\n" if s.first_seen else "")
                + (f"Last shop price {s.updated.astimezone().strftime('%d %b %Y, %H:%M')}"
                   if s.updated else "No shop price yet")
                + ("" if s.listed else "\nNo longer listed by the shop: in no figure, "
                   "and its alerts are paused"))
            if not s.listed:
                font = name.font()
                font.setItalic(True)
                name.setFont(font)
                name.setForeground(QBrush(QColor(DIM_INK)))

            shop = QTableWidgetItem(scrape.shop_name(s.shop) or "\u2014")
            if not s.shop:
                shop.setToolTip("Added by you")

            cap = QTableWidgetItem(
                f"{s.capacity_gb // 1000} TB" if s.capacity_gb and s.capacity_gb >= 1000
                else (f"{s.capacity_gb} GB" if s.capacity_gb else "\u2014")
            )
            cap.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

            now = _numeric_item(money(s.current), s.current or 0, font)
            if s.in_stock is False:
                # Kept and shown, never hidden: just not buyable right now.
                now.setText(f"{OUT_OF_STOCK_MARK} {money(s.current)}")
                now.setForeground(QBrush(QColor(DIM_INK)))
                now.setToolTip("Out of stock at the last check - left out of "
                               "“cheapest available”")
            surge = _numeric_item(format_change(s.since_first), s.since_first or 0, font)
            surge.setForeground(QBrush(QColor(change_colour(self.settings.theme, s.since_first))))
            week = _numeric_item(format_change(s.week), s.week or 0, font)
            week.setForeground(QBrush(QColor(change_colour(self.settings.theme, s.week))))
            peak = _numeric_item(money(s.peak), s.peak or 0, font)

            for col, item in enumerate([star, name, shop, cap, now, surge, week, peak]):
                self.table.setItem(r, col, item)

        self.table.blockSignals(False)
        self.table.setSortingEnabled(True)
        fit_columns(self.table, range(2, len(COLUMNS)))
        self._fit_name_column()

        if reselect:
            self._select_ids(reselect)
        elif self._visible:
            self.table.selectRow(0)
        else:
            self.chart.clear()

    def _fit_name_column(self) -> None:
        """Give the names whatever the numbers leave, but never less than a name.

        A stretched name column shrinks to nothing once the number columns
        widen. Below NAME_MIN_WIDTH the table scrolls sideways instead.
        """
        header = self.table.horizontalHeader()
        numbers = sum(header.sectionSize(c)
                      for c in range(self.table.columnCount()) if c != 1)
        spare = self.table.viewport().width() - numbers
        width = max(NAME_MIN_WIDTH, spare)
        if header.sectionSize(1) != width:
            self.table.setColumnWidth(1, width)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self.table.viewport() and event.type() == QEvent.Resize:
            self._fit_name_column()
        return super().eventFilter(watched, event)

    def _update_summary(self) -> None:
        listed = [s for s in self._stats if s.listed]
        if not listed:
            self.summary.setText("Nothing tracked here yet")
            return
        priced = [s for s in listed if s.current]
        in_stock = sum(1 for s in priced if s.in_stock is True)
        cheapest = analytics.cheapest_available(priced)
        if cheapest:
            line = (f"cheapest available: {cheapest.name} at "
                    f"{at_shop(self.settings.money(cheapest.current), cheapest.shop)}")
        elif priced:
            line = "nothing here is in stock right now"
        else:
            line = "no shop prices yet"
        self.summary.setText(
            f"{len(listed):,} products \u00b7 {len(priced):,} priced \u00b7 "
            f"{in_stock:,} in stock\n" + line)

    # -- selection --------------------------------------------------------
    def _selected_ids(self) -> List[int]:
        ids: List[int] = []
        for index in self.table.selectionModel().selectedRows() if self.table.selectionModel() else []:
            item = self.table.item(index.row(), 1)
            if item:
                ids.append(int(item.data(Qt.UserRole)))
        return ids

    def _select_ids(self, ids: List[int]) -> None:
        wanted = set(ids)
        self.table.blockSignals(True)
        self.table.clearSelection()
        found = False
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 1)
            if item and int(item.data(Qt.UserRole)) in wanted:
                self.table.selectRow(r)
                found = True
        self.table.blockSignals(False)
        if not found and self.table.rowCount():
            self.table.selectRow(0)
        self._on_selection()

    def select_product(self, product_id: int) -> None:
        self._select_ids([product_id])

    def _on_selection(self) -> None:
        ids = self._selected_ids()
        self._sync_remove_button(ids)
        if not ids:
            self.chart.clear()
            self.empty_note.setText("Pick a product on the left to draw its history.")
            self.alert_btn.setEnabled(False)
            return
        self.alert_btn.setEnabled(len(ids) == 1)
        series: List[Series] = []
        shop_of = {s.id: s.shop for s in self._stats}
        several = len({shop_of.get(pid) for pid in ids[:10]}) > 1
        for i, pid in enumerate(ids[:10]):
            layers = analytics.chart_layers(self.db, pid)
            if layers:
                series.append(Series(
                    label=(f"{scrape.shop_name(shop_of.get(pid)) or 'Yours'}: {layers.name}"
                           if several else layers.name),
                    points=layers.observed,
                    colour=SERIES_COLOURS[i % len(SERIES_COLOURS)],
                ))
        self.chart.set_series(series)

        real = [p for s in series for p in s.points]
        notes = []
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

    def _on_cell_clicked(self, row: int, column: int) -> None:
        if column != 0:
            return
        item = self.table.item(row, 0)
        if not item:
            return
        pid = int(item.data(Qt.UserRole))
        stat = next((s for s in self._stats if s.id == pid), None)
        if not stat:
            return
        self.db.set_watched(pid, not stat.watched)
        stat.watched = not stat.watched
        item.setText(STAR_ON if stat.watched else STAR_OFF)
        item.setForeground(QBrush(QColor("#E8C547" if stat.watched else "#6B7787")))
        self.watch_changed.emit()

    def _clear_filters(self) -> None:
        self.search.clear()
        for combo in (self.shop, self.brand, self.capacity, self.form):
            combo.setCurrentIndex(0)
        if self.category is not None:
            self.watch_only.setChecked(False)
            self.show_gone.setChecked(False)

    # -- actions ----------------------------------------------------------
    def _sync_remove_button(self, ids: List[int]) -> None:
        custom = [pid for pid in ids if pid in self._custom_ids]
        self.remove_btn.setEnabled(len(ids) == 1 and len(custom) == 1)
        self.move_btn.setEnabled(bool(ids))

    def _show_move_menu(self) -> None:
        menu = QMenu(self)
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
        dialog = AddProductDialog(self.db, self.settings, self.category, self)
        if dialog.exec() != QDialog.Accepted or dialog.created_id is None:
            return
        row = self.db.product(dialog.created_id)
        self.refresh(keep_selection=False)
        if row and row["category"] == self.category:
            self.select_product(dialog.created_id)
        self.watch_changed.emit()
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
        answer = QMessageBox.question(
            self, "Remove this product?",
            f"{stat.name} and its whole price history will be deleted.\n\n"
            "Products that shipped with the app cannot be removed, only ones you added.")
        if answer != QMessageBox.Yes:
            return
        self.db.delete_product(stat.id)
        self.refresh(keep_selection=False)
        self.watch_changed.emit()
        self.alert_created.emit(f"Removed {stat.name}")

    def _create_alert(self) -> None:
        ids = self._selected_ids()
        if len(ids) != 1:
            return
        stat = next((s for s in self._stats if s.id == ids[0]), None)
        if not stat:
            return
        if not stat.current:
            QMessageBox.information(
                self, "No shop prices yet",
                f"{stat.name} has no price from a shop yet, and an alert measures "
                "from one. Set it once a price arrives.")
            return
        value, ok = QInputDialog.getDouble(
            self, "Alert me when this moves",
            f"{stat.name}\nNotify when the price moves this far from "
            f"{self.settings.money(stat.current)}:",
            self.settings.notify_threshold_pct, 0.5, 90.0, 1,
        )
        if not ok:
            return
        self.db.add_alert(stat.id, "both", float(value), stat.current)
        self.alert_created.emit(
            f"Watching {stat.name} for a {value:.1f}% move from "
            f"{self.settings.money(stat.current)}"
        )

    def _export_csv(self) -> None:
        ids = self._selected_ids() or [s.id for s in self._visible]
        if not ids:
            return
        default = exports_dir() / f"nandtrack-{self.category or 'watchlist'}.csv"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export price history", str(default), "CSV files (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["sku", "product", "timestamp_utc",
                                 f"price_{self.settings.currency}", "stock"])
                writer.writerows(self.db.export_rows(ids))
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", f"That file could not be written.\n\n{exc}")
            return
        self.alert_created.emit(f"Saved {len(ids)} product(s) to {path}")

    def _export_png(self) -> None:
        default = exports_dir() / f"nandtrack-{self.category or 'watchlist'}.png"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save chart", str(default), "PNG image (*.png)")
        if not path:
            return
        if self.chart.save_png(path):
            self.alert_created.emit(f"Chart saved to {path}")
        else:
            QMessageBox.warning(self, "Save failed", "The chart image could not be written.")

    # -- theming ----------------------------------------------------------
    def apply_theme(self, theme: str) -> None:
        """Recolour what is shown; nothing is read from the database again."""
        self.chart.apply_theme(theme)
        if not self.isVisible():                 # opening it fills the table again
            return
        model = self.table.model()
        model.blockSignals(True)                 # one repaint, not one per cell
        for row in range(self.table.rowCount()):
            for col in CHANGE_COLUMNS:
                item = self.table.item(row, col)
                item.setForeground(QBrush(QColor(
                    change_colour(theme, item.data(Qt.UserRole + 1)))))
        model.blockSignals(False)
        self.table.viewport().update()


class _NumericItem(QTableWidgetItem):
    """Sorts on the underlying number, not the formatted string."""

    def __lt__(self, other) -> bool:  # noqa: D105
        try:
            return float(self.data(Qt.UserRole + 1)) < float(other.data(Qt.UserRole + 1))
        except (TypeError, ValueError):
            return super().__lt__(other)


def _numeric_item(text: str, value: float, font=None) -> QTableWidgetItem:
    item = _NumericItem(text)
    item.setData(Qt.UserRole + 1, float(value))
    item.setFont(font or num_font(10))
    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return item
