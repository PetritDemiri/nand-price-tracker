"""Telling "this computer is offline" from "the shop did not answer".

Right after the PC starts the network is often not up yet. That says nothing
about a page or a shop, so it must not count as a failed try at either. And a
shop that can't be reached says nothing about the connection: `reachable` asks
elsewhere too before anyone says there is none.
"""

from __future__ import annotations

import errno
import queue
import socket
import threading
import time
from typing import Iterable, Optional, Tuple

# The network or the host can't be reached from here: Windows' codes, then POSIX.
_UNREACHABLE = {10050, 10051, 10065, errno.ENETDOWN, errno.ENETUNREACH, errno.EHOSTUNREACH}


def no_network(error: BaseException) -> bool:
    """True when the request never left: no name could be looked up, or there is
    no route. requests and urllib3 wrap the cause, so every layer is looked at."""
    seen, todo = [], [error]
    while todo:
        exc = todo.pop()
        if any(exc is known for known in seen):
            continue
        seen.append(exc)
        if isinstance(exc, socket.gaierror) or (
                isinstance(exc, OSError) and exc.errno in _UNREACHABLE):
            return True
        inner = (exc.__cause__, exc.__context__, getattr(exc, "reason", None), *exc.args)
        todo += [e for e in inner if isinstance(e, BaseException)]
    return False


# The page Windows itself loads to tell whether there is internet, and what it says.
NEUTRAL = ("http://www.msftconnecttest.com/connecttest.txt", b"Microsoft Connect Test")


def _answers(url: str, expect: bytes, timeout: Tuple[float, float]) -> bool:
    """Whether the site at `url` answers. An error page is an answer. The neutral
    page has to say what it always says: a hotel's sign-in page answers for it too."""
    import requests
    try:
        if not expect:                             # https: nobody else can answer for it
            requests.head(url, timeout=timeout, allow_redirects=False)
            return True
        response = requests.get(url, timeout=timeout, allow_redirects=False)
        return expect in response.content[:200]
    except (requests.RequestException, OSError):
        return False


def reachable(sites: Iterable[str], cancel: Optional[threading.Event] = None,
              patience: float = 8.0) -> bool:
    """Really try to connect: to each of the shops' sites and to a neutral page, all
    at once. One answer is enough, so a shop that is down is never taken for the
    connection; none within `patience` seconds means there is none."""
    answers: "queue.Queue[bool]" = queue.Queue()
    tries = [(site, b"") for site in dict.fromkeys(sites) if site] + [NEUTRAL]
    for url, expect in tries:
        # Daemons: looking up a name can hang far longer than anyone should wait.
        threading.Thread(target=lambda u=url, e=expect: answers.put(_answers(u, e, (5, 5))),
                         name="connection-try", daemon=True).start()
    end, waiting = time.monotonic() + patience, len(tries)
    while waiting and time.monotonic() < end and not (cancel is not None and cancel.is_set()):
        try:
            if answers.get(timeout=0.1):
                return True
            waiting -= 1
        except queue.Empty:
            pass
    return False
