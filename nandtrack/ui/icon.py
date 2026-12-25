"""The app's icon: a rising line on a dark tile. The one drawing for the window, the
taskbar, the tray and the .exe.

Each size is drawn for itself. One big picture shrunk by Windows had a jagged line and
an edge that fell between pixels.
"""

from __future__ import annotations

import struct
from typing import Iterable, List, Tuple

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap

# What Windows asks for at 100, 125, 150, 175 and 200% scaling:
SIZES = (16, 20, 24, 28, 32,            # title bar, tray
         30, 36, 42, 48,                # taskbar, with 24
         40, 56, 64,                    # Alt+Tab, with 32 and 48
         60, 72, 84, 96,                # desktop, with 48
         256)                           # large tiles; Windows shrinks it for what is between

TILE, EDGE = "#141A23", "#2A3441"
RISING, OFFLINE, AMBER = "#F2994A", "#6B7889", "#FFB020"
# The line's points, on a tile of 64.
POINTS = ((13, 48), (25, 42), (35, 34), (44, 18), (51, 13))


def curve(points: Iterable[Tuple[float, float]]) -> QPainterPath:
    """A smooth line through the points, never above or below two neighbours: the
    slope at each is the harmonic mean of the slopes beside it (monotone cubic)."""
    p = list(points)
    steps = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(p, p[1:])]
    slopes = [steps[0]]
    for a, b in zip(steps, steps[1:]):
        slopes.append(2 * a * b / (a + b) if a * b > 0 else 0.0)
    slopes.append(steps[-1])
    path = QPainterPath(QPointF(*p[0]))
    for (x0, y0), (x1, y1), m0, m1 in zip(p, p[1:], slopes, slopes[1:]):
        third = (x1 - x0) / 3
        path.cubicTo(x0 + third, y0 + m0 * third, x1 - third, y1 - m1 * third, x1, y1)
    return path


def draw(size: int, offline: bool = False) -> QImage:
    """The icon at that many pixels. Offline, the line is grey under a crossed-out
    amber disc."""
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    unit = size / 64
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)

    # The tile's edge lies on whole pixels, or it blurs.
    edge = max(1, round(unit))
    inset = size // 32 + edge / 2
    painter.setPen(QPen(QColor(EDGE), edge))
    painter.setBrush(QColor(TILE))
    painter.drawRoundedRect(QRectF(inset, inset, size - 2 * inset, size - 2 * inset),
                            13 * unit, 13 * unit)

    # Never thinner than two pixels: below that it fades into the tile.
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QColor(OFFLINE if offline else RISING), max(2.0, 5 * unit),
                        Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawPath(curve((x * unit, y * unit) for x, y in POINTS))

    if offline:                                 # big: the tray shows it at 16 pixels
        painter.scale(unit, unit)
        painter.setPen(QPen(QColor(TILE), 4))
        painter.setBrush(QColor(AMBER))
        painter.drawEllipse(26, 26, 35, 35)
        painter.setPen(QPen(QColor(TILE), 6, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(37, 37, 50, 50)
        painter.drawLine(50, 37, 37, 50)
    painter.end()
    return image


def app_icon(offline: bool = False) -> QIcon:
    """Drawn, not loaded, with every size in it for Windows to choose from."""
    icon = QIcon()
    for size in sorted(SIZES):
        icon.addPixmap(QPixmap.fromImage(draw(size, offline)))
    return icon


def _bitmap(image: QImage) -> bytes:
    """One picture as an .ico holds it: a bitmap written upwards, then a mask."""
    size = image.width()
    pixels = image.convertToFormat(QImage.Format_ARGB32)
    rows = [bytes(pixels.constScanLine(y))[:size * 4] for y in reversed(range(size))]
    mask = bytes((size + 31) // 32 * 4 * size)          # unused: the pixels carry alpha
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0,
                         size * size * 4 + len(mask), 0, 0, 0, 0)
    return header + b"".join(rows) + mask


def _png(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise OSError("could not write the icon's largest picture")
    return bytes(data)


def ico(sizes: Iterable[int] = SIZES) -> bytes:
    """A Windows .ico with a picture for each size. Written here because Qt saves only
    one per file. The largest is a PNG, as Windows' own are, or it alone is 256 KB."""
    sizes = sorted(sizes)
    pictures: List[bytes] = [(_png if s >= 256 else _bitmap)(draw(s)) for s in sizes]
    offset = 6 + 16 * len(sizes)
    out = [struct.pack("<HHH", 0, 1, len(sizes))]
    for size, picture in zip(sizes, pictures):
        out.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32,
                               len(picture), offset))
        offset += len(picture)
    return b"".join(out + pictures)
