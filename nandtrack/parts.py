"""Work that can be done in small parts, for a page nobody has asked for yet.

Such a function is a generator: it stops wherever it may be interrupted, and what it returns
is its result. The background does one part and lets the window have its turn; whoever needs
the result now does them all. It is the same code either way, so the figures are the same."""

from __future__ import annotations

from typing import Generator, TypeVar

T = TypeVar("T")
Parts = Generator[None, None, T]


def whole(parts: Parts[T]) -> T:
    """Every part, now; the result."""
    while True:
        try:
            next(parts)
        except StopIteration as end:
            return end.value
