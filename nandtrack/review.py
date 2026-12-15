"""Your verdict on products the rules could not place.

A crawl never guesses: a product its rules can't settle is kept as
`unclassified`, with the reason, and stays out of every figure. Here you give
it a category or set it aside. Either way the verdict is stored with the
product, and later crawls leave it be.
"""

from __future__ import annotations

from typing import Iterable

from . import classify
from .catalog import CATEGORIES
from .db import Database


def assign(db: Database, product_ids: Iterable[int], category: str) -> int:
    """Put these products in `category`, with what their names say about
    capacity, form factor and specification. Returns how many moved."""
    if category not in CATEGORIES:
        raise ValueError(f"not one of the app's categories: {category!r}")
    moved = 0
    for pid in product_ids:
        row = db.product(int(pid))
        if row is None or row["category"] != classify.UNCLASSIFIED_CATEGORY:
            continue
        a = classify.specs(row["name"], category)
        db.assign_category(int(pid), category, {
            "capacity_gb": a.capacity_gb, "form_factor": a.form_factor,
            "interface": a.interface or a.model})
        moved += 1
    return moved


def ignore(db: Database, product_ids: Iterable[int]) -> None:
    db.set_ignored([int(p) for p in product_ids], True)


def restore(db: Database, product_ids: Iterable[int]) -> None:
    db.set_ignored([int(p) for p in product_ids], False)
