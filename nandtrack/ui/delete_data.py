"""Delete all data: the question before it, and the end of the app after it.

The dialog says what will be lost in real numbers and offers a backup first. Once
confirmed, the window closes as it does on Quit, and only then, with the crawl
stopped and the database closed, delete_everything() deletes (see wipe.py), says
what it did, and the process ends.
"""

from __future__ import annotations

import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import QEventLoop, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

from .. import APP_NAME, logsetup, paths, scrape, wipe
from .focus import focus_by_tab

log = logging.getLogger("nandtrack.delete")

WORD = "DELETE"
STOP_PATIENCE_S = 45.0        # a page that doesn't answer is given up after 20 s
SHOWN = 8                     # files named in a message; the rest are counted


def many(n: int, one: str, more: str = "") -> str:
    return f"{n:,} {one if n == 1 else more or one + 's'}"


def and_list(parts: List[str]) -> str:
    return ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else "".join(parts)


def megabytes(n: int) -> str:
    return f"{n / 1e6:,.1f} MB" if n >= 50_000 else "under 0.1 MB"


def lost_lines(found: wipe.Losses) -> List[Tuple[str, str]]:
    """What goes, as (what, how much): only true numbers, nothing left out."""
    t, files = found.tally, found.files
    since = f"{found.since.day} {found.since:%B %Y}" if found.since else ""
    lines = [("Price history",
              f"{many(t['prices'], 'price')} of {many(t['priced'], 'product')}, recorded since "
              f"{since} in {many(t['crawls'], 'finished crawl')}" if t["prices"]
              else "no prices recorded yet"),
             ("Watchlist", many(t["watched"], "starred product")),
             ("Alerts", many(t["alerts"], "alert")),
             ("Review decisions", many(t["reviewed"], "decision"))]
    if t["added"]:
        lines.append(("Added by you", many(t["added"], "product")))
    other = ["your settings"]
    if files.count(wipe.SOURCES):
        other.append("sources.json")
    if files.count(wipe.RULES):
        other.append(many(files.count(wipe.RULES), "rule override"))
    other.append("the log")
    if files.count(wipe.BACKUP):
        other.append(many(files.count(wipe.BACKUP), "backup") + " the app made itself")
    lines.append(("Files", f"{and_list(other)}; {megabytes(files.bytes())} in all, "
                           "with the database"))
    if found.startup:
        lines.append(("Start with Windows", "its entry, so NANDTrack no longer starts at sign-in"))
    return lines


def left_line(files: wipe.Inventory) -> str:
    """What stays in the data folder, or ''."""
    if not files.left:
        return ""
    exports = [p for p in files.left if p.parent != files.folder and p.parent.name == "exports"]
    rest = [str(p.relative_to(files.folder)) for p in files.left if p not in exports]
    parts = [many(len(exports), "exported file")] if exports else []
    parts += rest[:2]
    if len(rest) > 2:
        parts.append(many(len(rest) - 2, "more", "more"))
    return and_list(parts)


def breakable(text: str) -> str:
    """Let a long path go to the next line after a folder, not in a name."""
    return text.replace("\\", "\\\u200b").replace("-", "\u2011")


class DeleteDataDialog(QDialog):
    """Accepted only by its delete button, which needs the word typed out."""

    def __init__(self, db, folder: Path, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db, self.folder = db, Path(folder)
        found = wipe.losses(db, self.folder)
        self.setWindowTitle("Delete all data")
        self.setFixedWidth(600)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)

        title = QLabel(f"Delete everything {APP_NAME} has collected?")
        title.setObjectName("Heading")
        layout.addWidget(title)
        layout.addWidget(self._text(
            f"This removes everything {APP_NAME} made on this computer, then closes it. "
            "There is no undo. You lose:"))

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self.lines = lost_lines(found)
        for row, (what, much) in enumerate(self.lines):
            name = QLabel(what)
            name.setObjectName("CardTitle")
            grid.addWidget(name, row, 0, Qt.AlignTop)
            grid.addWidget(self._text(much), row, 1)
        layout.addLayout(grid)

        self.warning = self._text(
            "Price history can never be collected again. Shops only show today\u2019s "
            "prices, so what they asked on past days exists nowhere else.", "DangerText")
        layout.addWidget(self.warning)

        left = left_line(found.files)
        self.stays = self._text(
            f"Not deleted: {left}. {APP_NAME} deletes only files it knows are its own, so "
            f"the folder stays too: {breakable(str(self.folder))}" if left else
            f"The data folder goes as well, as nothing else is in it: "
            f"{breakable(str(self.folder))}", "CardFoot")
        layout.addWidget(self.stays)

        line = QFrame()
        line.setObjectName("Rule")
        line.setFixedHeight(1)
        layout.addWidget(line)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.backup_btn = QPushButton("Save a backup first\u2026")
        self.backup_btn.clicked.connect(self._save_backup)
        self.backup_note = self._text(
            "One file with all prices, stars, alerts and decisions, kept where you choose.",
            "CardFoot")
        row.addWidget(self.backup_btn)
        row.addWidget(self.backup_note, 1)
        layout.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(12)
        ask = QLabel(f"Type {WORD} to confirm")
        self.word = QLineEdit()
        self.word.setAccessibleName(ask.text())
        self.word.textChanged.connect(
            lambda text: self.delete_btn.setEnabled(text == WORD))
        row.addWidget(ask)
        row.addWidget(self.word, 1)
        layout.addLayout(row)

        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        self.delete_btn = QPushButton("Delete all data")
        self.delete_btn.setObjectName("Danger")
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self.accept)
        for button in (self.backup_btn, self.cancel_btn, self.delete_btn):
            button.setAutoDefault(False)          # Enter in the text field presses nothing
        row.addWidget(self.cancel_btn)
        row.addWidget(self.delete_btn)
        layout.addLayout(row)

        focus_by_tab(self)
        self.word.setFocus()
        self._fit()

    @staticmethod
    def _text(text: str, name: str = "") -> QLabel:
        label = QLabel(text)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        if name:
            label.setObjectName(name)
        return label

    def _fit(self) -> None:
        """As high as its wrapped lines need, at its one width."""
        self.ensurePolished()
        layout = self.layout()
        layout.activate()
        self.setFixedHeight(layout.totalHeightForWidth(self.width()))

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            focused = self.focusWidget()          # on a button, Enter is its click
            if isinstance(focused, QPushButton) and focused.isEnabled():
                focused.click()
            return
        super().keyPressEvent(event)

    def _save_backup(self) -> None:
        documents = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        name = f"NANDTrack prices {datetime.now():%Y-%m-%d}.db"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save a backup", str(Path(documents or Path.home()) / name),
            "SQLite database (*.db)")
        if not path:
            return
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            prices = wipe.save_backup(self.db, path, self.folder)
        except wipe.BackupRefused as exc:
            self._note(str(exc), wrong=True)
        else:
            self._note(f"Saved and checked, with {many(prices, 'price')}: {Path(path)}")
        finally:
            QGuiApplication.restoreOverrideCursor()

    def _note(self, text: str, wrong: bool = False) -> None:
        self.backup_note.setText(breakable(text))
        self.backup_note.setObjectName("Warning" if wrong else "CardFoot")
        self.backup_note.style().unpolish(self.backup_note)
        self.backup_note.style().polish(self.backup_note)
        self._fit()


# -- once the window has closed ----------------------------------------------------
def _wait_for(thread, sheet: str) -> bool:
    """Give a crawl that is waiting for a page time to end, saying so."""
    if not thread.isRunning():
        return True
    note = QDialog(None, Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint)
    note.setWindowTitle(APP_NAME)
    note.setStyleSheet(sheet)
    box = QVBoxLayout(note)
    box.setContentsMargins(26, 20, 26, 20)
    box.addWidget(QLabel("Stopping the crawl. A page it asked for has not answered yet\u2026"))
    note.show()
    loop, end = QEventLoop(), time.monotonic() + STOP_PATIENCE_S
    while thread.isRunning() and time.monotonic() < end:
        QTimer.singleShot(50, loop.quit)
        loop.exec()
    note.close()
    return thread.wait(0) or not thread.isRunning()


def _say(sheet: str, icon, title: str, text: str) -> None:
    box = QMessageBox(icon, APP_NAME, title)
    box.setInformativeText(text)
    box.setTextFormat(Qt.PlainText)
    box.setTextInteractionFlags(Qt.TextSelectableByMouse)      # to copy a path
    box.setStyleSheet(sheet)
    box.exec()


def _named(paths_: List[str]) -> str:
    shown = "\n".join(paths_[:SHOWN])
    return shown + (f"\n\u2026 and {len(paths_) - SHOWN:,} more" if len(paths_) > SHOWN else "")


def delete_everything(window, folder: Path, release: Callable[[], None]) -> bool:
    """After the event loop, with the window closed. `release` gives up the data
    folder's lock, held until its files are gone so that no other copy starts on them.
    False if the crawl would not stop: then nothing was deleted."""
    sheet, folder = window.sheet(), Path(folder)
    if not _wait_for(window.fetcher.thread, sheet):
        log.error("asked to delete all data, but the crawl did not stop; nothing was deleted")
        _say(sheet, QMessageBox.Warning, "Nothing was deleted",
             "The crawl did not stop, and it still has the database open. "
             f"{APP_NAME} closes now. Start it again and delete the data then.")
        return False

    log.info("deleting all data in %s", folder)
    paths.shut_for_good()                             # nothing can write anything back now
    logsetup.stop_logging_to_file()
    entry = wipe.remove_startup_entry()
    failed = wipe.delete(folder)
    release()
    failed += wipe.tidy_up(folder)
    left = wipe.look(folder).left

    parts = []
    if failed or entry:
        lines = [f"{path}\n    {why}" for path, why in failed] + ([entry] if entry else [])
        parts.append("Still there:\n" + _named(lines)
                     + "\n\nClose any program that uses them, or restart Windows, and delete "
                       "them by hand.")
    if left:
        parts.append(f"Left in {folder}, because {APP_NAME} did not make them or you exported "
                     "them:\n" + _named([str(p.relative_to(folder)) for p in left]))
    if not wipe.autostart.applies() and wipe.autostart.supported():
        parts.append("This copy ran on another data folder (NANDTRACK_HOME), so Windows start-up "
                     "and the data in your usual folder were not touched.")
    exe = Path(sys.executable) if getattr(sys, "frozen", False) else None
    parts.append(f"To remove the program too, delete {exe.name}. The folder it is in opens when "
                 f"you close this message:\n{exe.parent}" if exe else
                 f"{APP_NAME} itself runs from its source folder, which was not touched.")
    _say(sheet, QMessageBox.Warning if failed or entry else QMessageBox.Information,
         "Some of the data could not be deleted" if failed or entry
         else "All data was deleted", "\n\n".join(parts))
    if exe:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(exe.parent)))
    return True


def link_refused(folder: Path) -> str:
    """Why nothing can be deleted here, or ''."""
    if not wipe.is_link(folder):
        return ""
    return (f"{folder} is a link to {os.path.realpath(folder)}. {APP_NAME} does not delete "
            "through a link. Quit it and delete the files there by hand.")
