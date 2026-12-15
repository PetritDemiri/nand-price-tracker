"""First-run setup: load the catalogue.

There is no history to build. `prices` only ever holds what a source reported,
and the modelled curve drawn behind it is computed on demand by market.py, so a
new product needs nothing but its row in `products`.
"""

from __future__ import annotations

from .catalog import CATALOG, DEFAULT_WATCHLIST
from .db import Database


def ensure_catalog(db: Database) -> None:
    """Insert or refresh the shipped products and star the default watchlist."""
    for product in CATALOG:
        db.upsert_product(product)
    watch = set(DEFAULT_WATCHLIST)
    for row in db.products():
        if row["sku"] in watch and not row["watched"]:
            db.set_watched(int(row["id"]), True)
