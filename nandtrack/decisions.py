"""Decisions that ship with the app: where products its rules can't place belong.

Someone looked at each of these - the shop's page, the maker's part number - and
decided. rules/decisions.json carries them to every installation, so a new user
doesn't start with hundreds of products to review. The order is always:

    1. your own decision       2. a shipped one       3. the rules

A shipped decision is for one product of one shop, by the shop's own number, and only
while the product has the name it had when it was decided on: a shop can give a number
to something else. Otherwise it says nothing, and the rules or To review handle it.
You can change one like any other, and then it is yours.

It reaches a product in two places: when a crawl reads it (discovery._place), and at
start-up, for what is in the database already (apply_to). What you sent to review
yourself stays there.

The file is made from a database, before a release:

    python -m nandtrack.decisions            # yours: %APPDATA%\\NANDTrack\\prices.db

It only reads the database, so NANDTrack may be open.
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import classify, scrape
from .catalog import CATEGORIES
from .db import ASSIGNED, IGNORED, SHIPPED, WAITING, Database, yours

log = logging.getLogger("nandtrack.decisions")

FILE = "decisions.json"
UNCLASSIFIED = classify.UNCLASSIFIED_CATEGORY
REASON = "set aside by a decision that comes with NANDTrack"
ABOUT = ("Decisions made by hand, by shop and the shop's own product number: "
         "[category or \"ignored\", the product's name when it was decided on]. "
         "Made by `python -m nandtrack.decisions`; do not edit.")

CONFIRMED, SETTLED, CORRECTED = "confirmed", "settled", "corrected"


class Decision(NamedTuple):
    where: str                   # a category, or IGNORED: set aside
    name: str                    # the product's name when it was decided on


class Shipped:
    def __init__(self, shops: Optional[Dict[str, Dict[str, Decision]]] = None) -> None:
        self.shops = shops or {}

    def __len__(self) -> int:
        return sum(len(found) for found in self.shops.values())

    def get(self, shop: Optional[str], shop_id: Optional[str], name: str) -> Optional[str]:
        """Where this product belongs - a category or IGNORED - or None: not decided,
        or not under this name."""
        found = self.shops.get(shop or "", {}).get(shop_id or "")
        return found.where if found and found.name == classify.normalise(name) else None


def read(path: Path) -> Shipped:
    """The decisions in a file. ValueError if it isn't one."""
    data = json.loads(path.read_text(encoding="utf-8"))
    shops: Dict[str, Dict[str, Decision]] = {}
    for shop, found in data.items():
        if shop == "about":
            continue
        for shop_id, (where, name) in found.items():
            if where != IGNORED and where not in CATEGORIES:
                raise ValueError(f"{shop} {shop_id}: not one of the app's categories: {where!r}")
            shops.setdefault(shop, {})[shop_id] = Decision(where, name)
    return Shipped(shops)


@lru_cache(maxsize=1)
def load() -> Shipped:
    """The shipped decisions. Without them the app works as before, with more to review."""
    path = scrape.bundled_rules_dir() / FILE
    try:
        return read(path)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        log.error("the decisions that come with the app can't be read from %s: %s", path, exc)
        return Shipped()


def verdict(where: str) -> classify.Classification:
    """A decision as the crawl reads one."""
    if where == IGNORED:
        return classify.Classification(classify.IGNORED, reason=REASON)
    return classify.Classification(classify.CLASSIFIED, where)


def fields(where: str, name: str) -> dict:
    """The columns of a product a shipped decision places."""
    aside = where == IGNORED
    a = classify.specs(name, None if aside else where)
    return {"category": UNCLASSIFIED if aside else where,
            "reviewed": IGNORED if aside else ASSIGNED,
            "decided_by": SHIPPED, "decided_name": classify.normalise(name),
            "review_reason": REASON if aside else None, "capacity_gb": a.capacity_gb,
            "form_factor": a.form_factor, "interface": a.interface or a.model}


def effect(row, where: str) -> Optional[str]:
    """What this decision does to a product already in the database: None if it is in
    force or not allowed to, else CONFIRMED (it is there already), SETTLED (it was
    waiting for review) or CORRECTED (the rules had put it elsewhere)."""
    if yours(row) or row["reviewed"] == WAITING:
        return None
    if (IGNORED if row["reviewed"] == IGNORED else row["category"]) == where:
        return None if row["decided_by"] == SHIPPED else CONFIRMED
    waiting = row["category"] == UNCLASSIFIED and not row["reviewed"]
    return SETTLED if waiting else CORRECTED


def place_name(where: str) -> str:
    return "Set aside" if where == IGNORED else CATEGORIES.get(where, {}).get("label", where)


def log_correction(row, where: str) -> None:
    was = IGNORED if row["reviewed"] == IGNORED else row["category"]
    log.info("%s: %r was in %s and is in %s now, by a decision that comes with NANDTrack",
             row["shop"], row["name"], place_name(was), place_name(where))


def apply_to(db: Database, shipped: Optional[Shipped] = None) -> Tuple[int, int]:
    """Put the products already here where the shipped decisions say, at start-up. All or
    nothing. Returns (settled, corrected) and leaves that to be said once, in the app."""
    shipped = load() if shipped is None else shipped
    changes: List[dict] = []
    corrected, settled = [], 0
    for row in db.shop_products():
        where = shipped.get(row["shop"], row["shop_id"], row["name"])
        what = effect(row, where) if where else None
        if what is None:
            continue
        changes.append({**fields(where, row["name"]), "id": row["id"]})
        settled += what == SETTLED
        if what == CORRECTED:
            corrected.append((row, where))
    if not changes or not db.apply_shipped(changes, settled, len(corrected)):
        return 0, 0
    for row, where in corrected:
        log_correction(row, where)
    log.info("%d decision(s) that come with NANDTrack now hold here: %d product(s) no longer "
             "wait for review, %d moved from where the rules had put them", len(changes),
             settled, len(corrected))
    return settled, len(corrected)


def notice(db: Database) -> str:
    """What the shipped decisions changed here, in words; "" once you have read it."""
    settled, corrected = db.shipped_notice()
    if not settled and not corrected:
        return ""

    def many(n: int) -> str:
        return f"{n:,} product{'s' if n != 1 else ''}"
    did = []
    if settled:
        did.append(f"{many(settled)} no longer wait{'s' if settled == 1 else ''} under To review")
    if corrected:
        did.append(f"{many(corrected)} moved out of the wrong place")
    return (f"NANDTrack now comes with decisions about products its rules can't place: "
            f"{' and '.join(did)}. What you decided yourself is unchanged, "
            "and you can change these like any other.")


# -- making the file ---------------------------------------------------------
def collect(conn: sqlite3.Connection, before: Shipped) -> Tuple[Shipped, List[str], int]:
    """The decisions that hold in a database: yours, and shipped ones you left alone.
    Never a product you typed in yourself, nor what the rules set aside. A decision in
    `before` whose product isn't in this database is kept. Also the products renamed
    since they were decided on, and how many decisions were only kept."""
    columns = {r[1] for r in conn.execute("PRAGMA table_info(products)")}
    extra = ", ".join(c if c in columns else f"NULL AS {c}" for c in ("decided_by", "decided_name"))
    cursor = conn.execute("SELECT shop, shop_id, name, category, custom, reviewed, "
                          f"review_reason, {extra} FROM products WHERE shop_id IS NOT NULL")
    names = [d[0] for d in cursor.description]
    shops: Dict[str, Dict[str, Decision]] = {}
    renamed, here = [], set()
    for values in cursor:
        row = dict(zip(names, values))
        here.add((row["shop"], row["shop_id"]))
        if row["custom"] or not (yours(row) or row["decided_by"] == SHIPPED):
            continue
        name = row["decided_name"] or row["name"]
        if name != row["name"]:
            renamed.append(f"{row['shop']} {row['shop_id']}: {name!r} is now {row['name']!r}")
        where = IGNORED if row["reviewed"] == IGNORED else row["category"]
        shops.setdefault(row["shop"], {})[row["shop_id"]] = Decision(where, name)
    kept = 0
    for shop, found in before.shops.items():
        for shop_id, decision in found.items():
            if (shop, shop_id) not in here:
                shops.setdefault(shop, {})[shop_id] = decision
                kept += 1
    return Shipped(shops), renamed, kept


def write(shipped: Shipped, path: Path) -> None:
    """One decision a line, in a fixed order, so a release shows what changed."""
    def text(value) -> str:
        return json.dumps(value, ensure_ascii=False)
    parts = [f'  "about": {text(ABOUT)}']
    for shop, found in sorted(shipped.shops.items()):
        lines = [f"    {text(shop_id)}: {text(list(found[shop_id]))}"
                 for shop_id in sorted(found, key=lambda i: (len(i), i))]
        parts.append(f"  {text(shop)}: {{\n" + ",\n".join(lines) + "\n  }")
    path.write_text("{\n" + ",\n".join(parts) + "\n}\n", encoding="utf-8", newline="\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    from .paths import data_dir
    parser = argparse.ArgumentParser(
        prog="python -m nandtrack.decisions",
        description="Refresh the decisions that ship with the app from a database.")
    parser.add_argument("--db", type=Path, help="the database to read (default: yours)")
    parser.add_argument("--to", type=Path, default=scrape.bundled_rules_dir() / FILE,
                        help="the file to write (default: the one that ships)")
    args = parser.parse_args(argv)
    source = args.db or data_dir() / "prices.db"
    if not source.is_file():
        print(f"There is no database at {source}.", file=sys.stderr)
        return 1
    before = read(args.to) if args.to.exists() else Shipped()
    conn = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        after, renamed, kept = collect(conn, before)
        waiting = conn.execute(
            "SELECT COUNT(*) FROM products WHERE active=1 AND category='unclassified' AND "
            "status='listed' AND (reviewed IS NULL OR reviewed='waiting')").fetchone()[0]
    finally:
        conn.close()
    write(after, args.to)

    old = {(s, i): d for s, found in before.shops.items() for i, d in found.items()}
    new = {(s, i): d for s, found in after.shops.items() for i, d in found.items()}
    print(f"{len(new)} decisions in {args.to}")
    for shop, found in sorted(after.shops.items()):
        aside = sum(d.where == IGNORED for d in found.values())
        print(f"  {scrape.shop_name(shop)}: {len(found) - aside} in a category, {aside} set aside")
    print(f"  {len(new.keys() - old.keys())} added, {len(old.keys() - new.keys())} removed, "
          f"{sum(old[k] != new[k] for k in old.keys() & new.keys())} changed")
    if kept:
        print(f"  {kept} kept from the file: their products are not in this database")
    if renamed:
        print(f"  {len(renamed)} renamed by the shop since, so they reach nobody until you "
              "decide again:")
        for line in renamed:
            print(f"    {line}")
    if waiting:
        print(f"  {waiting} product(s) still wait under To review: new users will have them too")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
