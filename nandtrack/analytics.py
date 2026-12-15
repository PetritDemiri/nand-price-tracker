"""The numbers the views show, and the one rule for where each comes from.

Two kinds of number exist:

observed   something a source reported - the only kind stored in `prices`
estimate   the modelled curve, computed by market.price_for() on demand

A real price always wins. Where a product has none, its estimate stands in and
is marked as one. The two are never mixed in one figure: a week's change is
observed-to-observed or model-to-model, because a real price set against a
model value would show the model's noise as a price movement. Estimates never
count as in stock, never fire alerts and never feed calibration.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from . import market
from .catalog import CATEGORIES, CATEGORY_ORDER
from .db import Database
from .market import BASELINE_DATE

OBSERVED = "observed"
ESTIMATE = "estimate"

# A "7-day change" needs a reading from roughly a week ago: anything reported
# between 7 and 10.5 days back counts, nothing older pretends to be a week.
WINDOW_SLACK = 1.5


def pct(new: Optional[float], old: Optional[float]) -> Optional[float]:
    if not new or not old:
        return None
    return (new - old) / old * 100.0


def _model_params(row) -> Optional[dict]:
    """The per-product model's inputs; None for a product found in a shop's
    listings, which has real prices and no modelled baseline."""
    if row["baseline"] is None:
        return None
    return {"sku": row["sku"], "category": row["category"],
            "baseline": float(row["baseline"]),
            "surge_scale": float(row["surge_scale"] if row["surge_scale"] is not None else 1.0)}


def _noon(day) -> datetime:
    return datetime.combine(day, time(12, 0), tzinfo=timezone.utc)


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
    baseline: Optional[float]        # None: found in a shop's listings, no model
    current: Optional[float]
    updated: Optional[datetime]      # when it was observed; None for an estimate
    since_surge: Optional[float]     # % vs the product's (fitted or typed) baseline
    week: Optional[float]            # % over 7 days, one kind throughout
    month: Optional[float]           # % over 30 days, one kind throughout
    peak: Optional[float]
    trough: Optional[float]
    in_stock: Optional[bool] = None  # latest real stock reading; None = never reported
    current_kind: str = ESTIMATE
    week_kind: str = ESTIMATE
    month_kind: str = ESTIMATE
    range_kind: str = ESTIMATE
    surge_scale: float = 1.0

    @property
    def model_params(self) -> Optional[dict]:
        if self.baseline is None:
            return None
        return {"sku": self.sku, "category": self.category,
                "baseline": self.baseline, "surge_scale": self.surge_scale}

    @property
    def is_estimate(self) -> bool:
        return self.current_kind == ESTIMATE

    @property
    def available(self) -> bool:
        """A real price that is not known to be out of stock. Estimates never are."""
        return self.current_kind == OBSERVED and self.in_stock is not False

    @property
    def per_gb(self) -> Optional[float]:
        if self.current and self.capacity_gb:
            return self.current / self.capacity_gb
        return None


@dataclass
class CategoryStat:
    key: str
    label: str
    colour: str
    blurb: str
    count: int
    average: Optional[float]
    lowest: Optional[float]          # cheapest *available* real price
    lowest_name: str
    since_surge: Optional[float]
    week: Optional[float]
    index_series: List[Tuple[str, float]]          # the model, 1.0 = 1 Sep 2025
    observed: int = 0                # products with at least one real price
    estimated: bool = False          # average/changes include model estimates
    observed_points: List[Tuple[datetime, float]] = field(default_factory=list)


@dataclass
class ChartLayers:
    """What the category chart draws for one product."""
    product_id: int
    name: str
    baseline: Optional[float]
    backdrop: List[Tuple[datetime, float]]                    # the model, context only
    observed: List[Tuple[datetime, float, Optional[bool]]]    # real prices, stock flag


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _window(days: int) -> Tuple[str, str]:
    now = _now()
    return ((now - timedelta(days=days * WINDOW_SLACK)).isoformat(),
            (now - timedelta(days=days)).isoformat())


def _model_change(params: dict, days: int) -> Optional[float]:
    today = market.today()
    return pct(market.price_for(params, today),
               market.price_for(params, today - timedelta(days=days)))


def _change(params: Optional[dict], current: Optional[float], kind: str,
            observed_then: Optional[float], days: int) -> Tuple[Optional[float], str]:
    """Observed-to-observed when both ends were seen, otherwise model-to-model -
    and nothing at all for a product with no model."""
    if kind == OBSERVED and observed_then:
        return pct(current, observed_then), OBSERVED
    if params is None:
        return None, OBSERVED
    return _model_change(params, days), ESTIMATE


def product_stats(db: Database, category: Optional[str] = None,
                  watched_only: bool = False) -> List[ProductStat]:
    rows = db.products(category=category, watched_only=watched_only)
    latest = db.latest_map()
    stock = db.stock_map()
    week_then = db.price_between_map(*_window(7))
    month_then = db.price_between_map(*_window(30))
    ranges = db.range_map()
    today = market.today()

    stats: List[ProductStat] = []
    for row in rows:
        pid = int(row["id"])
        params = _model_params(row)
        seen = latest.get(pid)
        if seen:
            updated, current, kind = seen[0], seen[1], OBSERVED
        elif params is not None:
            updated, current, kind = None, market.price_for(params, today), ESTIMATE
        else:
            updated, current, kind = None, None, OBSERVED      # listed, no price yet

        week, week_kind = _change(params, current, kind, week_then.get(pid), 7)
        month, month_kind = _change(params, current, kind, month_then.get(pid), 30)

        if pid in ranges:
            trough, peak = ranges[pid]
            range_kind = OBSERVED
        elif params is None:
            trough = peak = None
            range_kind = OBSERVED
        else:
            trough, peak = market.model_range(params, today)
            range_kind = ESTIMATE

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
            baseline=params["baseline"] if params else None,
            current=current,
            updated=updated,
            since_surge=pct(current, params["baseline"]) if params else None,
            week=week,
            month=month,
            peak=peak,
            trough=trough,
            in_stock=stock.get(pid, (None, None))[1],
            current_kind=kind,
            week_kind=week_kind,
            month_kind=month_kind,
            range_kind=range_kind,
            surge_scale=params["surge_scale"] if params else 1.0,
        ))
    return stats


def cheapest_available(stats: List[ProductStat]) -> Optional[ProductStat]:
    """Lowest real price that is not known to be out of stock.

    Estimates never qualify - the model says nothing about whether a shop has
    the part. Real prices from a source that does not report stock do.
    """
    buyable = [s for s in stats if s.current and s.available]
    return min(buyable, key=lambda s: s.current) if buyable else None


def category_index_series(category: str) -> List[Tuple[str, float]]:
    """The model's category curve, one point a day, 1.0 = 1 September 2025."""
    out: List[Tuple[str, float]] = []
    day, today = BASELINE_DATE, market.today()
    while day <= today:
        out.append((day.isoformat(), market.category_index(category, day)))
        day += timedelta(days=1)
    return out


def category_stats(db: Database) -> List[CategoryStat]:
    out: List[CategoryStat] = []
    for key in CATEGORY_ORDER:
        meta = CATEGORIES[key]
        stats = [s for s in product_stats(db, category=key) if s.current]
        baselines = {s.id: s.baseline for s in stats}
        observed_points = [
            (when, price / baselines[pid])
            for when, pid, price in db.category_observations(key)
            if baselines.get(pid)
        ]
        if stats:
            cheapest = cheapest_available(stats)
            surge = [s.since_surge for s in stats if s.since_surge is not None]
            week = [s.week for s in stats if s.week is not None]
            out.append(CategoryStat(
                key=key, label=meta["label"], colour=meta["colour"], blurb=meta["blurb"],
                count=len(stats),
                average=sum(s.current for s in stats) / len(stats),
                lowest=cheapest.current if cheapest else None,
                lowest_name=cheapest.name if cheapest else "",
                since_surge=sum(surge) / len(surge) if surge else None,
                week=sum(week) / len(week) if week else None,
                index_series=category_index_series(key),
                observed=sum(1 for s in stats if not s.is_estimate),
                estimated=any(s.is_estimate or s.week_kind == ESTIMATE for s in stats),
                observed_points=observed_points,
            ))
        else:
            out.append(CategoryStat(
                key=key, label=meta["label"], colour=meta["colour"], blurb=meta["blurb"],
                count=0, average=None, lowest=None, lowest_name="",
                since_surge=None, week=None, index_series=category_index_series(key),
            ))
    return out


def movers(db: Database, days: int = 7,
           limit: int = 8) -> List[Tuple[ProductStat, float, str]]:
    """Biggest moves over the window: real ones first, then the model's, each by size.

    Returns (stat, change %, kind). Each change is one kind throughout (see
    _change), and a model move never outranks a real one however large it is.
    """
    then = db.price_between_map(*_window(days))
    observed: List[Tuple[ProductStat, float, str]] = []
    modelled: List[Tuple[ProductStat, float, str]] = []
    for stat in product_stats(db):
        change, kind = _change(stat.model_params, stat.current, stat.current_kind,
                               then.get(stat.id), days)
        if change is None or abs(change) < 0.05:
            continue
        (observed if kind == OBSERVED else modelled).append((stat, change, kind))
    for group in (observed, modelled):
        group.sort(key=lambda item: abs(item[1]), reverse=True)
    return (observed + modelled)[:limit]


def portfolio_summary(db: Database) -> Dict[str, object]:
    """What a mid-range build's memory and storage bill has done since the baseline."""
    stats = {s.sku: s for s in product_stats(db)}
    basket = ["ram-ddr5-32-6000c30", "nvme-sn850x-2tb", "gpu-rtx5070"]
    present = [stats[s] for s in basket if s in stats]
    then = sum(s.baseline for s in present)
    now = sum(s.current or 0 for s in present)
    return {"then": then or None, "now": now or None, "change": pct(now, then),
            "estimated": any(s.is_estimate for s in present)}


def chart_layers(db: Database, product_id: int) -> Optional[ChartLayers]:
    """The model behind a product, and its real prices on top - no Qt involved."""
    row = db.product(product_id)
    if not row:
        return None
    params = _model_params(row)
    backdrop = [(_noon(day), price) for day, price in market.model_series(params)] \
        if params else []
    return ChartLayers(
        product_id=product_id,
        name=row["name"],
        baseline=params["baseline"] if params else None,
        backdrop=backdrop,
        observed=db.history_marked(product_id),
    )
