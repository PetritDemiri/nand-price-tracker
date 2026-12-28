"""The monthly prices from outside that the dashboard's chart is using now.

One price a month, by what the series holds (marketdata.SERIES), as marketdata.py read
them. They are drawn dashed behind the real index, as context: they are not prices here
and never enter a figure, an alert or an export. Empty means there are no dashed lines.
"""

from __future__ import annotations

from datetime import date
from typing import Dict, List, Tuple

BASELINE_DATE = date(2025, 9, 1)         # the shortage's start: nothing earlier is drawn

_MONTHLY: Dict[str, List[Tuple[date, float]]] = {}


def set_monthly(series: Dict[str, List[Tuple[date, float]]]) -> None:
    """What it holds -> (first day of the month, price). Pass {} for none."""
    global _MONTHLY
    _MONTHLY = {k: sorted(v) for k, v in series.items() if v}


def monthly(holds: str) -> List[Tuple[date, float]]:
    return _MONTHLY.get(holds, [])
