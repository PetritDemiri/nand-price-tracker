"""Hearing from Windows when the internet connection goes or comes.

Qt asks Windows' Network List Manager, the service behind the network icon in
the taskbar, so a pulled cable is known within a second or two instead of at the
next check. It is a hint, never the verdict: Windows can be wrong both ways (a
firewall that blocks its test page, a network that has only just come up), so
the worker makes a real try before anything is said (fetcher.FetchWorker).

Where Qt has no such service, `available` is False and a connection is found
missing the slower way, when a page can't be fetched.
"""

from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import QObject, Signal

log = logging.getLogger("nandtrack.netwatch")


class NetWatch(QObject):
    """Lives on the UI thread, where Qt's network information has to be loaded."""

    changed = Signal(bool)          # whether Windows says there is internet now

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._info = None
        self._last: Optional[bool] = None
        try:
            from PySide6.QtNetwork import QNetworkInformation
            if QNetworkInformation.loadBackendByFeatures(
                    QNetworkInformation.Feature.Reachability):
                self._info = QNetworkInformation.instance()
        except Exception as exc:                           # noqa: BLE001
            log.debug("no network information: %s", exc)
        if self._info is None:
            log.info("Windows can't be asked about the connection; a lost one is noticed "
                     "when a page can't be fetched")
            return
        log.info("watching the connection through Windows (%s)", self._info.backendName())
        self._last = self.online()
        self._info.reachabilityChanged.connect(self._on_change)

    @property
    def available(self) -> bool:
        return self._info is not None

    def online(self) -> Optional[bool]:
        """What Windows says now; None if it doesn't know or can't be asked."""
        if self._info is None:
            return None
        from PySide6.QtNetwork import QNetworkInformation
        reach = self._info.reachability()
        if reach == QNetworkInformation.Reachability.Unknown:
            return None
        return reach == QNetworkInformation.Reachability.Online

    def _on_change(self, _reachability) -> None:
        now = self.online()
        if now is not None and now != self._last:          # Local to Site is no news
            self._last = now
            self.changed.emit(now)
