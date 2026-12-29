"""The switch between countries, in the sidebar.

One button for each country the app shows, side by side in a frame, and under them "Show
in euro" where the chosen one has another currency. The tick box keeps its room when it is
out of sight, so nothing below moves when you switch. With a single country there is
nothing to choose, and the whole of it is hidden.
"""

from __future__ import annotations

from typing import Dict, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QVBoxLayout, QWidget

from .. import countries
from .pages import NavButton
from .widgets import FlowLayout, TickBox


class CountrySwitch(QWidget):
    chosen = Signal(str)                     # a country's button was pressed; lights nothing up
    euro = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 9, 0, 0)
        column.setSpacing(8)
        frame = QFrame()
        frame.setObjectName("CountryFrame")
        inside = QVBoxLayout(frame)
        inside.setContentsMargins(2, 2, 2, 2)
        # A third one goes on a line of its own where there is no room beside the two.
        row = FlowLayout(spacing=2, fill=True)
        inside.addLayout(row)
        column.addWidget(frame)

        self.buttons: Dict[str, NavButton] = {}
        group = QButtonGroup(self)
        for code in countries.every():
            button = NavButton(countries.get(code).name)
            button.setObjectName("Country")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _=False, c=code: self.chosen.emit(c))
            group.addButton(button)
            row.addWidget(button)
            self.buttons[code] = button

        self.in_euro = TickBox("Show in euro")
        self.in_euro.toggled.connect(self.euro)
        policy = self.in_euro.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.in_euro.setSizePolicy(policy)
        column.addWidget(self.in_euro)
        self.hide()

    def offer(self, codes: Sequence[str]) -> None:
        """The countries to choose from."""
        for code, button in self.buttons.items():
            button.setVisible(code in codes)
        self.setVisible(len(codes) > 1)

    def show_chosen(self, code: str, in_euro: bool) -> None:
        self.buttons[code].setChecked(True)
        currency = countries.get(code).currency
        self.in_euro.blockSignals(True)
        self.in_euro.setChecked(in_euro)
        self.in_euro.blockSignals(False)
        self.in_euro.setVisible(bool(currency.per_euro))
        self.in_euro.setToolTip(
            f"{countries.get(code).name}\u2019s prices in whole euros, at a fixed "
            f"{currency.per_euro:g}{currency.after or ' ' + currency.code} each, here and in your "
            "lists. What is stored, exported and compared with an alert stays as the shop "
            "gave it." if currency.per_euro else "")
