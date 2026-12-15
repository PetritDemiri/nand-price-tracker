"""Start-up: open the database, load the catalogue, then show the window.

Nothing has to be built first. The modelled history is computed when it is
drawn, so first launch is as quick as every other.
"""

from __future__ import annotations

import sys
import traceback

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_NAME, ORG_NAME, VERSION
from .config import Settings
from .db import Database
from .seed import ensure_catalog
from .ui.main_window import MainWindow, app_icon
from .ui.theme import stylesheet


def main() -> int:
    QApplication.setApplicationName(APP_NAME)
    QApplication.setApplicationVersion(VERSION)
    QApplication.setOrganizationName(ORG_NAME)
    if hasattr(Qt, "AA_EnableHighDpiScaling"):
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    from .logsetup import setup_logging
    setup_logging()

    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)      # the tray keeps it alive

    settings = Settings.load()
    app.setStyleSheet(stylesheet(settings.theme))

    try:
        db = Database()                       # also migrates older databases in place
        ensure_catalog(db)
    except Exception as exc:                  # noqa: BLE001
        QMessageBox.critical(None, APP_NAME,
                             f"The price database could not be opened.\n\n{exc}")
        return 1

    # A cached market index reshapes the curve, so it has to be in place before
    # anything is drawn against it.
    try:
        from .marketdata import load_into_curve
        load_into_curve(db)
    except Exception:                         # noqa: BLE001
        traceback.print_exc()

    window = MainWindow(db, settings)
    app.aboutToQuit.connect(window.fetcher.shutdown)   # never leave the thread running
    window.show()
    QTimer.singleShot(0, window.raise_)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
