"""Visual language.

The palette is cold and instrument-like: a blue-black chassis with two signal
colours that carry meaning rather than decoration. Rising prices read warm
(copper, the colour of everything getting more expensive) and falling prices
read cool mint - deliberately the opposite of a stock ticker, because on this
screen a rising line is the bad news.

Prices and percentages are set in a tabular monospace so decimal points line up
down a column; everything else uses the system UI face.

Nothing is left to Windows. Its own styles differ from version to version: on Windows
11 the same code drew a number box's arrows as two blank squares and a selected row as
bright blue blocks. So the app always runs on Qt's own style, STYLE, which is the same
code everywhere, and every kind of control it uses is given its look below. A new kind
needs its rules here too (tests/test_look.py finds what is left out).
"""

from __future__ import annotations

from typing import Dict

from PySide6.QtCore import QDir, Qt
from PySide6.QtWidgets import QApplication

from ..paths import resource

STYLE = "Fusion"
# The name the stylesheet finds its few pictures under, whatever folder the app is in.
ART = "nandtrackart"

DARK: Dict[str, str] = {
    "bg": "#0F131A",
    "panel": "#161C25",
    "panel_hi": "#1D2530",
    "line": "#2A3441",
    "line_soft": "#212A36",
    "ink": "#E7ECF3",
    # Every colour of text is 4.5 to 1 or more on every background it lies on, which
    # tests/test_look.py works out. Only what is switched off is fainter: ink_off.
    "ink_dim": "#C6CFDB",
    "ink_faint": "#A6B2C2",
    "ink_hint": "#8290A2",      # in an empty box: not to be taken for what was typed
    "ink_off": "#5F6B7C",
    "rise": "#F2994A",
    "fall": "#3ECFB0",
    "flat": "#C6CFDB",
    "surge": "#E85D75",         # where the chart says the shortage begins
    "focus": "#6C8CFF",
    "focus_ink": "#0F131A",     # the words on a button in that blue, and the tick in a box
    "grid": "#1F2733",
    "select": "#22303F",
    "scroll": "#68758A",        # 3 to 1 or more on every background it lies on
    "edge": "#68758A",          # of an empty tick box: 3 to 1 or more, as above
    "warn": "#4A3208",
    "warn_line": "#85601F",
    "warn_ink": "#FFE3B0",
    # Deleting for good. Prices never use it: there a rise is copper, a fall mint.
    "danger": "#B93A3A",
    "danger_ink": "#FF9B94",
}

LIGHT: Dict[str, str] = {
    "bg": "#F1F3F7",
    "panel": "#FFFFFF",
    "panel_hi": "#F7F9FC",
    "line": "#DCE2EA",
    "line_soft": "#E7ECF2",
    "ink": "#121924",
    "ink_dim": "#2F3947",
    "ink_faint": "#465264",
    "ink_hint": "#606D81",
    "ink_off": "#8A97A8",
    "rise": "#9C5215",
    "fall": "#0F735D",
    "flat": "#2F3947",
    "surge": "#D3223F",
    "focus": "#3D63E0",
    "focus_ink": "#FFFFFF",
    "grid": "#E4E9F0",
    "select": "#E3EBF6",
    "scroll": "#7D8A9C",
    "edge": "#7D8A9C",
    "warn": "#FFE9BF",
    "warn_line": "#D9A441",
    "warn_ink": "#573800",
    "danger": "#B42B2B",
    "danger_ink": "#A32020",
}

# First in each list is what every Windows has. Segoe UI Variable and Cascadia Mono come
# with Windows 11 only and are wider, which took the room from the products' names there.
UI_FONT = '"Segoe UI", "Inter", "Noto Sans", sans-serif'
# The numbers' font: the first of these that is installed. The one list for both
# the stylesheet and widgets.num_font, which is for what a stylesheet can't reach.
NUM_FAMILIES = ("Consolas", "Cascadia Mono", "DejaVu Sans Mono", "Courier New")
NUM_FONT = ", ".join(f'"{family}"' for family in NUM_FAMILIES) + ", monospace"


def use_own_style(app: QApplication) -> None:
    """The same look on every Windows, and pop-ups without Qt's own effects. It slides them
    open in a picture of their own for 0.15 s and puts the real one in its place after:
    for a frame or two there was neither, and a list came back lower than it had been.
    A DropDown moves its real list instead; menus and tooltips are simply there."""
    app.setStyle(STYLE)
    app.setEffectEnabled(Qt.UI_General, False)       # lists, menus and tooltips alike


def palette(theme: str) -> Dict[str, str]:
    return DARK if theme == "dark" else LIGHT


def change_colour(theme: str, value) -> str:
    c = palette(theme)
    if value is None or abs(value) < 0.05:
        return c["flat"]
    return c["rise"] if value > 0 else c["fall"]


def stylesheet(theme: str) -> str:
    c = palette(theme)
    QDir.setSearchPaths(ART, [str(resource("art"))])

    def art(name: str) -> str:
        return f"url({ART}:{name}-{theme}.svg)"
    return f"""
QWidget {{
    color: {c['ink']};
    font-family: {UI_FONT};
    font-size: 13px;
}}
/* Only windows paint the background colour. Every other widget is transparent
   unless a rule below gives it one, so a label or sparkline on a card shows
   the card, not a window-coloured box. */
QMainWindow, QDialog, QMenu {{
    background: {c['bg']};
}}
QToolTip {{
    background: {c['panel_hi']};
    color: {c['ink']};
    border: 1px solid {c['line']};
    padding: 5px 10px 5px 11px;
    opacity: 255;
}}
QMenu {{ border: 1px solid {c['line']}; padding: 3px; }}
/* Room on the right as on the left: the text ran into the menu's edge on Windows 11. */
QMenu::item {{ background: transparent; padding: 3px 17px 3px 16px; }}
QMenu::item:selected {{ background: {c['select']}; }}
QMenu::item:disabled {{ color: {c['ink_off']}; background: transparent; }}
QMenu::separator {{ background: {c['line']}; height: 1px; margin: 4px 2px; }}

/* ---- left navigation rail ---- */
#NavRail {{
    background: {c['panel']};
    border-right: 1px solid {c['line']};
}}
#NavRail QPushButton {{
    background: transparent;
    border: none;
    border-left: 3px solid transparent;
    padding: 9px 14px;
    text-align: left;
    color: {c['ink_dim']};
    font-size: 13.5px;
}}
#NavRail QPushButton:hover {{
    background: {c['panel_hi']};
    color: {c['ink']};
}}
#NavRail QPushButton:checked {{
    background: {c['select']};
    color: {c['ink']};
    border-left: 3px solid {c['focus']};
    font-weight: 600;
}}
#WordMark {{ font-size: 17px; font-weight: 700; letter-spacing: 0.2px; }}
#WordMarkSub {{ color: {c['ink_faint']}; font-size: 11.5px; }}
/* The switch between countries: a frame of the window's own background, and what is chosen
   as in a row of ranges. No bold there either: the words would move. */
#CountryFrame {{
    background: {c['bg']};
    border: 1px solid {c['line']};
    border-radius: 8px;
}}
#NavRail QPushButton#Country {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: {c['ink']};
    padding: 4px 7px;
    text-align: center;
    font-size: 12px;
    font-weight: 400;
}}
#NavRail QPushButton#Country:hover {{ border-color: {c['line']}; }}
#NavRail QPushButton#Country:checked {{
    background: {c['select']};
    color: {c['ink']};
    border-color: {c['focus']};
}}
#NavRail QCheckBox {{ font-size: 12px; color: {c['ink_dim']}; }}
#NavRail QCheckBox:disabled {{ color: {c['ink_off']}; }}
#NavGroup {{ color: {c['ink_faint']}; font-size: 11.5px; padding: 14px 14px 4px 17px; }}

/* ---- the strip that says something once ---- */
#NoticeBar {{ background: {c['panel']}; border-bottom: 1px solid {c['line']}; }}
#NoticeText {{ color: {c['ink']}; }}

/* ---- the banner while there is no internet connection ---- */
#OfflineBanner {{ background: {c['warn']}; border-bottom: 1px solid {c['warn_line']}; }}
#BannerTitle {{ color: {c['warn_ink']}; font-weight: 650; }}
#BannerText {{ color: {c['warn_ink']}; }}
#BannerButton {{
    background: transparent;
    border: 1px solid {c['warn_line']};
    color: {c['warn_ink']};
    font-weight: 600;
    padding: 6px 16px;
}}
#BannerButton:hover {{ border-color: {c['warn_ink']}; }}
#BannerButton:pressed {{ background: {c['warn_line']}; }}
#BannerButton:disabled {{ border-color: transparent; color: {c['warn_line']}; }}

/* ---- cards and panels ---- */
#Card, #Panel {{
    background: {c['panel']};
    border: 1px solid {c['line']};
    border-radius: 8px;
}}
#CardTitle {{ color: {c['ink_dim']}; font-size: 12.5px; }}
#CardValue {{ font-family: {NUM_FONT}; font-size: 26px; font-weight: 600; }}
#CardFoot {{ color: {c['ink_faint']}; font-size: 11.5px; }}
#GroupHeading {{ font-weight: 600; padding-top: 4px; }}
#CardNote {{ color: {c['ink']}; font-size: 11.5px; }}
#Warning {{ color: {c['rise']}; font-size: 11.5px; }}
#DangerText {{ color: {c['danger_ink']}; font-weight: 600; }}
#Rule {{ background: {c['line']}; }}
#Heading {{ font-size: 19px; font-weight: 650; }}
#SubHeading {{ color: {c['ink_dim']}; font-size: 12.5px; }}
#Numeral {{ font-family: {NUM_FONT}; }}

/* ---- tables ---- */
QTableView {{
    background: {c['panel']};
    alternate-background-color: {c['panel_hi']};
    gridline-color: {c['line_soft']};
    border: 1px solid {c['line']};
    border-radius: 8px;
    selection-background-color: {c['select']};
    selection-color: {c['ink']};
    font-size: 12.5px;
}}
QTableView::item {{ padding: 5px 8px; }}
/* Focus is shown by the ring in focus.py, and the current cell in its colour. */
QPushButton, QCheckBox, QGroupBox {{ outline: none; }}
QTableView {{ outline: 1px solid {c['focus']}; }}
QHeaderView::section {{
    background: {c['panel']};
    color: {c['ink_dim']};
    border: none;
    border-bottom: 1px solid {c['line']};
    padding: 10px;
    font-weight: 600;
    font-size: 12px;
}}
/* Clear of the table's own round border (8 px). Square, they covered its corners,
   which left a gap in it on a card of the same colour. */
QHeaderView::section:horizontal:first {{ border-top-left-radius: 10px; }}
QHeaderView::section:horizontal:last {{ border-top-right-radius: 10px; }}
/* What the sides give up here is the room of the names' dots (DottedNames). */
QTableView#Movers::item {{ padding: 5px; }}
QTableView#Movers QHeaderView::section {{ padding: 10px 7px; }}
QHeaderView {{ background: transparent; border: none; }}
QTableCornerButton::section, QAbstractScrollArea::corner {{ background: {c['panel']}; border: none; }}

/* ---- controls ---- */
QPushButton {{
    background: {c['panel_hi']};
    border: 1px solid {c['line']};
    border-radius: 6px;
    padding: 6px 12px;
    color: {c['ink']};
}}
QPushButton:hover {{ border-color: {c['focus']}; }}
QPushButton:pressed {{ background: {c['select']}; }}
QPushButton:disabled {{ color: {c['ink_off']}; border-color: {c['line_soft']}; }}
QPushButton#Primary {{
    background: {c['focus']};
    border-color: {c['focus']};
    color: {c['focus_ink']};
    font-weight: 600;
}}
QPushButton#Ghost {{ background: transparent; border-color: {c['line']}; }}
/* A few words to press in a line of small text (LinkLine): as high as that text. */
QPushButton#Link {{
    background: transparent;
    border: none;
    padding: 0;
    color: {c['focus']};
    font-size: 11.5px;
}}
QPushButton#Link:hover, QPushButton#Link:pressed {{ text-decoration: underline; }}
/* A rule that names a button wins over the plain :disabled one above, so each kind
   that sets its own colours has to say what it looks like switched off. */
QPushButton#Primary:disabled {{
    background: transparent;
    border-color: {c['line']};
    color: {c['ink_off']};
}}
QPushButton#Ghost:disabled, QPushButton#Range:disabled {{
    border-color: {c['line_soft']};
    color: {c['ink_off']};
}}
QPushButton#Danger {{
    background: {c['danger']};
    border-color: {c['danger']};
    color: #FFFFFF;
    font-weight: 600;
}}
QPushButton#Danger:hover {{ border-color: {c['ink']}; }}
QPushButton#Danger:disabled {{
    background: transparent;
    border-color: {c['line']};
    color: {c['ink_off']};
}}
QPushButton#Range {{ background: transparent; border-color: {c['line']}; padding: 4px 10px; }}
/* No bold here: it is wider, so the label would move whenever it is selected. */
QPushButton#Range:checked {{
    background: {c['select']};
    border-color: {c['focus']};
    color: {c['ink']};
}}
QPushButton#Range:checked:disabled {{
    border-color: {c['line']};
    color: {c['ink_off']};
}}

QComboBox, QSpinBox, QLineEdit, QDoubleSpinBox {{
    background: {c['panel_hi']};
    border: 1px solid {c['line']};
    border-radius: 6px;
    padding: 5px 8px;
    min-height: 18px;
    selection-background-color: {c['focus']};
    selection-color: {c['bg']};
    placeholder-text-color: {c['ink_hint']};
}}
QComboBox:editable:focus, QSpinBox:focus, QLineEdit:focus, QDoubleSpinBox:focus {{
    border-color: {c['focus']};
}}
QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled, QDoubleSpinBox:disabled {{
    background: transparent;
    border-color: {c['line_soft']};
    color: {c['ink_off']};
    placeholder-text-color: {c['ink_off']};
}}
QLineEdit {{ lineedit-clear-button-icon: {art('clear')}; }}
QSpinBox, QDoubleSpinBox {{ padding: 4px 8px 3px 8px; min-height: 17px; }}     /* as high as the rest */
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    width: 21px;
    margin: 1px;
    border: none;
    border-left: 1px solid {c['line']};
    background: transparent;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-position: top right;
    border-top-right-radius: 5px;
    margin-bottom: 0px;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-position: bottom right;
    border-bottom-right-radius: 5px;
    margin-top: 0px;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: {c['select']}; }}
QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {{ background: {c['line']}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: {art('up')}; width: 7px; height: 4px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: {art('down')}; width: 7px; height: 4px; }}
/* ":off" is a number at its limit. */
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled,
QSpinBox::up-arrow:off, QDoubleSpinBox::up-arrow:off {{ image: {art('up-off')}; }}
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled,
QSpinBox::down-arrow:off, QDoubleSpinBox::down-arrow:off {{ image: {art('down-off')}; }}
QLabel {{ selection-background-color: {c['focus']}; selection-color: {c['bg']}; }}
QLabel:disabled, QCheckBox:disabled, QRadioButton:disabled {{ color: {c['ink_off']}; }}
QComboBox {{ combobox-popup: 0; }}                /* a list under the box, not over it */
/* As wide as a number box's arrows, so in a column of boxes they are all in one line. */
QComboBox::drop-down {{
    subcontrol-origin: border;
    subcontrol-position: center right;
    width: 21px;
    margin: 1px;
    border: none;
    border-left: 1px solid transparent;
}}
QComboBox::down-arrow {{ image: {art('down')}; width: 7px; height: 4px; }}
QComboBox::down-arrow:disabled {{ image: {art('down-off')}; }}
QComboBox QAbstractItemView {{
    background: {c['panel_hi']};
    border: 1px solid {c['line']};
    selection-background-color: {c['select']};
    selection-color: {c['ink']};
    outline: none;
}}
QComboBox QAbstractItemView::item {{ min-height: 19px; }}
QMessageBox {{ icon-size: 32px; }}
QDialogButtonBox {{ button-layout: 0; dialogbuttonbox-buttons-have-icons: 0; }}

QCheckBox {{ spacing: 7px; }}
/* Not as an "image": at 125 and 150 % Qt draws that on whole pixels and squeezes it into
   place, which blurs it. The boxes draw this one's lines themselves (widgets.py). */
TickBox, TickGroup {{ qproperty-tick: {art('tick')}; }}
QCheckBox::indicator, QGroupBox::indicator {{
    width: 15px; height: 15px;
    border: 1px solid {c['edge']};
    border-radius: 4px;
    background: {c['panel_hi']};
}}
QCheckBox::indicator:checked, QGroupBox::indicator:checked {{
    background: {c['focus']};
    border-color: {c['focus']};
}}

QRadioButton::indicator {{
    width: 14px; height: 14px; border-radius: 7px;
    border: 1px solid {c['edge']}; background: {c['panel_hi']};
}}
QRadioButton::indicator:checked {{ background: {c['focus']}; border-color: {c['focus']}; }}
/* Switched off, a tick stays readable as one, without the colour of a live control. */
QCheckBox::indicator:disabled, QGroupBox::indicator:disabled, QRadioButton::indicator:disabled {{
    background: transparent;
    border-color: {c['line_soft']};
}}
QCheckBox::indicator:checked:disabled, QGroupBox::indicator:checked:disabled,
QRadioButton::indicator:checked:disabled {{
    background: {c['ink_off']};
    border-color: {c['ink_off']};
}}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['scroll']}; border-radius: 3px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {c['scroll']}; border-radius: 3px; min-width: 30px; }}
QScrollBar::handle:hover, QScrollBar::handle:pressed {{ background: {c['ink_dim']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QScrollArea {{ border: none; background: transparent; }}
/* A scroll area's viewport and page fill with the system palette otherwise. */
QScrollArea > QWidget#qt_scrollarea_viewport,
QScrollArea > QWidget#qt_scrollarea_viewport > QWidget {{ background: transparent; }}

/* ---- status strip ---- */
#StatusStrip {{
    background: {c['panel']};
    border-top: 1px solid {c['line']};
}}
#StatusText {{ color: {c['ink_dim']}; font-size: 12px; }}
#StatusDot {{ font-size: 12px; }}

QSplitter::handle {{ background: {c['line_soft']}; }}
QSplitter::handle:horizontal {{ width: 5px; }}
QSplitter::handle:vertical {{ height: 5px; }}
QGroupBox {{
    border: 1px solid {c['line']};
    border-radius: 8px;
    margin-top: 14px;
    padding: 10px;
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 5px; color: {c['ink_dim']}; }}
QGroupBox::title:disabled {{ color: {c['ink_off']}; }}
"""
