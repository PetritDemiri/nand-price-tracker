"""Where NANDTrack keeps its data.

On Windows this resolves to %APPDATA%\\NANDTrack, so a one-file .exe can live
anywhere (Desktop, a USB stick) and still keep its history between runs.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


class DataDeleted(OSError):
    """All data was deleted and the app is closing: there is no data folder any more."""


_shut = False


def shut_for_good() -> None:
    """All data is being deleted. From here on nothing in this process gets a place to
    write, so no setting, log line or database can bring a file back."""
    global _shut
    _shut = True


def is_shut() -> bool:
    return _shut


def data_dir() -> Path:
    """Per-user writable directory for the database, config and exports."""
    if _shut:
        raise DataDeleted("NANDTrack's data was deleted")
    override = os.environ.get("NANDTRACK_HOME")
    base = Path(override) if override else default_dir()
    base.mkdir(parents=True, exist_ok=True)
    return base


def default_dir() -> Path:
    """Where the data is unless NANDTRACK_HOME says otherwise. Not created here."""
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "NANDTrack"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "NANDTrack"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "nandtrack"


def db_path() -> Path:
    return data_dir() / "prices.db"


def config_path() -> Path:
    return data_dir() / "settings.json"


def sources_path() -> Path:
    """Optional user-supplied live scraper definitions."""
    return data_dir() / "sources.json"


def log_path() -> Path:
    """Diagnostics, including every scraping rule that failed to match."""
    return data_dir() / "nandtrack.log"


def exports_dir() -> Path:
    d = data_dir() / "exports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resource(*parts: str) -> Path:
    """Resolve a bundled read-only resource, PyInstaller-aware."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return root.joinpath(*parts)
