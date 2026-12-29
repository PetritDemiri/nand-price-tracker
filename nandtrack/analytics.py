"""The numbers the views show. Every one comes from a price a shop reported.

Products: the latest price, and changes measured from one real price to
another. A product with no price yet shows none; nothing stands in for it.

Categories: a real index of what is in stock, chained from one complete crawl to
the next (see chain_index). Hundreds of mixed products make an average price meaningless,
and one that rises because the shop started listing 4 TB drives is not a
price rise; matched pairs of the same products are.

One country at a time: every figure asks which, and reads nothing of another's
(countries.py). Prices of two never meet, being in two currencies.

Monthly prices from outside (market.py) appear only as context: drawn dashed,
rebased to the month the real index starts, and never used in a figure.
"""

from __future__ import annotations

import logging
import math
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import classify, countries, market, marketdata
from .catalog import CATEGORIES, CATEGORY_ORDER
from .db import Database, parse_iso
from .parts import Parts, whole

log = logging.getLogger("nandtrack.analytics")

# A "7-day change" needs a reading from roughly a week ago: anything reported
# between 7 and 10.5 days back counts, nothing older pretends to be a week.
WINDOW_SLACK = 1.5

# Fewer matched products than this between two crawls and the index leaves a
# gap rather than let a handful of parts speak for a category.
MIN_MATCHED = 10

# Stored index links were made by this rule. Change how chain_index works and
# change the number: the links made the old way are then worked out again.
INDEX_RULE = f"2, in stock only, at least {MIN_MATCHED} matched"


def index_rule() -> str:
    """INDEX_RULE, and where a country asks for another number of products (countries.json)."""
    return INDEX_RULE + "".join(
        f", {countries.get(c).min_matched} in {c}" for c in countries.every()
        if countries.get(c).min_matched != MIN_MATCHED)


# Combining shops: how long one can go unheard while others report and still
# count, and how far apart two shops' crawls can be and still be one reading.
FOLLOWED_FOR = timedelta(days=7)
ONE_ROUND = timedelta(hours=6)

# "Back in stock this week": away for two days, to the nearest day, as a daily crawl runs
# at another hour each day. Missing from one alone is 20 to 30 hours, from two 40 or more.
BACK_WITHIN = timedelta(days=7)
AWAY_FOR = timedelta(days=1.5)


def pct(new: Optional[float], old: Optional[float]) -> Optional[float]:
    if not new or not old:
        return None
    return (new - old) / old * 100.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _window(days: int) -> Tuple[str, str]:
    end = _now()
    return ((end - timedelta(days=days * WINDOW_SLACK)).isoformat(),
            (end - timedelta(days=days)).isoformat())


def _noon(day) -> datetime:
    return datetime.combine(day, time(12, 0), tzinfo=timezone.utc)


# -- products -----------------------------------------------------------------
@dataclass
class ProductStat:
    id: int
    sku: str
    name: str
    category: str
    brand: str
    capacity_gb: Optional[int]
    form_factor: str
    interface: str
    watched: bool
    current: Optional[float]         # latest real price; None until a shop reports one
    updated: Optional[datetime]      # when that price was reported
    first: Optional[float]           # the first price reported for it
    first_seen: Optional[datetime]
    since_first: Optional[float]     # % from the first price to the latest
    week: Optional[float]            # % over 7 days; None unless it was in stock both times
    peak: Optional[float]            # highest and lowest price ever reported
    trough: Optional[float]
    in_stock: Optional[bool] = None  # latest real stock reading; None = never reported
    week_ago: Optional[float] = None         # the price about a week ago, if there is one ...
    week_ago_stock: Optional[bool] = None    # ... and whether it was in stock; None: not known
    status: str = "listed"
    shop: str = ""                   # the shop's key; "" for one you added by hand
    custom: bool = False             # you added it yourself
    country: str = ""                # whose currency its prices are in

    @property
    def listed(self) -> bool:
        return self.status != "delisted"

    @property
    def out_of_stock(self) -> bool:
        """The shop said so at the last check. A source that never reports stock
        leaves it unknown, which is not this."""
        return self.in_stock is False

    @property
    def available(self) -> bool:
        """A price that is not known to be out of stock, from a product the
        shop still lists."""
        return self.current is not None and not self.out_of_stock and self.listed

    @property
    def per_gb(self) -> Optional[float]:
        if self.current and self.capacity_gb:
            return self.current / self.capacity_gb
        return None


def product_stats(db: Database, country: str, category: Optional[str] = None,
                  watched_only: bool = False,
                  include_delisted: bool = False) -> List[ProductStat]:
    return whole(product_stats_in_parts(db, country, category, watched_only, include_delisted))


def product_stats_in_parts(db: Database, country: str, category: Optional[str] = None,
                           watched_only: bool = False,
                           include_delisted: bool = False) -> Parts[List[ProductStat]]:
    rows = db.products(country, category=category, watched_only=watched_only,
                       include_delisted=include_delisted, with_prices=True)
    yield
    week_then = db.price_between_map(*_window(7))
    yield
    moments: Dict[str, datetime] = {}        # a crawl's products share its stamp

    def moment(ts: Optional[str]) -> Optional[datetime]:
        if ts and ts not in moments:
            moments[ts] = parse_iso(ts)
        return moments.get(ts)

    stats: List[ProductStat] = []
    for (pid, sku, name, kind, brand, capacity_gb, form_factor, interface, watched, status,
         shop, custom, last_ts, current, first_ts, first, in_stock, stock_ts, low, high) in rows:
        if len(stats) % 500 == 499:
            yield
        then, was_in_stock = week_then.get(pid, (None, None))
        # As in the index, only from one price in stock to another. stock_ts: a price whose
        # stock isn't known, or that sold out since, is not in stock.
        both = was_in_stock and in_stock and stock_ts == last_ts
        stats.append(ProductStat(
            id=pid,
            sku=sku,
            name=name,
            category=kind,
            brand=brand,
            capacity_gb=capacity_gb,
            form_factor=form_factor or "",
            interface=interface or "",
            watched=bool(watched),
            current=current,
            updated=moment(last_ts),
            first=first,
            first_seen=moment(first_ts),
            since_first=pct(current, first) if first_ts != last_ts else None,
            week=pct(current, then) if both else None,
            week_ago=then,
            week_ago_stock=was_in_stock,
            peak=high,
            trough=low,
            in_stock=None if in_stock is None else bool(in_stock),
            status=status or "listed",
            shop=shop or "",
            custom=bool(custom),
            country=country,
        ))
    return stats


def cheapest_available(stats: Iterable[ProductStat]) -> Optional[ProductStat]:
    """Lowest price at any shop that is not known to be out of stock, of products from
    one country. A price
    from a source that does not report stock counts. A shop last heard from more
    than FOLLOWED_FOR before another - switched off, say - is left out: what it
    once asked is not what you can pay now."""
    stats = [s for s in stats if s.current]
    heard: Dict[str, datetime] = {}
    for s in stats:
        if s.shop and s.updated:
            heard[s.shop] = max(s.updated, heard.get(s.shop, s.updated))
    latest = max(heard.values(), default=None)
    silent = {shop for shop, when in heard.items() if latest - when > FOLLOWED_FOR}
    buyable = [s for s in stats if s.available and s.shop not in silent]
    return min(buyable, key=lambda s: s.current) if buyable else None


# -- the real index -------------------------------------------------------------
@dataclass
class IndexPoint:
    when: datetime
    value: float                     # 100 = the first crawl it could be measured on
    matched: int                     # products priced in both crawls of the link


Snapshot = Tuple[datetime, Dict[int, float]]


Seen = Dict[int, Tuple[float, float]]        # product -> (price, the index at the time)


def chain_index(snapshots: Iterable[Snapshot], min_matched: int = MIN_MATCHED,
                seen: Optional[Seen] = None, value: float = 100.0) -> List[IndexPoint]:
    """A chained geometric-mean (Jevons) index over successive snapshots of what
    was in stock.

    Each link takes the products priced now and in any snapshot counted before,
    and moves the index by the geometric mean of their price ratios. One that was
    there last time is compared with that price. One that comes back is compared
    with its last price moved along with the index since: the others' moves while
    it was away are in the index already, and its whole change would count them
    twice. A product that appears or disappears changes nothing: only like is
    compared with like, and a 4 TB drive never averages against a 256 GB one.

    The index starts at 100 on the first snapshot with at least `min_matched`
    products; one with fewer than that to compare is a gap, and the next is
    compared across it. To carry an index on, give what it has `seen`, which is
    kept up to date here, and the value of its last point.
    """
    seen = {} if seen is None else seen
    out: List[IndexPoint] = []
    for when, prices in snapshots:
        prices = {pid: p for pid, p in prices.items() if p and p > 0}
        matched = prices.keys() & seen.keys() if seen else prices.keys()
        if len(matched) < min_matched:
            continue
        if seen:
            # fsum: the same to the last digit in whatever order the products come.
            value *= math.exp(math.fsum(
                math.log(prices[pid] / seen[pid][0]) - math.log(value / seen[pid][1])
                for pid in matched) / len(matched))
        out.append(IndexPoint(when, value, len(matched)))
        seen.update((pid, (p, value)) for pid, p in prices.items())
    return out


Link = Tuple[str, Optional[float], int]      # stamp, value (None: not counted), matched


def all_shop_indexes(db: Database, country: str) -> Dict[str, Dict[str, List[IndexPoint]]]:
    """category -> {shop: its own index} for a country's shops, from each one's complete
    crawls alone, oldest first. Shops whose index hasn't started are left out.

    Only what was in stock counts, as the index is of what people can pay: the page
    of a product that sold out can keep an old price for months. Not known to be in
    stock is not in stock.

    The links are kept in the database, so only crawls finished since the last
    time are read. What could change a link - a price, a product's category -
    deletes it there, from that moment on (see db.DERIVED).
    """
    least = countries.get(country).min_matched
    crawls, links = _crawls_and_links(db, country)
    if _unlinked(crawls, links):
        try:
            with db.index_update(index_rule()) as store:
                crawls, links = _crawls_and_links(db, country)
                _extend(db, crawls, links, store, least)
        except sqlite3.OperationalError as exc:      # busy, or the disk is full
            log.warning("could not store the index (%s); worked out for now only", exc)
            crawls, links = _crawls_and_links(db, country)
            _extend(db, crawls, links, lambda *links: None, least)
    when = {stamp: parse_iso(stamp) for stamps in crawls.values() for stamp in stamps}
    out: Dict[str, Dict[str, List[IndexPoint]]] = {key: {} for key in CATEGORY_ORDER}
    for shop in crawls:
        for category in CATEGORY_ORDER:
            points = [IndexPoint(when[stamp], value, matched)
                      for stamp, value, matched in links[shop, category] if value is not None]
            if points:
                out[category][shop] = points
    return out


def link_in_parts(db: Database, country: str) -> Parts[None]:
    """Store the links all_shop_indexes would find missing, one shop's category at a time, so
    that it has nothing left to do. Each is read and stored in one go, like there. If the
    database can't be written to, it is left to all_shop_indexes, which can do without."""
    least = countries.get(country).min_matched
    for one in _unlinked(*_crawls_and_links(db, country)):
        yield
        try:
            with db.index_update(index_rule()) as store:
                crawls, links = _crawls_and_links(db, country)
                if one in links:
                    _extend(db, crawls, {one: links[one]}, store, least)
        except sqlite3.OperationalError:
            return


def _crawls_and_links(db: Database, country: str
                      ) -> Tuple[Dict[str, List[str]], Dict[Tuple[str, str], List[Link]]]:
    """Each shop's complete crawls, and the links already made from them."""
    crawls: Dict[str, List[str]] = {}
    for shop, stamp in db.complete_crawls(country):
        mine = crawls.setdefault(shop, [])
        if stamp not in mine[-1:]:
            mine.append(stamp)
    links: Dict[Tuple[str, str], List[Link]] = {
        (shop, category): [] for shop in crawls for category in CATEGORY_ORDER}
    for shop, category, *link in db.index_links(index_rule()):
        if (shop, category) in links:
            links[shop, category].append(tuple(link))
    return crawls, links


def _unlinked(crawls: Dict[str, List[str]], links: Dict[Tuple[str, str], List[Link]]
              ) -> Dict[Tuple[str, str], int]:
    """(shop, category) -> its first crawl without a link, for those that have one."""
    out = {}
    for (shop, category), mine in links.items():
        have = [stamp for stamp, _, _ in mine]
        if have != crawls[shop]:
            out[shop, category] = next((i for i, (a, b) in enumerate(zip(have, crawls[shop]))
                                        if a != b), min(len(have), len(crawls[shop])))
    return out


def _extend(db: Database, crawls: Dict[str, List[str]],
            links: Dict[Tuple[str, str], List[Link]], store: Callable,
            min_matched: int) -> None:
    """Add the missing links, in `links` and through `store`, carrying each index
    on from its last point."""
    missing = _unlinked(crawls, links)
    for shop, stamps in crawls.items():
        todo = {category: at for (s, category), at in missing.items() if s == shop}
        last: Dict[str, Tuple[Seen, float]] = {}
        for category, at in todo.items():
            del links[shop, category][at:]
            values = {stamp: value for stamp, value, _ in links[shop, category]
                      if value is not None}
            last[category] = ({pid: (price, values[stamp]) for pid, stamp, price in
                               db.last_in_stock_prices(shop, category, max(values))}
                              if values else {}, values[max(values)] if values else 100.0)
        for i in range(min(todo.values(), default=len(stamps)), len(stamps)):
            found = db.crawl_prices(shop, stamps[i], [c for c, at in todo.items() if at <= i])
            for category, prices in found.items():
                seen, value = last[category]
                link: Link = (stamps[i], None, 0)
                for point in chain_index([(parse_iso(stamps[i]), prices)], min_matched,
                                         seen=seen, value=value):
                    last[category] = (seen, point.value)
                    link = (stamps[i], point.value, point.matched)
                links[shop, category].append(link)
        for category, at in todo.items():
            store(shop, category, stamps[at - 1] if at else "", links[shop, category][at:])


def shop_indexes(db: Database, country: str, category: str) -> Dict[str, List[IndexPoint]]:
    """Each shop's own index for one category."""
    return all_shop_indexes(db, country)[category]


def combine_indexes(by_shop: Dict[str, List[IndexPoint]]) -> List[IndexPoint]:
    """One index from several shops', each weighing the same however many
    products it lists.

    Every shop's move is applied when its crawl reports it, at 1/n of its size
    for n shops being followed. So a shop that misses a day counts as unmoved
    until its next crawl, which then brings the whole move: skipping it and
    averaging only who reported would count a catch-up move on top of the
    others' daily ones. A shop joins without moving the index. One not heard
    from for FOLLOWED_FOR while others were stops counting, and joins afresh if
    it comes back. Crawls of different shops within ONE_ROUND make one point.
    With a single shop the result is that shop's index, unchanged.
    """
    if len(by_shop) <= 1:
        return list(next(iter(by_shop.values()), []))
    events = sorted(((p.when, shop, p) for shop, points in by_shop.items() for p in points),
                    key=lambda e: (e[0], e[1]))
    out: List[IndexPoint] = []
    last: Dict[str, IndexPoint] = {}          # each followed shop's latest point
    value = 100.0
    earlier = 0                               # events[:earlier] are of past rounds
    opened: Optional[datetime] = None         # when the current point began
    in_point: set = set()
    for when, shop, point in events:
        # Judged on past rounds: after weeks with the app closed, the first shop
        # to report must not make the others, minutes behind it, look gone.
        while events[earlier][0] < when - ONE_ROUND:
            earlier += 1
        if earlier:
            heard = events[earlier - 1][0]
            last = {s: p for s, p in last.items() if heard - p.when <= FOLLOWED_FOR}
        before = last.get(shop)
        last[shop] = point
        if before is not None:
            value *= (point.value / before.value) ** (1.0 / len(last))
        if opened is not None and shop not in in_point and when - opened <= ONE_ROUND:
            out[-1] = IndexPoint(when, value, out[-1].matched + point.matched)
            in_point.add(shop)
        else:
            out.append(IndexPoint(when, value, point.matched))
            opened, in_point = when, {shop}
    return out


def real_index(db: Database, country: str, category: str) -> List[IndexPoint]:
    """The category's index across every shop crawled in the country."""
    return combine_indexes(shop_indexes(db, country, category))


def index_change(points: Sequence[IndexPoint], days: int) -> Optional[float]:
    """% change from the point about `days` before the latest one (within the
    usual slack) to the latest; None when the index doesn't reach that far."""
    if len(points) < 2:
        return None
    last = points[-1]
    oldest = last.when - timedelta(days=days * WINDOW_SLACK)
    newest = last.when - timedelta(days=days)
    earlier = [p for p in points if oldest <= p.when <= newest]
    return pct(last.value, earlier[-1].value) if earlier else None


def generation_shares(stats: Sequence["ProductStat"]) -> Dict[str, float]:
    """What share of the listings is each memory generation. Out of all of them: a
    name that doesn't say leaves the shares short of 1."""
    counts = {g: sum(s.interface.startswith(g) for s in stats) for g in ("DDR5", "DDR4")}
    return {g: n / len(stats) for g, n in counts.items()} if stats else {}


def monthly_context(holds: str, rebase_on: Optional[datetime] = None
                    ) -> List[Tuple[datetime, float]]:
    """A series of outside prices, one point a month, as 100 in the month the
    real index starts - or in the last month there is, when they don't reach it.
    Empty when there are none. A price is for its whole month, so it stands in
    the middle of it. Context for the chart; never a figure."""
    months = market.monthly(holds)
    if not months:
        return []
    start = (rebase_on or _now()).date()
    base = [value for month, value in months if month <= start] or [months[0][1]]
    return [(_noon(month.replace(day=15)), value / base[-1] * 100.0) for month, value in months]


# -- categories -----------------------------------------------------------------
@dataclass
class CategoryStat:
    key: str
    label: str
    colour: str
    blurb: str
    listed: int                      # products shown in the category
    priced: int                      # ... with at least one real price
    in_stock: int                    # ... buyable at the last reading
    lowest: Optional[float]          # cheapest available price
    lowest_name: str
    lowest_shop: str = ""            # ... and the key of the shop asking it
    index: List[IndexPoint] = field(default_factory=list)      # across the shops
    by_shop: Dict[str, List[IndexPoint]] = field(default_factory=dict)   # each shop's own
    week: Optional[float] = None     # real index over 7 days
    since_start: Optional[float] = None   # ... since it started; None until a shop has two crawls
    context: List[Tuple[datetime, float]] = field(default_factory=list)   # never a figure
    context_source: str = ""         # what those outside prices are of
    shares: Dict[str, float] = field(default_factory=dict)    # memory: DDR5 and DDR4 listings
    needs: int = MIN_MATCHED         # products a shop must have in stock for an index to start
    # Set while no shop has that many, though there was a complete crawl: the most one has.
    too_few: Optional[int] = None
    at_shops: int = 0                # shops with products in the category

    @property
    def started(self) -> Optional[datetime]:
        return self.index[0].when if self.index else None


def category_stats(db: Database, country: str,
                   products: Optional[Sequence[ProductStat]] = None) -> List[CategoryStat]:
    """Every category's figures. `products` is product_stats(db, country), when the caller
    has just read it for other figures too."""
    in_category: Dict[str, List[ProductStat]] = {key: [] for key in CATEGORY_ORDER}
    for stat in product_stats(db, country) if products is None else products:
        in_category.setdefault(stat.category, []).append(stat)
    indexes = all_shop_indexes(db, country)
    crawled, least = bool(db.complete_crawls(country)), countries.get(country).min_matched
    out: List[CategoryStat] = []
    for key in CATEGORY_ORDER:
        meta = CATEGORIES[key]
        stats = in_category[key]
        priced = [s for s in stats if s.current]
        cheapest = cheapest_available(priced)
        by_shop = indexes[key]
        index = combine_indexes(by_shop)
        started = index[0].when if index else None
        there: Dict[str, int] = {}
        for s in filter(lambda s: s.shop, priced):
            there[s.shop] = there.get(s.shop, 0) + (s.in_stock is True)
        most = max(there.values(), default=0)
        shares = generation_shares(stats)
        source = marketdata.choose(key, shares)
        monthly = monthly_context(source, started)
        out.append(CategoryStat(
            key=key, label=meta["label"], colour=meta["colour"], blurb=meta["blurb"],
            listed=len(stats),
            priced=len(priced),
            in_stock=sum(1 for s in priced if s.in_stock is True),
            lowest=cheapest.current if cheapest else None,
            lowest_name=cheapest.name if cheapest else "",
            lowest_shop=cheapest.shop if cheapest else "",
            index=index,
            by_shop=by_shop,
            week=index_change(index, 7),
            # Two shops' first crawls make two points, but nothing was compared yet.
            since_start=(pct(index[-1].value, index[0].value)
                         if any(len(own) > 1 for own in by_shop.values()) else None),
            context=monthly,
            context_source=source if monthly else "",
            shares=shares,
            needs=least,
            too_few=most if crawled and priced and not index and most < least else None,
            at_shops=len(there),
        ))
    return out


def movers(db: Database, country: str, limit: int = 8,
           products: Optional[Sequence[ProductStat]] = None) -> List[Tuple[ProductStat, float]]:
    """Biggest real moves over 7 days: (stat, change %), largest first. As in the index,
    only from one price in stock to another."""
    moved = [(stat, stat.week)
             for stat in (product_stats(db, country) if products is None else products)
             if stat.week is not None and abs(stat.week) >= 0.05]
    moved.sort(key=lambda item: abs(item[1]), reverse=True)
    return moved[:limit]


@dataclass(frozen=True)
class Return:
    """A product in stock again, and the last price its shop showed before."""
    stat: ProductStat
    back: datetime                   # the first time it was found in stock again
    old_price: float                 # shown in stock or not
    old_seen: datetime
    change: float                    # % from that price to the one now


def came_back(db: Database, country: str,
              products: Optional[Sequence[ProductStat]] = None) -> List[Return]:
    """What is in stock now and came back within the last week, after two days or more out
    of stock: the newest day first, then the largest change. One the shop never listed
    before is new, not back: nothing ever found it out of stock. In no index: that
    counts these moves by a rule of its own (chain_index)."""
    found = {pid: (parse_iso(back), parse_iso(gone), old, parse_iso(seen))
             for pid, back, gone, old, seen in
             db.came_back((_now() - BACK_WITHIN).isoformat())}
    returns = []
    for stat in product_stats(db, country) if products is None else products:
        if stat.id in found and stat.listed:
            back, gone, old, seen = found[stat.id]
            change = pct(stat.current, old)
            if change is not None and back - gone >= AWAY_FOR:
                returns.append(Return(stat, back, old, seen, change))
    returns.sort(key=lambda r: (-r.back.astimezone().toordinal(), -abs(r.change), r.stat.name))
    return returns


def average_change(returns: Iterable[Return]) -> Optional[float]:
    """The geometric mean of their changes, in %: twice as dear and half as dear cancel out."""
    logs = [math.log(r.stat.current / r.old_price) for r in returns]
    return (math.exp(math.fsum(logs) / len(logs)) - 1) * 100.0 if logs else None


# -- exports ----------------------------------------------------------------------
def price_table(db: Database, product_ids: Sequence[int], currency_of: Callable[[str], str],
                country: str = "") -> Tuple[List[str], List[tuple]]:
    """The price history of these products for a file: its header and its rows. The price's
    column names the currency; with prices from two countries, each row does. This alone
    decides the columns. `currency_of` names a country's (Settings.currency_of); `country` is
    whose it is without any price."""
    rows = db.export_rows(product_ids)
    found = sorted({row[-1] for row in rows}) or [country or countries.first()]
    start = ["sku", "product", "timestamp_utc"]
    if len(found) == 1:
        return start + [f"price_{currency_of(found[0])}", "stock"], [row[:-1] for row in rows]
    said = {code: (currency_of(code), countries.get(code).name) for code in found}
    return (start + ["price", "currency", "country", "stock"],
            [row[:4] + said[row[-1]] + (row[4],) for row in rows])


# -- a mid-range build's memory bill ----------------------------------------------
def _ddr5_kit_32(a: classify.Attributes) -> bool:
    return a.modules == 2 and a.module_gb == 16 and a.interface.startswith("DDR5")


def _nvme_2tb(a: classify.Attributes) -> bool:
    return a.capacity_gb in (2000, 2048, 2050)       # "2.05 TB" is 2,048 GB, rounded


def _rtx_5070(a: classify.Attributes) -> bool:
    return a.model == "RTX 5070"


@dataclass(frozen=True)
class BillPart:
    label: str
    category: str
    matches: Callable[[classify.Attributes], bool]


BILL: Tuple[BillPart, ...] = (
    BillPart("32 GB DDR5 kit", "ram", _ddr5_kit_32),
    BillPart("2 TB NVMe", "nvme_ssd", _nvme_2tb),
    BillPart("RTX 5070", "gpu", _rtx_5070),
)


@dataclass
class BillLine:
    part: str
    product_id: Optional[int]
    name: str
    price: Optional[float]
    shop: str = ""


@dataclass
class Bill:
    lines: List[BillLine]
    total: Optional[float]           # None unless every part has an in-stock match
    month: Optional[float]           # % against the same bill about 30 days earlier
    when: Optional[datetime]         # the crawl it was priced from


def memory_bill(db: Database, country: str) -> Bill:
    return whole(memory_bill_in_parts(db, country))


def memory_bill_in_parts(db: Database, country: str) -> Parts[Bill]:
    """The cheapest in-stock match for each part at any shop in the country, as of the latest
    complete crawl (each other shop's latest by then, if no older than
    FOLLOWED_FOR), and what the same rule gave about 30 days earlier. Matches are by
    what each name says (2x16 GB DDR5, 2 TB, RTX 5070), so the bill follows
    whichever product is cheapest that day rather than one fixed listing."""
    matching: Dict[str, List[int]] = {}
    names: Dict[int, str] = {}
    shop_of: Dict[int, str] = {}
    for part in BILL:
        ids = []
        for i, row in enumerate(db.products(country, category=part.category)):
            if i % 50 == 0:                  # the first time, each name has to be read
                yield
            if part.matches(classify.specs(row["name"], part.category)):
                ids.append(int(row["id"]))
                names[int(row["id"])] = row["name"]
                shop_of[int(row["id"])] = row["shop"] or ""
        matching[part.label] = ids
    empty = Bill([BillLine(part.label, None, "", None) for part in BILL], None, None, None)
    yield
    buyable = [db.last_in_stock(ids) if ids else None for ids in matching.values()]
    if None in buyable:
        return empty
    every = [pid for ids in matching.values() for pid in ids]
    crawls: Dict[str, List[Tuple[datetime, str]]] = {}        # shop -> oldest first
    for shop, stamp in db.complete_crawls(country):
        crawls.setdefault(shop, []).append((parse_iso(stamp), stamp))
    offers: Dict[Tuple[str, str], Dict] = {}                  # only the crawls looked at

    def priced(at: datetime) -> Optional[List[BillLine]]:
        prices: Dict = {}
        for shop, mine in crawls.items():
            upto = [crawl for crawl in mine if crawl[0] <= at]
            if upto and at - upto[-1][0] <= FOLLOWED_FOR:
                key = (shop, upto[-1][1])
                if key not in offers:
                    offers[key] = db.crawl_offers(*key, every)
                prices.update(offers[key])
        lines = []
        for part in BILL:
            options = [(prices[pid][0], pid) for pid in matching[part.label]
                       if pid in prices and prices[pid][1] is True]
            if not options:
                return None
            price, pid = min(options)
            lines.append(BillLine(part.label, pid, names[pid], price, shop_of[pid]))
        return lines

    moments = sorted({when for mine in crawls.values() for when, _ in mine})
    # Nothing to look for later than the last time every part could be bought.
    newest_possible = min(buyable) + FOLLOWED_FOR
    for when in reversed([m for m in moments if m <= newest_possible]):
        lines = priced(when)
        if lines is None:
            continue
        total = sum(line.price for line in lines)
        oldest = when - timedelta(days=30 * WINDOW_SLACK)
        newest = when - timedelta(days=30)
        month = None
        for then in reversed(moments):
            if oldest <= then <= newest:
                earlier = priced(then)
                if earlier:
                    month = pct(total, sum(line.price for line in earlier))
                    break
        return Bill(lines, total, month, when)
    return empty


# -- the product chart -----------------------------------------------------------
@dataclass
class ChartLayers:
    """What the category chart draws for one product: its real prices."""
    product_id: int
    name: str
    observed: List[Tuple[datetime, float, Optional[bool]]]    # price, stock flag


def chart_layers(db: Database, product_id: int) -> Optional[ChartLayers]:
    row = db.product(product_id)
    if not row:
        return None
    return ChartLayers(product_id=product_id, name=row["name"],
                       observed=db.history_marked(product_id))
