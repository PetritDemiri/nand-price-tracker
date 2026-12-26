"""Where the window goes: whole on its screen, whatever the screen's size and scaling.

Everything here counts as Qt does, in pixels at 100 %, so a screen of 1920x1080 at 150 %
is 1280x720. Windows' taskbar and the title bar come off that, and 1360x860 no longer fits:
the window used to open with its status line and Check now behind the taskbar.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, QRect, QSize

WANTED = QSize(1360, 860)      # without the title bar, as are all sizes of a window here
SMALLEST = QSize(1040, 640)    # where a screen has the room; below it the pages scroll
OUTLINE = 1                    # what Windows draws round a window


def room(free: QRect, title: int) -> QRect:
    """What is left for the inside of a window, of a screen's free area. The wide borders
    Windows adds at the sides and below are unseen, and may lie outside: they do whenever
    you snap a window to an edge."""
    return free.adjusted(OUTLINE, title, -OUTLINE, -OUTLINE)


def smallest(free: QRect, title: int) -> QSize:
    return SMALLEST.boundedTo(room(free, title).size())


def fit(free: QRect, title: int, wanted: QSize, at: Optional[QPoint] = None) -> QRect:
    """The window's inside: as wanted, or as large as there is room for, and centred. One
    that has a place already (`at`) and fits keeps it, moved only as far as it sticks out."""
    inside = room(free, title)
    size = wanted.boundedTo(inside.size())
    if at is None or size != wanted:
        return QRect(QPoint(inside.x() + (inside.width() - size.width()) // 2,
                            inside.y() + (inside.height() - size.height()) // 2), size)

    def within(place: int, first: int, spare: int) -> int:
        kept = max(first, min(place, first + spare))
        return place if abs(place - kept) <= 1 else kept      # rounded, at 125 and 175 %
    return QRect(QPoint(within(at.x(), inside.x(), inside.width() - size.width()),
                        within(at.y(), inside.y(), inside.height() - size.height())), size)
