"""Removing everything NANDTrack made on this computer, and nothing else.

What is deleted is found by name: the names this app gives its files, listed here,
in its data folder. Anything else in there is not ours to judge and stays: your
exports, a copy you made by hand, a file from another program. No folder is ever
deleted with what is in it; `rules`, `exports` and the data folder itself go only
once they are empty. Nothing is reached through a link or a junction.

The order matters, and app.py keeps it: the crawl has stopped, the databases are
closed and paths.shut_for_good() is in force, so nothing can write a file back;
then delete(), then the lock is given up, then tidy_up().
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import stat
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import autostart, paths, scrape
from .db import (COUNTRIES_BACKUP_SUFFIX, DECISIONS_BACKUP_SUFFIX, DISCOVERY_BACKUP_SUFFIX,
                 SPLIT_BACKUP_SUFFIX, Database, parse_iso)

log = logging.getLogger("nandtrack.wipe")

DATABASE, BACKUP, SETTINGS, SOURCES, RULES, LOG, LOCK = (
    "database", "backup", "settings", "sources", "rules", "log", "lock")

SIDES = ("-wal", "-shm", "-journal")            # SQLite's, beside any database
_LOCKS = ("nandtrack.lock", "nandtrack.lock.rmlock")      # the second for a moment, by Qt
_NAMES = {
    "prices.db": DATABASE,
    "settings.json": SETTINGS,
    "sources.json": SOURCES,
    **{f"nandtrack.log{n}": LOG for n in ("", ".1", ".2", ".3")},
    **{name: LOCK for name in _LOCKS},
    **{f"prices.db{suffix}{partial}": BACKUP          # .partial: one cut off half way
       for suffix in (SPLIT_BACKUP_SUFFIX, DISCOVERY_BACKUP_SUFFIX, DECISIONS_BACKUP_SUFFIX,
                      COUNTRIES_BACKUP_SUFFIX)
       for partial in ("", ".partial")},
}
_RECHECK_BACKUP = re.compile(r"prices\.before-recheck-\d{8}-\d{6}\.db")
_FOLDERS = ("rules", "exports")                 # the app makes or reads these; empty, they go

TRIES, BETWEEN_TRIES_S = 5, 0.2                 # a virus scanner may hold a file a moment


def _spelled(name: str) -> str:
    return name.lower() if os.name == "nt" else name


def _is_link(info: os.stat_result) -> bool:
    """A symbolic link or a junction: something that stands for another place."""
    if stat.S_ISLNK(info.st_mode):
        return True
    # Windows marks every tag that names another place with this bit. A file kept in
    # the cloud has a tag as well, without it, and is a file like any other.
    return bool(getattr(info, "st_reparse_tag", 0) & 0x20000000)


def is_link(path) -> bool:
    try:
        return _is_link(os.lstat(path))
    except OSError:
        return False


def _real_folder(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and not _is_link(info)


def _is_file(path: Path) -> bool:
    info = os.lstat(path)
    return stat.S_ISREG(info.st_mode) and not _is_link(info)


def kind_of(name: str) -> str:
    """What one of the app's own files in the data folder is, by its name; or ''."""
    name = _spelled(name)
    base = next((name[:-len(side)] for side in SIDES if name.endswith(side)), name)
    kind = _NAMES.get(base, "") or (BACKUP if _RECHECK_BACKUP.fullmatch(base) else "")
    return kind if base == name or kind in (DATABASE, BACKUP) else ""


def _rule_names() -> set:
    return {_spelled(p.name) for p in scrape.bundled_rules_dir().glob("*.json")}


@dataclass
class Inventory:
    folder: Path
    own: List[Tuple[Path, str]] = field(default_factory=list)      # each file, and its kind
    left: List[Path] = field(default_factory=list)                 # stays, as deep as `exports`

    def count(self, kind: str) -> int:
        """Files of that kind; what SQLite keeps beside one isn't counted."""
        return sum(k == kind and not p.name.endswith(SIDES) for p, k in self.own)

    def bytes(self) -> int:
        total = 0
        for path, _ in self.own:
            try:
                total += os.lstat(path).st_size
            except OSError:
                pass
        return total


def look(folder) -> Inventory:
    """What in the data folder is the app's own, and what isn't. Changes nothing."""
    folder = Path(folder)
    found = Inventory(folder)
    if not _real_folder(folder):
        return found
    rules = _rule_names()
    for path in sorted(folder.iterdir()):
        try:
            kind = kind_of(path.name) if _is_file(path) else ""
        except OSError:
            continue                                     # gone meanwhile
        if kind:
            found.own.append((path, kind))
        elif _spelled(path.name) in _FOLDERS and _real_folder(path):
            try:
                inside = sorted(path.iterdir())
            except OSError:
                inside = [path]
            for item in inside:
                ours = _spelled(path.name) == "rules" and _spelled(item.name) in rules
                if ours and item != path and _is_file(item):
                    found.own.append((item, RULES))
                else:
                    found.left.append(item)
        else:
            found.left.append(path)
    return found


# -- what would be lost ------------------------------------------------------------
@dataclass
class Losses:
    """Real numbers for the question the dialog asks."""
    tally: Dict[str, object]
    files: Inventory
    startup: bool                 # a start-up entry that would go

    @property
    def since(self):
        first = self.tally["first_price"]
        return parse_iso(first).astimezone() if first else None


def losses(db: Database, folder) -> Losses:
    return Losses(db.tally(), look(folder),
                  autostart.applies() and autostart.registered() is not None)


# -- a backup first ----------------------------------------------------------------
class BackupRefused(Exception):
    """Why it was not made, in words for the dialog."""


def _within(path: Path, folder: Path) -> bool:
    def spelled(p: Path) -> str:
        return os.path.normcase(str(p))
    for a, b in ((path.absolute(), folder.absolute()), (path.resolve(), folder.resolve())):
        if spelled(a) == spelled(b) or spelled(a).startswith(spelled(b).rstrip("\\/") + os.sep):
            return True
    return False


def save_backup(db: Database, target, folder) -> int:
    """Copy the whole database, recent writes included, to one file outside the data
    folder, and read it back. How many prices are in it. Nothing takes the name
    `target` until the copy is whole and checked."""
    target = Path(target)
    for place in (Path(folder), paths.default_dir()):
        if _within(target, place):
            raise BackupRefused(f"That is inside {place}, NANDTrack\u2019s data folder. "
                                "Choose another place, so the backup stays.")
    before = db.tally()
    try:
        handle, name = tempfile.mkstemp(prefix=target.stem + "-", suffix=".partial",
                                        dir=target.parent)
        os.close(handle)
    except OSError as exc:
        raise BackupRefused(f"Nothing can be written there: {exc}") from exc
    partial = Path(name)
    try:
        copy = sqlite3.connect(str(partial))
        try:
            db.conn.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")        # one file, with nothing beside it
            sound = copy.execute("PRAGMA integrity_check").fetchone()[0]
            prices, products = (copy.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                                for t in ("prices", "products"))
        finally:
            copy.close()
        if sound != "ok" or prices < before["prices"] or products < before["products"]:
            raise BackupRefused("The copy was not complete, so it was not kept. Try again.")
        os.replace(partial, target)
    except (OSError, sqlite3.Error) as exc:
        raise BackupRefused(f"The backup could not be made: {exc}") from exc
    finally:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
    return prices


# -- deleting ----------------------------------------------------------------------
def remove_startup_entry() -> Optional[str]:
    """The Windows start-up entry, unless this copy runs on another data folder: then
    it is not this copy's. None if that went well, else what is still there."""
    if not autostart.applies():
        return None
    if autostart.disable() and autostart.registered() is None:
        return None
    return (f"the start-up entry \u201c{autostart.VALUE}\u201d, in the registry under "
            f"HKEY_CURRENT_USER\\{autostart.RUN_KEY}")


def _remove(path: Path) -> str:
    """Delete one file. '' if it is gone, else why not."""
    for attempt in range(TRIES):
        try:
            if not _is_file(path):               # swapped for something else since
                return "it is a link or a folder now"
            os.remove(path)
            return ""
        except FileNotFoundError:
            return ""
        except OSError as exc:
            why = "another program is using it" if getattr(exc, "winerror", 0) == 32 \
                else (exc.strerror or str(exc))
        if attempt < TRIES - 1:
            time.sleep(BETWEEN_TRIES_S)
    return why


def delete(folder) -> List[Tuple[Path, str]]:
    """Every file of the app's own but its lock. What could not be deleted, and why."""
    failed: List[Tuple[Path, str]] = []
    own = [(path, kind) for path, kind in look(folder).own if kind != LOCK]
    mains = [path for path, _ in own if not _spelled(path.name).endswith(SIDES)]
    sides = [path for path, _ in own if _spelled(path.name).endswith(SIDES)]
    for path in mains:
        why = _remove(path)
        if why:
            failed.append((path, why))
    kept = tuple(_spelled(path.name) for path, _ in failed)
    for path in sides:
        # A database that stays keeps its -wal: the latest prices are in it.
        if any(_spelled(path.name) == main + side for main in kept for side in SIDES):
            failed.append((path, "it belongs to the database that could not be deleted"))
            continue
        why = _remove(path)
        if why:
            failed.append((path, why))
    return failed


def tidy_up(folder) -> List[Tuple[Path, str]]:
    """Once the lock is given up: its file, then the folders that are now empty."""
    folder = Path(folder)
    failed: List[Tuple[Path, str]] = []
    if not _real_folder(folder):
        return failed
    for path, kind in look(folder).own:
        if kind == LOCK:
            why = _remove(path)
            if why:
                failed.append((path, why))
    for place in (*(folder / name for name in _FOLDERS), folder):
        if not _real_folder(place):
            continue
        for attempt in range(TRIES):
            try:
                if any(place.iterdir()):
                    break
                os.rmdir(place)                          # refuses one that isn't empty
                break
            except OSError as exc:
                if attempt == TRIES - 1:
                    failed.append((place, exc.strerror or str(exc)))
                else:
                    time.sleep(BETWEEN_TRIES_S)
    return failed
