"""The look is the app's own, the same on every Windows: the style, every kind of control,
the fonts and the icon.

Needs Qt: runs offscreen, and skips if PySide6 is not installed.
"""

from __future__ import annotations

import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from itertools import product as every
from pathlib import Path

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads
from tests.contrast import TEXT, contrast

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QRegion
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialogButtonBox,
                                   QDoubleSpinBox, QGroupBox, QLabel, QLineEdit, QMenu,
                                   QPushButton, QRadioButton, QScrollArea, QSpinBox, QSplitter,
                                   QStyle, QStyleOptionButton, QStyleOptionComboBox,
                                   QStyleOptionGroupBox,
                                   QTableWidget, QTableWidgetItem, QVBoxLayout,
                                   QWidget)
    import make_icon
    from nandtrack.catalog import CATEGORIES
    from nandtrack.paths import resource
    from nandtrack.ui import icon
    from nandtrack.ui.names import brief
    from nandtrack.ui.theme import (NUM_FAMILIES, STYLE, UI_FONT, palette, stylesheet,
                                    use_own_style)
    from nandtrack.ui.widgets import DropDown, SortHeader, TickBox, TickGroup
except ImportError:                              # pragma: no cover
    QApplication = None

ROOT = Path(__file__).resolve().parent.parent
THEMES = ("dark", "light")


def colours(image: "QImage") -> set:
    """The colours in a picture, as "#rrggbb"."""
    return {image.pixelColor(x, y).name() for x in range(image.width())
            for y in range(image.height())}


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class LookTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        before = self.app.style().objectName()
        self.app.setStyle(STYLE)
        self.addCleanup(self.app.setStyle, before)

    def shown(self, widget: "QWidget", theme: str, size=None, real=False) -> "QWidget":
        """real: Qt treats it as on the screen, and keeps its lists there. Offscreen
        nobody sees it either way."""
        # What the main window gives every page: its background, then the stylesheet.
        widget.setStyleSheet(f"QWidget#Test {{ background: {palette(theme)['bg']}; }}"
                             + stylesheet(theme))
        widget.setObjectName("Test")
        widget.setAttribute(Qt.WA_DontShowOnScreen, not real)
        if size:
            widget.resize(*size)
        widget.show()
        self.app.processEvents()
        self.addCleanup(widget.deleteLater)
        return widget


def _table(parent=None) -> "QTableWidget":
    table = QTableWidget(12, 3, parent)
    table.setHorizontalHeaderLabels(["", "Product", "Now"])
    for r, c in every(range(12), range(3)):
        table.setItem(r, c, QTableWidgetItem(f"{r} {c}"))
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setShowGrid(False)
    table.verticalHeader().hide()
    SortHeader(table).switch_on()
    table.selectRow(1)
    return table


class ControlTests(LookTest):
    def gallery(self) -> "QWidget":
        """One of every kind of control the app has, in each state."""
        page = QWidget()
        layout = QVBoxLayout(page)
        group = QGroupBox("Group")
        group.setCheckable(True)
        inside = QVBoxLayout(group)
        spin, limit, off = QSpinBox(), QDoubleSpinBox(), QSpinBox()
        spin.setRange(0, 9), spin.setValue(4), off.setEnabled(False)
        line = QLineEdit("found")
        line.setClearButtonEnabled(True)
        combo, editable = QComboBox(), QComboBox()
        combo.addItems(["one", "two"]), editable.setEditable(True)
        checked, radio, dead = QCheckBox("on"), QRadioButton("on"), QCheckBox("off")
        checked.setChecked(True), radio.setChecked(True), dead.setEnabled(False)
        gone = QPushButton("no")
        gone.setEnabled(False)
        table, area, split = _table(), QScrollArea(), QSplitter()
        area.setWidget(QLabel("a long line\n" * 20))
        split.addWidget(QLabel("left")), split.addWidget(QLabel("right"))
        for each in (spin, limit, off, line, combo, editable, checked, radio, dead,
                     QPushButton("yes"), gone, QCheckBox("no"),
                     QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)):
            inside.addWidget(each)
        for each in (group, table, area, split):
            layout.addWidget(each)
        return page

    def menu(self) -> "QMenu":
        menu = QMenu()
        first = menu.addAction("Open NANDTrack")
        menu.addAction("Gone").setEnabled(False)
        menu.addSeparator()
        menu.addAction("Quit")
        menu.first = first
        return menu

    def pictures(self, theme: str) -> dict:
        page = self.shown(self.gallery(), theme, (420, 900))
        page.setFocus()
        out = {"controls": page.grab().toImage()}
        menu = self.shown(self.menu(), theme)
        menu.setActiveAction(menu.first)
        out["menu"] = menu.grab().toImage()
        combo = page.findChild(QComboBox)
        combo.showPopup()
        out["list"] = combo.view().window().grab().toImage()
        combo.hidePopup()
        line = self.shown(QLineEdit("selected"), theme)
        line.selectAll()
        out["selected text"] = line.grab().toImage()
        label = self.shown(QLabel("selected"), theme)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.setSelection(0, 8)
        out["selected label"] = label.grab().toImage()
        return out

    def test_no_control_takes_a_colour_from_windows(self) -> None:
        # Windows' colours reach an app as its palette. With a shrill one in its place,
        # whatever a rule doesn't cover shows.
        self.addCleanup(self.app.setPalette, QPalette(self.app.palette()))
        for theme in THEMES:
            before = self.pictures(theme)
            shrill = QPalette()
            for role in QPalette.ColorRole:
                if role != QPalette.ColorRole.NColorRoles:
                    text = "Text" in role.name
                    shrill.setColor(role, QColor("#00ff00" if text else "#ff00ff"))
            self.app.setPalette(shrill)
            after = self.pictures(theme)
            self.app.setPalette(self.app.style().standardPalette())
            for name, picture in before.items():
                with self.subTest(theme=theme, control=name):
                    self.assertGreater(len(colours(picture)), 1)          # it drew something
                    self.assertEqual(picture, after[name])

    def test_every_kind_of_control_the_app_uses_is_known_here(self) -> None:
        # A new one needs its rules in theme.py, and a place in gallery() or menu().
        known = {"QCheckBox", "QComboBox", "QDialogButtonBox", "QDoubleSpinBox", "QGroupBox",
                 "QLabel", "QLineEdit", "QMenu", "QPushButton", "QRadioButton", "QScrollArea",
                 "QSpinBox", "QSplitter", "QTableView", "QTableWidget", "QHeaderView", "QToolTip"}
        built_of_those = {"QDialog", "QInputDialog", "QMessageBox"}
        drawn_by_windows = {"QFileDialog", "QSystemTrayIcon"}
        plain = {"QWidget", "QFrame", "QMainWindow", "QStackedWidget", "QAbstractScrollArea",
                 "QSizePolicy", "QTableWidgetItem", "QLayout", "QLayoutItem", "QApplication",
                 "QButtonGroup", "QStyle", "QStyledItemDelegate", "QGraphicsView",
                 "QAbstractItemView", "QAbstractButton", "QAbstractSpinBox"}
        used = set()
        for path in [*(ROOT / "nandtrack" / "ui").glob("*.py"), ROOT / "nandtrack" / "app.py"]:
            for names in re.findall(r"from PySide6\.QtWidgets import (\([^)]*\)|.*)",
                                    path.read_text(encoding="utf-8")):
                used |= {n for n in re.findall(r"Q\w+", names) if not n.endswith("Layout")
                         and not n.startswith("QStyleOption")}
        self.assertIn("QSpinBox", used)
        self.assertEqual(used - known - built_of_those - drawn_by_windows - plain, set())
        sheet = stylesheet("dark")
        for kind in known - {"QTableWidget", "QDialogButtonBox", "QLabel"}:
            self.assertRegex(sheet, rf"\b{kind}\b", kind)

    def test_number_boxes_have_their_arrows(self) -> None:
        for theme, kind in every(THEMES, (QSpinBox, QDoubleSpinBox)):
            with self.subTest(theme=theme, kind=kind.__name__):
                c = palette(theme)
                box = kind()
                box.setRange(0, 9), box.setValue(9)
                self.shown(box, theme, (120, 31))
                right = box.grab().toImage().copy(100, 1, 18, 29)
                up, down = colours(right.copy(0, 0, 18, 14)), colours(right.copy(0, 15, 18, 14))
                self.assertIn(c["ink_off"].lower(), up)           # at its limit
                self.assertNotIn(c["ink"].lower(), up)
                self.assertIn(c["ink"].lower(), down)
                box.setEnabled(False)
                self.assertNotIn(c["ink"].lower(),
                                 colours(box.grab().toImage().copy(100, 1, 18, 29)))

    def test_the_arrows_are_in_the_themes_colours(self) -> None:
        for theme in THEMES:
            c = palette(theme)
            for name, ink in (("up", "ink"), ("down", "ink"), ("up-off", "ink_off"),
                              ("down-off", "ink_off"), ("clear", "ink_dim"),
                              ("tick", "focus_ink")):
                text = resource("art", f"{name}-{theme}.svg").read_text(encoding="utf-8")
                self.assertIn(f'{"stroke" if name == "tick" else "fill"}="{c[ink]}"', text, name)
            wanted = set(re.findall(r"url\(\w+:([\w-]+\.svg)\)", stylesheet(theme)))
            self.assertEqual(wanted, {p.name for p in resource("art").glob(f"*-{theme}.svg")})

    def inside(self, box) -> "QImage":
        """What is drawn inside a tick box, without its border."""
        if isinstance(box, QGroupBox):
            option = QStyleOptionGroupBox()
            box.initStyleOption(option)
            at = box.style().subControlRect(QStyle.CC_GroupBox, option,
                                            QStyle.SC_GroupBoxCheckBox, box)
        else:
            option = QStyleOptionButton()
            box.initStyleOption(option)
            at = box.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, box)
        self.assertEqual((at.width(), at.height()), (17, 17))
        return box.grab().toImage().copy(at.adjusted(3, 3, -3, -3))

    def test_a_ticked_box_has_a_tick_in_it(self) -> None:
        for theme, kind, on in every(THEMES, (TickBox, TickGroup), (True, False)):
            with self.subTest(theme=theme, kind=kind.__name__, on=on):
                c, box = palette(theme), kind("Follow this one")
                box.setCheckable(True)
                box.setChecked(True)
                box.setEnabled(on)
                self.shown(box, theme, (160, 60))
                image = self.inside(box)
                tick, ground = QColor(c["focus_ink"]), QColor(c["focus" if on else "ink_off"])
                marked = {(x, y) for x in range(image.width()) for y in range(image.height())
                          if image.pixelColor(x, y) == tick}
                self.assertGreater(len(marked), 8)
                self.assertEqual({image.pixelColor(x, 0).name() for x in (0, 1)}, {ground.name()})
                # Its lowest point is left of the middle, its highest at the right.
                self.assertLess(max(marked, key=lambda p: p[1])[0], image.width() / 2)
                self.assertGreater(min(marked, key=lambda p: p[1])[0], image.width() / 2)
                box.setChecked(False)
                self.assertEqual(len(colours(self.inside(box))), 1)

    def test_an_empty_box_can_be_seen_and_a_disabled_one_is_fainter(self) -> None:
        """Its edge as drawn, against what it lies on: 3 to 1 is what a control needs."""
        for theme, kind in every(THEMES, (TickBox, TickGroup, QRadioButton)):
            box, seen = kind(""), {}
            box.setCheckable(True)
            box.setChecked(False)
            self.shown(box, theme, (60, 60))
            grounds = [palette(theme)[name] for name in ("bg", "panel", "panel_hi")]
            for on in (True, False):
                box.setEnabled(on)
                self.app.processEvents()
                page = QImage(box.size(), QImage.Format_RGB32)
                page.fill(QColor(palette(theme)["panel"]))
                box.render(page, QPoint(), QRegion(), QWidget.DrawChildren)
                seen[on] = max(min(contrast(c, ground) for ground in grounds)
                               for c in colours(page))
            with self.subTest(theme=theme, kind=kind.__name__):
                self.assertGreaterEqual(seen[True], 3.0)
                self.assertLess(seen[False], 1.6)

    def test_a_group_that_is_off_has_a_fainter_title(self) -> None:
        for theme in THEMES:
            c, box = palette(theme), TickGroup("Where its price comes from")
            box.setEnabled(False)
            self.shown(box, theme, (220, 60))
            title = colours(box.grab().toImage().copy(35, 0, 180, 17))
            self.assertIn(c["ink_off"].lower(), title)
            self.assertNotIn(c["ink_dim"].lower(), title)

    def test_a_tick_is_sharp_at_every_scale(self) -> None:
        """As sharp as its lines drawn at that size, wherever the box lies: at 125 and 150 %
        that is between two pixels."""
        def solid(image: "QImage", colour: str) -> int:
            return sum(image.pixelColor(x, y).name() == colour.lower()
                       for x in range(image.width()) for y in range(image.height()))
        for theme, scale, left in every(THEMES, (1.0, 1.25, 1.5, 2.0), (4, 5)):
            c, page = palette(theme), QWidget()
            box = TickBox("", page)
            box.setChecked(True)
            box.setGeometry(left, 4, 17, 17)
            self.shown(page, theme, (28, 28))
            image, ideal = (QImage(QSize(round(28 * scale), round(28 * scale)), QImage.Format_RGB32)
                            for _ in range(2))
            image.setDevicePixelRatio(scale)
            page.render(image, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
            image.setDevicePixelRatio(1)
            ideal.fill(QColor(c["focus"]))
            painter = QPainter(ideal)
            painter.setRenderHint(QPainter.Antialiasing)
            QSvgRenderer(str(resource("art", f"tick-{theme}.svg"))).render(
                painter, QRectF((left + 1) * scale, 5 * scale, 15 * scale, 15 * scale))
            painter.end()
            middle = QRect(round((left + 3) * scale), round(7 * scale), round(11 * scale),
                           round(11 * scale))
            drawn, best = (solid(each.copy(middle), c["focus_ink"]) for each in (image, ideal))
            self.assertGreater(best, 8)
            self.assertGreaterEqual(drawn, 0.9 * best, (theme, scale, left))

    def test_a_drop_down_has_the_number_boxes_arrow_in_line_with_theirs(self) -> None:
        for theme, on in every(THEMES, (True, False)):
            with self.subTest(theme=theme, on=on):
                c, places = palette(theme), []
                combo, spin = DropDown(), QSpinBox()
                spin.setRange(0, 9), spin.setValue(4)
                for box in (combo, spin):
                    box.setEnabled(on)
                    self.shown(box, theme, (160, 31))
                    image = QImage(box.size(), QImage.Format_RGB32)      # a dead one is see-through
                    image.fill(QColor(c["bg"]))
                    box.render(image, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
                    image = image.copy(138, 2, 20, 27)
                    ink = c["ink" if on else "ink_off"].lower()
                    at = [(x, y) for x in range(20) for y in range(27)
                          if image.pixelColor(x, y).name() == ink]
                    self.assertGreater(len(at), 8, type(box).__name__)
                    places.append({x for x, _ in at})
                    if box is combo:
                        self.assertNotIn(c["ink_off" if on else "ink"].lower(), colours(image))
                self.assertEqual(*places)

    def test_a_drop_down_is_as_wide_as_its_longest_entry_needs(self) -> None:
        for theme in THEMES:
            combo = DropDown()
            combo.addItem("Any chip")
            self.shown(combo, theme)
            for text in ("Radeon AI Pro R9700S", "RTX PRO 6000 Blackwell Max-Q"):
                combo.addItem(text)                     # a crawl brings a longer one
                combo.setCurrentIndex(combo.count() - 1)
                combo.resize(combo.minimumSizeHint())
                option = QStyleOptionComboBox()
                combo.initStyleOption(option)
                self.assertEqual(option.currentText, text)
                edit, arrow = (combo.style().subControlRect(QStyle.CC_ComboBox, option, part, combo)
                               for part in (QStyle.SC_ComboBoxEditField, QStyle.SC_ComboBoxArrow))
                self.assertGreaterEqual(edit.width(), combo.fontMetrics().horizontalAdvance(text))
                self.assertLess(edit.right(), arrow.left())
                size = combo.size()
                time.sleep(0.03)                        # Qt would resize it by then
                self.app.processEvents()
                self.assertEqual(combo.size(), size)
                combo.resize(combo.width() - 30, combo.height())
                combo.initStyleOption(option)
                self.assertTrue(option.currentText.endswith("\u2026"))     # and not under the arrow

    def test_the_line_round_a_table_has_no_gap_in_its_corners(self) -> None:
        """The titles lie in the top corners. Square, they covered the round line there: on a
        card of their own colour, as under Moved most this week, it broke off."""
        for theme, name in every(THEMES, ("Movers", "")):
            pictures = []
            for headed in (True, False):
                page = QWidget()
                table = _table(page) if headed else QTableWidget(page)
                table.setObjectName(name)
                if headed:
                    table.horizontalHeader().setStretchLastSection(True)
                table.setGeometry(10, 10, 400, 480)       # no scroll bar
                self.shown(page, theme, (420, 500))
                page.setStyleSheet(page.styleSheet() + "QWidget#Test { background: %s; }"
                                   % palette(theme)["panel"])
                self.app.processEvents()
                picture = QImage(page.size(), QImage.Format_RGB32)
                page.render(picture)
                pictures.append(picture)
            bare = pictures[1]
            for left in (10, 410 - 9):
                corner = QRect(left, 10, 9, 9)
                self.assertGreater(len(colours(bare.copy(corner))), 5)       # a round line
                off = max(abs(a - b) for y in range(9) for x in range(9) for a, b in zip(
                    *(picture.copy(corner).pixelColor(x, y).getRgb() for picture in pictures)))
                self.assertLessEqual(off, 2, (theme, name, left))            # of 255

    def test_a_selected_row_is_one_band_in_the_apps_colour(self) -> None:
        for theme in THEMES:
            table = self.shown(_table(), theme, (400, 300))
            port = table.viewport().grab().toImage()
            y = table.rowViewportPosition(1) + 2               # above the letters
            across = {port.pixelColor(x, y).name() for x in range(port.width())
                      if table.columnAt(x) >= 0}
            self.assertEqual(across, {palette(theme)["select"].lower()})

    def test_a_list_marks_its_entry_readably(self) -> None:
        for theme in THEMES:
            c = palette(theme)
            combo = QComboBox()
            combo.addItems(["one", "two"])
            self.shown(combo, theme)
            combo.showPopup()
            self.app.processEvents()
            view = combo.view()
            row = view.viewport().grab(view.visualRect(view.model().index(0, 0))).toImage()
            combo.hidePopup()
            seen = colours(row)
            self.assertIn(c["select"].lower(), seen)
            self.assertIn(c["ink"].lower(), seen)

    def test_a_menu_leaves_room_on_both_sides(self) -> None:
        for theme in THEMES:
            menu = self.shown(self.menu(), theme)
            picture, ink = menu.grab().toImage(), palette(theme)["ink"].lower()
            line = menu.actionGeometry(menu.first)
            band = picture.pixelColor(line.left() + 2, line.center().y())
            xs = [x for x in range(line.left() + 2, line.right() - 2)
                  for y in range(line.top() + 2, line.bottom() - 1)
                  if picture.pixelColor(x, y) != band]
            self.assertGreaterEqual(min(xs), 14)
            self.assertGreaterEqual(picture.width() - 1 - max(xs), 14)
            gone = menu.actionGeometry(menu.actions()[1])
            self.assertNotIn(ink, colours(picture.copy(gone)))
            self.assertIn(palette(theme)["ink_off"].lower(), colours(picture.copy(gone)))


class PopupTests(LookTest):
    """Qt's own effects stay off: they made lists vanish and jump. How a drop-down opens
    instead is in test_dropdown; here, as with Windows' animations off, it is there at once."""

    EFFECTS = (Qt.UI_General, Qt.UI_AnimateMenu, Qt.UI_FadeMenu, Qt.UI_AnimateCombo,
               Qt.UI_AnimateTooltip) if QApplication is not None else ()

    def setUp(self) -> None:
        super().setUp()
        before = {e: self.app.isEffectEnabled(e) for e in self.EFFECTS}
        for effect in self.EFFECTS:                     # as Windows has them
            self.app.setEffectEnabled(effect, True)
        self.addCleanup(lambda: [self.app.setEffectEnabled(e, on) for e, on in before.items()])

    def box(self, entries: int, theme: str = "dark") -> "DropDown":
        """Made as the app makes one: filled first, given its stylesheet later."""
        combo = DropDown()
        combo.addItems([f"entry {i}" for i in range(entries)])
        return self.shown(combo, theme, (160, 31), real=True)

    def opened(self, combo) -> "QWidget":
        combo.showPopup()
        self.addCleanup(combo.hidePopup)
        return combo.view().window()

    def rolling(self) -> list:
        return [w for w in self.app.topLevelWidgets()
                if w.isVisible() and w.metaObject().className() == "QRollEffect"]

    def test_nothing_slides(self) -> None:
        self.assertTrue(self.app.isEffectEnabled(Qt.UI_AnimateCombo))
        combo = self.box(5)
        self.opened(combo)
        self.assertEqual(len(self.rolling()), 1)        # what Qt does when left to itself
        combo.hidePopup()
        end = time.monotonic() + 5                      # it slides on for a moment
        while self.rolling() and time.monotonic() < end:
            self.app.processEvents()
        use_own_style(self.app)
        self.assertEqual([e for e in self.EFFECTS if self.app.isEffectEnabled(e)], [])
        self.assertEqual(self.app.style().objectName(), STYLE.lower())
        combo = self.box(5)
        popup = self.opened(combo)                      # there already, before any event
        self.assertTrue(popup.isVisible())
        self.assertEqual(self.rolling(), [])
        place = popup.geometry()
        self.assertEqual(place.topLeft(), combo.mapToGlobal(QPoint(0, combo.height() - 1)))
        self.app.processEvents()
        self.assertEqual(popup.geometry(), place)       # and there it stays

    @unittest.skipUnless(sys.platform == "win32", "Windows draws the shadow")
    def test_no_shadow_comes_before_a_list_or_a_menu(self) -> None:
        # Asked of Windows: Qt doesn't give the flag back. Nothing is shown.
        code = (
            "import ctypes, os\n"
            "from PySide6.QtWidgets import QApplication, QMenu\n"
            "from nandtrack.ui.widgets import DropDown, without_shadow\n"
            "app = QApplication([])\n"
            "ask = ctypes.windll.user32.GetClassLongPtrW\n"
            "ask.restype, ask.argtypes = ctypes.c_size_t, [ctypes.c_void_p, ctypes.c_int]\n"
            "box, ours, qts = DropDown(), without_shadow(QMenu()), QMenu()\n"
            "print([bool(ask(int(w.winId()), -26) & 0x20000)\n"     # CS_DROPSHADOW
            "       for w in (box.view().window(), ours, qts)], flush=True)\n"
            "os._exit(0)\n")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             cwd=str(ROOT), env={**os.environ, "QT_QPA_PLATFORM": "windows"},
                             timeout=30)
        self.assertEqual(out.stdout.strip(), "[False, False, True]", out.stderr[-1500:])

    def test_no_light_line_at_the_charts_edge_at_any_scaling(self) -> None:
        code = """if True:
            import os
            import tests
            from PySide6.QtCore import QPoint
            from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
            from nandtrack.ui.charts import PriceChart
            from nandtrack.ui.theme import palette, stylesheet, use_own_style
            app = QApplication([])
            use_own_style(app)
            for off in range(4):
                for width in range(500, 504):
                    page = QWidget()
                    page.setObjectName("Panel")
                    page.setStyleSheet(stylesheet("dark"))
                    box = QVBoxLayout(page)
                    box.setContentsMargins(11 + off, 11, 11, 11)
                    chart = PriceChart("dark")
                    box.addWidget(chart)
                    page.resize(width, 200)
                    page.show()
                    app.processEvents()
                    image, plot = page.grab().toImage(), chart.plot
                    scale, corner = image.devicePixelRatio(), plot.mapTo(page, QPoint())
                    right = (corner.x() + plot.width()) * scale
                    for x in range(int(right) - 3, int(right) + 3):
                        light = image.pixelColor(x, int((corner.y() + 4) * scale)).lightness()
                        if light > 100:
                            print("light at", off, width, x, light)
            print("looked")
            """
        for scale in ("1.25", "1.5", "1.75"):
            with self.subTest(scale=scale):
                out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                     cwd=str(ROOT), env={**os.environ, "QT_SCALE_FACTOR": scale},
                                     timeout=60)
                self.assertEqual(out.stdout.split("\n")[:-1], ["looked"], out.stderr[-1500:])

    def test_a_long_list_has_a_scroll_bar_you_can_see(self) -> None:
        use_own_style(self.app)
        for theme in THEMES:
            for entries in (3, 20, 21, 87):
                with self.subTest(theme=theme, entries=entries):
                    combo = self.box(entries, theme)
                    popup, view = self.opened(combo), combo.view()
                    self.app.processEvents()
                    bar = view.verticalScrollBar()
                    self.assertEqual(bar.isVisible(), entries > 20)
                    self.assertEqual(view.viewport().height() // view.sizeHintForRow(0),
                                     min(entries, 20))
                    self.assertEqual(bar.maximum(), max(0, entries - 20))
                    if bar.isVisible():
                        beside = popup.grab().toImage().copy(popup.width() - 12, 0, 12, 60)
                        self.assertIn(palette(theme)["scroll"].lower(), colours(beside))
                    combo.hidePopup()

    def test_a_list_stays_on_the_screen(self) -> None:
        use_own_style(self.app)
        combo = self.box(87)
        combo.setMaxVisibleItems(87)                    # taller than any screen here
        popup = self.opened(combo)
        self.app.processEvents()
        self.assertTrue(combo.screen().geometry().contains(popup.geometry()), popup.geometry())
        self.assertTrue(combo.view().verticalScrollBar().isVisible())

    def test_every_drop_down_and_menu_in_the_app_is_one_of_these(self) -> None:
        for path in (ROOT / "nandtrack").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\bQComboBox\((?!\):)[^)]*\)(?!:)", path.name)
            self.assertNotRegex(text, r"(?<!without_shadow\()\bQMenu\(", path.name)

    def test_every_tick_box_in_the_app_is_one_with_a_tick(self) -> None:
        for path in (ROOT / "nandtrack").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\bQCheckBox\((?!\):)", path.name)
            if path.name != "widgets.py":
                self.assertFalse("QGroupBox" in text and "setCheckable(True)" in text, path.name)

    def test_scroll_bars_stand_out(self) -> None:
        for theme in THEMES:
            c = palette(theme)
            for ground in ("bg", "panel", "panel_hi"):
                self.assertGreaterEqual(contrast(c["scroll"], c[ground]), 3, (theme, ground))
            area = QScrollArea()
            area.setWidget(QLabel("a long line of text\n" * 40))
            self.shown(area, theme, (100, 100))
            for bar in (area.verticalScrollBar(), area.horizontalScrollBar()):
                self.assertIn(c["scroll"].lower(), colours(bar.grab().toImage()))


class TextColourTests(LookTest):
    """Every colour of text can be read on every background it lies on, in both themes. The
    colours the stylesheet doesn't set are in test_ui_views (TextInTheWindowTests)."""

    PAGE = ("bg", "panel", "panel_hi")
    # What lies on something else than a page, a card or every other row of a table.
    ON = {"#BannerTitle": ("warn",), "#BannerText": ("warn",), "#BannerButton": ("warn",)}

    @classmethod
    def pairs(cls, theme: str) -> list:
        """(selector, colour, background) for all the text the stylesheet describes."""
        c, out, rules = palette(theme), [], {}
        sheet = re.sub(r"/\*.*?\*/", "", stylesheet(theme), flags=re.S)
        for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", sheet):
            found = dict(re.findall(r"([\w-]+)\s*:\s*(#[0-9A-Fa-f]{6}|transparent)\b", body))
            for selector in selectors.split(","):
                rules.setdefault(selector.strip(), {}).update(found)
        for selector, found in rules.items():
            if ":disabled" in selector:
                continue
            base = rules.get(re.sub(r":(?!:)[\w-]+$", "", selector), {})
            ink = found.get("color") or base.get("color") or c["ink"]
            ground = found.get("background") or base.get("background") or "transparent"
            grounds = ([c[key] for key in cls.ON.get(re.sub(r":.*", "", selector), cls.PAGE)]
                       if ground == "transparent" else [ground])
            if "color" in found or found.get("background", "transparent") != "transparent":
                if not re.search("::(?:indicator|handle|(?:up|down)-button)|#Rule|QSplitter", selector):
                    out += [(selector, ink, each) for each in grounds]
            if "placeholder-text-color" in found:
                out += [(selector + " placeholder", found["placeholder-text-color"], each)
                        for each in grounds]
            if "alternate-background-color" in found:
                out.append((selector + " every other row", ink, found["alternate-background-color"]))
            if "selection-background-color" in found:
                out.append((selector + " selected", found["selection-color"],
                            found["selection-background-color"]))
        return out

    def test_the_stylesheets_text_can_be_read(self) -> None:
        for theme in THEMES:
            pairs = self.pairs(theme)
            self.assertGreaterEqual({s for s, _, _ in pairs}, {
                "QWidget", "#CardFoot", "#NavGroup", "#NavRail QPushButton:checked",
                "#NavRail QPushButton#Country", "#NavRail QPushButton#Country:checked",
                "QHeaderView::section", "#StatusText", "#Warning", "#DangerText",
                "QPushButton#Primary", "QPushButton#Danger", "QPushButton#Link", "#BannerButton:pressed",
                "QLineEdit placeholder", "QTableView selected", "QTableView every other row",
                "QToolTip", "QMenu::item:selected"})
            for selector, ink, ground in pairs:
                self.assertGreaterEqual(contrast(ink, ground), TEXT, (theme, selector, ink, ground))

    def test_what_is_switched_off_has_a_fainter_colour_of_its_own(self) -> None:
        for theme in THEMES:
            c = palette(theme)
            for ground in self.PAGE:
                off = contrast(c["ink_off"], c[ground])
                self.assertGreater(off, 2, (theme, ground))              # there, all the same
                for ink in ("ink", "ink_dim", "ink_faint"):
                    self.assertLess(off, 0.7 * contrast(c[ink], c[ground]), (theme, ground, ink))
            sheet = re.sub(r"/\*.*?\*/", "", stylesheet(theme), flags=re.S)
            for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", sheet):
                if ":disabled" in selectors:
                    self.assertNotIn(c["ink_faint"], body, selectors)
                else:
                    self.assertNotIn(c["ink_off"], body, selectors)

    def test_the_greys_are_told_apart_from_the_text_beside_them(self) -> None:
        """An out-of-stock price (ink_faint) among prices, a hint among what was chosen."""
        for theme, (grey, least) in every(THEMES, (("ink_faint", 1.75), ("ink_hint", 2.5))):
            c = palette(theme)
            self.assertGreaterEqual(contrast(c["ink"], c[grey]), least, (theme, grey))

    def test_the_words_in_an_empty_box_are_in_the_themes_colour(self) -> None:
        for theme in THEMES:
            c, line = palette(theme), QLineEdit()
            line.setPlaceholderText("Filter by name")
            self.shown(line, theme, (200, 32))
            self.assertIn(c["ink_hint"].lower(), colours(line.grab().toImage()))
            line.setEnabled(False)
            seen = colours(line.grab().toImage())
            self.assertIn(c["ink_off"].lower(), seen)
            self.assertNotIn(c["ink_hint"].lower(), seen)

    def test_a_colour_outside_the_theme_is_a_picture_not_text(self) -> None:
        """A fixed colour can't suit both themes. These are lines, dots and stars."""
        allowed = {"charts.py": 10, "category.py": 4, "widgets.py": 1}
        for path in sorted((ROOT / "nandtrack" / "ui").glob("*.py")):
            if path.name in ("theme.py", "icon.py"):
                continue
            text = path.read_text(encoding="utf-8")
            self.assertEqual(len(re.findall(r"#[0-9A-Fa-f]{6}\b", text)), allowed.get(path.name, 0),
                             path.name)
            self.assertNotRegex(text, r"Qt\.(?:red|green|blue|gray|darkGray|lightGray|white|black)\b",
                                path.name)


class SortArrowTests(LookTest):
    def marked(self, table, col: int) -> bool:
        """Whether there is anything above that column's title."""
        header = table.horizontalHeader()
        left, width = header.sectionViewportPosition(col), header.sectionSize(col)
        # Clear of the line between two sections and of the letters.
        return len(colours(header.viewport().grab().toImage().copy(left + 3, 3, width - 6, 7))) > 1

    def test_it_is_over_the_sorted_column_and_never_over_the_stars(self) -> None:
        for theme in THEMES:
            table = self.shown(_table(), theme, (400, 300))
            for by, over in ((1, 1), (2, 2), (0, None)):
                table.sortByColumn(by, Qt.DescendingOrder)
                self.app.processEvents()
                self.assertEqual([c for c in range(3) if self.marked(table, c)],
                                 [over] if over else [], (theme, by))

    def test_it_points_the_way_of_the_sort(self) -> None:
        table = self.shown(_table(), "dark", (400, 300))
        pictures = []
        for order in (Qt.DescendingOrder, Qt.AscendingOrder):
            table.sortByColumn(1, order)
            self.app.processEvents()
            header = table.horizontalHeader()
            pictures.append(header.viewport().grab().toImage().copy(
                header.sectionViewportPosition(1) + header.sectionSize(1) // 2 - 6, 3, 13, 7))
        self.assertNotEqual(*pictures)
        # Greatest first points down: its lowest row is the tip, near the middle.
        low = [x for x in range(13) if pictures[0].pixelColor(x, 5).lightness() > 80]
        high = [x for x in range(13) if pictures[1].pixelColor(x, 1).lightness() > 80]
        self.assertTrue(low and high and max(low) - min(low) <= 4 and max(high) - min(high) <= 4,
                        (low, high))

    def test_it_takes_no_width_from_the_columns(self) -> None:
        # Qt's own arrow takes 19 pixels from every column, and the names pay for it.
        table = self.shown(_table(), "dark")
        header = table.horizontalHeader()
        ours = header.sectionSizeHint(1)
        header.setSortIndicatorShown(True)
        self.assertGreater(header.sectionSizeHint(1), ours + 10)

    def test_a_click_on_a_title_still_sorts(self) -> None:
        from PySide6.QtTest import QTest
        table = self.shown(_table(), "dark", (400, 300))
        header = table.horizontalHeader()
        where = QPoint(header.sectionViewportPosition(1) + 20, 15)
        QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, where)
        self.assertEqual(header.arrow_over(), 1)
        first = table.item(0, 1).text()
        QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, where)
        self.assertNotEqual(table.item(0, 1).text(), first)


class FontTests(unittest.TestCase):
    def test_the_first_choice_is_what_every_windows_has(self) -> None:
        self.assertEqual(NUM_FAMILIES[0], "Consolas")
        self.assertTrue(UI_FONT.startswith('"Segoe UI",'))
        self.assertNotIn("Variable", UI_FONT)

    def test_workstation_cards_keep_their_model_number(self) -> None:
        for name, model in (
                ("Kartelë grafike AMD Radeon PRO W7600 8GB GDDR6", "W7600"),
                ("Kartë grafike AMD Radeon Pro W7500, 8GB GDDR6, PCIe 4.0 x8", "W7500"),
                ("Kartelë grafike AMD Radeon Pro WX 3200 4GB GDDR5", "WX 3200"),
                ("Kartelë grafike PNY NVIDIA RTX PRO 2000, 16GB GDDR7, ray tracing", "PRO 2000"),
                ("Kartelë grafike ASRock Intel Arc Pro B70 Creator, 32GB GDDR6", "Pro B70"),
                ("Kartelë grafike Gigabyte Radeon AI PRO R9700 Turbo Fan, 32GB GDDR6", "R9700"),
                ("Kartelë grafike NVIDIA Quadro T400 4GB GDDR6, 3x mini DisplayPort", "T400"),
                ("Kartelë grafike PNY NVIDIA L40S 48GB GDDR6, PCI Express 4.0", "L40S")):
            self.assertIn(model, brief(name, lambda text: len(text) <= 26), name)


class SubtitleTests(unittest.TestCase):
    def test_they_leave_nothing_out_that_is_listed(self) -> None:
        self.assertNotIn("GDDR6", CATEGORIES["gpu"]["blurb"])      # DDR3 cards are listed too
        self.assertIn("3.0", CATEGORIES["nvme_ssd"]["blurb"])
        for form in ("2.5-inch", "M.2", "mSATA"):
            self.assertIn(form, CATEGORIES["sata_ssd"]["blurb"])


class IconTests(LookTest):
    # Title bar and tray, taskbar, Alt+Tab, desktop: at 100, 125, 150, 175 and 200%.
    ASKED = {int(base * scale) for base in (16, 24, 32, 48) for scale in (1, 1.25, 1.5, 1.75, 2)}

    def pictures(self, data: bytes) -> dict:
        """What an .ico holds, by size, read as its format says."""
        zero, kind, count = struct.unpack_from("<HHH", data)
        self.assertEqual((zero, kind), (0, 1))
        out, end = {}, 6 + 16 * count
        for i in range(count):
            w, h, _, _, planes, bits, length, at = struct.unpack_from("<BBBBHHII", data, 6 + 16 * i)
            self.assertEqual((w, planes, bits, at), (h, 1, 32, end))
            size, end = w or 256, at + length
            body = data[at:end]
            if body.startswith(b"\x89PNG"):
                image = QImage.fromData(body)
            else:
                head, width, height = struct.unpack_from("<Iii", body)
                self.assertEqual((head, width, height), (40, size, 2 * size))
                self.assertEqual(length, 40 + size * size * 4 + (size + 31) // 32 * 4 * size)
                image = QImage(body[40:], size, size, size * 4, QImage.Format_ARGB32)
                image = image.flipped(Qt.Vertical)
            self.assertEqual((image.width(), image.height()), (size, size))
            out[size] = image.convertToFormat(QImage.Format_ARGB32)
        self.assertEqual(end, len(data))
        return out

    def test_the_file_has_every_size_each_drawn_for_itself(self) -> None:
        found = self.pictures(icon.ico())
        self.assertEqual(self.ASKED - set(found), set())
        self.assertIn(256, found)
        for size, image in found.items():
            drawn = icon.draw(size).convertToFormat(QImage.Format_ARGB32)
            self.assertEqual(image, drawn, size)

    def test_make_icon_writes_that_file(self) -> None:
        from unittest import mock
        folder = Path(tempfile.mkdtemp(dir=_HOME))
        with mock.patch.object(make_icon, "__file__", str(folder / "make_icon.py")), \
                mock.patch.object(make_icon, "QGuiApplication"), mock.patch("builtins.print"):
            self.assertEqual(make_icon.main(), 0)
        self.assertEqual((folder / "nandtrack.ico").read_bytes(), icon.ico())

    def test_the_window_and_the_tray_have_every_size_too(self) -> None:
        for offline in (False, True):
            made = icon.app_icon(offline)
            self.assertEqual(self.ASKED - {s.width() for s in made.availableSizes()}, set())
            for size in sorted(self.ASKED):
                got = made.pixmap(QSize(size, size), 1.0).toImage()
                self.assertEqual(got.convertToFormat(QImage.Format_ARGB32),
                                 icon.draw(size, offline).convertToFormat(QImage.Format_ARGB32),
                                 (size, offline))
        self.assertNotEqual(icon.draw(16), icon.draw(16, True))

    def test_the_line_is_smooth_and_goes_through_its_points(self) -> None:
        path = icon.curve(icon.POINTS)
        ends = [(path.elementAt(i).x, path.elementAt(i).y) for i in range(0, path.elementCount(), 3)]
        self.assertEqual(ends, [tuple(map(float, p)) for p in icon.POINTS])
        for i in range(3, path.elementCount() - 3, 3):          # no corner at any of them
            before, at, after = (path.elementAt(i + d) for d in (-1, 0, 1))
            self.assertAlmostEqual((at.y - before.y) / (at.x - before.x),
                                   (after.y - at.y) / (after.x - at.x))
        heights = [path.pointAtPercent(t / 200).y() for t in range(201)]
        self.assertEqual(heights, sorted(heights, reverse=True))          # it only rises

    def test_the_small_ones_are_still_clear(self) -> None:
        for size in (16, 20, 24):
            image = icon.draw(size)
            middle = image.pixelColor(size // 2, size // 32)
            self.assertEqual(middle.name(), icon.EDGE.lower(), size)       # a crisp edge
            full = sum(1 for x in range(size) for y in range(size)
                       if image.pixelColor(x, y).name() == icon.RISING.lower())
            self.assertGreater(full, size // 2, size)                      # a line in full colour


if __name__ == "__main__":
    unittest.main()
