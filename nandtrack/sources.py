"""Where live prices come from.

Two sources ship with the app:

ModelledSource   Always available. Continues the shipped curve to the current
                 minute so the dashboard visibly ticks without any network.

HttpSource       Reads sources.json from the data directory and scrapes real
                 retailer pages you nominate. Nothing is hard-coded to a
                 particular shop, because the cheapest place to buy a 2TB SN850X
                 in Pristina is not the cheapest one in Portland - and most
                 large retailers forbid scraping in their terms of use, so this
                 has to be your call, not the app's.

sources.json looks like:

    {
      "retailer": "gjirafa50",
      "timeout": 12,
      "currency": "EUR",
      "products": {
        "nvme-sn850x-2tb": {
          "url": "https://example.com/wd-black-sn850x-2tb",
          "selector": "span.price",
          "regex": "([0-9][0-9.,]*)"
        },
        "nvme-990pro-2tb": {
          "url": "https://gjirafa50.com/...",
          "adapter": "gjirafa50"
        }
      }
    }

An entry with "adapter" is read by the named rules file in nandtrack/rules/
(see scrape.py) instead of a single selector: name, price, old price, stock and
canonical URL, each rule checked, and every rule that fails logged.

Write a class with the same three methods to add your own - an affiliate API, a
price-comparison feed, a CSV your colleague maintains.
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from . import scrape
from .market import intraday_price
from .paths import sources_path
from .scrape import to_float as _to_float

log = logging.getLogger("nandtrack.sources")

# product_id, iso ts, price, source, in_stock (True / False / None = unknown)
PriceQuote = Tuple[int, str, float, str, Optional[bool]]

# What the adapters' stock values mean for "can I buy it today?". A pre-order
# or back-order is a price you cannot pay yet, so it counts as not in stock.
STOCK_FLAGS: Dict[str, Optional[bool]] = {
    "in_stock": True,
    "out_of_stock": False,
    "discontinued": False,
    "preorder": False,
    "backorder": False,
    scrape.UNKNOWN: None,
}

CURSOR_KEY = "live_cursor"


def _delay_range(config: Dict) -> Tuple[float, float]:
    """'delay_seconds' as a number or [low, high]; 0 when absent or unreadable."""
    raw = config.get("delay_seconds", 0)
    try:
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            low, high = float(raw[0]), float(raw[1])
        else:
            low = high = float(raw)
    except (TypeError, ValueError):
        return 0.0, 0.0
    low = max(0.0, low)
    return low, max(low, high)


class PriceSource:
    name = "source"

    def available(self) -> bool:
        return True

    def fetch(self, products: List[dict]) -> List[PriceQuote]:
        raise NotImplementedError

    def describe(self) -> str:
        return self.name


class ModelledSource(PriceSource):
    """Offline ticker that follows the shipped surge curve."""

    name = "modelled"

    def fetch(self, products: List[dict]) -> List[PriceQuote]:
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        stamp = now.isoformat()
        quotes: List[PriceQuote] = []
        for p in products:
            quotes.append((p["id"], stamp, intraday_price(p, now), self.name, None))
        return quotes

    def describe(self) -> str:
        return "Modelled curve (offline)"


class HttpSource(PriceSource):
    """Scrapes retailer pages listed in sources.json.

    A round visits the mapped products in a fixed order, starting just after
    `start_after` and wrapping round. It stops early when `deadline` (a
    time.monotonic() value) would be passed or `cancel` is set, and `cursor`
    always names the last product it finished with - so the next round picks up
    there instead of starting from the top again, and every product is sampled
    equally often however short the rounds are. fetch_round() keeps the
    cursor in the database, so it survives a restart.
    """

    name = "retailer"

    def __init__(self) -> None:
        self.config: Dict = {}
        self.error: Optional[str] = None
        # Stock as last read from a product page, by sku. Only adapter-read
        # pages report it; nothing here is guessed from a listing.
        self.stock: Dict[str, str] = {}
        self._rules: Dict[str, Dict] = {}
        # Round control, set by the caller before fetch().
        self.start_after: Optional[str] = None
        self.deadline: Optional[float] = None
        self.cancel = None                       # threading.Event, or None
        # Round outcome.
        self.cursor: Optional[str] = None
        self.visited = 0
        self.remaining = 0
        self.reload()

    def reload(self) -> None:
        path = sources_path()
        if not path.exists():
            self.config = {}
            self.error = "sources.json not found"
            return
        try:
            self.config = json.loads(path.read_text(encoding="utf-8"))
            self.name = self.config.get("retailer", "retailer")
            self.error = None
        except (OSError, ValueError) as exc:
            self.config = {}
            self.error = f"sources.json is not valid JSON: {exc}"

    def available(self) -> bool:
        if not self.config.get("products"):
            return False
        try:
            import requests  # noqa: F401
        except ImportError:
            self.error = "the requests package is not installed"
            return False
        return True

    def _extract(self, html: str, rule: dict) -> Optional[float]:
        chunk = html
        selector = rule.get("selector")
        if selector:
            try:
                from bs4 import BeautifulSoup
                node = BeautifulSoup(html, "html.parser").select_one(selector)
                if node is None:
                    return None
                chunk = node.get_text(" ", strip=True)
            except ImportError:
                self.error = "install beautifulsoup4 to use CSS selectors"
                return None
        pattern = rule.get("regex")
        if pattern:
            match = re.search(pattern, chunk, re.S)
            if not match:
                return None
            chunk = match.group(match.lastindex or 0)
        return _to_float(chunk)

    def _adapter_rules(self, adapter: str) -> Dict:
        if adapter not in self._rules:
            self._rules[adapter] = scrape.load_rules(adapter)
        return self._rules[adapter]

    def _ordered(self, products: List[dict]) -> List[dict]:
        """Mapped products, rotated to start just after the cursor."""
        rules = self.config.get("products", {})
        mapped = [p for p in products if (rules.get(p["sku"]) or {}).get("url")]
        skus = [p["sku"] for p in mapped]
        if self.start_after in skus:
            i = skus.index(self.start_after) + 1
            return mapped[i:] + mapped[:i]
        return mapped

    def _wait(self, seconds: float) -> bool:
        """Pause between requests. False if cancelled meanwhile."""
        if seconds <= 0:
            return not (self.cancel is not None and self.cancel.is_set())
        if self.cancel is not None:
            return not self.cancel.wait(seconds)
        time.sleep(seconds)
        return True

    def fetch(self, products: List[dict]) -> List[PriceQuote]:
        import requests

        rules = self.config.get("products", {})
        timeout = float(self.config.get("timeout", 12))
        headers = {"User-Agent": self.config.get(
            "user_agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) NANDTrack/1.0",
        )}
        stamp = datetime.now(timezone.utc).replace(second=0, microsecond=0).isoformat()
        quotes: List[PriceQuote] = []
        failures = 0
        requested = False
        order = self._ordered(products)
        self.cursor = self.start_after
        self.visited = 0
        stop_reason = ""
        for p in order:
            sku = p["sku"]
            rule = rules[sku]
            adapter = rule.get("adapter")
            adapter_rules: Optional[Dict] = None
            if adapter:
                try:
                    adapter_rules = self._adapter_rules(adapter)
                except scrape.RulesError as exc:
                    log.error("%s: not read - %s", sku, exc)
                    failures += 1
                    self.cursor, self.visited = sku, self.visited + 1
                    continue

            low, high = _delay_range(adapter_rules or self.config)
            pause = random.uniform(low, high) if requested and high > 0 else 0.0
            if self.deadline is not None and requested \
                    and time.monotonic() + pause >= self.deadline:
                stop_reason = "the round's time budget ran out"
                break
            if not self._wait(pause):
                stop_reason = "polling was stopped"
                break
            requested = True

            quote, ok = self._fetch_one(p, rule, adapter_rules, url=rule["url"],
                                        headers=headers, timeout=timeout,
                                        stamp=stamp, requests=requests)
            if quote is not None:
                quotes.append(quote)
            if not ok:
                failures += 1
            self.cursor, self.visited = sku, self.visited + 1

        self.remaining = len(order) - self.visited
        if self.remaining:
            log.info("%s: %s after %d of %d product(s); the next round resumes after %s",
                     self.name, stop_reason or "the round ended", self.visited, len(order),
                     self.cursor or "the start")
        self.error = (f"{failures} page(s) could not be read - details in nandtrack.log"
                      if failures else None)
        return quotes

    def _fetch_one(self, p: dict, rule: Dict, adapter_rules: Optional[Dict], *, url: str,
                   headers: Dict, timeout: float, stamp: str,
                   requests) -> Tuple[Optional[PriceQuote], bool]:
        """One product page -> (quote or None, whether it was read cleanly)."""
        sku = p["sku"]
        try:
            response = requests.get(url, headers=headers, timeout=timeout)
            response.raise_for_status()
        except Exception as exc:                   # network, DNS, TLS, 403, ...
            log.warning("%s: could not fetch %s - %s", sku, url, exc)
            return None, False

        if adapter_rules is not None:
            try:
                page = scrape.parse_product(response.content, adapter_rules, url)
            except Exception:                      # noqa: BLE001
                log.exception("%s: %s could not be parsed", sku, url)
                return None, False
            if not page.ok:
                log.error("%s: no price recorded from %s - see the parse failures above",
                          sku, url)
                return None, False
            self.stock[sku] = page.stock
            # Out-of-stock prices are recorded too, flagged: history keeps
            # them, "cheapest available" leaves them out.
            return (p["id"], stamp, page.price, adapter_rules["retailer"],
                    STOCK_FLAGS.get(page.stock)), True

        price = self._extract(response.text, rule)
        if price is None:
            log.error("%s: no price recorded from %s - selector %r / regex %r "
                      "matched nothing readable", sku, url,
                      rule.get("selector", ""), rule.get("regex", ""))
            return None, False
        return (p["id"], stamp, price, self.name, None), True

    def fetch_round(self, products: List[dict], db, budget_seconds: Optional[float] = None,
                    cancel=None) -> List[PriceQuote]:
        """One polling round that resumes where the last one stopped.

        The cursor lives in the database's meta table, so it also carries over
        a restart. budget_seconds of None means no time limit;
        'round_budget_seconds' in sources.json overrides whatever is passed.
        """
        configured = self.config.get("round_budget_seconds")
        if configured is not None:
            try:
                budget_seconds = float(configured)
            except (TypeError, ValueError):
                log.warning("round_budget_seconds %r in sources.json is not a number",
                            configured)
        self.start_after = db.get_meta(CURSOR_KEY)
        self.deadline = (time.monotonic() + budget_seconds) if budget_seconds else None
        self.cancel = cancel
        try:
            return self.fetch(products)
        finally:
            if self.cursor and self.cursor != self.start_after:
                db.set_meta(CURSOR_KEY, self.cursor)

    def describe(self) -> str:
        return f"{self.name} (live)"


def write_rule(sku: str, url: str, selector: str = "", regex: str = "") -> None:
    """Add or replace one product's scraping rule in sources.json."""
    path = sources_path()
    config: Dict = {}
    if path.exists():
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            config = {}
    config.setdefault("retailer", "my-retailer")
    config.setdefault("timeout", 12)
    rule: Dict[str, str] = {"url": url}
    if selector:
        rule["selector"] = selector
    if regex:
        rule["regex"] = regex
    if not selector and not regex:
        adapter = scrape.adapter_for_url(url)
        if adapter:
            rule["adapter"] = adapter
    config.setdefault("products", {})[sku] = rule
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")


def build_sources(use_live: bool) -> List[PriceSource]:
    sources: List[PriceSource] = [ModelledSource()]
    if use_live:
        http = HttpSource()
        if http.available():
            sources.insert(0, http)
    return sources
