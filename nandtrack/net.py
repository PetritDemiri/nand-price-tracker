"""Telling "this computer is offline" from "the shop did not answer".

Right after the PC starts the network is often not up yet. That says nothing
about a page or a shop, so it must not count as a failed try at either.
"""

from __future__ import annotations

import errno
import socket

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
