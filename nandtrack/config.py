"""User settings, stored as JSON next to the database."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List

from . import scrape
from .paths import config_path

FIRST_SHOP = "gjirafa50"                # the shop `Settings.discovery` switches

CURRENCIES = {
    "EUR": "\u20ac",
    "USD": "$",
    "GBP": "\u00a3",
    "CHF": "CHF ",
    "PLN": "z\u0142 ",
}


@dataclass
class Settings:
    theme: str = "dark"                  # dark | light
    poll_minutes: int = 60               # 1..180
    currency: str = "EUR"
    notifications: bool = True
    notify_threshold_pct: float = 2.0    # move since last notification
    minimise_to_tray: bool = True
    poll_when_minimised: bool = True
    # Start at Windows logon, minimised to the tray (see autostart.py). Off
    # until switched on in Settings.
    start_with_windows: bool = False
    use_live_sources: bool = False       # requires sources.json
    # Which shops to crawl for what they sell, and whose pages to read for the
    # products you star: shop key -> on. Off until you opt in: nothing is
    # fetched from a shop before then. `discovery` is the first shop's switch,
    # from when there was only one; see tracks().
    discovery: bool = False
    shops: Dict[str, bool] = field(default_factory=dict)
    default_chart_mode: str = "price"    # price | percent
    log_scale: bool = False
    last_view: str = "dashboard"
    window_geometry: str = ""            # base64 QByteArray
    index_provider: str = "off"          # off | fred | csv
    fred_api_key: str = ""
    fred_series: Dict[str, str] = field(default_factory=dict)
    index_csv_urls: Dict[str, str] = field(default_factory=dict)
    index_refresh_hours: int = 12
    extra: Dict[str, Any] = field(default_factory=dict)

    # -- persistence ------------------------------------------------------
    @classmethod
    def load(cls) -> "Settings":
        path = config_path()
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def save(self) -> None:
        try:
            config_path().write_text(
                json.dumps(asdict(self), indent=2), encoding="utf-8"
            )
        except OSError:
            pass  # a read-only profile must not take the app down

    # -- shops ------------------------------------------------------------
    def tracks(self, shop: str) -> bool:
        return self.discovery if shop == FIRST_SHOP else bool(self.shops.get(shop))

    def track(self, shop: str, on: bool) -> None:
        if shop == FIRST_SHOP:
            self.discovery = on
        else:
            self.shops[shop] = on

    def tracked_shops(self) -> List[str]:
        """Keys of the shops switched on, in crawling order."""
        return [s.key for s in scrape.shops() if self.tracks(s.key)]

    def shops_label(self) -> str:
        """The shops switched on, by name; the first shop's while none is."""
        names = [s.name for s in scrape.shops() if self.tracks(s.key)]
        if not names:
            return scrape.shop_name(FIRST_SHOP)
        return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]

    # -- helpers ----------------------------------------------------------
    @property
    def symbol(self) -> str:
        return CURRENCIES.get(self.currency, "\u20ac")

    def money(self, value: float | None, decimals: int = 2) -> str:
        if value is None:
            return "\u2014"
        return f"{self.symbol}{value:,.{decimals}f}"

    @property
    def poll_seconds(self) -> int:
        return max(60, int(self.poll_minutes) * 60)
