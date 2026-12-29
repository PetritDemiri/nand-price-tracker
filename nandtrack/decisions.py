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

Some entries are no decision: BY_PART_NUMBER marks what the rules place by its part
number. An earlier version, which didn't know the number, put it elsewhere, and a crawl
never moves a product that has a category. Start-up moves it to where today's rules put
it, and it stays a product the rules placed. A crawl needs no such entry.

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
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import classify, partnumbers, scrape
from .catalog import CATEGORIES
from .db import ASSIGNED, BY_RULE, IGNORED, SHIPPED, WAITING, Database, yours

log = logging.getLogger("nandtrack.decisions")

FILE = "decisions.json"
UNCLASSIFIED = classify.UNCLASSIFIED_CATEGORY
REASON = "set aside by a decision that comes with NANDTrack"
NUMBER_REASON = f"{BY_RULE}server memory, by its part number"
BY_PART_NUMBER = "part number"
ABOUT = ("Decisions made by hand, by shop and the shop's own product number: "
         "[category or \"ignored\", the product's name when it was decided on]. "
         "With \"part number\" after it, nobody decided: the rules place it by that. "
         "Made by `python -m nandtrack.decisions`; do not edit.")

CONFIRMED, SETTLED, CORRECTED = "confirmed", "settled", "corrected"


class Decision(NamedTuple):
    where: str                   # a category, or IGNORED: set aside
    name: str                    # the product's name when it was decided on
    by: str = ""                 # BY_PART_NUMBER: placed by the rules, not by anyone


class Shipped:
    def __init__(self, shops: Optional[Dict[str, Dict[str, Decision]]] = None) -> None:
        self.shops = shops or {}

    def __len__(self) -> int:
        return sum(len(found) for found in self.shops.values())

    def find(self, shop: Optional[str], shop_id: Optional[str], name: str) -> Optional[Decision]:
        found = self.shops.get(shop or "", {}).get(shop_id or "")
        return found if found and found.name == classify.normalise(name) else None

    def get(self, shop: Optional[str], shop_id: Optional[str], name: str) -> Optional[str]:
        """Where this product was decided to belong - a category or IGNORED - or None: not
        decided, or not under this name."""
        found = self.find(shop, shop_id, name)
        return found.where if found and not found.by else None


def read(path: Path) -> Shipped:
    """The decisions in a file. ValueError if it isn't one."""
    data = json.loads(path.read_text(encoding="utf-8"))
    shops: Dict[str, Dict[str, Decision]] = {}
    for shop, found in data.items():
        if shop == "about":
            continue
        for shop_id, (where, name, *by) in found.items():
            if where != IGNORED and where not in CATEGORIES:
                raise ValueError(f"{shop} {shop_id}: not one of the app's categories: {where!r}")
            if by not in ([], [BY_PART_NUMBER]):
                raise ValueError(f"{shop} {shop_id}: placed by what? {by!r}")
            shops.setdefault(shop, {})[shop_id] = Decision(where, name, *by)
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


def fields(where: str, name: str, by: str = "") -> dict:
    """The columns of a product a shipped decision places - or, BY_PART_NUMBER, the
    ones it has when the rules do."""
    aside = where == IGNORED
    a = classify.specs(name, None if aside else where)
    found = {"category": UNCLASSIFIED if aside else where,
             "reviewed": IGNORED if aside else ASSIGNED,
             "decided_by": SHIPPED, "decided_name": classify.normalise(name),
             "review_reason": REASON if aside else None, "capacity_gb": a.capacity_gb,
             "form_factor": a.form_factor, "interface": a.interface or a.model}
    if by:
        found.update(decided_by=None, decided_name=None, reviewed=IGNORED if aside else None,
                     review_reason=NUMBER_REASON if aside else None)
    return found


def effect(row, where: str, by: str = "") -> Optional[str]:
    """What this decision does to a product already in the database: None if it is in
    force or not allowed to, else CONFIRMED (it is there already), SETTLED (it was
    waiting for review) or CORRECTED (the rules had put it elsewhere)."""
    if yours(row) or row["reviewed"] == WAITING:
        return None
    if (IGNORED if row["reviewed"] == IGNORED else row["category"]) == where:
        return None if by or row["decided_by"] == SHIPPED else CONFIRMED
    waiting = row["category"] == UNCLASSIFIED and not row["reviewed"]
    return SETTLED if waiting else CORRECTED


def place_name(where: str) -> str:
    return "Set aside" if where == IGNORED else CATEGORIES.get(where, {}).get("label", where)


def log_correction(row, where: str, by: str = "") -> None:
    was = IGNORED if row["reviewed"] == IGNORED else row["category"]
    log.info("%s: %r was in %s and is in %s now, by %s",
             row["shop"], row["name"], place_name(was), place_name(where),
             "its part number" if by else "a decision that comes with NANDTrack")


def apply_to(db: Database, shipped: Optional[Shipped] = None) -> Tuple[int, int]:
    """Put the products already here where the shipped decisions say, at start-up. All or
    nothing. Returns (settled, corrected) and leaves that to be said once, in the app."""
    shipped = load() if shipped is None else shipped
    changes: List[dict] = []
    corrected, settled = [], 0
    for row in db.shop_products():
        found = shipped.find(row["shop"], row["shop_id"], row["name"])
        what = effect(row, found.where, found.by) if found else None
        if what is None:
            continue
        changes.append({**fields(found.where, row["name"], found.by), "id": row["id"]})
        settled += what == SETTLED
        if what == CORRECTED:
            corrected.append((row, found.where, found.by))
    if not changes or not db.apply_shipped(changes, settled, len(corrected)):
        return 0, 0
    for row, where, by in corrected:
        log_correction(row, where, by)
    log.info("%d product(s) placed by what comes with NANDTrack: %d no longer "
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
    return (f"NANDTrack now knows better where some products belong: "
            f"{' and '.join(did)}. What you decided yourself is unchanged, "
            "and you can change these like any other.")


# -- making the file ---------------------------------------------------------
def _hidden() -> set:
    return {shop.key for shop in scrape.shops() if shop.hidden}


def collect(conn: sqlite3.Connection, before: Shipped) -> Tuple[Shipped, List[str], int]:
    """The decisions that hold in a database: yours, and shipped ones you left alone.
    Never a product you typed in yourself, nor what the rules placed, unless they needed
    its part number for it (_by_part_number). An entry in `before` whose product isn't in
    this database is kept. Nothing of a hidden shop (scrape.offered). Also the products renamed since they were decided on, and how
    many entries were only kept."""
    columns = {r[1] for r in conn.execute("PRAGMA table_info(products)")}
    extra = ", ".join(c if c in columns else f"NULL AS {c}" for c in ("decided_by", "decided_name"))
    by_number = _by_part_number(conn)
    cursor = conn.execute("SELECT id, shop, shop_id, name, category, custom, reviewed, "
                          f"review_reason, {extra} FROM products WHERE shop_id IS NOT NULL")
    names = [d[0] for d in cursor.description]
    shops: Dict[str, Dict[str, Decision]] = {}
    renamed, here, hidden = [], set(), _hidden()
    for row in [dict(zip(names, values)) for values in cursor]:
        here.add((row["shop"], row["shop_id"]))
        if row["custom"] or row["shop"] in hidden:
            continue
        if not (yours(row) or row["decided_by"] == SHIPPED):
            where = by_number(row)
            if where:
                shops.setdefault(row["shop"], {})[row["shop_id"]] = Decision(
                    where, row["name"], BY_PART_NUMBER)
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


def _by_part_number(conn: sqlite3.Connection) -> Callable[[dict], Optional[str]]:
    """Tells where a product is, if the rules put it there and needed its part number to
    keep it out of Desktop RAM: where versions that didn't know the number put memory
    whose name doesn't say."""
    by_shop = {}
    for shop in scrape.shops():
        rules = classify.build(scrape.load_rules(shop.key), set(CATEGORIES))
        by_shop[shop.key] = (partnumbers.of(conn, rules, shop.country),
                             replace(rules, part_numbers=[]))

    def place(verdict: classify.Classification) -> Optional[str]:
        return IGNORED if verdict.status == classify.IGNORED else verdict.category

    def where(row: dict) -> Optional[str]:
        now = IGNORED if row["reviewed"] == IGNORED else row["category"]
        if now in (UNCLASSIFIED, "ram") or row["shop"] not in by_shop:
            return None
        listings, by_name = by_shop[row["shop"]]
        if place(listings.classify(row["name"], row["id"])) != now:
            return None
        return now if place(by_name.classify(row["name"])) != now else None
    return where


def write(shipped: Shipped, path: Path) -> None:
    """One decision a line, in a fixed order, so a release shows what changed."""
    def text(value) -> str:
        return json.dumps(value, ensure_ascii=False)

    def entry(d: Decision) -> str:
        return text([d.where, d.name, *([d.by] if d.by else [])])
    parts = [f'  "about": {text(ABOUT)}']
    for shop, found in sorted(shipped.shops.items()):
        lines = [f"    {text(shop_id)}: {entry(found[shop_id])}"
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
        waiting = sum(shop not in _hidden() for (shop,) in
                      conn.execute("SELECT shop FROM products WHERE active != 0 AND "
                                   "category='unclassified' AND status='listed' AND "
                                   "(reviewed IS NULL OR reviewed='waiting')"))
    finally:
        conn.close()
    write(after, args.to)

    old = {(s, i): d for s, found in before.shops.items() for i, d in found.items()}
    new = {(s, i): d for s, found in after.shops.items() for i, d in found.items()}
    numbered = sum(bool(d.by) for d in new.values())
    print(f"{len(new) - numbered} decisions in {args.to}")
    for shop, found in sorted(after.shops.items()):
        decided = [d.where for d in found.values() if not d.by]
        aside = decided.count(IGNORED)
        print(f"  {scrape.shop_name(shop)}: {len(decided) - aside} in a category, "
              f"{aside} set aside")
    print(f"  and {numbered} product(s) the rules place by part number")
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
