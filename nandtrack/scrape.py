"""Rule-driven extraction from retailer pages.

The selectors live in data, not here. Each retailer has a JSON file in
nandtrack/rules/ that ships inside the app; a file with the same name in
<data dir>/rules/ is merged over it field by field, so a rule the retailer broke
by restyling a page can be fixed by editing a text file instead of waiting for a
release.

A shop's lists can also come as data: with "format": "json" in `listing`, `item` and
`select` are paths into it ("products.data", "selling_price.amount"), true and false
are the texts "true" and "false", and there are no attributes.

A rules file has a "product" section (one product page -> one record) and a
"listing" section (one category page -> one record per product tile). Each
field rule says:

    select    CSS selector, or a list tried in order; omit it to read the
              element itself (listing tiles)
    attr      read this attribute instead of the element's text
    prefix    url: put before what was read, as data may hold only the end of one
    regex     keep group 1 of this pattern (or the whole match without groups)
    type      text | price | split_price | url | enum | presence
              split_price: whole euros and cents in separate elements, so the
              text reads "€ 1,252 00"
    map       enum: raw value -> stored value
              presence: selector -> stored value, the first one found wins. Each
              value needs its own evidence; nothing found is a miss, not a value
    missing   fail  - the record cannot be used without it
              warn  - keep the record, report the gap
              ok    - normally absent (an old price on an undiscounted item);
                      silent only when nothing matched. Matching something that
                      cannot be read is always reported.
    check     {"equals" | "greater_than": <other field>, "on_fail": fail|drop|warn}

Nothing is skipped quietly. Every rule that matches nothing, or matches
something it cannot read, becomes a ParseFailure and a log record naming the
retailer, the page, the field and the selector.

Every file also says which `country` the shop is in (rules/countries.json), in which
`currency` its prices are, and how it writes `numbers`: "21.119" is twenty-one in
one country and twenty-one thousand in another. One field can say its own `numbers`,
as a page can show "21.119" and hold "21119.00" in its data.

A tile's stock is "unknown" unless the listing rules have a `stock` field and
the tile shows it. Where a shop's tiles don't (Gjirafa50), the crawler learns
stock from the shop's in-stock filter instead.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Pattern, Tuple, Union
from urllib.parse import urljoin, urlparse

from . import countries
from .paths import data_dir, resource

log = logging.getLogger("nandtrack.scrape")

UNKNOWN = "unknown"
SCHEMA = 1
CLASSIFY_FILE = "classify.json"

# What a page's stock value means for "can I buy it today?". A pre-order or
# back-order is a price you cannot pay yet, so it counts as not in stock.
STOCK_FLAGS: Dict[str, Optional[bool]] = {
    "in_stock": True,
    "out_of_stock": False,
    "discontinued": False,
    "preorder": False,
    "backorder": False,
    UNKNOWN: None,
}

_TYPES = {"text", "price", "split_price", "url", "enum", "presence"}
_MISSING = {"fail", "warn", "ok"}
_CHECKS = {"equals", "greater_than"}
_ON_FAIL = {"fail", "drop", "warn"}
HTML, JSON = "html", "json"              # what a shop's lists come as

Html = Union[str, bytes]


# -- numbers ---------------------------------------------------------------

_NUMBER = re.compile(r"(\d[\d\s.,]*)")
_SPACED = re.compile(r"\d{1,3}(?:\s\d{3})+(?:[.,]\d+)?")        # 1 299,00


@lru_cache(maxsize=None)
def _written(numbers: str) -> Tuple[Pattern, Pattern]:
    """What fits a number format: a whole price, and one with its cents apart. Three
    decimals never do: "21.119" is a price in thousands from the other format."""
    thousands, point = map(re.escape, countries.NUMBERS[numbers])
    whole = rf"(\d{{1,3}}(?:{thousands}\d{{3}})+|\d+)"
    return (re.compile(rf"{whole}(?:{point}(\d{{1,2}}|\d{{4,}}))?"),
            re.compile(rf"\D*{whole}\s+(\d{{2}})\D*"))


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def to_float(text: str, limit: float, numbers: Optional[str] = None) -> Optional[float]:
    """Parse a price: positive, and below `limit`, the currency's highest to believe.

    `numbers` is how the shop writes one (countries.NUMBERS). What doesn't fit is
    refused, never guessed at: "21.119" is 21,119 at one shop and nothing at another.

    Without it, for a page of yours, 1.299,00 / 1,299.00 / 1 299,00 / 1299 are told
    apart by their marks. A space may only separate thousands: "80 00" (cents in an
    element of their own) is refused rather than read as 8000."""
    match = _NUMBER.search(text.replace("\xa0", " "))
    if not match:
        return None
    raw = match.group(1).strip(" \t\r\n.,")
    if numbers:
        match = _written(numbers)[0].fullmatch(raw)
        if not match:
            return None
        value = float(f"{_digits(match.group(1))}.{match.group(2) or 0}")
        return value if 0 < value < limit else None
    if re.search(r"\s", raw) and not _SPACED.fullmatch(raw):
        return None
    raw = re.sub(r"\s", "", raw)
    if "," in raw and "." in raw:
        raw = raw.replace(".", "").replace(",", ".") if raw.rfind(",") > raw.rfind(".") \
            else raw.replace(",", "")
    elif "," in raw:
        head, _, tail = raw.rpartition(",")
        raw = f"{head.replace(',', '')}.{tail}" if len(tail) in (1, 2) else raw.replace(",", "")
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if 0 < value < limit else None


def split_price(text: str, limit: float, numbers: str) -> Optional[float]:
    """Parse "€ 80 00" or "€ 1,252 00": whole euros, then exactly two digits of
    cents. Anything else - no cents, a second price - is refused."""
    match = _written(numbers)[1].fullmatch(text.replace("\xa0", " "))
    if not match:
        return None
    value = int(_digits(match.group(1))) + int(match.group(2)) / 100
    return value if 0 < value < limit else None


# -- loading rules ---------------------------------------------------------

class RulesError(Exception):
    """A rules file is missing or does not describe a usable set of rules."""


@lru_cache(maxsize=None)            # it ships with the app: it can't move while this runs
def bundled_rules_dir() -> Path:
    return resource("rules")


def user_rules_dir() -> Path:
    return data_dir() / "rules"


def _merge(base: Dict, patch: Dict) -> Dict:
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _extend(base: Dict, extra: Dict) -> Dict:
    """Like _merge, but a list adds to the list it meets instead of replacing it."""
    out = copy.deepcopy(base)
    for key, value in extra.items():
        mine = out.get(key)
        if isinstance(value, dict) and isinstance(mine, dict):
            out[key] = _extend(mine, value)
        elif isinstance(value, list) and isinstance(mine, list):
            out[key] = mine + copy.deepcopy(value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _validate_fields(fields: Any, where: str, allow_self: bool, data: bool = False) -> None:
    if not isinstance(fields, dict) or not fields:
        raise RulesError(f"{where}: 'fields' must be a non-empty object")
    for name, spec in fields.items():
        at = f"{where}.{name}"
        if not isinstance(spec, dict):
            raise RulesError(f"{at}: must be an object")
        select = spec.get("select")
        if select is None and not allow_self and spec.get("type") != "presence":
            raise RulesError(f"{at}: needs a 'select'")
        if select is not None and not (
                isinstance(select, str) and select.strip()
                or isinstance(select, list) and select
                and all(isinstance(s, str) and s.strip() for s in select)):
            raise RulesError(f"{at}: 'select' must be a selector or a list of them")
        if spec.get("type", "text") not in _TYPES:
            raise RulesError(f"{at}: unknown type {spec.get('type')!r}")
        if data and (select is None or "attr" in spec or spec.get("type") == "presence"):
            raise RulesError(f"{at}: data has no elements, so it needs a 'select' and takes "
                             "no 'attr' and no presence")
        if "prefix" in spec and not (spec.get("type") == "url"
                                     and isinstance(spec["prefix"], str)):
            raise RulesError(f"{at}: 'prefix' is a text, and only for a url")
        if spec.get("type") == "enum" and not isinstance(spec.get("map"), dict):
            raise RulesError(f"{at}: an enum needs a 'map'")
        if spec.get("type") == "presence":
            found = spec.get("map")
            if not (isinstance(found, dict) and found
                    and all(s.strip() and isinstance(v, str) for s, v in found.items())):
                raise RulesError(f"{at}: a presence needs a 'map' of selector to value")
            if any(spec.get(k) for k in ("select", "attr", "regex")):
                raise RulesError(f"{at}: a presence takes only a 'map' of selectors")
        if where == "listing" and name == "stock" and spec.get("type") in ("enum", "presence"):
            odd = set(map(str, spec["map"].values())) - set(STOCK_FLAGS)
            if odd:
                raise RulesError(f"{at}: stock must be one of {sorted(STOCK_FLAGS)}, "
                                 f"not {sorted(odd)}")
        if spec.get("numbers", next(iter(countries.NUMBERS))) not in countries.NUMBERS:
            raise RulesError(f"{at}: 'numbers' must be one of {sorted(countries.NUMBERS)}")
        if spec.get("missing", "fail") not in _MISSING:
            raise RulesError(f"{at}: 'missing' must be one of {sorted(_MISSING)}")
        if spec.get("regex"):
            try:
                re.compile(spec["regex"])
            except re.error as exc:
                raise RulesError(f"{at}: bad regex: {exc}") from None
        check = spec.get("check")
        if check is not None:
            kinds = [k for k in _CHECKS if k in check] if isinstance(check, dict) else []
            if len(kinds) != 1 or check[kinds[0]] not in fields:
                raise RulesError(f"{at}: 'check' needs one of {sorted(_CHECKS)} "
                                 f"naming another field")
            if check.get("on_fail", "warn") not in _ON_FAIL:
                raise RulesError(f"{at}: 'on_fail' must be one of {sorted(_ON_FAIL)}")


def _misplaced(rules: Dict) -> str:
    """What is wrong with the country and currency a rules file gives, or "". A country's
    figures can't mix two currencies, so its shops all have its own."""
    code = rules.get("country")
    if code not in countries.every():
        return f"'country' must be one of {sorted(countries.every())}, not {code!r}"
    currency = countries.get(code).currency.code
    if rules.get("currency") != currency:
        return (f"'currency' must be {currency}, the one of {countries.get(code).name}, "
                f"not {rules.get('currency')!r}")
    return ""


def validate(rules: Dict) -> None:
    if not isinstance(rules, dict):
        raise RulesError("rules must be a JSON object")
    if rules.get("schema") != SCHEMA:
        raise RulesError(f"schema {rules.get('schema')!r} is not supported (expected {SCHEMA})")
    if not rules.get("retailer"):
        raise RulesError("'retailer' is missing")
    problem = _misplaced(rules)
    if problem:
        raise RulesError(problem)
    if rules.get("numbers") not in countries.NUMBERS:
        raise RulesError(f"'numbers' must be one of {sorted(countries.NUMBERS)}")
    if "product" in rules:
        _validate_fields(rules["product"].get("fields"), "product", allow_self=False)
    if "listing" in rules:
        if not isinstance(rules["listing"].get("item"), str):
            raise RulesError("listing: 'item' must be a selector")
        if rules["listing"].get("format", HTML) not in (HTML, JSON):
            raise RulesError(f"listing: 'format' must be {HTML} or {JSON}")
        _validate_fields(rules["listing"].get("fields"), "listing", allow_self=True,
                         data=rules["listing"].get("format") == JSON)
    if "classify" in rules:
        from . import classify                    # pure; imports nothing of ours
        from .catalog import CATEGORIES
        try:
            classify.build(rules, set(CATEGORIES))
        except classify.ClassifyRulesError as exc:
            raise RulesError(str(exc)) from None
    if "discovery" in rules:
        from . import discovery
        try:
            discovery.config(rules)
        except discovery.DiscoveryRulesError as exc:
            raise RulesError(str(exc)) from None


def _read_json(path: Path) -> Dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("the top level must be a JSON object")
    return data


def _shared_classify() -> Dict:
    """What product names mean: classify.json, the same for every shop, with
    the user's own classify.json merged over it (a broken one is ignored)."""
    from . import classify                        # pure; imports nothing of ours
    from .catalog import CATEGORIES
    shipped = _read_json(bundled_rules_dir() / CLASSIFY_FILE)
    override = user_rules_dir() / CLASSIFY_FILE
    if not override.exists():
        return shipped
    try:
        merged = _merge(shipped, _read_json(override))
        classify.build({"classify": merged}, set(CATEGORIES))
    except (OSError, ValueError) as exc:
        log.error("ignoring rules override %s - %s. Using the shipped rules.", override, exc)
        return shipped
    log.info("classification rules override in effect from %s", override)
    return merged


def load_rules(retailer: str) -> Dict:
    """Shipped rules for a retailer, with the user's override merged on top.

    `classify` is the shared classify.json plus the shop's own `classify_extra`;
    an override may patch `classify` as if it were in the shop's file.

    The country and the currency are never overridden: the prices on file have no other
    mark of what they are in.

    A broken override is reported and ignored rather than allowed to take the
    retailer offline; the shipped rules are used instead.
    """
    bundled = bundled_rules_dir() / f"{retailer}.json"
    if not bundled.exists():
        raise RulesError(f"no rules ship for {retailer!r}")
    try:
        base = _read_json(bundled)
        base["classify"] = _extend(_shared_classify(), base.get("classify_extra") or {})
        validate(base)
    except (OSError, ValueError) as exc:
        raise RulesError(f"shipped rules for {retailer!r} are unreadable: {exc}") from None

    override = user_rules_dir() / f"{retailer}.json"
    if not override.exists():
        return base
    try:
        patch = _read_json(override)
        for fixed in ("country", "currency"):
            if patch.pop(fixed, base[fixed]) != base[fixed]:
                log.error("%s: a shop's %s can't be changed; %s says otherwise and is not "
                          "followed in that", retailer, fixed, override)
        merged = _merge(base, patch)
        validate(merged)
    except (OSError, ValueError, RulesError) as exc:
        log.error("%s: ignoring rules override %s - %s. Using the shipped rules.",
                  retailer, override, exc)
        return base
    merged["_override"] = str(override)
    log.info("%s: rules override in effect from %s", retailer, override)
    return merged


@dataclass(frozen=True)
class Shop:
    key: str                     # 'gjirafa50': names its rules, crawls and prices
    name: str                    # 'Gjirafa50': what the app calls it
    crawls: str = field(default="", compare=False)        # what its crawls cost, in words
    first_crawl: str = field(default="", compare=False)   # ... and the first one
    country: str = field(default="", compare=False)       # its code: see countries.py
    hidden: bool = field(default=False, compare=False)    # "hidden": true. See offered()


def shops(*country: str) -> List[Shop]:
    """The shops the app can crawl - every shipped rules file with a `discovery`
    section - in the order they are crawled and shown. Those of the given
    countries, or of all."""
    return [s for s in _shops_in(bundled_rules_dir()) if not country or s.country in country]


def offered(*country: str) -> List[Shop]:
    """Those with a switch in Settings. A hidden one is being tried out: it is crawled only
    where the settings file asks for it (Settings.collect_unseen), and in no figure."""
    return [s for s in shops(*country) if not s.hidden]


@lru_cache(maxsize=None)
def _shops_in(folder: Path) -> Tuple[Shop, ...]:
    found = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            data = _read_json(path)
        except (OSError, ValueError):
            continue
        if data.get("retailer") and "discovery" in data:
            key = str(data["retailer"])
            problem = _misplaced(data)
            if problem:
                log.error("%s is left out: %s", path.name, problem)
                continue
            found.append((data.get("order", 100), key, Shop(
                key, str(data.get("display_name") or key), str(data.get("crawls", "")),
                str(data.get("first_crawl", "")), data["country"],
                bool(data.get("hidden")))))
    return tuple(shop for _, _, shop in sorted(found, key=lambda f: f[:2]))


@lru_cache(maxsize=None)
def _countries_in(folder: Path) -> Dict[str, str]:
    found = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            data = _read_json(path)
        except (OSError, ValueError):
            continue
        if data.get("retailer") and not _misplaced(data):
            found[str(data["retailer"])] = data["country"]
    return found


def shop_countries() -> Dict[str, str]:
    """shop -> its country, for every shop whose pages the app can read."""
    return _countries_in(bundled_rules_dir())


def shop_name(key: Optional[str]) -> str:
    """What the app calls a shop; "" for a product that is from none."""
    return next((s.name for s in shops() if s.key == key), key or "")


def known_adapters() -> Dict[str, str]:
    """domain -> retailer, for every rules file that ships."""
    found: Dict[str, str] = {}
    folder = bundled_rules_dir()
    if not folder.is_dir():
        return found
    for path in sorted(folder.glob("*.json")):
        try:
            data = _read_json(path)
        except (OSError, ValueError):
            continue
        for domain in data.get("domains", []):
            found[str(domain).lower()] = data.get("retailer", path.stem)
    return found


def adapter_for_url(url: str) -> Optional[str]:
    host = (urlparse(url).hostname or "").lower()
    for domain, retailer in known_adapters().items():
        if host == domain or host.endswith("." + domain):
            return retailer
    return None


# -- results ---------------------------------------------------------------

@dataclass
class ParseFailure:
    retailer: str
    page: str
    field: str
    selector: str
    reason: str
    severity: str            # "fail": the record is unusable; "warn": kept
    item: str = ""           # which listing tile, if any

    def __str__(self) -> str:
        where = f" {self.item}" if self.item else ""
        return (f"{self.retailer}: {self.field!r}{where} on {self.page}: "
                f"{self.reason} (selector: {self.selector})")


@dataclass
class ProductPage:
    page: str
    name: Optional[str] = None
    price: Optional[float] = None
    old_price: Optional[float] = None
    stock: str = UNKNOWN
    url: Optional[str] = None
    id: Optional[str] = None         # the shop's own product id, when the page shows it
    gtin: Optional[str] = None
    failures: List[ParseFailure] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(f.severity == "fail" for f in self.failures)


@dataclass
class ListingTile:
    id: str
    name: str
    url: str
    price: float
    old_price: Optional[float] = None
    stock: str = UNKNOWN     # unless the rules read it from the tile


@dataclass
class ListingPage:
    page: str
    tiles: List[ListingTile] = field(default_factory=list)
    failures: List[ParseFailure] = field(default_factory=list)
    excluded: int = 0        # tiles found but unusable; each one is in failures
    unread: List[str] = field(default_factory=list)      # their ids, "" where unreadable too

    @property
    def ok(self) -> bool:
        return not any(f.severity == "fail" for f in self.failures)


# -- extraction ------------------------------------------------------------

def _short(text: str, limit: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _selectors(spec: Dict) -> List[str]:
    select = spec.get("select")
    if select is None:
        return []
    return [select] if isinstance(select, str) else list(select)


def _describe(spec: Dict) -> str:
    if spec.get("type") == "presence":
        return " | ".join(spec["map"])
    sels = _selectors(spec)
    text = " | ".join(sels) if sels else "(the element itself)"
    if spec.get("attr"):
        text += f" @{spec['attr']}"
    return text


def _at(data: Any, path: str) -> Any:
    """What stands at "selling_price.amount" in some data; None for nothing."""
    for key in path.split("."):
        data = data.get(key) if isinstance(data, dict) else None
    return data


def _find(root, spec: Dict) -> Tuple[Optional[str], Optional[str], bool]:
    """(text, reason there is none, whether anything matched)."""
    if isinstance(root, dict):                           # an entry of a list that is data
        found = next((v for v in (_at(root, s) for s in _selectors(spec)) if v is not None), None)
        if found is None:
            return None, "matched nothing", False
        if isinstance(found, bool):
            return str(found).lower(), None, True
        if not isinstance(found, (str, int, float)):
            return None, f"matched {_short(repr(found))}, not one value", True
        return str(found).strip(), None, True

    node = root
    sels = _selectors(spec)
    if sels:
        node = None
        for sel in sels:
            try:
                node = root.select_one(sel)
            except Exception as exc:                     # noqa: BLE001  (bad selector)
                return None, f"selector {sel!r} is invalid: {exc}", False
            if node is not None:
                break
        if node is None:
            return None, "matched nothing", False

    attr = spec.get("attr")
    if attr:
        raw = node.get(attr)
        if raw is None:
            return None, f"matched an element with no {attr!r} attribute", True
        if isinstance(raw, list):                        # class and friends
            raw = " ".join(raw)
    else:
        raw = node.get_text(" ", strip=True)
    return raw.strip(), None, True


def _extract(root, spec: Dict, base: str, rules: Dict) -> Tuple[Any, Optional[str], bool]:
    """(value, reason it failed, whether any element matched)."""
    if spec.get("type") == "presence":
        for sel, value in spec["map"].items():
            try:
                if root.select_one(sel) is not None:
                    return value, None, True
            except Exception as exc:                     # noqa: BLE001  (bad selector)
                return None, f"selector {sel!r} is invalid: {exc}", False
        return None, "matched nothing", False

    raw, reason, matched = _find(root, spec)
    if raw is None:
        return None, reason, matched

    pattern = spec.get("regex")
    if pattern:
        match = re.search(pattern, raw, re.S)
        if not match:
            return None, f"regex {pattern!r} found nothing in {_short(raw)!r}", True
        raw = (match.group(1) if match.groups() else match.group(0)).strip()

    if not raw:
        return None, "matched an empty value", True
    kind = spec.get("type", "text")
    if kind in ("price", "split_price"):
        numbers = spec.get("numbers") or rules["numbers"]
        value = (to_float if kind == "price" else split_price)(raw, price_limit(rules), numbers)
        if value is None:
            return None, f"no price in {_short(raw)!r}, written like {numbers}", True
        return value, None, True
    if kind == "url":
        return urljoin(base, spec.get("prefix", "") + raw), None, True
    if kind == "enum":
        mapped = spec["map"].get(raw)
        if mapped is None:
            return None, f"value {raw!r} is not in the map", True
        return mapped, None, True
    return raw, None, True


def price_limit(rules: Dict) -> float:
    """A shop's price this high was misread."""
    return countries.get(rules["country"]).currency.limit


def _apply(root, fields: Dict[str, Dict], base: str, rules: Dict, page: str,
           item: str = "") -> Tuple[Dict[str, Any], List[ParseFailure]]:
    retailer = rules["retailer"]
    values: Dict[str, Any] = {}
    failures: List[ParseFailure] = []

    def report(name: str, spec: Dict, reason: str, severity: str) -> None:
        failure = ParseFailure(retailer, page, name, _describe(spec), reason, severity, item)
        failures.append(failure)
        (log.error if severity == "fail" else log.warning)("parse failure: %s", failure)

    for name, spec in fields.items():
        value, reason, matched = _extract(root, spec, base, rules)
        values[name] = value
        if value is not None:
            continue
        policy = spec.get("missing", "fail")
        if policy == "ok" and not matched and not reason.startswith("selector"):
            continue                         # normally absent, and genuinely absent
        report(name, spec, reason, "fail" if policy == "fail" else "warn")

    for name, spec in fields.items():
        check = spec.get("check")
        if not check or values.get(name) is None:
            continue
        kind = "equals" if "equals" in check else "greater_than"
        other = check[kind]
        mine, theirs = values[name], values.get(other)
        if theirs is None:
            continue
        if kind == "equals":
            good = (abs(mine - theirs) < 0.005 if isinstance(mine, float)
                    and isinstance(theirs, float) else mine == theirs)
            wanted = "equal"
        else:
            good = mine > theirs
            wanted = "be greater than"
        if good:
            continue
        on_fail = check.get("on_fail", "warn")
        reason = f"{mine} should {wanted} {other} ({theirs})"
        if on_fail == "drop":
            values[name] = None
            report(name, spec, reason + "; value dropped", "warn")
        else:
            report(name, spec, reason, "fail" if on_fail == "fail" else "warn")
    return values, failures


def _soup(html: Html):
    from bs4 import BeautifulSoup
    return BeautifulSoup(html, "html.parser")


def parse_product(html: Html, rules: Dict, page_url: str = "") -> ProductPage:
    """Read one product page. Check .ok before using .price."""
    page = page_url or rules.get("base_url", "")
    values, failures = _apply(_soup(html), rules["product"]["fields"],
                              base=page or rules.get("base_url", ""),
                              rules=rules, page=page)
    return ProductPage(
        page=page,
        name=values.get("name"),
        price=values.get("price"),
        old_price=values.get("old_price"),
        stock=values.get("stock") or UNKNOWN,
        url=values.get("url"),
        id=values.get("id"),
        gtin=values.get("gtin"),
        failures=failures,
    )


def _items(html: Html, spec: Dict) -> Tuple[List, str]:
    """(every product on a page, why there is none)."""
    if spec.get("format") != JSON:
        return _soup(html).select(spec["item"]), "matched no product tiles"
    try:
        found = _at(json.loads(html), spec["item"])
    except ValueError as exc:                            # a page to look at, or half of it
        return [], f"the list is not the data it should be: {exc}"
    if not isinstance(found, list) or not all(isinstance(entry, dict) for entry in found):
        return [], "matched no list of products"
    return found, "matched no product tiles"


def parse_listing(html: Html, rules: Dict, page_url: str = "") -> ListingPage:
    """Read every product tile on a category page.

    A tile missing a required field is excluded from .tiles, and both the
    failure and the exclusion are logged.
    """
    retailer = rules["retailer"]
    page = page_url or rules.get("base_url", "")
    base = page or rules.get("base_url", "")
    spec = rules["listing"]
    result = ListingPage(page=page)

    items, reason = _items(html, spec)
    if not items:
        failure = ParseFailure(retailer, page, "item", spec["item"], reason, "fail")
        result.failures.append(failure)
        log.error("parse failure: %s", failure)
        return result

    id_spec = spec["fields"].get("id")
    for number, node in enumerate(items, 1):
        label, ident = f"tile {number}", None
        if id_spec:
            ident, _, _ = _extract(node, id_spec, base, rules)
            if ident:
                label += f" (id {ident})"
        values, failures = _apply(node, spec["fields"], base, rules, page, item=label)
        result.failures.extend(failures)
        if any(f.severity == "fail" for f in failures):
            result.excluded += 1
            result.unread.append(str(ident or ""))
            log.error("%s: %s on %s excluded - %d required field(s) unreadable",
                      retailer, label, page,
                      sum(f.severity == "fail" for f in failures))
            continue
        result.tiles.append(ListingTile(
            id=str(values.get("id") or ""),
            name=values["name"],
            url=values["url"],
            price=values["price"],
            old_price=values.get("old_price"),
            stock=values.get("stock") or UNKNOWN,
        ))
    return result
