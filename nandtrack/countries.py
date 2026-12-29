"""Which country a price is from, and in which currency.

The countries are data, in rules/countries.json; each shop's rules file says which one
it is in. Prices of two countries never meet: not in an index, a cheapest price, a
bill or a list of what moved. So every function that works out a figure asks for the
country, and none has a default: one that forgot it would mix denars with euros, and
the figure would look like any other.

Which countries the app shows follows from the shops switched on, and which one's figures
from the switch in the sidebar: see Settings.shown_countries and Settings.country_shown.

A product is from its shop's country. One you added yourself has its own, in
products.country, until it is tied to a shop. Prices carry no currency: it follows
from the country.

Up to v2.8.1 there was one country, FIRST here, and those versions still open the
database: see `mark`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional, Tuple

FILE = "countries.json"

# How numbers are written -> (what stands between thousands, what before the decimals).
NUMBERS: Dict[str, Tuple[str, str]] = {"1,234.56": (",", "."), "1.234,56": (".", ",")}

# products.active and crawls.complete are 1 for yes. Up to v2.8.1 the app asks for exactly
# 1, so another country's rows have this yes instead: that version doesn't see them, where
# it would have taken their denars for euros. Everything here asks for "not 0".
ELSEWHERE = 2


class CountriesError(ValueError):
    """countries.json is missing or does not make sense."""


@dataclass(frozen=True)
class Currency:
    code: str
    before: str                  # what stands before an amount, and after it
    after: str
    decimals: int
    limit: float                 # a price this high was misread
    symbol_in_settings: bool     # `before` is chosen in Settings
    per_euro: float = 0.0        # how many make a euro, at a fixed rate; 0: not known

    def write(self, value: float, decimals: int = 2, symbol: Optional[str] = None) -> str:
        before = symbol if symbol is not None and self.symbol_in_settings else self.before
        return f"{before}{value:,.{min(decimals, self.decimals)}f}{self.after}"


@dataclass(frozen=True)
class Money:
    """money(value, decimals=2) -> how a price is written; a dash for none. With `rate`, how
    many make a euro, it is written in whole euros and as what it is, about right."""
    currency: Currency
    symbol: Optional[str] = None
    rate: float = 0.0

    def __call__(self, value: Optional[float], decimals: int = 2) -> str:
        if value is None:
            return "\u2014"
        if self.rate:
            return f"\u2248\u00a0{euro().write(value / self.rate, 0)}"
        return self.currency.write(value, decimals, self.symbol)

    @property
    def unit(self) -> str:
        """The currency it is written in: two prices share a chart only in the same one."""
        return euro().code if self.rate else self.currency.code

    def drawn(self, value: float) -> float:
        """What a chart draws for a price: its axis counts in the unit."""
        return value / self.rate if self.rate else value

    def of_drawn(self) -> "Money":
        """Writes what `drawn` gave."""
        return replace(self, rate=1.0) if self.rate else self


@dataclass(frozen=True)
class Country:
    code: str
    name: str
    currency: Currency
    numbers: str                 # one of NUMBERS: how its shops write a price
    min_matched: int             # products in common for the index to move by them


@dataclass(frozen=True)
class _Table:
    first: str
    countries: Dict[str, Country]
    euro: Currency


def read(path: Path) -> _Table:
    """The countries in a file. CountriesError if it isn't one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        currencies = {}
        for code, c in data["currencies"].items():
            currencies[code] = Currency(code, str(c.get("before", "")), str(c.get("after", "")),
                                        int(c["decimals"]), float(c["limit"]),
                                        bool(c.get("symbol_in_settings")),
                                        float(c.get("per_euro", 0)))
        found = {}
        for code, c in data["countries"].items():
            if c["numbers"] not in NUMBERS:
                raise ValueError(f"{code}: numbers must be one of {sorted(NUMBERS)}")
            found[code] = Country(code, str(c["name"]), currencies[c["currency"]], c["numbers"],
                                  int(c["min_matched"]))
        first, common = data["first"], currencies[data["euro"]]
        # The first one leads, whatever the order in the file.
        ordered = {first: found[first], **found}
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        raise CountriesError(f"{path} can't be read: {exc!r}") from None
    return _Table(first, ordered, common)


@lru_cache(maxsize=None)
def _in(folder: Path) -> _Table:
    return read(folder / FILE)


def _table() -> _Table:
    from . import scrape                     # which asks here in turn
    return _in(scrape.bundled_rules_dir())


# -- the countries -------------------------------------------------------------
def every() -> Tuple[str, ...]:
    """The code of every country the app knows, the first one first."""
    return tuple(_table().countries)


def first() -> str:
    """The one every version up to v2.8.1 took all prices to be from."""
    return _table().first


def euro() -> Currency:
    return _table().euro


def get(code: str) -> Country:
    try:
        return _table().countries[code]
    except KeyError:
        raise ValueError(f"not one of the app's countries: {code!r}") from None


# -- whose is what ---------------------------------------------------------------
def of_shop(shop: Optional[str]) -> Optional[str]:
    """The country a shop is in; None for a shop the app doesn't know."""
    from . import scrape
    return scrape.shop_countries().get(shop or "")


def of_product(row) -> Optional[str]:
    """The country a product is from, by its row (shop, country, active). None if
    that can't be told: it is from elsewhere, and its shop isn't known any more."""
    own = row["country"] if "country" in row.keys() else None       # see Database._add_country
    return (of_shop(row["shop"]) or own
            or (None if row["active"] == ELSEWHERE else first()))


def mark(country: Optional[str]) -> int:
    """The "yes" of this country's rows in products.active and crawls.complete."""
    return ELSEWHERE if country and country != first() else 1
