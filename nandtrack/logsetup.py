"""Application logging.

Everything under the "nandtrack" logger goes to <data dir>/nandtrack.log,
rotated at 1 MB with three old copies kept. When there is a console (running
from source), warnings and errors are echoed to it as well. The windowed .exe
has no console, so the file is the only place they land.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from typing import Optional

from .paths import log_path

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup_logging(level: int = logging.INFO) -> Optional[str]:
    """Attach the handlers once. Returns the log file path, or None if unwritable."""
    logger = logging.getLogger("nandtrack")
    if getattr(logger, "_nandtrack_configured", False):
        return getattr(logger, "_nandtrack_path", None)
    logger.setLevel(level)
    path: Optional[str] = None
    try:
        target = log_path()
        handler: logging.Handler = RotatingFileHandler(
            target, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        path = str(target)
    except OSError:                       # read-only profile: keep running, log nowhere
        handler = logging.NullHandler()
    handler.setFormatter(logging.Formatter(_FORMAT))
    logger.addHandler(handler)
    if sys.stderr is not None:
        console = logging.StreamHandler()
        console.setLevel(logging.WARNING)
        console.setFormatter(logging.Formatter(_FORMAT))
        logger.addHandler(console)
    logger._nandtrack_configured = True   # type: ignore[attr-defined]
    logger._nandtrack_path = path         # type: ignore[attr-defined]
    return path


def stop_logging_to_file() -> None:
    """Let go of the log file. The handler is taken out, not only closed: a closed one
    opens its file again at the next line."""
    logger = logging.getLogger("nandtrack")
    for handler in list(logger.handlers):
        if isinstance(handler, logging.FileHandler):
            logger.removeHandler(handler)
            handler.close()
    logger._nandtrack_path = None         # type: ignore[attr-defined]
