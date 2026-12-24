"""Listings that share a part number, compared with each other.

Shops describe one module in different words. Gjirafa50 lists "Crucial
CT32G48C40S5, 32GB, DDR5 SO DIMM"; Foleja lists "Crucial CT32G48C40S5, 32 GB,
DDR5" and leaves out that it is a laptop module. The part number is the same, so
what one listing says holds for the other: SO-DIMM, DIMM, ECC or registered, read as if
its own name had said it (classify.classify's `also`).

Only what a name states counts, never where a listing was filed: a category can be
an assumption, and an assumption is no evidence. When listings of one part number
contradict each other, or a product you decided on, nobody is right by default and
the listing goes to review.

Known part numbers - what a maker's code means whoever lists it - are data, in the
`part_numbers` section of rules/classify.json.
"""

from __future__ import annotations

import re
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

from . import classify
from .db import ASSIGNED, IGNORED, Database

BY_RULE = "set aside by the rules: "      # review_reason of what the rules set aside

# A run of letters and digits with the marks part numbers have inside: KCP432SD8/32,
# F5-6000J3238F16GX2-FX5. A "+" after it is a NAS model (RS2423RP+), which many modules name.
_RUN = re.compile(r"(?<![\w.,/+-])[A-Za-z0-9][A-Za-z0-9/.\-]{4,}[A-Za-z0-9](?![\w+])")
# ... unless it only gives a size, a speed, a voltage or timings.
_SPEC = re.compile(r"(?:ddr\d?l?-?|pc\d?l?-?|cl)?[\dx.,]+(?:[-/]?(?:mhz|mt/?s?|mts|gb|g|tb|mb/s|hz"
                   r"|v|w|pin|cl\d+|bit|k|p|mm))*(?:/s)?|(?:ddr|pc)[2-5].*|\d+x\d+.*|c?l?\d+(?:-\d+)+.*",
                   re.I)


def numbers(name: str) -> Set[str]:
    """The part numbers a name gives, spelled one way (KCP432SD832). At least seven
    letters and digits, three of them digits: shorter ones are model names."""
    found = set()
    for run in _RUN.findall(classify.normalise(name)):
        plain = re.sub(r"[^A-Za-z0-9]", "", run).upper()
        if len(plain) >= 7 and len(re.findall(r"\d", plain)) >= 3 \
                and re.search(r"[A-Z]", plain) and not _SPEC.fullmatch(run):
            found.add(plain)
    return found


class _Listing(NamedTuple):
    states: Tuple[str, ...]       # what its name says: SO-DIMM, DIMM, ECC, registered
    desktop: bool                 # ... or that it is for desktops
    decided: Optional[str]        # your decision, a category or "ignored"; None if none


class Listings:
    """Every memory listing by part number, from all shops."""

    def __init__(self, classifier: classify.Classifier) -> None:
        self.classifier = classifier
        self._by_number: Dict[str, Dict[int, _Listing]] = {}
        self._numbers: Dict[int, Set[str]] = {}

    def add(self, key: int, name: str, decided: Optional[str] = None) -> None:
        for number in self._numbers.pop(key, ()):
            self._by_number[number].pop(key, None)
        found = numbers(name)
        if not found or not self.classifier.is_memory(name):
            return
        self._numbers[key] = found
        listing = _Listing(tuple(self.classifier.stated(name)),
                           self.classifier.says_desktop(name), decided)
        for number in found:
            self._by_number.setdefault(number, {})[key] = listing

    def classify(self, name: str, key: Optional[int] = None) -> classify.Classification:
        """Where a listing belongs by its name, its part number, and what other
        listings of that part number say. `key` is its own, if it has one."""
        rules = self.classifier
        others: List[Tuple[str, _Listing]] = [
            (number, listing) for number in sorted(numbers(name))
            for k, listing in self._by_number.get(number, {}).items() if k != key]
        if not others or not rules.is_memory(name):
            return rules.classify(name)
        own = rules.stated(name)
        heard = dict.fromkeys(w for _, other in others for w in other.states if w not in own)
        verdict = rules.classify(name, heard)
        if verdict.status != classify.CLASSIFIED:
            return verdict
        number = others[0][0]
        if verdict.category == "ram_sodimm" and any(o.desktop and classify.SO_DIMM not in o.states
                                                    for _, o in others):
            return _conflict(f"part number {number} is listed as a laptop module "
                             "and as a desktop one")
        for number, other in others:
            if other.decided and other.decided != verdict.category:
                where = "set aside" if other.decided == "ignored" else f"put in {other.decided}"
                return _conflict(f"looks like {verdict.category}, but you {where} "
                                 f"another listing of part number {number}")
        return verdict


def _conflict(reason: str) -> classify.Classification:
    return classify.Classification(classify.UNCLASSIFIED, reason=reason, conflict=True)


def of(db: Database, classifier: classify.Classifier) -> Listings:
    """The memory listings in a database. Products you typed in yourself are left
    out: their names are yours, not a shop's."""
    listings = Listings(classifier)
    for pid, name, category, reviewed, reason in db.conn.execute(
            "SELECT id, name, category, reviewed, review_reason FROM products "
            "WHERE active = 1 AND NOT custom").fetchall():
        # Waiting because it was sent to review is no decision.
        yours = reviewed in (ASSIGNED, IGNORED) and not (reason or "").startswith(BY_RULE)
        decided = (IGNORED if reviewed == IGNORED else category) if yours else None
        listings.add(pid, name, decided)
    return listings
