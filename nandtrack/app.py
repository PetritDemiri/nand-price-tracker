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
from .paths import data_dir
from .single import SingleInstance
from .ui.main_window import MainWindow, app_icon
from .ui.theme import stylesheet


def own_taskbar_identity() -> bool:
    """Run from source, the process is python.exe, and Windows groups its windows
    under Python's icon. An application ID of our own makes the taskbar use the
    window's icon. The built .exe needs none: it already is its own application,
    and an ID would part it from a shortcut pinned to the taskbar."""
    if sys.platform != "win32" or getattr(sys, "frozen", False):
        return False
    import ctypes
    try:
        return ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            ctypes.c_wchar_p(APP_NAME)) == 0
    except (AttributeError, OSError):         # cosmetic: never a reason not to start
        return False


def main() -> int:
    own_taskbar_identity()                    # has to come before the first window
    QApplication.setApplicationName(APP_NAME)
    QApplication.setApplicationVersion(VERSION)
    QApplication.setOrganizationName(ORG_NAME)
    if hasattr(Qt, "AA_EnableHighDpiScaling"):
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)      # the tray keeps it alive

    from . import autostart
    # --minimised: started by Windows at logon - open in the tray, not on screen.
    at_logon = autostart.MINIMISED_FLAG in sys.argv[1:]

    # Before the log, the settings and the database: they belong to one copy.
    # Windows starting a second copy is no reason to bring the window up.
    single = SingleInstance(data_dir())
    verdict = single.start(raise_first=not at_logon)
    if verdict != "run":
        if verdict == "stuck":
            QMessageBox.warning(None, APP_NAME, (
                f"{APP_NAME} is already running on this data folder but is not answering.\n\n"
                "Quit it from its notification-area icon, or end it in Task Manager, and "
                f"start it again.\n\n{single.path}"))
        return 0 if verdict == "exit" else 1
    try:
        return _run(app, single, at_logon)
    finally:
        single.release()


def _run(app: QApplication, single: SingleInstance, at_logon: bool) -> int:
    from .logsetup import setup_logging
    setup_logging()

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
        load_into_curve(db, settings)
    except Exception:                         # noqa: BLE001
        traceback.print_exc()

    from . import autostart
    if autostart.supported():
        try:                                  # keep the Run value's path current
            autostart.sync(settings.start_with_windows)
        except Exception:                     # noqa: BLE001
            traceback.print_exc()

    window = MainWindow(db, settings, at_logon=at_logon)
    single.on_show(window.restore)
    app.aboutToQuit.connect(single.stop_answering)
    app.aboutToQuit.connect(window.fetcher.shutdown)   # never leave the thread running
    if not at_logon:
        window.show()
        QTimer.singleShot(0, window.raise_)
    elif not window.tray.isVisible():         # no tray to live in: show it minimised
        window.showMinimized()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
