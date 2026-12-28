"""Threshold alerts.

Each rule stores the price it was last measured against, so a drifting price
fires once per threshold crossed rather than once per poll.

Only real prices can fire an alert: `latest_map` reads `prices`, which holds
observations only. A product with no price yet is skipped, and so is one the
shop no longer lists: its alerts are paused, not deleted, and pick up again if
it comes back.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List

from .db import DELISTED, Database


@dataclass
class AlertHit:
    alert_id: int
    product_id: int
    name: str
    direction: str
    change_pct: float
    price: float
    country: str                 # whose currency it is in

    def title(self) -> str:
        return "Price drop" if self.change_pct < 0 else "Price rise"

    def body(self, money) -> str:
        arrow = "down" if self.change_pct < 0 else "up"
        return f"{self.name} is {arrow} {abs(self.change_pct):.1f}% at {money(self.price)}"


def evaluate(db: Database, country: str) -> List[AlertHit]:
    """The alerts on products from this country that fire now."""
    latest = db.latest_map()
    hits: List[AlertHit] = []
    now = datetime.now(timezone.utc).isoformat()
    for rule in db.alerts(country, enabled_only=True):
        if rule["status"] == DELISTED:
            continue
        pid = int(rule["product_id"])
        entry = latest.get(pid)
        if not entry:
            continue
        price = entry[1]
        reference = rule["reference"] or price
        if not reference:
            continue
        change = (price - reference) / reference * 100.0
        threshold = float(rule["threshold"])
        direction = rule["direction"]
        fired = (
            (direction in ("down", "both") and change <= -threshold)
            or (direction in ("up", "both") and change >= threshold)
        )
        if fired:
            hits.append(AlertHit(
                alert_id=int(rule["id"]), product_id=pid, name=rule["name"],
                direction=direction, change_pct=change, price=price, country=country,
            ))
            db.touch_alert(int(rule["id"]), price, now)
    return hits
