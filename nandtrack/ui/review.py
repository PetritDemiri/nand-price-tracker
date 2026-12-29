"""Products the rules could not place, for you to settle.

A crawl never guesses: a product whose name doesn't settle its category is
kept as unclassified, with the reason, and is in no figure. Here you give it
a category or set it aside; the verdict is stored with the product and later
crawls leave it alone. Several rows can be settled at once.
"""

from __future__ import annotations

import re
from typing import List, Optional

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import countries, review, scrape
from ..catalog import CATEGORIES, CATEGORY_ORDER
from .widgets import DropDown, SortHeader, fit_columns, num_font, scrolling_page

WAITING, SET_ASIDE = "waiting", "set_aside"
COLUMNS = ["Product", "Shop", "Why it is here", "Price", "Country"]
COUNTRY = 4                              # the last, but shown beside the shop; see refresh()
TABLE_MIN_HEIGHT = 240                   # in a lower window the page scrolls instead

# Reasons name categories by key ("looks like ram or ram_sodimm ..."); show labels.
_KEYS = re.compile(r"\b(" + "|".join(sorted(CATEGORIES, key=len, reverse=True)) + r")\b")


def readable(reason: Optional[str]) -> str:
    if not reason:
        return "no rule placed it"
    return _KEYS.sub(lambda m: CATEGORIES[m.group(1)]["label"], reason)


def _country_name(row) -> str:
    return countries.get(countries.of_product(row)).name


class PriceItem(QTableWidgetItem):
    """Sorts by the price itself: as text, €1,008.50 comes before €95.50."""

    def __init__(self, text: str, price: Optional[float], per_euro: float = 0.0) -> None:
        super().__init__(text)
        self.price = (price or 0.0) / (per_euro or 1.0)     # denars and euros by their worth

    def __lt__(self, other) -> bool:
        return self.price < other.price


class ReviewView(QWidget):
    changed = Signal()                 # products moved into (or out of) the figures
    notice = Signal(str)

    def __init__(self, db, settings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self.settings = settings
        self._rows: List = []

        self.scroll = scrolling_page(self)
        root = QVBoxLayout(self.scroll.widget())
        root.setContentsMargins(20, 18, 20, 12)
        root.setSpacing(12)

        head = QHBoxLayout()
        column = QVBoxLayout()
        column.setSpacing(2)
        title = QLabel("To review")
        title.setObjectName("Heading")
        sub = QLabel("Products the rules could not place. They are in no figure until "
                     "you give them a category; set aside what isn't one of ours.")
        sub.setObjectName("SubHeading")
        sub.setWordWrap(True)
        column.addWidget(title)
        column.addWidget(sub)
        head.addLayout(column, 1)
        self.summary = QLabel()
        self.summary.setObjectName("SubHeading")
        self.summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(self.summary)
        root.addLayout(head)

        bar = QFrame()
        bar.setObjectName("Panel")
        rows = QVBoxLayout(bar)
        rows.setContentsMargins(12, 9, 12, 9)
        rows.setSpacing(8)
        tools, actions = QHBoxLayout(), QHBoxLayout()       # what to show; what to do
        for row in (tools, actions):
            row.setSpacing(9)
            rows.addLayout(row)
        self.which = DropDown()
        self.which.addItem("Waiting for review", WAITING)
        self.which.addItem("Set aside", SET_ASIDE)
        self.which.currentIndexChanged.connect(self.refresh)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name, shop or reason")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(220)
        self.search.textChanged.connect(self._fill)
        tools.addWidget(self.which)
        tools.addWidget(self.search, 1)
        actions.addStretch(1)

        self.category = DropDown()
        for key in CATEGORY_ORDER:
            self.category.addItem(CATEGORIES[key]["label"], key)
        self.assign_btn = QPushButton("Put in this category")
        self.assign_btn.setObjectName("Primary")
        self.assign_btn.clicked.connect(self._assign)
        self.aside_btn = QPushButton("Set aside")
        self.aside_btn.setObjectName("Ghost")
        self.aside_btn.setToolTip("Not one of the app's categories: keep it out for good")
        self.aside_btn.clicked.connect(self._set_aside)
        self.open_btn = QPushButton("Open shop page")
        self.open_btn.setObjectName("Ghost")
        self.open_btn.clicked.connect(self._open_page)
        for widget in (self.category, self.assign_btn, self.aside_btn, self.open_btn):
            actions.addWidget(widget)
        root.addWidget(bar)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        SortHeader(self.table)
        # Grouped by reason, A-Z within (the sort is stable over the list's order).
        self.table.horizontalHeader().setSortIndicator(2, Qt.AscendingOrder)
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        self.table.cellDoubleClicked.connect(lambda *_: self._open_page())
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)          # see fit_columns
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.setSectionResizeMode(COUNTRY, QHeaderView.Fixed)
        header.moveSection(COUNTRY, 2)
        self.table.setColumnWidth(2, 420)
        self.table.setMinimumHeight(TABLE_MIN_HEIGHT)
        root.addWidget(self.table, 1)

        hint = QLabel("Select several rows to settle them together; double-click a row to "
                      "check the shop's page. A category you give is kept, and the product "
                      "joins that category's figures from the next refresh. Placed one wrongly? "
                      "Select it in its category and use Move to\u2026")
        hint.setObjectName("CardFoot")
        hint.setWordWrap(True)
        root.addWidget(hint)
        self._sync_buttons()

    # -- data -------------------------------------------------------------
    def _set_aside_mode(self) -> bool:
        return self.which.currentData() == SET_ASIDE

    def _listed(self, ignored: bool) -> List:
        return [row for country in self.settings.shown_countries()
                for row in self.db.review_list(country, ignored=ignored)]

    def refresh(self) -> None:
        shown = self.settings.shown_countries()
        self.table.setColumnHidden(COUNTRY, len(shown) < 2)      # it would say the same everywhere
        self._rows = self._listed(self._set_aside_mode())
        waiting = sum(map(self.db.review_count, shown))
        aside = len(self._rows if self._set_aside_mode() else self._listed(True))
        self.summary.setText(f"{waiting:,} waiting · {aside:,} set aside")
        self.aside_btn.setText("Bring back" if self._set_aside_mode() else "Set aside")
        self.aside_btn.setToolTip("Back to the list waiting for review" if self._set_aside_mode()
                                  else "Not one of the app's categories: keep it out for good")
        self._fill()

    def _fill(self) -> None:
        text = self.search.text().strip().lower()
        rows = [r for r in self._rows
                if not text or text in r["name"].lower()
                or text in scrape.shop_name(r["shop"]).lower()
                or text in readable(r["review_reason"]).lower()
                or not self.table.isColumnHidden(COUNTRY) and text in _country_name(r).lower()]
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        money = {c: self.settings.shown_money(c) for c in self.settings.shown_countries()}
        for i, row in enumerate(rows):
            name = QTableWidgetItem(row["name"])
            name.setData(Qt.UserRole, int(row["id"]))
            name.setData(Qt.UserRole + 1, row["url"] or "")
            name.setToolTip(row["name"])
            shop = QTableWidgetItem(scrape.shop_name(row["shop"]) or "\u2014")
            why = readable(row["review_reason"])
            reason = QTableWidgetItem(why)
            reason.setToolTip(why)
            its = money[countries.of_product(row)]
            price = PriceItem(its(row["price"] or None), row["price"], its.currency.per_euro)
            price.setFont(num_font(10))
            price.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            country = QTableWidgetItem(_country_name(row))
            for col, item in enumerate((name, shop, reason, price, country)):
                self.table.setItem(i, col, item)
        self.table.horizontalHeader().switch_on()
        fit_columns(self.table, (1, 3, COUNTRY))
        self._sync_buttons()

    def _selected(self) -> List[int]:
        model = self.table.selectionModel()
        return [int(self.table.item(index.row(), 0).data(Qt.UserRole))
                for index in (model.selectedRows() if model else [])]

    def _sync_buttons(self) -> None:
        count = len(self._selected())
        # Set aside by mistake? Put it straight in a category from here too.
        self.assign_btn.setEnabled(count > 0)
        self.aside_btn.setEnabled(count > 0)
        self.open_btn.setEnabled(count == 1)

    # -- actions ----------------------------------------------------------
    def _assign(self) -> None:
        ids = self._selected()
        key = self.category.currentData()
        moved = review.assign(self.db, ids, key)
        self.refresh()
        self.changed.emit()
        self.notice.emit(f"{moved} product(s) put in {CATEGORIES[key]['label']}")

    def _set_aside(self) -> None:
        ids = self._selected()
        if self._set_aside_mode():
            review.restore(self.db, ids)
            self.notice.emit(f"{len(ids)} product(s) back in the review list")
        else:
            review.ignore(self.db, ids)
            self.notice.emit(f"{len(ids)} product(s) set aside")
        self.refresh()
        self.changed.emit()

    def _open_page(self) -> None:
        ids = self._selected()
        if len(ids) != 1:
            return
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item and int(item.data(Qt.UserRole)) == ids[0] and item.data(Qt.UserRole + 1):
                QDesktopServices.openUrl(QUrl(item.data(Qt.UserRole + 1)))
                return
