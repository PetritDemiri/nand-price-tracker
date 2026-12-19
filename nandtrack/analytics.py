"""The numbers the views show. Every one comes from a price a shop reported.

Products: the latest price, and changes measured from one real price to
another. A product with no price yet shows none; nothing stands in for it.

Categories: a real index, chained from one complete crawl to the next (see
real_index). Hundreds of mixed products make an average price meaningless,
and one that rises because the shop started listing 4 TB drives is not a
price rise; matched pairs of the same products are.

The modelled category curve (market.py) appears only as context: drawn
dashed, rebased to the day the real index starts, and never used in a figure.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import classify, market
from .catalog import CATEGORIES, CATEGORY_ORDER
from .db import Database, parse_iso
from .market import BASELINE_DATE

# A "7-day change" needs a reading from roughly a week ago: anything reported
# between 7 and 10.5 days back counts, nothing older pretends to be a week.
WINDOW_SLACK = 1.5

# Fewer matched products than this between two crawls and the index leaves a
# gap rather than let a handful of parts speak for a category.
MIN_MATCHED = 10

# Combining shops: how long one can go unheard while others report and still
# count, and how far apart two shops' crawls can be and still be one reading.
FOLLOWED_FOR = timedelta(days=7)
ONE_ROUND = timedelta(hours=6)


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
    week: Optional[float]            # % over 7 days, real price to real price
    month: Optional[float]           # % over 30 days
    peak: Optional[float]            # highest and lowest price ever reported
    trough: Optional[float]
    in_stock: Optional[bool] = None  # latest real stock reading; None = never reported
    status: str = "listed"
    shop: str = ""                   # the shop's key; "" for one you added by hand

    @property
    def listed(self) -> bool:
        return self.status != "delisted"

    @property
    def available(self) -> bool:
        """A price that is not known to be out of stock, from a product the
        shop still lists."""
        return self.current is not None and self.in_stock is not False and self.listed

    @property
    def per_gb(self) -> Optional[float]:
        if self.current and self.capacity_gb:
            return self.current / self.capacity_gb
        return None


def product_stats(db: Database, category: Optional[str] = None,
                  watched_only: bool = False,
                  include_delisted: bool = False) -> List[ProductStat]:
    rows = db.products(category=category, watched_only=watched_only,
                       include_delisted=include_delisted)
    latest = db.latest_map()
    first = db.first_map()
    stock = db.stock_map()
    week_then = db.price_between_map(*_window(7))
    month_then = db.price_between_map(*_window(30))
    ranges = db.range_map()

    stats: List[ProductStat] = []
    for row in rows:
        pid = int(row["id"])
        updated, current = latest.get(pid, (None, None))
        first_seen, first_price = first.get(pid, (None, None))
        trough, peak = ranges.get(pid, (None, None))
        stats.append(ProductStat(
            id=pid,
            sku=row["sku"],
            name=row["name"],
            category=row["category"],
            brand=row["brand"],
            capacity_gb=row["capacity_gb"],
            form_factor=row["form_factor"] or "",
            interface=row["interface"] or "",
            watched=bool(row["watched"]),
            current=current,
            updated=updated,
            first=first_price,
            first_seen=first_seen,
            since_first=pct(current, first_price) if first_seen != updated else None,
            week=pct(current, week_then.get(pid)),
            month=pct(current, month_then.get(pid)),
            peak=peak,
            trough=trough,
            in_stock=stock.get(pid, (None, None))[1],
            status=row["status"] or "listed",
            shop=row["shop"] or "",
        ))
    return stats


def cheapest_available(stats: Iterable[ProductStat]) -> Optional[ProductStat]:
    """Lowest price at any shop that is not known to be out of stock. A price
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


def chain_index(snapshots: Sequence[Snapshot],
                min_matched: int = MIN_MATCHED) -> List[IndexPoint]:
    """A chained geometric-mean (Jevons) index over successive snapshots.

    Each link takes the products priced in both this snapshot and the last
    one that made it into the index, and moves the index by the geometric
    mean of their price ratios. A product that appears or disappears changes
    nothing: only like is compared with like, and a 4 TB drive never averages
    against a 256 GB one. The index starts at 100 on the first snapshot with
    at least `min_matched` products; a snapshot that shares fewer than that
    with the last one counted is a gap, and the next is compared across it.
    """
    out: List[IndexPoint] = []
    base: Optional[Dict[int, float]] = None
    value = 100.0
    for when, prices in snapshots:
        prices = {pid: p for pid, p in prices.items() if p and p > 0}
        if base is None:
            if len(prices) >= min_matched:
                out.append(IndexPoint(when, value, len(prices)))
                base = prices
            continue
        shared = prices.keys() & base.keys()
        if len(shared) < min_matched:
            continue
        logs = [math.log(prices[pid] / base[pid]) for pid in shared]
        value *= math.exp(sum(logs) / len(logs))
        out.append(IndexPoint(when, value, len(shared)))
        base = prices
    return out


def shop_indexes(db: Database, category: str,
                 min_matched: int = MIN_MATCHED) -> Dict[str, List[IndexPoint]]:
    """Each shop's own index for the category, from its complete crawls alone,
    oldest first. Shops whose index hasn't started are left out.

    The listed price counts whatever the stock, so the sample stays stable
    from one crawl to the next.
    """
    stamps: Dict[str, List[str]] = {}
    for shop, stamp in db.complete_crawls():
        stamps.setdefault(shop, []).append(stamp)
    out = {}
    for shop, mine in stamps.items():
        by_stamp = db.crawl_prices(shop, category=category)
        points = chain_index([(parse_iso(stamp), {pid: price for pid, (price, _) in
                                                  by_stamp.get(stamp, {}).items()})
                              for stamp in mine], min_matched)
        if points:
            out[shop] = points
    return out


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


def real_index(db: Database, category: str,
               min_matched: int = MIN_MATCHED) -> List[IndexPoint]:
    """The category's index across every shop crawled."""
    return combine_indexes(shop_indexes(db, category, min_matched))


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


def modelled_context(category: str, rebase_on: Optional[datetime] = None
                     ) -> List[Tuple[datetime, float]]:
    """The modelled category curve from September 2025 to today, as 100 on
    the day the real index starts (today, when it hasn't started). Context
    for the chart; never a figure."""
    rebase_day = (rebase_on or _now()).date()
    anchor = market.category_index(category, rebase_day) or 1.0
    out: List[Tuple[datetime, float]] = []
    day, today = BASELINE_DATE, market.today()
    while day <= today:
        out.append((_noon(day), market.category_index(category, day) / anchor * 100.0))
        day += timedelta(days=1)
    return out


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
    since_start: Optional[float] = None   # real index since it started
    modelled: List[Tuple[datetime, float]] = field(default_factory=list)

    @property
    def started(self) -> Optional[datetime]:
        return self.index[0].when if self.index else None


def category_stats(db: Database) -> List[CategoryStat]:
    out: List[CategoryStat] = []
    for key in CATEGORY_ORDER:
        meta = CATEGORIES[key]
        stats = product_stats(db, category=key)
        priced = [s for s in stats if s.current]
        cheapest = cheapest_available(priced)
        by_shop = shop_indexes(db, key)
        index = combine_indexes(by_shop)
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
            since_start=pct(index[-1].value, index[0].value) if len(index) > 1 else None,
            modelled=modelled_context(key, index[0].when if index else None),
        ))
    return out


def movers(db: Database, days: int = 7, limit: int = 8) -> List[Tuple[ProductStat, float]]:
    """Biggest real moves over the window: (stat, change %), largest first."""
    then = db.price_between_map(*_window(days))
    moved: List[Tuple[ProductStat, float]] = []
    for stat in product_stats(db):
        change = pct(stat.current, then.get(stat.id))
        if change is not None and abs(change) >= 0.05:
            moved.append((stat, change))
    moved.sort(key=lambda item: abs(item[1]), reverse=True)
    return moved[:limit]


# -- a mid-range build's memory bill ----------------------------------------------
def _ddr5_kit_32(a: classify.Attributes) -> bool:
    return a.modules == 2 and a.module_gb == 16 and a.interface.startswith("DDR5")


def _nvme_2tb(a: classify.Attributes) -> bool:
    return a.capacity_gb in (2000, 2048)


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


def memory_bill(db: Database) -> Bill:
    """The cheapest in-stock match for each part at any shop, as of the latest
    complete crawl (each other shop's latest by then, if no older than
    FOLLOWED_FOR), and what the same rule gave about 30 days earlier. Matches are by
    what each name says (2x16 GB DDR5, 2 TB, RTX 5070), so the bill follows
    whichever product is cheapest that day rather than one fixed listing."""
    matching: Dict[str, List[int]] = {}
    names: Dict[int, str] = {}
    shop_of: Dict[int, str] = {}
    for part in BILL:
        ids = []
        for row in db.products(category=part.category):
            if part.matches(classify.specs(row["name"], part.category)):
                ids.append(int(row["id"]))
                names[int(row["id"])] = row["name"]
                shop_of[int(row["id"])] = row["shop"] or ""
        matching[part.label] = ids
    every = [pid for ids in matching.values() for pid in ids]
    crawls: Dict[str, List[Tuple[datetime, Dict]]] = {}       # shop -> oldest first
    for shop, stamp in db.complete_crawls():
        crawls.setdefault(shop, []).append((parse_iso(stamp), stamp))
    for shop, mine in crawls.items():
        by_stamp = db.crawl_prices(shop, product_ids=every)
        crawls[shop] = [(when, by_stamp.get(stamp, {})) for when, stamp in mine]

    def priced(at: datetime) -> Optional[List[BillLine]]:
        prices: Dict = {}
        for mine in crawls.values():
            upto = [(when, found) for when, found in mine if when <= at]
            if upto and at - upto[-1][0] <= FOLLOWED_FOR:
                prices.update(upto[-1][1])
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
    for when in reversed(moments):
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
    return Bill([BillLine(part.label, None, "", None) for part in BILL], None, None, None)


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
