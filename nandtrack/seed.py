"""Load the catalogue on every launch.

There is no history to build. `prices` only ever holds what a source reported,
and the modelled curve drawn behind it is computed on demand by market.py, so a
new product needs nothing but its row in `products`.

Running this on every launch must not undo anything the user or the app did
since the last one: a calibrated product keeps its fitted baseline and trend
factor (see Database.upsert_product), and the default watchlist is starred only
for products being added for the first time, so an un-starred one stays that way.
"""

from __future__ import annotations

from .catalog import CATALOG, DEFAULT_WATCHLIST
from .db import Database


def ensure_catalog(db: Database) -> None:
    """Add new shipped products, refresh existing ones, star new defaults."""
    existing = db.skus()
    for product in CATALOG:
        db.upsert_product(product)
    watch = set(DEFAULT_WATCHLIST) - existing
    if not watch:
        return
    for row in db.products():
        if row["sku"] in watch and not row["watched"]:
            db.set_watched(int(row["id"]), True)
