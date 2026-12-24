"""Recheck categorised products against today's rules - deliberately.

A crawl never moves a product that already has a category (see
discovery._refresh): once review exists, a category can be your decision.
When a rule was wrong, this is the deliberate way to correct what it
filed. It lists every categorised product the rules would now file
differently, with counts, and changes nothing unless told which moves to
apply:

    python -m nandtrack.recheck                      # what would change, counted
    python -m nandtrack.recheck --apply ram:ram_sodimm

Left alone always: products you reviewed (your category or set-aside
stands) and products you added yourself. --apply copies the database
next to it first (prices.before-recheck-<time>.db).

It does not run while NANDTrack is open on the same data folder, not even
to list: a crawl could change the products between the count and the move.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from . import classify, partnumbers, scrape
from .catalog import CATEGORIES
from .db import Database
from .paths import data_dir
from .single import SingleInstance

UNCLASSIFIED = classify.UNCLASSIFIED_CATEGORY
IGNORED = "ignored"          # a move "to" this means the rules now set it aside


@dataclass
class Move:
    product_id: int
    name: str
    old: str
    new: str                 # a category, IGNORED, or UNCLASSIFIED (back to review)
    reason: str = ""


def plan(db: Database, shop: str = "gjirafa50",
         classifier: Optional[classify.Classifier] = None) -> Dict[Tuple[str, str], List[Move]]:
    """Every categorised product today's rules would file elsewhere, by (from, to).
    Products the rules can no longer place at all are not listed: the rules
    being unsure is no reason to take a category away. A part number that
    contradicts the name, or that two listings describe differently, is: that
    is evidence against the category, and the move is back to review."""
    classifier = classifier or classify.build(scrape.load_rules(shop), set(CATEGORIES))
    listings = partnumbers.of(db, classifier)
    moves: Dict[Tuple[str, str], List[Move]] = defaultdict(list)
    rows = db.conn.execute(
        "SELECT id, name, category FROM products WHERE shop=? AND category != ? "
        "AND reviewed IS NULL AND NOT custom", (shop, UNCLASSIFIED)).fetchall()
    # Set aside by an earlier recheck that left the category in place (before
    # 2026-12-18): still counted in that category's figures. Listed to finish.
    for pid, name, category, reason in db.conn.execute(
            "SELECT id, name, category, review_reason FROM products WHERE shop=? "
            "AND category != ? AND reviewed = ? AND NOT custom",
            (shop, UNCLASSIFIED, IGNORED)).fetchall():
        moves[(category, IGNORED)].append(Move(
            pid, name, category, IGNORED,
            (reason or "").replace("set aside by the rules: ", "") or "set aside"))
    for pid, name, category in rows:
        verdict = listings.classify(name, pid)
        if verdict.status == classify.CLASSIFIED and verdict.category != category:
            moves[(category, verdict.category)].append(Move(pid, name, category, verdict.category))
        elif verdict.status == classify.IGNORED:
            moves[(category, IGNORED)].append(
                Move(pid, name, category, IGNORED, verdict.reason))
        elif verdict.conflict:
            moves[(category, UNCLASSIFIED)].append(
                Move(pid, name, category, UNCLASSIFIED, verdict.reason))
    return dict(moves)


def apply(db: Database, moves: Sequence[Move], shop: str = "gjirafa50",
          classifier: Optional[classify.Classifier] = None) -> int:
    """Carry the given moves out; returns how many products changed."""
    classifier = classifier or classify.build(scrape.load_rules(shop), set(CATEGORIES))
    for m in moves:
        if m.new == IGNORED:
            # Set aside means out of its category too, like a set-aside product in
            # review: the figures read the category, not the review mark.
            db.update_discovered(m.product_id, {
                "category": UNCLASSIFIED, "reviewed": IGNORED,
                "review_reason": f"set aside by the rules: {m.reason}"})
            continue
        if m.new == UNCLASSIFIED:
            # Back to waiting for you, with nothing read from the name but the brand:
            # the same as a new product the rules can't place.
            db.update_discovered(m.product_id, {
                "category": UNCLASSIFIED, "reviewed": None, "review_reason": m.reason,
                "capacity_gb": None, "form_factor": "", "interface": ""})
            continue
        a = classifier.attributes(m.name, m.new)
        db.update_discovered(m.product_id, {
            "category": m.new, "review_reason": None, "brand": a.brand,
            "capacity_gb": a.capacity_gb, "form_factor": a.form_factor,
            "interface": a.interface or a.model})
    return len(moves)


def backup(db: Database) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = Path(db.path).with_name(f"prices.before-recheck-{stamp}.db")
    copy = sqlite3.connect(str(target))
    db.conn.backup(copy)
    copy.close()
    return target


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m nandtrack.recheck", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="append", default=[], metavar="FROM:TO",
                        help="carry out one listed move, e.g. ram:ram_sodimm, ram:ignored "
                             "or ram:unclassified (back to review)")
    parser.add_argument("--examples", type=int, default=5, help="names shown per move")
    args = parser.parse_args(argv)

    folder = SingleInstance(data_dir())
    if not folder.lock():
        print(f"NANDTrack is open on {data_dir()}, so nothing was read or changed.\n"
              "Quit it (right-click its notification-area icon, then Quit) and run "
              "this again.", file=sys.stderr)
        return 1
    try:
        db = Database()
        try:
            return _run(db, args)
        finally:
            db.close()
    finally:
        folder.release()


def _run(db: Database, args: argparse.Namespace) -> int:
    by_shop = {shop.key: plan(db, shop.key) for shop in scrape.shops()}
    moves: Dict[Tuple[str, str], List[Move]] = defaultdict(list)
    for found in by_shop.values():
        for key, items in found.items():
            moves[key] += items
    if not moves:
        print("Every categorised product is where today's rules would put it.")
        return 0
    print(f"{sum(len(v) for v in moves.values())} categorised product(s) would be filed "
          "differently by today's rules:")
    for (old, new), items in sorted(moves.items(), key=lambda kv: -len(kv[1])):
        print(f"\n  {old} -> {new}: {len(items)}")
        for m in items[:args.examples]:
            print(f"      {m.name}" + (f"   [{m.reason}]" if m.reason else ""))
        if len(items) > args.examples:
            print(f"      ... and {len(items) - args.examples} more")

    wanted = []
    for spec in args.apply:
        key = tuple(spec.split(":", 1))
        if len(key) != 2 or key not in moves:
            print(f"\nNo such move listed: {spec}", file=sys.stderr)
            return 2
        wanted.append(key)
    if not wanted:
        print("\nNothing changed. Apply a move with --apply FROM:TO.")
        return 0
    saved = backup(db)
    changed = sum(apply(db, [m for key in dict.fromkeys(wanted) for m in found.get(key, [])],
                        shop) for shop, found in by_shop.items())
    print(f"\nMoved {changed} product(s). The database before: {saved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
