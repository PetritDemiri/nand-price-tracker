"""The strips across the top of the window: one while there is no internet
connection, one to say something once.

The first says since when, how old the prices on screen are, and what the last try
brought. It takes its own room above the views and covers nothing: they go on
working on the saved prices. It has no close button; MainWindow takes it away
when the connection is really back.
"""

from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import QPointF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from .widgets import ElidedLabel


def moment(when: datetime) -> str:
    """09:13, or 20 Dec 09:13 when that was not today; local time."""
    when = when.astimezone()
    today = when.date() == datetime.now().astimezone().date()
    return f"{when:%H:%M}" if today else f"{when:%d %b %H:%M}"


class WarningMark(QWidget):
    """A triangle with an exclamation mark, drawn: the fonts have no such character."""

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(18, 18)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        colour = self.palette().windowText().color()
        painter.setPen(QPen(colour, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPolygon(QPolygonF([QPointF(9, 2.5), QPointF(16.5, 15.5), QPointF(1.5, 15.5)]))
        painter.drawLine(QPointF(9, 7.2), QPointF(9, 10.6))
        painter.setBrush(colour)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(9, 13.1), 1.0, 1.0)
        painter.end()


class NoticeBar(QFrame):
    """Something to know, said once: it stays until you press OK, as NANDTrack may have
    started in the tray, with nobody looking."""

    read = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("NoticeBar")
        self.setAttribute(Qt.WA_StyledBackground)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 14, 8)
        layout.setSpacing(14)
        self.text = QLabel()
        self.text.setObjectName("NoticeText")
        self.text.setWordWrap(True)
        self.button = QPushButton("OK")
        self.button.setObjectName("Ghost")
        self.button.clicked.connect(self.read)
        layout.addWidget(self.text, 1)
        layout.addWidget(self.button, 0, Qt.AlignVCenter)
        self.hide()

    def say(self, text: str) -> None:
        self.text.setText(text)
        self.setVisible(bool(text))


class OfflineBanner(QFrame):
    retry = Signal()

    # A try can fail in no time (no cable). It is shown this long all the same,
    # or pressing Retry would seem to do nothing.
    SEEN_TRYING_MS = 800

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("OfflineBanner")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setFixedHeight(46)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 0, 14, 0)
        layout.setSpacing(10)
        mark = WarningMark()
        mark.setObjectName("BannerText")
        mark.setFixedSize(mark.sizeHint())
        self.title = QLabel()
        self.title.setObjectName("BannerTitle")
        self.detail = ElidedLabel()
        self.detail.setObjectName("BannerText")
        self.result = QLabel()
        self.result.setObjectName("BannerText")
        self.button = QPushButton("Retry")
        self.button.setObjectName("BannerButton")
        self.button.clicked.connect(self.retry)
        layout.addWidget(mark)
        layout.addWidget(self.title)
        layout.addWidget(self.detail, 1)
        layout.addWidget(self.result)
        layout.addWidget(self.button)
        self._tried_from = 0.0
        self._trying = self._had_focus = False
        self._said = ""
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self._show_result)
        self.hide()

    def describe(self, since: datetime, prices: str) -> None:
        self.title.setText(f"No internet connection since {moment(since)}")
        self.detail.setText(prices)
        self.detail.setToolTip(prices)

    def start(self) -> None:
        """A new outage: nothing has been tried yet."""
        self._hold.stop()
        self._done()
        self.result.clear()

    def trying(self) -> None:
        self._hold.stop()
        if not self._trying:
            self._had_focus = self.button.hasFocus()
        self._trying, self._tried_from = True, time.monotonic()
        self.result.setText("Trying to connect\u2026")
        self.button.setEnabled(False)

    def failed(self, at: datetime) -> None:
        self._said = f"Tried at {moment(at)}: still no connection."
        left = self.SEEN_TRYING_MS - (time.monotonic() - self._tried_from) * 1000
        if self._trying and left > 0:
            self._hold.start(int(left))
        else:
            self._show_result()

    def _show_result(self) -> None:
        self._done()
        self.result.setText(self._said)

    def _done(self) -> None:
        self._trying = False
        self.button.setEnabled(True)
        if self._had_focus:                      # a disabled button loses it
            self._had_focus = False
            self.button.setFocus(Qt.OtherFocusReason)
