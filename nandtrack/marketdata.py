"""Monthly memory prices from outside, as context behind the real index.

Stanford's Digital Assets Model publishes one file with several categories in
it: DRAM, NAND, hard disks and HBM, each in one or more named series and some
in several units. A row belongs to a series, so this picks the series it needs
by name, and finds the columns by name too: new ones are added at the end.

Only dollars per GB of DRAM and NAND are read. A row covers a whole calendar
month and appears once that month is over, so a series is one point a month
and is kept, and drawn, as exactly that: nothing is filled in between, and
nothing is carried past the last month.

What these prices are: the cheapest new listing on Amazon that month, in US
dollars. They show the shortage's shape. They are not Kosovo prices, and never
enter a figure, an alert or an export.

The file can be out of reach, or change. Neither may cost the chart what it
already has: the last good copy is kept until a new one is read in full, each
series by itself, and what went wrong is kept for Settings to say.
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Dict, List, Tuple

from .market import BASELINE_DATE, model_category

FEED = "stanford"                        # settings.index_provider, and the cache's key
FEED_NAME = "Stanford's Digital Assets Model"

# (category in the file, series in the file) for each category here. DDR5 and
# not "DRAM cheapest": that one follows whatever generation is being cleared
# out, which in most months is DDR3, and DDR3 is out of scope here.
# The NAND series is NVMe drives only. SATA drives are built on the same flash,
# so they share it, as laptop memory shares desktop memory's (market.MODEL_OF).
# No graphics card prices are in the file: that curve stays the shipped one.
SERIES: Dict[str, Tuple[str, str]] = {
    "ram": ("DRAM", "DDR5 (Keepa)"),
    "nvme_ssd": ("NAND", "NAND cheapest (Keepa)"),
    "sata_ssd": ("NAND", "NAND cheapest (Keepa)"),
}
# What each series holds, in a word, and the categories it doesn't match but is
# drawn for all the same, with why. The chart marks those and says so.
HOLDS = {("DRAM", "DDR5 (Keepa)"): "DDR5", ("NAND", "NAND cheapest (Keepa)"): "NVMe"}
STAND_INS: Dict[str, str] = {
    "ram_sodimm": "though much laptop memory is DDR4",
    "sata_ssd": "as the file has no SATA drives",
}
METRIC, UNIT = "usd_per_gb", "USD/GB"
COLUMNS = ("date", "category", "series", "metric", "value", "unit")

Points = List[Tuple[str, float]]         # (ISO first day of the month, $/GB), oldest first


class FeedError(Exception):
    """The file could not be had or read; the message is for the user."""

    def __init__(self, message: str, offline: bool = False) -> None:
        super().__init__(message)
        self.offline = offline


@dataclass
class Fetched:
    """What one try brought: the series that could be read, and what went wrong."""
    points: Dict[str, Points] = field(default_factory=dict)
    problem: str = ""
    offline: bool = False


def holds(category: str) -> str:
    """What the series drawn for a category holds."""
    return HOLDS[SERIES[model_category(category)]]


# -- reading the file ---------------------------------------------------------
def download(url: str, timeout: float = 20.0) -> str:
    import requests

    from .net import no_network
    try:
        response = requests.get(url, timeout=timeout)
    except requests.RequestException as exc:
        if no_network(exc):
            raise FeedError("The address could not be reached: there is no internet connection, "
                            "or no such site", offline=True) from exc
        if isinstance(exc, requests.Timeout):
            raise FeedError("The site did not answer in time") from exc
        raise FeedError("The site could not be reached") from exc
    if response.status_code != 200:
        raise FeedError("The file is not at that address any more"
                        if response.status_code in (404, 410)
                        else f"The site answered with error {response.status_code}")
    return response.content.decode("utf-8-sig", errors="replace")


def read_file(body: str) -> Tuple[Dict[str, Points], List[str]]:
    """Each category's months, and what is wrong with those that have none."""
    reader = csv.DictReader(io.StringIO(body))
    try:
        missing = [c for c in COLUMNS if c not in (reader.fieldnames or ())]
        if missing:
            raise FeedError("The file is not the memory price file, or its columns have "
                            f"changed: it has no \u201c{missing[0]}\u201d column")
        rows = list(reader)
    except csv.Error as exc:
        raise FeedError("The file could not be read as a table") from exc

    read: Dict[Tuple[str, str], Points] = {}
    problems: List[str] = []
    for wanted in dict.fromkeys(SERIES.values()):
        try:
            read[wanted] = _series(rows, *wanted)
        except FeedError as exc:
            problems.append(str(exc))
    return ({category: read[wanted] for category, wanted in SERIES.items() if wanted in read},
            problems)


def _series(rows: List[dict], category: str, series: str) -> Points:
    months: Dict[date, float] = {}
    named = False
    for row in rows:
        if (row["category"], row["series"]) != (category, series):
            continue
        named = True
        if (row["metric"], row["unit"]) != (METRIC, UNIT):
            continue
        try:
            month = date.fromisoformat(row["date"] or "").replace(day=1)
            value = float(row["value"] or "")
        except ValueError:
            continue
        if month < BASELINE_DATE or not (math.isfinite(value) and value > 0):
            continue
        if month in months:
            raise FeedError(f"\u201c{series}\u201d has more than one price for {month:%b %Y}, "
                            "so the file has changed")
        months[month] = value
    if not named:
        raise FeedError(f"The file has no \u201c{series}\u201d series any more")
    if len(months) < 2:
        raise FeedError(f"\u201c{series}\u201d has no monthly {UNIT} prices since "
                        f"{BASELINE_DATE:%B %Y}")
    return [(month.isoformat(), months[month]) for month in sorted(months)]


def fetch(url: str) -> Fetched:
    """Get and read the file. Needs no database and never raises, so it can run
    on any thread."""
    try:
        points, problems = read_file(download(url))
        return Fetched(points, ". ".join(problems))
    except FeedError as exc:
        return Fetched(problem=str(exc), offline=exc.offline)
    except Exception as exc:                            # noqa: BLE001
        return Fetched(problem=f"The file could not be read ({type(exc).__name__})")


# -- keeping and using it -----------------------------------------------------
def store(db, fetched: Fetched) -> bool:
    """Keep what was read; a series that wasn't keeps its last good copy."""
    now = datetime.now(timezone.utc).isoformat()
    for category, points in fetched.points.items():
        db.replace_index(category, FEED, points)
    if fetched.points:
        db.set_meta("index_refreshed", now)
    # Being offline says nothing about the file: the next round tries again.
    db.set_meta("index_tried", "" if fetched.offline else now)
    db.set_meta("index_problem", fetched.problem)
    return bool(fetched.points)


def refresh(db, settings) -> bool:
    """Fetch, keep and use. True when there is something new to draw."""
    if not store(db, fetch(settings.index_url)):
        return False
    load_into_curve(db, settings)
    return True


def load_into_curve(db, settings) -> None:
    """Hand the chart the months on file; with the market index off, the shipped
    curve stands and what was fetched stays on file."""
    from . import market

    market.set_monthly({} if settings.index_provider == "off" else {
        category: [(date.fromisoformat(day), value)
                   for day, value in db.index_series(category, FEED)]
        for category in SERIES})


def status(db, settings) -> str:
    """Where the curve comes from and whether that works, in plain words."""
    from .market import LAST_REPORTED

    if settings.index_provider == "off":
        return (f"The dashed curve is the shipped model. Everything after {LAST_REPORTED.day} "
                f"{LAST_REPORTED:%B %Y} in it is extrapolated.")
    problem = db.get_meta("index_problem") or ""
    last = {category: points[-1][0] for category in SERIES
            if (points := db.index_series(category, FEED))}
    if not last:
        return (f"{problem}. Until that works, the chart shows the shipped model." if problem
                else "No copy yet: it comes with the next check, or at once with Fetch it now.")
    try:
        when = datetime.fromisoformat(db.get_meta("index_refreshed") or "")
        stamp = f"{when.astimezone():%d %b %H:%M}"
    except ValueError:
        stamp = "earlier"
    until = f"{date.fromisoformat(min(last.values())):%b %Y}"
    if problem:
        return (f"{problem}. The chart keeps the last good copy, which runs to {until}."
                + (" Anything it has no copy of shows the shipped model."
                   if len(last) < len(SERIES) else ""))
    return (f"Fetched {stamp}. One price a month, to {until}: memory follows "
            f"\u201c{SERIES['ram'][1]}\u201d and SSDs \u201c{SERIES['nvme_ssd'][1]}\u201d.")
