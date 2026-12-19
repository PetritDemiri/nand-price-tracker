"""One running copy per data folder.

Two copies on one folder would crawl the same crawl twice and count each absent
product twice, so the second asks the first to show its window, and exits.

The lock is a file in the data folder (nandtrack.lock), held while the app runs
- and while recheck does, so the two never work on one database at once.
One left by a crash is recognised - its process is gone - and taken over. A copy
on another data folder (NANDTRACK_HOME) has its own lock and is not affected.
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger("nandtrack.single")

_SHOW = b"show"


class SingleInstance:
    def __init__(self, folder: Path) -> None:
        folder = Path(folder).resolve()
        self.path = folder / "nandtrack.lock"
        key = hashlib.sha1(os.path.normcase(str(folder)).encode("utf-8")).hexdigest()[:16]
        self.name = f"NANDTrack-{key}"
        self._lock = QLockFile(str(self.path))
        self._lock.setStaleLockTime(0)           # held for days: only a dead owner is stale
        self._server: Optional[QLocalServer] = None
        self._show: Optional[Callable[[], None]] = None
        self._asked = False

    def lock(self) -> bool:
        """Take the folder; False if something else has it. A folder that can't
        hold a lock file stops nobody: there is then nothing to tell by.

        On its own this is for a short job without a window (recheck). It answers
        no other copy, so an app started meanwhile waits for it to finish."""
        if self._lock.tryLock(0):
            return True
        if self._lock.error() == QLockFile.LockError.LockFailedError:
            return False
        log.warning("no lock could be made in %s; a second copy would not be noticed",
                    self.path.parent)
        return True

    def acquire(self) -> bool:
        """True if this copy of the app may run; it then answers later copies."""
        if not self.lock():
            return False
        if not self._lock.isLocked():
            return True                          # nothing to tell copies apart by
        QLocalServer.removeServer(self.name)     # a socket file left by a crash
        self._server = QLocalServer()
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_connection)
        if not self._server.listen(self.name):
            log.warning("a second copy could not ask for this window: %s",
                        self._server.errorString())
        return True

    def ask_to_show(self, timeout_ms: int = 1000) -> bool:
        """Ask the copy that holds the lock to show its window."""
        self._let_it_come_forward()
        socket = QLocalSocket()
        socket.connectToServer(self.name)
        if not socket.waitForConnected(timeout_ms):
            return False
        socket.write(_SHOW)
        sent = socket.waitForBytesWritten(timeout_ms) or not socket.bytesToWrite()
        # Wait for it to hang up: leaving first could lose the message.
        if socket.state() == QLocalSocket.LocalSocketState.ConnectedState:
            socket.waitForDisconnected(timeout_ms)
        return sent

    def start(self, raise_first: bool, patience: float = 10.0) -> str:
        """'run': this copy has the folder. 'exit': another has it and, if asked,
        is showing its window. 'stuck': another has it and does not answer.

        A copy that is closing no longer answers but holds the lock a little
        longer, so this keeps trying for a while."""
        deadline = time.monotonic() + patience
        while True:
            if self.acquire():
                return "run"
            if not raise_first or self.ask_to_show():
                return "exit"
            if time.monotonic() >= deadline:
                return "stuck"
            time.sleep(0.2)

    def on_show(self, show: Callable[[], None]) -> None:
        self._show = show
        if self._asked:                          # asked while still starting
            self._asked = False
            show()

    def stop_answering(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None

    def release(self) -> None:
        self.stop_answering()
        self._lock.unlock()

    def _on_connection(self) -> None:
        while self._server is not None and self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            socket.readyRead.connect(lambda s=socket: self._on_message(s))
            socket.disconnected.connect(socket.deleteLater)
            if socket.bytesAvailable():
                self._on_message(socket)

    def _on_message(self, socket: QLocalSocket) -> None:
        if not bytes(socket.readAll().data()).startswith(_SHOW):
            return
        socket.disconnectFromServer()
        if self._show is None:
            self._asked = True
        else:
            self._show()

    def _let_it_come_forward(self) -> None:
        """Windows lets only the program in use hand over the foreground. That
        is this copy, just started by you, so it passes the right on."""
        if not sys.platform.startswith("win"):
            return
        info = self._lock.getLockInfo()
        pid = next((v for v in info if isinstance(v, int) and not isinstance(v, bool) and v), 0) \
            if isinstance(info, tuple) else 0
        if pid:
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(pid)
