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


SET_ASIDE = "ignored"


def recategorise(db: Database, product_ids: Iterable[int], target: str) -> int:
    """Change your mind about products that already have a category: move them
    to `target` (a category) or set them aside (SET_ASIDE). Whether the rules or
    you placed them before, the result is your decision - reviewed - so no
    crawl or recheck moves them again. Returns how many changed."""
    if target != SET_ASIDE and target not in CATEGORIES:
        raise ValueError(f"not one of the app's categories: {target!r}")
    changed = 0
    for pid in product_ids:
        row = db.product(int(pid))
        if row is None or row["category"] == classify.UNCLASSIFIED_CATEGORY:
            continue                       # waiting or set aside: the review list's job
        if target == SET_ASIDE:
            was = CATEGORIES.get(row["category"], {}).get("label", row["category"])
            db.update_discovered(int(pid), {
                "category": classify.UNCLASSIFIED_CATEGORY, "reviewed": "ignored",
                "review_reason": f"set aside by you (was in {was})",
                "decided_by": None, "decided_name": row["name"]})
        else:
            if row["category"] == target and row["reviewed"] == "assigned" \
                    and not row["decided_by"]:             # a shipped one becomes yours
                continue
            a = classify.specs(row["name"], target)
            db.assign_category(int(pid), target, {
                "capacity_gb": a.capacity_gb, "form_factor": a.form_factor,
                "interface": a.interface or a.model})
        changed += 1
    return changed


def ignore(db: Database, product_ids: Iterable[int]) -> None:
    db.set_ignored([int(p) for p in product_ids], True)


def restore(db: Database, product_ids: Iterable[int]) -> None:
    """Back to waiting, until you decide: no crawl sets it aside or places it again."""
    db.set_ignored([int(p) for p in product_ids], False)
