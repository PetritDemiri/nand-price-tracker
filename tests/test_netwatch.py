"""Whether there is internet: the real try, and Windows' word through Qt.

Nothing here goes on the network; answers are played.
"""

from __future__ import annotations

import sys
import threading
import time
import unittest
from unittest import mock

import requests

from tests import HOME as _HOME  # noqa: F401  sets NANDTRACK_HOME before nandtrack loads

from nandtrack import net

try:
    from PySide6.QtCore import QCoreApplication, QObject, Signal
    from PySide6.QtNetwork import QNetworkInformation
    from nandtrack.netwatch import NetWatch
except ImportError:                              # pragma: no cover
    QCoreApplication = None

SHOPS = ["https://gjirafa50.com/", "https://www.foleja.com/"]


class ReachableTests(unittest.TestCase):
    def reachable(self, answers, **more) -> bool:
        def one(url, expect, timeout):
            answer = answers.get(url, False)
            return answer() if callable(answer) else answer
        with mock.patch.object(net, "_answers", one):
            return net.reachable(SHOPS, **more)

    def test_any_one_answer_is_enough(self) -> None:
        for url in (*SHOPS, net.NEUTRAL[0]):
            self.assertTrue(self.reachable({url: True}), url)
        self.assertFalse(self.reachable({}))

    def test_one_that_hangs_holds_up_neither_a_yes_nor_for_ever_a_no(self) -> None:
        hang = threading.Event()
        self.addCleanup(hang.set)
        started = time.monotonic()
        self.assertTrue(self.reachable({SHOPS[0]: lambda: hang.wait(9), SHOPS[1]: True}))
        self.assertFalse(self.reachable({SHOPS[0]: lambda: hang.wait(9)}, patience=0.4))
        self.assertLess(time.monotonic() - started, 3)

    def test_quitting_ends_it(self) -> None:
        hang, cancel = threading.Event(), threading.Event()
        self.addCleanup(hang.set)
        cancel.set()
        started = time.monotonic()
        self.assertFalse(self.reachable({SHOPS[0]: lambda: hang.wait(9)}, cancel=cancel))
        self.assertLess(time.monotonic() - started, 2)

    def test_an_error_page_is_an_answer_and_silence_is_not(self) -> None:
        for status in (200, 403, 503):
            with mock.patch("requests.head", return_value=mock.Mock(status_code=status)):
                self.assertTrue(net._answers(SHOPS[0], b"", (1, 1)))
        for failure in (requests.ConnectionError("no"), requests.Timeout("late"),
                        requests.exceptions.SSLError("a sign-in page in its place")):
            with mock.patch("requests.head", side_effect=failure):
                self.assertFalse(net._answers(SHOPS[0], b"", (1, 1)))

    def test_a_sign_in_page_is_not_the_internet(self) -> None:
        for content, there in ((b"Microsoft Connect Test", True), (b"<html>Welcome to Hotel", False)):
            with mock.patch("requests.get", return_value=mock.Mock(content=content)):
                self.assertEqual(net._answers(*net.NEUTRAL, (1, 1)), there)


@unittest.skipIf(QCoreApplication is None, "PySide6 not installed")
class NetWatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def played(self, loads: bool = True):
        Reach = QNetworkInformation.Reachability

        class Info(QObject):
            reachabilityChanged = Signal(object)
            now = Reach.Online

            def reachability(self):
                return self.now

            def backendName(self):
                return "played"

            def say(self, reach):
                self.now = reach
                self.reachabilityChanged.emit(reach)
        info = Info()
        fake = mock.Mock(Reachability=Reach, Feature=QNetworkInformation.Feature)
        fake.loadBackendByFeatures.return_value = loads
        fake.instance.return_value = info
        patch = mock.patch("PySide6.QtNetwork.QNetworkInformation", fake)
        patch.start()
        self.addCleanup(patch.stop)
        return info, Reach

    def test_a_change_is_told_once(self) -> None:
        info, Reach = self.played()
        watch, told = NetWatch(), []
        watch.changed.connect(told.append)
        for reach in (Reach.Online, Reach.Local, Reach.Disconnected, Reach.Unknown, Reach.Site,
                      Reach.Online):
            info.say(reach)
        self.assertEqual(told, [False, True])

    def test_not_knowing_is_not_offline(self) -> None:
        info, Reach = self.played()
        info.now = Reach.Unknown
        self.assertIsNone(NetWatch().online())

    def test_without_it_the_app_goes_on(self) -> None:
        self.played(loads=False)
        with self.assertLogs("nandtrack.netwatch", "INFO") as said:
            watch = NetWatch()
        self.assertEqual((watch.available, watch.online()), (False, None))
        self.assertIn("can't be asked", said.output[0])

    @unittest.skipUnless(sys.platform == "win32", "Windows' own service")
    def test_the_real_one_loads_on_windows(self) -> None:
        self.assertTrue(NetWatch().available)


if __name__ == "__main__":
    unittest.main()
