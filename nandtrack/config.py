"""User settings, stored as JSON next to the database."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, List, Optional
from urllib.parse import urlsplit

from . import countries, scrape
from .paths import config_path

FIRST_SHOP = "gjirafa50"                # the shop `Settings.discovery` switches

# The dashed lines on the dashboard: none, or monthly prices (marketdata.py) from this
# file. None unless you choose it: Stanford's terms allow downloads for "personal,
# non-commercial use", and whether yours is that is not for the app to say.
INDEX_PROVIDERS = ("off", "stanford")
INDEX_URL = "https://dam.stanford.edu/assets/memory-prices/memory-prices.csv"


def is_web_address(text: object) -> bool:
    try:
        parts = urlsplit(text if isinstance(text, str) else "")
        return parts.scheme in ("http", "https") and bool(parts.hostname) \
            and not any(c.isspace() for c in text)
    except ValueError:
        return False


# What a settings file was written by: goes up when a default changes that is saved in
# older files as if it had been chosen. None: up to v2.7.0.
FILE_VERSION = 2
_OLD_REFRESH_HOURS = 12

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
    notify_threshold_pct: float = 2.0    # what a new alert starts at
    minimise_to_tray: bool = True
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
    # Shops of a country the app doesn't show yet, crawled all the same: their old prices
    # can't be had later. By key, e.g. ["anhoch"]. Only this file has it, not Settings.
    collect_unseen: List[str] = field(default_factory=list)
    default_chart_mode: str = "price"    # price | percent
    log_scale: bool = False
    in_stock_only: bool = False          # the categories' tables; no figure follows it
    index_provider: str = "off"          # one of INDEX_PROVIDERS
    index_url: str = INDEX_URL           # always a web address: see __post_init__
    index_refresh_hours: int = 24        # the file changes once a month

    def __post_init__(self) -> None:
        """A source that is on always has an address to go to."""
        if self.index_provider not in INDEX_PROVIDERS:
            self.index_provider = "off"
        if not is_web_address(self.index_url):
            self.index_url = INDEX_URL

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
        # Up to v2.2.5 a source could be "csv", with an address of your own or
        # with none. "fred" is gone, and ends up off.
        if raw.get("index_provider") == "csv":
            raw["index_provider"] = "stanford"
            raw.setdefault("index_url", (raw.get("index_csv_urls") or {}).get("all"))
        # Once: chosen in this version, 12 hours is a choice like any other.
        if raw.get("version") is None and raw.get("index_refresh_hours") == _OLD_REFRESH_HOURS:
            del raw["index_refresh_hours"]
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in raw.items() if k in known})

    @staticmethod
    def saved_theme() -> str:
        """The theme in the settings file, or "" if it can't be told. For a message about a
        start that failed, perhaps over that very file: so load() is not asked."""
        try:
            theme = json.loads(config_path().read_text(encoding="utf-8"))["theme"]
        except Exception:                     # noqa: BLE001  (whatever is in there)
            return ""
        return theme if theme in ("dark", "light") else ""

    def save(self) -> None:
        try:
            config_path().write_text(
                json.dumps({**asdict(self), "version": FILE_VERSION}, indent=2), encoding="utf-8"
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
        """Keys of the shops switched on, in crawling order: of the countries shown."""
        return [s.key for s in scrape.shops(*countries.shown()) if self.tracks(s.key)]

    def unseen_shops(self) -> List[str]:
        """Keys of the shops to crawl without a word of it anywhere but in the log. One of a
        country that is shown is not among them: that has its own switch in Settings."""
        wanted = self.collect_unseen if isinstance(self.collect_unseen, list) else []
        return [s.key for s in scrape.shops()
                if s.key in wanted and s.country not in countries.shown()]

    def shops_label(self) -> str:
        """The shops switched on, by name; the first shop's while none is."""
        shops = scrape.shops(*countries.shown())
        names = [s.name for s in shops if self.tracks(s.key)] or [shops[0].name]
        return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]

    # -- helpers ----------------------------------------------------------
    @property
    def symbol(self) -> str:
        return CURRENCIES.get(self.currency, "\u20ac")

    def money_for(self, country: str) -> Callable[..., str]:
        """money(value, decimals=2) -> how this country's prices are written; a dash for
        none. The symbol chosen here is for a currency that takes one (countries.json)."""
        currency = countries.get(country).currency

        def money(value: Optional[float], decimals: int = 2) -> str:
            return "\u2014" if value is None else currency.write(value, decimals, self.symbol)
        return money

    def currency_of(self, country: str) -> str:
        """What a file calls the currency of this country's prices."""
        currency = countries.get(country).currency
        return self.currency if currency.symbol_in_settings else currency.code

    @property
    def poll_seconds(self) -> int:
        return max(60, int(self.poll_minutes) * 60)
