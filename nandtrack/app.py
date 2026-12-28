"""Start-up: open the database, then show the window.

Nothing has to be built first, and nothing is shipped: products come from what
the shop lists, and the modelled category curve is computed when drawn.

The log is opened first, so every start leaves a line, including one that ends
early. Started by Windows the app has no console, and an error with nowhere to
go would end it without a trace; errors go to the log, and one that stops the
start says so on screen.
"""

from __future__ import annotations

import logging
import os
import sys
import threading

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from . import APP_NAME, ORG_NAME, VERSION
from .config import Settings
from .db import Database
from .paths import data_dir
from .single import SingleInstance
from .ui.delete_data import delete_everything
from .ui.dialogs import MessageBox
from .ui.icon import app_icon
from .ui.main_window import MainWindow
from .ui.theme import stylesheet, use_own_style

log = logging.getLogger("nandtrack.app")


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


def log_uncaught_errors() -> None:
    """An error nothing catches goes to the log. Without a console it was lost,
    and in a slot Qt carried on as if nothing had happened."""
    def to_log(kind, value, tb):
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, value, tb)
            return
        log.critical("uncaught error", exc_info=(kind, value, tb))
    sys.excepthook = to_log
    threading.excepthook = lambda a: to_log(a.exc_type, a.exc_value, a.exc_traceback)


def message_look() -> str:
    """The stylesheet for a message with no window behind it: in the theme you chose, and if
    the settings can't tell, dark or light as Windows is. "" if that fails: whatever is
    wrong with the settings or the theme, the message still has to come."""
    try:
        dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        return stylesheet(Settings.saved_theme() or ("dark" if dark else "light"))
    except Exception:                         # noqa: BLE001
        log.exception("the message is shown without the app's colours")
        return ""


def main() -> int:
    from .logsetup import setup_logging
    folder = data_dir()
    setup_logging()
    log_uncaught_errors()
    log.info("NANDTrack %s starting (pid %d, %s): %s", VERSION, os.getpid(),
             " ".join(sys.argv[1:]) or "no arguments", folder)
    own_taskbar_identity()                    # has to come before the first window
    QApplication.setApplicationName(APP_NAME)
    QApplication.setApplicationVersion(VERSION)
    QApplication.setOrganizationName(ORG_NAME)
    if hasattr(Qt, "AA_EnableHighDpiScaling"):
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication.instance() or QApplication(sys.argv)
    try:
        use_own_style(app)
        app.setWindowIcon(app_icon())
    except Exception:                         # noqa: BLE001
        log.exception("the app starts without its own look")
    app.setQuitOnLastWindowClosed(False)      # the tray keeps it alive

    from . import autostart
    # --minimised: started by Windows at logon - open in the tray, not on screen.
    at_logon = autostart.MINIMISED_FLAG in sys.argv[1:]

    # Before the settings and the database: they belong to one copy.
    # Windows starting a second copy is no reason to bring the window up.
    single = SingleInstance(folder)
    verdict = single.start(raise_first=not at_logon)
    if verdict == "exit":
        log.info("another copy has this data folder; %s", "this one leaves it to it"
                 if at_logon else "it was asked to show its window, and this one closes")
    elif verdict == "stuck":
        log.warning("another copy has this data folder but does not answer")
    if verdict != "run":
        if verdict == "stuck":
            MessageBox.warning(None, APP_NAME, (
                f"{APP_NAME} is already running on this data folder but is not answering.\n\n"
                "Quit it from its notification-area icon, or end it in Task Manager, and "
                f"start it again.\n\n{single.path}"), message_look())
        return 0 if verdict == "exit" else 1
    try:
        return _run(app, single, at_logon)
    except Exception as exc:                  # noqa: BLE001
        log.critical("NANDTrack could not start", exc_info=True)
        MessageBox.critical(None, APP_NAME, (
            f"{APP_NAME} could not start, so it is not collecting prices.\n\n{exc}\n\n"
            "The details are in nandtrack.log, in the data folder:\n" f"{folder}"), message_look())
        return 1
    finally:
        single.release()
        log.info("NANDTrack closed")
        end_if_a_page_is_still_awaited()


def end_if_a_page_is_still_awaited() -> None:
    """Settings and database are closed by now. Python can't wind down around a
    thread that is still waiting for a shop, so the process ends here instead."""
    from . import fetcher
    if any(thread.isRunning() for thread, _ in fetcher.left_running):
        logging.shutdown()
        if sys.platform == "win32":               # os._exit still unloads Qt around the thread
            import ctypes
            this_process = ctypes.c_void_p(-1)
            ctypes.windll.kernel32.TerminateProcess(this_process, 0)
        os._exit(0)


def _run(app: QApplication, single: SingleInstance, at_logon: bool) -> int:
    folder = data_dir()
    settings = Settings.load()

    try:
        db = Database()                       # also migrates older databases in place
    except Exception as exc:                  # noqa: BLE001
        log.critical("the price database could not be opened", exc_info=True)
        MessageBox.critical(None, APP_NAME,
                             f"The price database could not be opened.\n\n{exc}", message_look())
        return 1

    # Before anything is drawn, too: it changes what is in the categories.
    try:
        from . import decisions
        decisions.apply_to(db)
    except Exception:                         # noqa: BLE001
        log.exception("the decisions that come with the app could not be applied")

    # The market index on file has to be in place before anything is drawn.
    try:
        from .marketdata import load_into_curve
        load_into_curve(db, settings)
    except Exception:                         # noqa: BLE001
        log.exception("the market index on file could not be loaded")

    from . import autostart
    if autostart.supported():
        try:                                  # keep the Run value current, or put it back
            autostart.at_launch(settings.start_with_windows)
        except Exception:                     # noqa: BLE001
            log.exception("Windows start-up could not be checked")

    window = MainWindow(db, settings, at_logon=at_logon)
    single.on_show(window.restore)
    app.aboutToQuit.connect(single.stop_answering)
    app.aboutToQuit.connect(window.fetcher.shutdown)   # never leave the thread running
    if not at_logon:
        window.show()
        QTimer.singleShot(0, window.raise_)
    elif not window.tray.isVisible():         # no tray to live in: show it minimised
        window.showMinimized()
    code = app.exec()
    if window.delete_data:                    # everything is closed: only now
        delete_everything(window, folder, single.release)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
