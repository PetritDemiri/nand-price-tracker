"""Where observed prices come from.

Every source here reports what a shop actually asks. With no live source configured a
poll fetches nothing.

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
canonical URL, each rule checked, and every rule that fails logged. The shop has to be in
the country the product was added for: its prices are in that one's currency.

Which pages a round reads:

* sources.json entries (when "Use sources.json" is on) - except one the last
  listing crawl already priced: the crawler owns it, and reading its page too
  would only load the shop twice. A starred one is still read (below).
* products you starred that a shop lists (when shop discovery is on): their
  page gives exact stock and the old price between crawls.

Every page read cleanly is reported in `page_reads`, with the shop's own id for
the product: the fetcher links your products by that id and counts the
product as present, so one the listings never show is not delisted while its
page is live.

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
from typing import Collection, Dict, List, Optional, Tuple

from . import countries, scrape
from .net import no_network
from .paths import sources_path
from .scrape import STOCK_FLAGS, to_float as _to_float

log = logging.getLogger("nandtrack.sources")

# product_id, iso ts, price, source, in_stock (True / False / None = unknown)
PriceQuote = Tuple[int, str, float, str, Optional[bool]]

CURSOR_KEY = "live_cursor"

# (product id, shop, the shop's id for it or None, GTIN or None, canonical URL)
PageRead = Tuple[int, str, Optional[str], Optional[str], Optional[str]]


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


def _country(p: dict) -> str:
    """Whose currency a product's prices are in."""
    return p.get("country") or countries.first()


class PriceSource:
    name = "source"

    def available(self) -> bool:
        return True

    def fetch(self, products: List[dict]) -> List[PriceQuote]:
        raise NotImplementedError

    def describe(self) -> str:
        return self.name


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

    def __init__(self, use_config: bool = True, watched_shops: Collection[str] = (),
                 covered_since: Optional[Dict[str, str]] = None) -> None:
        self.use_config = use_config
        # Shops whose starred products get their page read: those switched on.
        self.watched_shops = frozenset(watched_shops)
        # Each shop's latest crawl: a product seen at or after it is priced already.
        self.covered_since = dict(covered_since or {})
        self.page_reads: List[PageRead] = []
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
        self.offline = False                     # this computer had no connection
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
        if not (self.use_config and self.config.get("products") or self.watched_shops):
            return False
        try:
            import requests  # noqa: F401
        except ImportError:
            self.error = "the requests package is not installed"
            return False
        return True

    def _extract(self, html: str, rule: dict, limit: float) -> Optional[float]:
        """The price on a page of yours, below `limit`: higher, and it was misread."""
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
        return _to_float(chunk, limit)

    def _adapter_rules(self, adapter: str) -> Dict:
        if adapter not in self._rules:
            self._rules[adapter] = scrape.load_rules(adapter)
        return self._rules[adapter]

    def _covered(self, p: dict) -> bool:
        since = self.covered_since.get(p.get("shop") or "")
        return bool(p.get("shop_id") and p.get("last_seen") and since
                    and p["last_seen"] >= since)

    def _rule_for(self, p: dict) -> Optional[Dict]:
        """How to read this product's page this round, or None to leave it."""
        if self.watched_shops and p.get("watched") and p.get("url"):
            adapter = scrape.adapter_for_url(p["url"])
            if adapter in self.watched_shops:
                configured = (self.config.get("products", {}).get(p["sku"]) or {}) \
                    if self.use_config else {}
                return configured if configured.get("url") else \
                    {"url": p["url"], "adapter": adapter}
        if not self.use_config:
            return None
        rule = self.config.get("products", {}).get(p["sku"]) or {}
        if not rule.get("url") or self._covered(p):
            return None
        return rule

    def _ordered(self, products: List[dict]) -> List[dict]:
        """Products to read, rotated to start just after the cursor."""
        mapped = [p for p in products if self._rule_for(p)]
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

        timeout = float(self.config.get("timeout", 12))
        headers = {"User-Agent": self.config.get(
            "user_agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) NANDTrack/1.0",
        )}
        stamp = datetime.now(timezone.utc).replace(second=0, microsecond=0).isoformat()
        self.page_reads = []
        quotes: List[PriceQuote] = []
        failures = 0
        self.offline = False
        requested = False
        order = self._ordered(products)
        self.cursor = self.start_after
        self.visited = 0
        stop_reason = ""
        for p in order:
            sku = p["sku"]
            rule = self._rule_for(p)
            adapter = rule.get("adapter")
            adapter_rules: Optional[Dict] = None
            if adapter:
                try:
                    adapter_rules = self._adapter_rules(adapter)
                    if adapter_rules["country"] != _country(p):
                        raise scrape.RulesError(
                            f"{adapter} is in {countries.get(adapter_rules['country']).name}, "
                            f"and this product is from {countries.get(_country(p)).name}")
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
            if self.offline:                     # none of the others can be read either
                stop_reason = "nothing could be sent to the shop"
                break
            if quote is not None:
                quotes.append(quote)
            if not ok:
                failures += 1
            self.cursor, self.visited = sku, self.visited + 1

        self.remaining = len(order) - self.visited
        if self.remaining and (self.visited or not self.offline):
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
            self.offline = no_network(exc)         # said once, by the fetcher
            log.log(logging.DEBUG if self.offline else logging.WARNING,
                    "%s: could not fetch %s - %s", sku, url, exc)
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
            self.page_reads.append((p["id"], adapter_rules["retailer"], page.id, page.gtin,
                                    page.url))
            # Out-of-stock prices are recorded too, flagged: history keeps
            # them, "cheapest available" leaves them out.
            return (p["id"], stamp, page.price, adapter_rules["retailer"],
                    STOCK_FLAGS.get(page.stock), page.old_price), True

        price = self._extract(response.text, rule,
                              countries.get(_country(p)).currency.limit)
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
        return "product pages"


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


def apply_page_reads(db, reads: List[PageRead]) -> int:
    """Act on product pages read cleanly: each product is present (its absence
    count resets, its GTIN is kept), and one not yet tied to the shop's id is
    linked by it - merging the row a crawl made for it, if any. Returns links made."""
    links = 0
    for product_id, shop, shop_id, gtin, url in reads:
        db.page_seen(product_id, gtin)
        if not shop_id:
            continue
        row = db.product(product_id)
        if row is not None and (row["shop"], row["shop_id"]) != (shop, shop_id):
            db.link_shop_id(product_id, shop, shop_id, url)
            links += 1
    return links


def build_sources(use_live: bool, shops: Collection[str] = (),
                  covered_since: Optional[Dict[str, str]] = None) -> List[PriceSource]:
    """The live sources to poll - possibly none.

    use_live reads your sources.json; `shops` are the ones switched on, whose
    starred products get their pages read. Either one alone is enough."""
    if not (use_live or shops):
        return []
    http = HttpSource(use_config=use_live, watched_shops=shops, covered_since=covered_since)
    return [http] if http.available() else []
