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
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Tuple

from .market import BASELINE_DATE

FEED = "stanford"                        # settings.index_provider, and the cache's key
FEED_NAME = "Stanford's Digital Assets Model"

# The series read, by what each holds: (category, series) in the file. Not "DRAM
# cheapest": it follows whatever generation is being cleared out, in most months
# DDR3, which is out of scope here.
SERIES: Dict[str, Tuple[str, str]] = {
    "DDR5": ("DRAM", "DDR5 (Keepa)"),
    "DDR4": ("DRAM", "DDR4 (Keepa)"),
    "NVMe": ("NAND", "NAND cheapest (Keepa)"),
}
# Which of them a category can be drawn with. Of two, the one most of its listings
# are (analytics.category_stats); the first while there are none. No graphics card
# prices are in the file: that curve stays the shipped one.
CHOICES: Dict[str, Tuple[str, ...]] = {
    "ram": ("DDR5", "DDR4"),
    "ram_sodimm": ("DDR5", "DDR4"),
    "nvme_ssd": ("NVMe",),
    "sata_ssd": ("NVMe",),
}
# Drawn with a series that holds none of it, and why. The chart marks and says so.
STAND_INS: Dict[str, str] = {"sata_ssd": "as the file has no SATA drives"}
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


def choose(category: str, shares: Dict[str, float]) -> str:
    """The series for a category, given what share of its listings each one is;
    empty when the file has none for it."""
    return max(CHOICES.get(category, ("",)), key=lambda holds: shares.get(holds, 0.0))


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
    """Each series' months, by what it holds, and what is wrong with the others."""
    reader = csv.DictReader(io.StringIO(body))
    try:
        missing = [c for c in COLUMNS if c not in (reader.fieldnames or ())]
        if missing:
            raise FeedError("The file is not the memory price file, or its columns have "
                            f"changed: it has no \u201c{missing[0]}\u201d column")
        rows = list(reader)
    except csv.Error as exc:
        raise FeedError("The file could not be read as a table") from exc

    read: Dict[str, Points] = {}
    problems: List[str] = []
    for holds, (category, series) in SERIES.items():
        try:
            read[holds] = _series(rows, category, series)
        except FeedError as exc:
            problems.append(str(exc))
    return read, problems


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
    for holds, points in fetched.points.items():
        db.replace_index(holds, FEED, points)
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


def missing(db) -> List[str]:
    """The series there is no copy of."""
    return [holds for holds in SERIES if not db.index_series(holds, FEED)]


def due(db, settings) -> bool:
    """Whether the last try is old enough for another. One that failed waits as
    long: the file changes once a month. A series no try has asked for yet - new
    in this version - doesn't wait."""
    if missing(db) and not db.get_meta("index_problem"):
        return True
    try:
        tried = datetime.fromisoformat(db.get_meta("index_tried") or "")
    except ValueError:
        return True
    return datetime.now(timezone.utc) - tried >= timedelta(
        hours=max(1, int(settings.index_refresh_hours)))


def load_into_curve(db, settings) -> None:
    """Hand the chart the months on file; with the market index off, the shipped
    curve stands and what was fetched stays on file."""
    from . import market

    market.set_monthly({} if settings.index_provider == "off" else {
        holds: [(date.fromisoformat(day), value) for day, value in db.index_series(holds, FEED)]
        for holds in SERIES})


def status(db, settings) -> str:
    """Where the curve comes from and whether that works, in plain words."""
    from .market import LAST_REPORTED

    if settings.index_provider == "off":
        return (f"The dashed curve is the shipped model. Everything after {LAST_REPORTED.day} "
                f"{LAST_REPORTED:%B %Y} in it is extrapolated.")
    problem = db.get_meta("index_problem") or ""
    last = {holds: points[-1][0] for holds in SERIES
            if (points := db.index_series(holds, FEED))}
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
    return f"Fetched {stamp}. One price a month, to {until}, for each of {', '.join(last)}."
