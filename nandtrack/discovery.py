"""Crawling a shop's category listings to find what it sells, and at what price.

Feeds are data: the `discovery` section of the retailer's rules file names the
category paths, the page and in-stock URL parameters, and how to read a page's
page count. Which of the app's categories a tile belongs to is decided by
classify.py from its name alone - never from the feed it came from.

Two kinds of crawl, both stamped with their start time on every price they
record, so any two crawls can be compared product by product:

* daily  - the in-stock pass: each feed with the in-stock filter. A product
           seen there is in stock. One missing may only be out of stock, so
           its absence says nothing about whether the shop still lists it.
* weekly - the in-stock pass, then the full pass over every page. A product in
           the full pass but not the in-stock one is out of stock - recorded
           as such only if that feed's in-stock pass was read in full, unknown
           otherwise. Only a weekly crawl counts towards delisting.

A shop with no in-stock filter (no `in_stock_param`) has only the full pass:
its tiles must say what is in stock, every crawl is a daily one over every
page, and each counts towards delisting - so `delist_after` counts days there.

A crawl is resumable: its cursor is saved after every page, so a run that hits
its time budget, is cancelled, or dies with the app carries on where it
stopped. A crawl that cannot finish within `abandon_after_hours` of its stamp
is abandoned rather than mixing day-old and fresh prices under one stamp.

Every run says how it ended, in the log and in the crawl's report ("stops"):
done, abandoned, or paused - where, and why. A run that carries a crawl on says
so, and says when the run before it ended without a word: the app was closed
hard or the computer went off mid-crawl.

Delisting is the only destructive thing a crawl can do, so it is guarded: a
product's absence counts only when every feed's full pass in a crawl
was clean and sane - every page read, no page with more than `max_bad_tiles`
unreadable tiles, and at least `sane_share` of the products the last clean
read of that feed found. A broken selector or a half crawl therefore delists
nothing. A real shrink beyond that share is doubted once, then accepted when
the next crawl finds the same. Nor does absence count when a full pass met a
product on two pages: pages that overlap can also leave a product on neither
(the shop's default order did so every week until `sort_param`, 2026-12-19).
The in-stock pass never decides presence.

Selling out is learnt from absence too, at a shop whose rules give `max_sold_out`:
a product that counted as in stock and that a crawl no longer finds is marked out
of stock (Database.sold_out) - the stock alone, with no price, and no step towards
delisting. Any later reading that finds it in stock undoes it. One crawl is enough,
so the crawl must be complete, with no repeat on any list, and more missing than
`max_sold_out` of what was in stock, or `max_sold_out_category` of one category, is
taken for a changed page or a crawl gone wrong: then nothing is marked, and the log
says so. No second crawl overrules that, since a changed page would agree with itself;
Gjirafa50's weekly crawl still sees for itself what is out of stock, and Foleja's
tiles say so every day, which leaves what is gone from its lists to delisting.

How much went missing is in the log and in the report ("missing") after every
complete crawl, however little: the limits were set on few crawls, and this is what
they can be checked against. The report stays when the log has moved on.

After `delist_after` counted absences in a row a product is delisted; its
history stays, and seeing it again lists it again under the same row.

Products you had added by hand (sources.json, adapter pages) are linked by
the shop's own product id, which their product page carries, when that page is
read - not here, and never by name or URL, which a shop can reuse. A row a
crawl made first is merged into yours (Database.link_shop_id).
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from typing import Callable, Collection, Dict, List, Optional, Pattern, Sequence, Tuple
from urllib.parse import urlencode

from . import classify, countries, decisions, partnumbers, scrape
from .catalog import CATEGORIES
from .db import DELISTED, LISTED, SHIPPED, Database, iso, parse_iso, utcnow
from .db import IGNORED as IGNORED_VERDICT
from .net import no_network

log = logging.getLogger("nandtrack.discovery")

DAILY, WEEKLY = "daily", "weekly"
IN_STOCK, ALL = "in_stock", "all"
PASSES = {DAILY: (IN_STOCK,), WEEKLY: (IN_STOCK, ALL)}
FULL_ONLY = {DAILY: (ALL,)}              # a shop without an in-stock filter

DAILY_SPACING = timedelta(hours=20)
WEEKLY_SPACING = timedelta(days=7)

_FEW = 10                # products missing at once that are too few for a share to mean much
_EXAMPLES = 8            # names kept per reason in a report, for a reviewer


class DiscoveryRulesError(ValueError):
    """The `discovery` section of a rules file is malformed."""


# -- configuration ---------------------------------------------------------
@dataclass(frozen=True)
class Feed:
    name: str
    path: str


@dataclass(frozen=True)
class Config:
    shop: str
    base_url: str
    page_param: str
    in_stock_param: Optional[Tuple[str, str]]    # None: the shop has no such filter
    sort_param: Optional[Tuple[str, str]]
    total_pages: Pattern
    highest_page: bool               # the count is the highest match, not the first
    max_pages: int
    feeds: Tuple[Feed, ...]
    sane_share: float
    max_bad_tiles: float
    delist_after: int
    page_attempts: int
    abandon_after: timedelta
    delay: Tuple[float, float]
    max_sold_out: Optional[float] = None             # None: absence says nothing of stock
    max_sold_out_category: float = 1.0
    headers: Tuple[Tuple[str, str], ...] = ()        # sent with every request

    @property
    def passes(self) -> Dict[str, Tuple[str, ...]]:
        """Kind of crawl -> the passes it makes."""
        return PASSES if self.in_stock_param else FULL_ONLY


def config(rules: Dict) -> Config:
    """Read and check a retailer's `discovery` section."""
    d = rules.get("discovery")
    if not isinstance(d, dict):
        raise DiscoveryRulesError("the rules have no 'discovery' section")

    def number(key, low, high, kind=float):
        value = d.get(key)
        try:
            value = kind(value)
        except (TypeError, ValueError):
            raise DiscoveryRulesError(f"discovery.{key}: must be a number") from None
        if not low <= value <= high:
            raise DiscoveryRulesError(f"discovery.{key}: must be between {low} and {high}")
        return value

    feeds = d.get("feeds")
    if not isinstance(feeds, list) or not feeds:
        raise DiscoveryRulesError("discovery.feeds: needs at least one feed")
    parsed = []
    for i, f in enumerate(feeds):
        if not (isinstance(f, dict) and isinstance(f.get("name"), str) and f["name"]
                and isinstance(f.get("path"), str) and f["path"].strip("/")):
            raise DiscoveryRulesError(f"discovery.feeds[{i}]: needs a 'name' and a 'path'")
        parsed.append(Feed(f["name"], f["path"].lstrip("/")))
    if len({f.name for f in parsed}) != len(parsed):
        raise DiscoveryRulesError("discovery.feeds: feed names must be unique")
    stock = d.get("in_stock_param")
    if stock is None:
        if "stock" not in ((rules.get("listing") or {}).get("fields") or {}):
            raise DiscoveryRulesError("discovery.in_stock_param: without one, 'listing' needs "
                                      "a 'stock' field, or stock would never be known")
    elif not (isinstance(stock, list) and len(stock) == 2
              and all(isinstance(s, str) for s in stock)):
        raise DiscoveryRulesError("discovery.in_stock_param: must be [name, value]")
    sort = d.get("sort_param")
    if sort is not None and not (isinstance(sort, list) and len(sort) == 2
                                 and all(isinstance(s, str) for s in sort)):
        raise DiscoveryRulesError("discovery.sort_param: must be [name, value]")
    if not isinstance(d.get("page_param"), str) or not d["page_param"]:
        raise DiscoveryRulesError("discovery.page_param: must be a parameter name")
    try:
        pages = re.compile(d.get("total_pages") or "")
        if pages.groups != 1:
            raise re.error("needs exactly one group: the page count")
    except re.error as exc:
        raise DiscoveryRulesError(f"discovery.total_pages: bad regex: {exc}") from None
    if d.get("total_pages_match", "first") not in ("first", "highest"):
        raise DiscoveryRulesError("discovery.total_pages_match: must be 'first' or 'highest'")
    headers = rules.get("headers", {})
    if not (isinstance(headers, dict) and all(isinstance(v, str) for v in headers.values())):
        raise DiscoveryRulesError("headers: must be an object of name -> text")
    delay = rules.get("delay_seconds", 0)
    low, high = (delay if isinstance(delay, list) and len(delay) == 2 else (delay, delay))
    return Config(
        shop=rules["retailer"],
        base_url=rules.get("base_url", ""),
        page_param=d["page_param"],
        in_stock_param=(stock[0], stock[1]) if stock else None,
        sort_param=(sort[0], sort[1]) if sort else None,
        total_pages=pages,
        highest_page=d.get("total_pages_match") == "highest",
        max_pages=number("max_pages", 1, 10000, int),
        feeds=tuple(parsed),
        sane_share=number("sane_share", 0.0, 1.0),
        max_bad_tiles=number("max_bad_tiles", 0.0, 1.0),
        delist_after=number("delist_after", 1, 100, int),
        page_attempts=number("page_attempts", 1, 20, int),
        abandon_after=timedelta(hours=number("abandon_after_hours", 1, 72)),
        delay=(max(0.0, float(low)), max(float(low), float(high))),
        max_sold_out=(number("max_sold_out", 0.0, 1.0) if "max_sold_out" in d else None),
        max_sold_out_category=(number("max_sold_out_category", 0.0, 1.0)
                               if "max_sold_out_category" in d else 1.0),
        headers=tuple(headers.items()),
    )


def page_url(cfg: Config, feed: Feed, page: int, in_stock: bool) -> str:
    params = []
    if page > 1:
        params.append((cfg.page_param, str(page)))
    if in_stock and cfg.in_stock_param:
        params.append(cfg.in_stock_param)
    if cfg.sort_param:
        params.append(cfg.sort_param)
    url = cfg.base_url.rstrip("/") + "/" + feed.path
    return url + (("&" if "?" in url else "?") + urlencode(params) if params else "")


def read_total_pages(cfg: Config, html: bytes) -> Optional[int]:
    text = html.decode("utf-8", "replace") if isinstance(html, bytes) else html
    found = (int(m.group(1)) for m in cfg.total_pages.finditer(text))
    return max(found, default=None) if cfg.highest_page else next(found, None)


def due(db: Database, shop: str, now: Optional[datetime] = None,
        kinds: Collection[str] = (DAILY, WEEKLY)) -> Optional[str]:
    """Which of the shop's kinds of crawl to start now, if any."""
    now = now or utcnow()
    if db.running_crawl(shop):
        return None
    if WEEKLY in kinds:
        weekly = db.crawls(shop, kind=WEEKLY, state="done", limit=1)
        if not weekly or now - parse_iso(weekly[0]["stamp"]) >= WEEKLY_SPACING:
            return WEEKLY
    # Finished ones only: a crawl the PC was shut down on, abandoned since, read
    # little or nothing and must not put off the one that replaces it.
    last = db.crawls(shop, state="done", limit=1)
    if not last or now - parse_iso(last[0]["stamp"]) >= DAILY_SPACING:
        return DAILY
    return None


# -- running ---------------------------------------------------------------
OFFLINE = "nothing could be sent to the shop"      # why a run stopped, as recorded


@dataclass
class RunResult:
    crawl_id: int
    kind: str
    finished: bool               # the crawl is over (done or abandoned)
    complete: bool               # ... and every feed was read in full and sane
    requests: int                # made by this run
    stopped: str = ""            # why this run ended before the crawl did
    unreachable: bool = False    # ... because a page could not be fetched
    offline: bool = False        # ... because this computer has no connection
    waited_at: str = ""          # where an outage held it, until a page is read again
    abandoned: bool = False      # over without being done: it got too old
    report: Dict = field(default_factory=dict)


def _default_get(timeout: float = 20.0,
                 headers: Sequence[Tuple[str, str]] = ()) -> Callable[[str], bytes]:
    import requests
    session = requests.Session()
    session.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) NANDTrack/1.0"
    session.headers.update(headers)

    def get(url: str) -> bytes:
        response = session.get(url, timeout=timeout)
        response.raise_for_status()
        return response.content
    return get


def _default_wait(seconds: float, cancel: Optional[threading.Event]) -> bool:
    if cancel is not None:
        return not cancel.wait(seconds) if seconds > 0 else not cancel.is_set()
    if seconds > 0:
        time.sleep(seconds)
    return True


class Crawler:
    """Runs a shop's crawls against a database. Everything external is injected
    (page fetching, waiting, clocks), so a test can drive it with fake pages."""

    def __init__(self, db: Database, rules: Optional[Dict] = None, *,
                 retailer: str = "gjirafa50",
                 get: Optional[Callable[[str], bytes]] = None,
                 wait: Callable[[float, Optional[threading.Event]], bool] = _default_wait,
                 clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = utcnow,
                 rng: Optional[random.Random] = None,
                 shipped: Optional[decisions.Shipped] = None) -> None:
        self.db = db
        self._shipped = decisions.load() if shipped is None else shipped
        self.rules = rules if rules is not None else scrape.load_rules(retailer)
        self.cfg = config(self.rules)
        self.classifier = classify.build(self.rules, set(CATEGORIES))
        self._listings: Optional[partnumbers.Listings] = None
        self._get = get
        self._wait = wait
        self._clock = clock
        self._now = now
        self._rng = rng or random.Random()

    @property
    def shop(self) -> str:
        return self.cfg.shop

    def steps(self, kind: str) -> List[Tuple[str, Feed]]:
        return [(p, f) for p in self.cfg.passes[kind] for f in self.cfg.feeds]

    # -- lifecycle --------------------------------------------------------
    def start(self, kind: str) -> int:
        if kind not in self.cfg.passes:
            raise ValueError(f"{self.shop} has no {kind!r} crawl")
        running = self.db.running_crawl(self.shop)
        if running:
            raise RuntimeError(f"crawl {running['id']} is still running")
        cursor = {"step": 0, "page": 1, "pages": None, "attempts": 0, "seen": []}
        crawl_id = self.db.start_crawl(self.shop, kind, iso(self._now()), json.dumps(cursor))
        log.info("%s: %s crawl %d started (%d feed(s))", self.shop, kind, crawl_id,
                 len(self.cfg.feeds))
        return crawl_id

    def run(self, budget_seconds: Optional[float] = None,
            cancel: Optional[threading.Event] = None,
            on_page: Optional[Callable[[bool], None]] = None) -> Optional[RunResult]:
        """Carry the running crawl forward; None if no crawl is running.

        on_page, if given, is called after every page is recorded, with True
        when that page finished one list - the moment a category has new
        prices to show."""
        row = self.db.running_crawl(self.shop)
        if row is None:
            return None
        crawl_id, kind, stamp = int(row["id"]), row["kind"], row["stamp"]
        cursor = json.loads(row["cursor"] or "{}")
        report = json.loads(row["report"] or "{}")
        result = RunResult(crawl_id, kind, False, False, 0, report=report)

        if self._now() - parse_iso(stamp) >= self.cfg.abandon_after:
            log.warning("%s: crawl %d (%s, started %s) abandoned - it could not finish "
                        "within %s; nothing it missed counts as an absence",
                        self.shop, crawl_id, kind, stamp, self.cfg.abandon_after)
            self.db.end_crawl(crawl_id, "abandoned", False, iso(self._now()),
                              json.dumps(report))
            result.finished = result.abandoned = True
            return result

        steps = self.steps(kind)
        deadline = self._clock() + budget_seconds if budget_seconds else None
        started = self._clock()
        get = self._get or _default_get(headers=self.cfg.headers)
        stops = report.setdefault("stops", [])
        runs = report.get("runs")
        if report.get("requests"):                         # carried on, not new
            if runs is not None and len(stops) < runs:
                log.warning("%s: %s crawl %d - the run before this one ended without "
                            "saying how: NANDTrack was closed or the computer went off "
                            "mid-crawl", self.shop, kind, crawl_id)
            where = self._where(steps, cursor, report)
            if stops and stops[-1]["why"] == OFFLINE:      # said once it really does
                result.waited_at = where
            else:
                log.info("%s: %s crawl %d carried on at %s", self.shop, kind, crawl_id, where)
        report["runs"] = len(stops) + 1                    # one that ended unsaid: said now

        def save() -> None:
            report["seconds"] = round(report.get("seconds", 0) + self._clock() - save.mark, 1)
            save.mark = self._clock()
            self.db.save_crawl(crawl_id, json.dumps(cursor), json.dumps(report))
        save.mark = started

        def record_pause(why: str) -> None:
            where = self._where(steps, cursor, report)
            last = stops[-1] if stops else {}
            if why == OFFLINE and (last.get("where"), last.get("why")) == (where, why):
                last["until"] = iso(self._now())           # the same outage, a round later
                report["runs"] = len(stops)
            else:
                stops.append({"at": iso(self._now()), "where": where, "why": why})
            save()
            if why == OFFLINE and result.requests <= 1:
                return                                     # the fetcher says it, once
            log.info("%s: %s crawl %d paused at %s - %s; it carries on %s",
                     self.shop, kind, crawl_id, where, why,
                     "when it is back" if why == OFFLINE else "in the next round")

        try:
            return self._crawl(result, steps, cursor, report, stamp, deadline, get, cancel,
                               on_page, save, record_pause)
        except Exception as exc:
            try:
                record_pause(f"an error stopped it: {exc}")
            except Exception:                              # noqa: BLE001  the database itself
                pass
            raise

    def _where(self, steps, cursor: Dict, report: Dict) -> str:
        """The page a crawl is at, e.g. "in_stock/ram page 33 of 44"."""
        if cursor["step"] >= len(steps):
            return "the end"
        pass_, feed = steps[cursor["step"]]
        key = f"{pass_}/{feed.name}"
        pages = cursor.get("pages")
        return f"{key} page {cursor['page']}" + (f" of {pages}" if pages else "")

    def _crawl(self, result: "RunResult", steps, cursor: Dict, report: Dict, stamp: str,
               deadline, get, cancel, on_page, save, record_pause) -> "RunResult":
        crawl_id, kind = result.crawl_id, result.kind
        while cursor["step"] < len(steps):
            pass_, feed = steps[cursor["step"]]
            key = f"{pass_}/{feed.name}"
            entry = report.setdefault(key, _new_entry(key))
            step = cursor["step"]

            pause = self._rng.uniform(*self.cfg.delay) if result.requests else 0.0
            if deadline is not None and result.requests \
                    and self._clock() + pause >= deadline:
                result.stopped = "the run's time budget ran out"
                break
            if not self._wait(pause, cancel):
                result.stopped = "crawling was stopped"
                break

            url = page_url(self.cfg, feed, cursor["page"], pass_ == IN_STOCK)
            result.requests += 1
            report["requests"] = report.get("requests", 0) + 1
            try:
                html = get(url)
            except Exception as exc:                       # network, DNS, TLS, 404, ...
                if no_network(exc):                        # not the page's fault: no try used
                    report["requests"] -= 1                # it never left
                    result.stopped = OFFLINE
                    result.unreachable = result.offline = True
                    break
                cursor["attempts"] += 1
                log.warning("%s: could not fetch %s (attempt %d of %d) - %s", self.shop,
                            url, cursor["attempts"], self.cfg.page_attempts, exc)
                if cursor["attempts"] < self.cfg.page_attempts:
                    result.stopped = (f"the page could not be fetched (attempt "
                                      f"{cursor['attempts']} of {self.cfg.page_attempts}): "
                                      f"{type(exc).__name__}")
                    result.unreachable = True
                    break
                _fail(entry, f"page {cursor['page']}: not fetched - {exc}")
                self._next_page(cursor, entry)
                save()
                continue
            if result.waited_at:
                log.info("%s: %s crawl %d carried on at %s", self.shop, kind, crawl_id,
                         result.waited_at)
                result.waited_at = ""
            report["bytes"] = report.get("bytes", 0) + len(html)
            seen = set(cursor["seen"])
            self._read_page(html, url, pass_, feed, cursor, entry, seen, report, stamp)
            if cursor["step"] == step:                 # still on this feed: remember its ids
                cursor["seen"] = sorted(seen)
            save()
            if on_page is not None:
                on_page(cursor["step"] != step)

        if result.stopped:
            record_pause(result.stopped)
            return result

        # Every step done. Presence is judged on the full pass alone: stock swings,
        # so a short in-stock list says nothing about what is still listed.
        complete = all(report.get(f"{p}/{f.name}", {}).get("complete") for p, f in steps)
        full = ALL in self.cfg.passes[kind]
        presence = full and all(
            report.get(f"{ALL}/{f.name}", {}).get("complete") for f in self.cfg.feeds)
        repeats = sum(report.get(f"{ALL}/{f.name}", {}).get("repeats", 0)
                      for f in self.cfg.feeds)
        if presence and repeats:
            report["absent"] = None                       # not counted: see the docstring
            log.warning("%s: %s crawl %d met %d product(s) on two pages, so as many may "
                        "have been on none - no product's absence counts towards delisting",
                        self.shop, kind, crawl_id, repeats)
        elif full and not presence:
            report["absent"] = None                       # not counted: incomplete
            log.warning("%s: %s crawl %d did not read every listing in full - no product's "
                        "absence counts towards delisting", self.shop, kind, crawl_id)
        gone = self._sold_out(kind, crawl_id, steps, report, stamp, complete)
        report["seconds"] = round(report.get("seconds", 0) + self._clock() - save.mark, 1)
        if presence and not repeats:
            _, delisted = self.db.end_full_crawl(
                crawl_id, self.shop, stamp, self.cfg.delist_after, complete, iso(self._now()),
                report, gone)
            if delisted:
                log.info("%s: %d product(s) delisted after %d complete crawls without them",
                         self.shop, len(delisted), self.cfg.delist_after)
        else:
            self.db.end_crawl(crawl_id, "done", complete, iso(self._now()),
                              json.dumps(report), gone)
        paused = len(report.get("stops", []))
        log.info("%s: %s crawl %d done - %s; %d request(s), %.1f MB, %.0f s%s", self.shop,
                 kind, crawl_id, "complete" if complete else "INCOMPLETE",
                 report.get("requests", 0), report.get("bytes", 0) / 1e6,
                 report.get("seconds", 0),
                 "" if not paused else f", paused {paused} time(s) on the way")
        result.finished, result.complete = True, complete
        return result

    def _sold_out(self, kind: str, crawl_id: int, steps, report: Dict, stamp: str,
                  complete: bool) -> List[int]:
        """The products a complete crawl shows to have sold out: in stock until now,
        and not found by it. None if it can't be trusted that far; see the docstring.
        Says how many went missing either way."""
        if self.cfg.max_sold_out is None:
            return []
        if not complete:
            log.info("%s: %s crawl %d did not read every list in full, so the share of products "
                     "gone from stock is not known", self.shop, kind, crawl_id)
            return []
        report["sold_out"] = None                          # not applied, until it is
        lists = [report[f"{pass_}/{feed.name}"] for pass_, feed in steps]
        unread = {i for entry in lists for i in entry.get("unread", ())}
        had, gone = {}, {}
        for pid, category, shop_id, missing in self.db.in_stock_and_gone(self.shop, stamp):
            had[category] = had.get(category, 0) + 1
            if missing and shop_id not in unread:
                gone.setdefault(category, []).append(pid)
        ids = [pid for some in gone.values() for pid in some]
        total = sum(had.values())
        last = next((c for c in self.db.crawls(self.shop, state="done") if c["complete"]), None)
        hours = (round((parse_iso(stamp) - parse_iso(last["stamp"])).total_seconds() / 3600, 1)
                 if last else None)
        report["missing"] = {"products": len(ids), "of": total, "hours": hours,
                             "by_category": {c: [len(gone.get(c, ())), n]
                                             for c, n in sorted(had.items())}}
        repeats = sum(entry.get("repeats", 0) for entry in lists)
        why = ""
        if repeats:
            why = f"{repeats} came up on two pages, so as many may have been on none"
        elif "" in unread:
            why = "it met products it could not read"
        elif len(ids) >= _FEW and len(ids) > self.cfg.max_sold_out * total:
            why = (f"more than {self.cfg.max_sold_out:.0%} of what was in stock at once means "
                   "the shop's page changed or the crawl went wrong")
        else:
            for category, some in gone.items():
                if len(some) >= _FEW and len(some) > self.cfg.max_sold_out_category * had[category]:
                    why = (f"{len(some)} of them are among the {had[category]} in {category}, more "
                           f"than {self.cfg.max_sold_out_category:.0%} of a category at once")
        found = f"{self.shop}: {kind} crawl {crawl_id} did not find {_share(len(ids), total)} " \
                "product(s) that counted as in stock"
        if hours is not None:
            found += f", {hours:.0f} h after the last complete crawl"
        if ids:
            found += " - " + ", ".join(f"{category} {_share(len(some), had[category])}"
                                       for category, some in sorted(gone.items()))
        if why:
            if ids:
                log.warning("%s; their stock is left as it was - %s", found, why)
            else:                                          # nothing was held back
                log.info("%s", found)
            return []
        report["sold_out"] = len(ids)
        log.info("%s%s", found, "; marked out of stock" if ids else "")
        return ids

    # -- pages ------------------------------------------------------------
    def _read_page(self, html: bytes, url: str, pass_: str, feed: Feed, cursor: Dict,
                   entry: Dict, seen: set, report: Dict, stamp: str) -> None:
        page = cursor["page"]
        entry["fetched"] += 1
        total = read_total_pages(self.cfg, html)
        if total is None:
            _fail(entry, f"page {page}: no page count found")
            if cursor["pages"] is None:              # can't know how far to go
                entry["pages"] = None
                self._end_step(cursor, entry)
                return
        elif page > total >= 1 and cursor["pages"] is not None:
            # The listing shrank while we read it; this page is past its end.
            entry["pages"] = cursor["pages"] = page - 1
            entry["fetched"] -= 1
            self._end_step(cursor, entry)
            return
        else:
            if total > self.cfg.max_pages:
                _fail(entry, f"{total} pages is more than max_pages ({self.cfg.max_pages}); "
                             f"only the first {self.cfg.max_pages} are read")
                total = self.cfg.max_pages
            cursor["pages"] = entry["pages"] = total

        try:
            listing = scrape.parse_listing(html, self.rules, url)
        except Exception as exc:                           # noqa: BLE001
            log.exception("%s: %s could not be parsed", self.shop, url)
            listing = scrape.ListingPage(page=url)
            _fail(entry, f"page {page}: could not be parsed - {exc}")
        found = len(listing.tiles) + listing.excluded
        entry["tiles"] += len(listing.tiles)
        entry["excluded"] += listing.excluded
        if listing.unread:
            entry.setdefault("unread", []).extend(listing.unread)
        if not listing.tiles and not listing.excluded or \
                found and listing.excluded / found > self.cfg.max_bad_tiles:
            _fail(entry, f"page {page}: {len(listing.tiles)} readable tile(s) of {found}")

        by_pass = self._stock_for(pass_, feed, report)
        rows = []
        for tile in listing.tiles:
            if not tile.id:
                continue
            if tile.id in seen:                       # on an earlier page too
                entry["repeats"] = entry.get("repeats", 0) + 1
                continue
            seen.add(tile.id)
            entry["unique"] += 1
            pid = self._place(tile, entry, stamp, feed)
            if pid is not None:
                said = scrape.STOCK_FLAGS.get(tile.stock)        # the tile's own word first
                stock = by_pass if said is None else said
                rows.append((pid, stamp, tile.price, self.shop, stock, tile.old_price))
        self.db.insert_prices(rows)
        entry["recorded"] += len(rows)
        self._next_page(cursor, entry)

    def _stock_for(self, pass_: str, feed: Feed, report: Dict) -> Optional[bool]:
        """In-stock pass: in stock. Full pass: rows already written by the in-stock
        pass win (same stamp), so what is left is out of stock - if that feed's
        in-stock pass saw everything; otherwise nobody knows (as at a shop with
        no in-stock pass, when a tile doesn't say)."""
        if pass_ == IN_STOCK:
            return True
        return False if report.get(f"{IN_STOCK}/{feed.name}", {}).get("complete") else None

    def _next_page(self, cursor: Dict, entry: Dict) -> None:
        cursor["attempts"] = 0
        if cursor["pages"] is None or cursor["page"] >= cursor["pages"]:
            self._end_step(cursor, entry)
        else:
            cursor["page"] += 1

    def _end_step(self, cursor: Dict, entry: Dict) -> None:
        entry["complete"] = self._judge(entry)
        log.info("%s: %s - %s", self.shop, entry["key"], summary({entry["key"]: entry}))
        cursor.update(step=cursor["step"] + 1, page=1, pages=None, attempts=0, seen=[])

    def _judge(self, entry: Dict) -> bool:
        """Clean (every page fetched and readable) and not far short of the last
        clean read. Comparing with the last *clean* read, trusted or not, means a
        real shrink is doubted once and accepted when the next crawl agrees,
        while a broken page is never clean and never becomes the yardstick."""
        entry["clean"] = not entry["failures"] and entry["pages"] is not None \
            and entry["fetched"] >= entry["pages"]
        if not entry["clean"]:
            return False
        previous = self._previous_unique(entry["key"])
        if previous and entry["unique"] < self.cfg.sane_share * previous:
            entry["short"] = previous
            log.warning("%s: %s found %d products where the last clean read found %d; "
                        "not trusted until a later crawl agrees", self.shop, entry["key"],
                        entry["unique"], previous)
            return False
        return True

    def _previous_unique(self, key: str) -> Optional[int]:
        for crawl in self.db.crawls(self.shop, state="done", limit=60):
            past = json.loads(crawl["report"] or "{}").get(key)
            if past and past.get("clean"):
                return int(past["unique"])
        return None

    # -- products ---------------------------------------------------------
    def _place(self, tile: scrape.ListingTile, entry: Dict, stamp: str,
               feed: Feed) -> Optional[int]:
        """The product a tile is, created or linked if need be; None if ignored."""
        if self._listings is None:
            self._listings = partnumbers.of(
                self.db, self.classifier, countries.of_shop(self.shop) or countries.first())
        existing = self.db.shop_product(self.shop, tile.id)
        # A decision that ships with the app comes before the rules. Your own comes before
        # both: _refresh changes nothing you decided.
        decided = self._shipped.get(self.shop, tile.id, tile.name)
        verdict = decisions.verdict(decided) if decided else \
            self._listings.classify(tile.name, existing["id"] if existing else None)
        _count(entry, verdict, tile.name)
        if existing is not None:
            self._refresh(existing, tile, verdict, decided, stamp, feed)
            return int(existing["id"])
        if not verdict.tracked and not decided:
            return None
        category = verdict.category if verdict.status == classify.CLASSIFIED \
            else classify.UNCLASSIFIED_CATEGORY
        a = self.classifier.attributes(tile.name, verdict.category)
        entry["new"] += 1
        pid = self.db.add_discovered({
            "shop": self.shop, "shop_id": tile.id, "sku": f"{self.shop}:{tile.id}",
            "name": classify.normalise(tile.name), "url": tile.url, "category": category,
            "brand": a.brand, "capacity_gb": a.capacity_gb, "form_factor": a.form_factor,
            "interface": a.interface or a.model, "seen": stamp,
            "review_reason": None if verdict.status == classify.CLASSIFIED else verdict.reason,
            **(decisions.fields(decided, tile.name) if decided else {}),
        })
        self._listings.add(pid, tile.name, decided)
        return pid

    def _refresh(self, row, tile: scrape.ListingTile, verdict: classify.Classification,
                 decided: Optional[str], stamp: str, feed: Feed) -> None:
        name = classify.normalise(tile.name)
        fields: Dict = {"last_seen": stamp, "missed_crawls": 0}
        if row["status"] == DELISTED:
            fields["status"] = LISTED
            log.info("%s: %r is listed again", self.shop, name)
        if name != row["name"] and not row["custom"]:
            fields["name"] = name
        if tile.url != row["url"]:
            fields["url"] = tile.url
        if row["capacity_gb"] is None and not row["custom"]:
            capacity = classify.specs(name, row["category"]).capacity_gb
            if capacity:                             # an older version could not read it
                fields["capacity_gb"] = capacity
        current = row["category"]
        # A shipped decision that no longer fits: the shop gave its number to something
        # else, or a newer version dropped it. The rules take over.
        lapsed = row["decided_by"] == SHIPPED and not decided
        if decided:
            what = decisions.effect(row, decided)
            if what:
                fields.update(decisions.fields(decided, name))
                self._listings.add(int(row["id"]), name, decided)
            if what == decisions.CORRECTED:
                decisions.log_correction(row, decided)
            if what in (decisions.SETTLED, decisions.CORRECTED):
                self.db.note_shipped(what == decisions.SETTLED, what == decisions.CORRECTED)
        elif row["reviewed"] and not lapsed:
            pass    # your verdict (a category, or set aside) stands; so does being sent to review
        elif current == classify.UNCLASSIFIED_CATEGORY or lapsed:
            if lapsed:
                log.info("%s: the shipped decision on %r does not cover %r; the rules place it",
                         self.shop, row["decided_name"], name)
                fields.update(category=classify.UNCLASSIFIED_CATEGORY, reviewed=None,
                              decided_by=None, decided_name=None, capacity_gb=None,
                              form_factor="", interface="")
                self._listings.add(int(row["id"]), name)
            if verdict.status == classify.CLASSIFIED:
                a = self.classifier.attributes(tile.name, verdict.category)
                fields.update(category=verdict.category, review_reason=None, brand=a.brand,
                              capacity_gb=a.capacity_gb, form_factor=a.form_factor,
                              interface=a.interface or a.model)
                log.info("%s: %r now classifies as %s", self.shop, name, verdict.category)
            elif verdict.status == classify.IGNORED:
                # The rules now say what it is, and it isn't ours: off the review list.
                fields.update(reviewed=IGNORED_VERDICT,
                              review_reason=f"set aside by the rules: {verdict.reason}")
                log.info("%s: %r set aside - %s", self.shop, name, verdict.reason)
            elif verdict.reason != row["review_reason"]:
                fields["review_reason"] = verdict.reason
        elif verdict.category != current and not row["custom"]:
            # A category is fixed once given; a different verdict is reported, not applied.
            log.info("%s: %r (in %s, seen in the %s feed) would now be %s - %s; "
                     "left in %s", self.shop, name, current, feed.name,
                     verdict.category or verdict.status, verdict.reason or "", current)
        self.db.update_discovered(int(row["id"]), fields)


def _new_entry(key: str) -> Dict:
    return {"key": key, "pages": None, "fetched": 0, "tiles": 0, "excluded": 0, "unique": 0,
            "recorded": 0, "new": 0, "classified": {}, "unclassified": 0,
            "ignored": {}, "examples": {}, "failures": [], "complete": False}


def _fail(entry: Dict, text: str) -> None:
    entry["failures"].append(text)
    log.error("discovery: %s", text)


def _count(entry: Dict, verdict: classify.Classification, name: str) -> None:
    if verdict.status == classify.CLASSIFIED:
        bucket = entry["classified"]
        bucket[verdict.category] = bucket.get(verdict.category, 0) + 1
        return
    if verdict.status == classify.IGNORED:
        entry["ignored"][verdict.reason] = entry["ignored"].get(verdict.reason, 0) + 1
        label = f"ignored: {verdict.reason}"
    else:
        entry["unclassified"] += 1
        label = f"unclassified: {verdict.reason}"
    examples = entry["examples"].setdefault(label, [])
    if len(examples) < _EXAMPLES:
        examples.append(classify.normalise(name))


def _share(part: int, whole: int) -> str:
    return f"{part:,} of {whole:,} ({part / whole if whole else 0:.1%})"


def summary(report: Dict) -> str:
    """A crawl report in a few lines, for the log and the status bar."""
    lines = []
    for key, e in report.items():
        if not isinstance(e, dict) or "unique" not in e:
            continue
        ignored = sum(e["ignored"].values())
        placed = ", ".join(f"{k} {v}" for k, v in sorted(e["classified"].items()))
        lines.append(f"{key}: {e['fetched']}/{e['pages']} pages, {e['unique']} products "
                     f"({placed or 'none placed'}; {e['unclassified']} unclassified, "
                     f"{ignored} ignored){'' if e['complete'] else ' - INCOMPLETE'}")
    return "\n".join(lines)


def covered_since(db: Database, shop: str) -> Optional[str]:
    """Stamp of the latest finished crawl. A product whose last_seen is at or
    after it was priced by that crawl, so its own page need not be polled."""
    rows = db.crawls(shop, state="done", limit=1)
    return rows[0]["stamp"] if rows else None


def delisting_paused(db: Database, shop: str) -> Tuple[int, str]:
    """(How many of the shop's latest full crawls in a row counted no absences,
    what kept the last one from it); (0, "") when the last one counted them. While
    this goes on, nothing the shop stops selling is ever delisted. The shop's first full
    crawl isn't among them: nothing was known before it, so nothing could be missing."""
    crawls = db.crawls(shop, state="done", limit=60)
    reports = [json.loads(crawl["report"] or "{}") for crawl in crawls]
    full = [r for r in reports if any(k.startswith(f"{ALL}/") for k in r)]   # newest first
    if len(crawls) < 60:
        full = full[:-1]
    count, why = 0, ""
    for report in full:
        if "absent" not in report:
            continue                                       # from before absences were counted
        if report["absent"] is not None:
            break
        count += 1
        if not why:
            lists = [e for k, e in report.items() if k.startswith(f"{ALL}/")]
            repeats = sum(e.get("repeats", 0) for e in lists)
            why = ("didn't get through every list"
                   if not all(e.get("complete") for e in lists) else
                   f"met {repeats} product{'s' if repeats != 1 else ''} on two pages and may "
                   "have missed others")
    return count, why


def run_due(db: Database, *, budget_seconds: Optional[float] = None,
            cancel: Optional[threading.Event] = None, force: bool = False,
            crawler: Optional[Crawler] = None, now: Optional[datetime] = None,
            on_page: Optional[Callable[[bool], None]] = None) -> Optional[RunResult]:
    """One step of the schedule: carry a running crawl on, or start the one that
    is due (with force, a daily one when nothing is due), then run it within the
    budget. A crawl too old to carry on is replaced at once, not a round later.
    None when there was nothing to do."""
    crawler = crawler or Crawler(db)
    result = None
    if db.running_crawl(crawler.shop) is not None:
        result = crawler.run(budget_seconds=budget_seconds, cancel=cancel, on_page=on_page)
        if result is None or not result.abandoned:
            return result
    kind = due(db, crawler.shop, now, crawler.cfg.passes) or (DAILY if force else None)
    if kind is None:
        return result
    crawler.start(kind)
    return crawler.run(budget_seconds=budget_seconds, cancel=cancel, on_page=on_page)


def run_shops(db: Database, shops: Sequence[str], *, budget_seconds: Optional[float] = None,
              cancel: Optional[threading.Event] = None, force: Collection[str] = (),
              make: Callable[..., Crawler] = Crawler,
              on_page: Optional[Callable[[Crawler, bool], None]] = None,
              clock: Callable[[], float] = time.monotonic
              ) -> List[Tuple[str, Optional[Crawler], Optional[RunResult]]]:
    """One step of every shop's schedule, one shop after another within one
    budget. A crawl already running is carried on before another shop's starts;
    otherwise the given order holds. A shop that can't be reached or fails
    doesn't hold the others up. `force` names shops to crawl even if nothing is
    due. Returns (shop, crawler, result) for each shop
    that had something to do; a crawl that raised has no result."""
    started = clock()
    out: List[Tuple[str, Optional[Crawler], Optional[RunResult]]] = []
    for shop in sorted(shops, key=lambda s: db.running_crawl(s) is None):
        left = None if budget_seconds is None else budget_seconds - (clock() - started)
        if out and left is not None and left <= 0 or cancel is not None and cancel.is_set():
            break
        crawler = None
        try:
            crawler = make(db, retailer=shop)
            result = run_due(db, budget_seconds=left, cancel=cancel, force=shop in force,
                             crawler=crawler,
                             on_page=on_page and partial(on_page, crawler))
        except Exception:                                  # noqa: BLE001
            log.exception("%s: the crawl could not run", shop)
            out.append((shop, crawler, None))
            continue
        if result is None:
            continue
        out.append((shop, crawler, result))
        if not result.finished and not result.unreachable:
            break                                          # out of time, or stopped
    return out


# What a feed holds, in words, for progress lines; a feed not here shows its name.
FEED_WORDS = {"ram": "memory", "laptop": "laptop memory", "gpu": "graphics cards", "disk": "drives"}


def progress(db: Database, crawler: "Crawler") -> str:
    """Where a running crawl is, else '': 'weekly crawl: drives in stock, page
    4 of 9 (list 3 of 6)'."""
    row = db.running_crawl(crawler.shop)
    if row is None:
        return ""
    cursor = json.loads(row["cursor"] or "{}")
    steps = crawler.steps(row["kind"])
    step = min(cursor.get("step", 0), len(steps) - 1)
    pass_, feed = steps[step]
    what = FEED_WORDS.get(feed.name, feed.name) + (", in stock" if pass_ == IN_STOCK
                                                    else ", everything listed")
    page = f"page {cursor.get('page', 1)}" + (f" of {cursor['pages']}" if cursor.get("pages")
                                              else "")
    return f"{row['kind']} crawl: {what}, {page} (list {step + 1} of {len(steps)})"
