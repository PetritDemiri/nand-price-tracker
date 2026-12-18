"""Start-up: open the database, then show the window.

Nothing has to be built first, and nothing is shipped: products come from what
the shop lists, and the modelled category curve is computed when drawn.
"""

from __future__ import annotations

import sys
import traceback

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_NAME, ORG_NAME, VERSION
from .config import Settings
from .db import Database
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

    from . import autostart
    if autostart.supported():
        try:                                  # keep the Run value's path current
            autostart.sync(settings.start_with_windows)
        except Exception:                     # noqa: BLE001
            traceback.print_exc()

    # --minimised: started by Windows at logon - open in the tray, not on screen.
    at_logon = autostart.MINIMISED_FLAG in sys.argv[1:]
    window = MainWindow(db, settings, at_logon=at_logon)
    app.aboutToQuit.connect(window.fetcher.shutdown)   # never leave the thread running
    if not at_logon:
        window.show()
        QTimer.singleShot(0, window.raise_)
    elif not window.tray.isVisible():         # no tray to live in: show it minimised
        window.showMinimized()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
