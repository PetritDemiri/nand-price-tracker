"""SQLite storage. One connection per thread, WAL mode, no ORM.

`prices` holds observations only: what a source actually reported. Nothing
estimated is ever stored here.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

from . import countries, scrape
from .paths import db_path, is_shut

log = logging.getLogger("nandtrack.db")

# Up to v1.2 the modelled curve was written into `prices` under this source.
LEGACY_MODELLED_SOURCE = "modelled"
SPLIT_META_KEY = "prices_observed_only"
SPLIT_BACKUP_SUFFIX = ".pre-split.bak"

# The catalogue is discovered from what shops list, not shipped. Databases from
# before that had baseline/surge_scale NOT NULL; the products table is rebuilt
# once (after a backup) to this layout, and the shipped products are retired.
DISCOVERY_BACKUP_SUFFIX = ".pre-discovery.bak"
DECISIONS_BACKUP_SUFFIX = ".pre-decisions.bak"      # before shipped ones first moved anything
COUNTRIES_BACKUP_SUFFIX = ".pre-countries.bak"      # before products had a country
RETIRED_META_KEY = "builtins_retired"

# Product status: `listed` - a shop lists it (or a product you added yourself);
# `delisted` - gone from the shop's listings; `retired` - shipped by an older
# version, hidden, kept so history and a downgrade still work.
LISTED, DELISTED, RETIRED = "listed", "delisted", "retired"

# Your verdict on a product the rules could not place: `assigned` (you gave it a
# category) or `ignored` (not one of ours). Either way later crawls leave it be.
ASSIGNED, IGNORED = "assigned", "ignored"
# Not a verdict: sent to review on purpose, so nothing but you takes it out again. A
# product a crawl couldn't place has NULL here, and the rules may still place it.
WAITING = "waiting"
# Who made a verdict, in decided_by: NULL is you, SHIPPED came with the app (decisions.py).
SHIPPED = "shipped"
BY_RULE = "set aside by the rules: "      # review_reason of what the rules set aside
SHIPPED_NOTICE_META_KEY = "shipped_notice"    # "settled corrected", until you have read it


def yours(row) -> bool:
    """Whether where this product is was decided by you, or typed in by you: neither a
    shipped decision nor a rule may change it."""
    return bool(row["custom"]) or (row["reviewed"] in (ASSIGNED, IGNORED)
                                   and row["decided_by"] != SHIPPED
                                   and not (row["review_reason"] or "").startswith(BY_RULE))

PRODUCTS_TABLE = """
CREATE TABLE IF NOT EXISTS {name} (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    sku           TEXT UNIQUE NOT NULL,
    name          TEXT NOT NULL,
    category      TEXT NOT NULL,
    brand         TEXT NOT NULL DEFAULT '',
    capacity_gb   INTEGER,
    form_factor   TEXT,
    interface     TEXT,
    baseline      REAL,                 -- retired products only; unused since v1.3
    surge_scale   REAL,
    watched       INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1,       -- 0: no. Yes is 1, and 2 for one from
                                        -- another country than the first: countries.mark
    custom        INTEGER NOT NULL DEFAULT 0,
    shop          TEXT,                 -- the shop that lists it, e.g. gjirafa50
    shop_id       TEXT,                 -- that shop's own product id
    url           TEXT,
    status        TEXT NOT NULL DEFAULT 'listed',
    first_seen    TEXT,
    last_seen     TEXT,
    missed_crawls INTEGER NOT NULL DEFAULT 0,
    gtin          TEXT,
    review_reason TEXT,                 -- why it is 'unclassified', for the reviewer
    reviewed      TEXT,                 -- assigned | ignored: your verdict, kept;
                                        -- waiting: sent to review, only you decide
    decided_by    TEXT,                 -- NULL: you | shipped: it came with the app
    decided_name  TEXT,                 -- the product's name when it was decided on
    country       TEXT,                 -- of one you added yourself; the others are from
                                        -- their shop's (countries.of_product)
    UNIQUE (shop, shop_id)
);
"""

# What a product's figures are made of: its own columns, then price_summary's.
FIGURE_COLUMNS = ("id, sku, name, category, brand, capacity_gb, form_factor, interface, watched, "
                  "status, shop, custom, "
                  "last_ts, last_price, first_ts, first_price, in_stock, stock_ts, low, high")

# Columns a pre-discovery products table can have, in the order they are copied.
_LEGACY_PRODUCT_COLUMNS = ("id", "sku", "name", "category", "brand", "capacity_gb",
                           "form_factor", "interface", "baseline", "surge_scale",
                           "watched", "active", "custom")

# Columns of the per-product model's fit, removed with it in v1.3.
_DROPPED_PRODUCT_COLUMNS = ("fitted_at", "fitted")

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
""" + PRODUCTS_TABLE.format(name="products") + """
CREATE TABLE IF NOT EXISTS prices (
    product_id INTEGER NOT NULL,
    ts         TEXT NOT NULL,           -- ISO-8601, UTC
    price      REAL NOT NULL,
    source     TEXT NOT NULL,
    in_stock   INTEGER,                 -- 1 buyable now, 0 not, NULL unknown
    old_price  REAL,                    -- the crossed-out price, when discounted
    PRIMARY KEY (product_id, ts, source),
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
);
-- The primary key already finds a product's prices by time; this finds its
-- lowest and highest. (ix_prices_pid_ts repeated the key, up to v2.2.4.)
DROP INDEX IF EXISTS ix_prices_pid_ts;
CREATE INDEX IF NOT EXISTS ix_prices_pid_price ON prices(product_id, price);
-- A crawl's prices all carry its stamp: the real index reads them by it.
CREATE INDEX IF NOT EXISTS ix_prices_ts ON prices(ts, source);

-- A product that was in stock and that a complete crawl's in-stock list no longer
-- had. No price was seen, so none is written: this is the stock alone, one row per
-- time it sold out. It counts until a later reading in `prices` knows better.
CREATE TABLE IF NOT EXISTS sold_out (
    product_id INTEGER NOT NULL,
    ts         TEXT NOT NULL,           -- the crawl's stamp
    PRIMARY KEY (product_id, ts),
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id  INTEGER NOT NULL,
    direction   TEXT NOT NULL,          -- up | down | both
    threshold   REAL NOT NULL,          -- percent
    reference   REAL,                   -- price the threshold is measured from
    enabled     INTEGER NOT NULL DEFAULT 1,
    last_fired  TEXT,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS index_points (
    category TEXT NOT NULL,
    day      TEXT NOT NULL,
    value    REAL NOT NULL,
    feed     TEXT NOT NULL,
    PRIMARY KEY (category, day, feed)
);
CREATE INDEX IF NOT EXISTS ix_index_cat_day ON index_points(category, day);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- One row per crawl of a shop's listings. Every price a crawl records carries
-- its `stamp`, so two crawls can be compared product by product.
CREATE TABLE IF NOT EXISTS crawls (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    shop      TEXT NOT NULL,
    kind      TEXT NOT NULL,            -- daily (in stock only) | weekly (everything)
    stamp     TEXT NOT NULL,            -- ISO-8601 UTC; the ts of its prices
    finished  TEXT,
    state     TEXT NOT NULL DEFAULT 'running',   -- running | done | abandoned
    complete  INTEGER NOT NULL DEFAULT 0,        -- every feed read in full, and sane:
                                        -- not 0, but 1 or 2, as in products.active
    cursor    TEXT,                     -- JSON: where a running crawl resumes
    report    TEXT                      -- JSON: per feed and pass, what was found
);
CREATE INDEX IF NOT EXISTS ix_crawls_shop ON crawls(shop, id);
"""

# -- derived tables -----------------------------------------------------------
# What the views need from `prices` and `sold_out`, kept so that opening one costs the same
# however long the history is. Nothing here is a source of truth: it can all be
# dropped and worked out again, and is, when its definition below changes.
#
# Triggers keep it right, not the code that writes: they run inside the writing
# transaction, whoever writes - the crawl's thread, a review decision, recheck
# in its own process, an older version of the app, the sqlite3 shell. There is
# no moment at which a price is committed and these tables don't know it.
DERIVED_META_KEY = "derived_tables"
INDEX_RULE_META_KEY = "index_rule"      # how the stored index links were made


def _summary_of(pid: str) -> str:
    """The price_summary row of one product, worked out from its prices and the
    times it sold out unseen. Every part is a lookup in an index, so it costs the
    same for a long history. A shop's own word wins over a silence of that moment.

    MIN(+price) where the moment is known: the plus keeps SQLite from walking
    the product's prices in order of price until one of them has that moment."""
    mine = f"FROM prices WHERE product_id = {pid}"
    last, first = f"(SELECT MAX(ts) {mine})", f"(SELECT MIN(ts) {mine})"
    said = f"(SELECT ts {mine} AND in_stock IS NOT NULL ORDER BY ts DESC LIMIT 1)"
    gone = f"(SELECT MAX(ts) FROM sold_out WHERE product_id = {pid})"
    newer = f"{gone} > COALESCE({said}, '')"          # NULL, so not true, if it never did
    return f"""
        SELECT {pid},
               {last}, (SELECT MIN(+price) {mine} AND ts = {last}),
               {first}, (SELECT MIN(+price) {mine} AND ts = {first}),
               CASE WHEN {newer} THEN {gone} ELSE {said} END,
               CASE WHEN {newer} THEN 0 ELSE (SELECT MAX(in_stock) {mine} AND ts = {said}) END,
               (SELECT MIN(price) {mine}), (SELECT MAX(price) {mine})"""


def _summarise(pid: str) -> str:
    # Not INSERT OR REPLACE: inside a trigger the conflict rule of the statement
    # that fired it wins, and insert_prices says OR IGNORE.
    return (f"DELETE FROM price_summary WHERE product_id = {pid}; "
            f"INSERT INTO price_summary {_summary_of(pid)} "
            f"WHERE EXISTS (SELECT 1 FROM prices WHERE product_id = {pid});")


def _unlink(row: str) -> str:
    return f"DELETE FROM index_links WHERE shop = {row}.source AND stamp >= {row}.ts;"


def _linked(row: str) -> str:
    return (f"EXISTS (SELECT 1 FROM index_links "
            f"WHERE shop = {row}.source AND stamp = {row}.ts)")


_TRIGGERS = {
    # A product's summary follows every change to its prices.
    "tr_summary_insert": f"AFTER INSERT ON prices BEGIN {_summarise('NEW.product_id')} END",
    "tr_summary_delete": f"AFTER DELETE ON prices BEGIN {_summarise('OLD.product_id')} END",
    "tr_summary_update": f"AFTER UPDATE ON prices BEGIN {_summarise('OLD.product_id')} "
                         f"{_summarise('NEW.product_id')} END",
    # ... and to when it sold out. No index link rests on that.
    "tr_summary_gone_insert": f"AFTER INSERT ON sold_out BEGIN {_summarise('NEW.product_id')} END",
    "tr_summary_gone_delete": f"AFTER DELETE ON sold_out BEGIN {_summarise('OLD.product_id')} END",
    "tr_summary_gone_update": f"AFTER UPDATE ON sold_out BEGIN {_summarise('OLD.product_id')} "
                              f"{_summarise('NEW.product_id')} END",
    # An index link rests on the prices in stock of the crawls up to it and on which
    # products are in the category. Change one of those and the links from that
    # moment on go; the next reader works them out again. It rests on which
    # crawls count, too, but that needs no trigger: the reader compares the links
    # it finds with the list of crawls, crawl by crawl (analytics._unlinked).
    "tr_links_price_insert": f"AFTER INSERT ON prices WHEN {_linked('NEW')} "
                             f"BEGIN {_unlink('NEW')} END",
    "tr_links_price_delete": f"AFTER DELETE ON prices WHEN {_linked('OLD')} "
                             f"BEGIN {_unlink('OLD')} END",
    "tr_links_price_update": "AFTER UPDATE OF product_id, ts, price, source, in_stock ON prices "
                             f"WHEN {_linked('OLD')} OR {_linked('NEW')} "
                             f"BEGIN {_unlink('OLD')} {_unlink('NEW')} END",
    "tr_links_category": "AFTER UPDATE OF category ON products "
                         "WHEN OLD.category IS NOT NEW.category BEGIN "
                         "DELETE FROM index_links WHERE category IN (OLD.category, NEW.category) "
                         "AND stamp >= (SELECT MIN(ts) FROM prices WHERE product_id = NEW.id); END",
    "tr_links_product_delete": "AFTER DELETE ON products BEGIN "
                               "DELETE FROM index_links WHERE category = OLD.category AND stamp >= "
                               "(SELECT MIN(ts) FROM prices WHERE product_id = OLD.id); END",
}

DERIVED = """
BEGIN IMMEDIATE;
""" + "".join(f"DROP TRIGGER IF EXISTS {name};\n" for name in _TRIGGERS) + """
DROP TABLE IF EXISTS price_summary;
DROP TABLE IF EXISTS index_links;
-- One row per product that has a price.
CREATE TABLE price_summary (
    product_id  INTEGER PRIMARY KEY,
    last_ts     TEXT NOT NULL,          -- its latest reading, the cheapest at that moment
    last_price  REAL NOT NULL,
    first_ts    TEXT NOT NULL,          -- ... and its first
    first_price REAL NOT NULL,
    stock_ts    TEXT,                   -- the latest reading that knew its stock,
                                        -- or the crawl that no longer found it
    in_stock    INTEGER,                -- in stock if any source said so then
    low         REAL NOT NULL,          -- lowest and highest price ever reported
    high        REAL NOT NULL
);
-- A shop's index for a category at each complete crawl (analytics.shop_indexes).
CREATE TABLE index_links (
    shop     TEXT NOT NULL,
    stamp    TEXT NOT NULL,
    category TEXT NOT NULL,
    value    REAL,                      -- NULL: too few products in common to count
    matched  INTEGER NOT NULL,
    PRIMARY KEY (shop, stamp, category)
) WITHOUT ROWID;
INSERT INTO price_summary """ + _summary_of("had.pid") + """
    FROM (SELECT DISTINCT product_id AS pid FROM prices) had;
""" + "".join(f"CREATE TRIGGER {name} {body};\n" for name, body in _TRIGGERS.items())
DERIVED_VERSION = hashlib.sha256(DERIVED.encode()).hexdigest()[:16]
DERIVED += f"""
INSERT INTO meta(key, value) VALUES('{DERIVED_META_KEY}', '{DERIVED_VERSION}')
    ON CONFLICT(key) DO UPDATE SET value = excluded.value;
COMMIT;
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_iso(text: str) -> datetime:
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def whose(has_country: bool, p: str = "") -> str:
    """SQL for the country a row of `products` (named `p`, with its dot) is from, as
    countries.of_product tells it: its shop's, else its own, else the first; '' if it is
    from elsewhere and its shop isn't known any more. A CASE, and no condition on
    `shop`: SQLite would look those up by index, and ties come out in another order."""
    def text(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"
    shops = " ".join(f"WHEN {text(shop)} THEN {text(country)}"
                     for shop, country in scrape.shop_countries().items())
    own = (f"COALESCE({p + 'country' if has_country else 'NULL'}, CASE {p}active "
           f"WHEN {countries.ELSEWHERE} THEN '' ELSE {text(countries.first())} END)")
    return f"(CASE {p}shop {shops} ELSE {own} END)"


class Database:
    """Thread-affine connections; every worker thread gets its own handle."""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = str(path or db_path())
        self._closed = False
        self._local = threading.local()
        self._write_lock = threading.Lock()
        self._init_schema()

    # -- plumbing ---------------------------------------------------------
    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            if self._closed or is_shut():        # opening it would make the file again
                raise sqlite3.ProgrammingError("the price database was closed for good")
            conn = sqlite3.connect(self.path, timeout=15.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn, self._local.links_stored = conn, 0     # see changes()
        return conn

    def _from(self, country: str, p: str = "") -> str:
        """The condition that a row of `products` is from this country, and not of a hidden
        shop (scrape.offered). Its shops first, as that settles nearly every row; the + keeps
        SQLite from looking them up (see whose)."""
        code = countries.get(country).code

        def listed(keys) -> str:
            return ", ".join("'" + key.replace("'", "''") + "'" for key in keys)
        hidden = listed(s.key for s in scrape.shops() if s.hidden)
        seen = f"COALESCE({p}shop, '') NOT IN ({hidden}) AND " if hidden else ""
        shops = listed(shop for shop, where in scrape.shop_countries().items() if where == code)
        return f"({seen}(+{p}shop IN ({shops}) OR {whose(self._has_country, p)} = '{code}'))"

    def changes(self) -> Tuple[int, int]:
        """Different after any write: by another connection, by this one. But not after this
        one stored links of the index: they follow from the rest, and no figure moves."""
        return (self.conn.execute("PRAGMA data_version").fetchone()[0],
                self.conn.total_changes - self._local.links_stored)

    def _init_schema(self) -> None:
        with self._write_lock:
            self.conn.executescript(SCHEMA)
            self._migrate()
            self.conn.commit()
            self._has_country = "country" in {
                r["name"] for r in self.conn.execute("PRAGMA table_info(products)")}
            self._derive()

    def _migrate(self) -> None:
        """Bring an older database up to the current shape, in place."""
        columns = {r["name"] for r in self.conn.execute("PRAGMA table_info(products)")}
        if "custom" not in columns:
            self.conn.execute(
                "ALTER TABLE products ADD COLUMN custom INTEGER NOT NULL DEFAULT 0")
        price_columns = {r["name"] for r in self.conn.execute("PRAGMA table_info(prices)")}
        if "in_stock" not in price_columns:
            # Existing rows become NULL: nobody checked their stock.
            self.conn.execute("ALTER TABLE prices ADD COLUMN in_stock INTEGER")
        if "old_price" not in price_columns:
            self.conn.execute("ALTER TABLE prices ADD COLUMN old_price REAL")
        # When a product was last listed as out of stock (came_back), without its whole
        # history. Not in SCHEMA: an old database has the column only from here on.
        self.conn.execute("CREATE INDEX IF NOT EXISTS ix_prices_out "
                          "ON prices(product_id, ts) WHERE in_stock = 0")
        self._split_out_modelled()
        if self._rebuild_products():
            self._retire_builtins()
            columns = {r["name"] for r in self.conn.execute("PRAGMA table_info(products)")}
            if "review_reason" not in columns:
                self.conn.execute("ALTER TABLE products ADD COLUMN review_reason TEXT")
            if "reviewed" not in columns:
                self.conn.execute("ALTER TABLE products ADD COLUMN reviewed TEXT")
            if "decided_by" not in columns:
                self.conn.execute("ALTER TABLE products ADD COLUMN decided_by TEXT")
            if "decided_name" not in columns:
                self.conn.execute("ALTER TABLE products ADD COLUMN decided_name TEXT")
                self.conn.execute("UPDATE products SET decided_name = name "
                                  "WHERE reviewed IN ('assigned', 'ignored')")
            self._drop_columns(columns)
            if "country" not in columns:
                self._add_country()

    def _add_country(self) -> None:
        """One-off: products can be from more than one country. Those you added yourself
        so far are from the first; prices stay as they are. Backs up first; if that
        fails nothing changes, the app does without the column, and the next start
        tries again."""
        if not self._backup_once(COUNTRIES_BACKUP_SUFFIX, "giving products a country"):
            return
        conn = self.conn
        conn.commit()
        try:
            conn.execute("BEGIN IMMEDIATE")          # the column and what is in it, or neither
            conn.execute("ALTER TABLE products ADD COLUMN country TEXT")
            conn.execute("UPDATE products SET country=? WHERE custom=1", (countries.first(),))
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            log.error("could not give products a country (%s); left as it was", exc)
            return
        log.info("products can have a country now; backup at %s%s",
                 self.path, COUNTRIES_BACKUP_SUFFIX)

    def _derive(self) -> None:
        """Build the derived tables, unless they are here as defined above with
        every trigger that keeps them right."""
        triggers = {r["name"] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'")}
        if (self.get_meta(DERIVED_META_KEY) == DERIVED_VERSION
                and triggers.issuperset(_TRIGGERS)):
            return
        try:
            self.conn.executescript(DERIVED)
        except sqlite3.Error:
            self.conn.rollback()
            raise

    def _drop_columns(self, columns: set) -> None:
        """Drop the per-product model's fit columns. Needs SQLite 3.35; on an
        older one they stay, unread, which is harmless."""
        for column in _DROPPED_PRODUCT_COLUMNS:
            if column not in columns:
                continue
            try:
                self.conn.execute(f"ALTER TABLE products DROP COLUMN {column}")
            except sqlite3.OperationalError as exc:
                log.info("left the unused column products.%s in place (%s)", column, exc)
                return

    def _meta_done(self, key: str) -> bool:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return bool(row and row["value"] == "1")

    def _mark_done(self, key: str) -> None:
        # Called with the write lock held, so this writes meta directly.
        self.conn.execute(
            "INSERT INTO meta(key,value) VALUES(?, '1') "
            "ON CONFLICT(key) DO UPDATE SET value='1'", (key,))

    def _backup_once(self, suffix: str, why: str) -> bool:
        """Copy the database to <path><suffix> unless that copy already exists.

        Written to a side file and renamed only once complete, so a backup that
        died half way can never pass for a real one. False if it could not be
        made: the caller then changes nothing and tries again next start.
        """
        backup = Path(self.path + suffix)
        partial = Path(str(backup) + ".partial")
        try:
            if not backup.exists():
                partial.unlink(missing_ok=True)
                target = sqlite3.connect(str(partial))
                try:
                    self.conn.commit()
                    self.conn.backup(target)
                finally:
                    target.close()
                partial.replace(backup)
            return True
        except (OSError, sqlite3.Error) as exc:
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
            log.error("could not back up %s before %s (%s); leaving it as it is for now",
                      self.path, why, exc)
            return False

    def _split_out_modelled(self) -> None:
        """One-off: take the modelled curve out of `prices`.

        Backs up to prices.db.pre-split.bak first - the only way back to a
        version that expects modelled rows here - and deletes nothing if that
        copy cannot be made; it simply tries again on the next start.
        """
        if self._meta_done(SPLIT_META_KEY):
            return
        count = self.conn.execute(
            "SELECT COUNT(*) c FROM prices WHERE source=?",
            (LEGACY_MODELLED_SOURCE,)).fetchone()["c"]
        if count:
            if not self._backup_once(SPLIT_BACKUP_SUFFIX, "removing modelled rows"):
                return
            self.conn.execute("DELETE FROM prices WHERE source=?", (LEGACY_MODELLED_SOURCE,))
            log.info("moved %d modelled row(s) out of prices; backup at %s%s",
                     count, self.path, SPLIT_BACKUP_SUFFIX)
        self._mark_done(SPLIT_META_KEY)

    def _rebuild_products(self) -> bool:
        """One-off: bring a pre-discovery products table to the current layout.

        SQLite cannot relax NOT NULL in place, so the table is rebuilt the way
        its documentation prescribes: new table, copy, drop, rename - with
        foreign keys off, or dropping the old table would cascade-delete every
        price and alert. Row ids are copied, so prices and alerts still point
        at the right products. Backs up first; if that fails nothing changes.
        True when the table is in the current layout.
        """
        columns = [r["name"] for r in self.conn.execute("PRAGMA table_info(products)")]
        if "status" in columns:
            return True
        if not self._backup_once(DISCOVERY_BACKUP_SUFFIX, "rebuilding the products table"):
            return False
        copied = ", ".join(c for c in _LEGACY_PRODUCT_COLUMNS if c in columns)
        conn = self.conn
        conn.commit()
        conn.execute("PRAGMA foreign_keys=OFF")    # only takes effect outside a transaction
        try:
            conn.execute("BEGIN")
            conn.execute("DROP TABLE IF EXISTS products_rebuild")
            conn.execute(PRODUCTS_TABLE.format(name="products_rebuild"))
            conn.execute(f"INSERT INTO products_rebuild ({copied}) "
                         f"SELECT {copied} FROM products")
            conn.execute("DROP TABLE products")
            conn.execute("ALTER TABLE products_rebuild RENAME TO products")
            broken = conn.execute("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise sqlite3.IntegrityError(f"{len(broken)} dangling reference(s)")
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            log.error("could not rebuild the products table (%s); left as it was", exc)
            return False
        finally:
            conn.execute("PRAGMA foreign_keys=ON")
        log.info("rebuilt the products table for discovery; backup at %s%s",
                 self.path, DISCOVERY_BACKUP_SUFFIX)
        return True

    def _retire_builtins(self) -> None:
        """One-off: hide the products older versions shipped in catalog.py.

        Nobody sells them where this app looks, so they could never have a real
        price. Their rows stay - status `retired`, inactive, alerts disabled -
        so nothing that points at them breaks. A product you added yourself is
        never retired, even if it reused one of those SKUs.
        """
        if self._meta_done(RETIRED_META_KEY):
            return
        from .catalog import RETIRED_SKUS          # plain data; no import cycle
        marks = ",".join("?" * len(RETIRED_SKUS))
        skus = sorted(RETIRED_SKUS)
        ids = [r["id"] for r in self.conn.execute(
            f"SELECT id FROM products WHERE custom=0 AND sku IN ({marks})", skus)]
        if ids:
            id_marks = ",".join("?" * len(ids))
            self.conn.execute(
                f"UPDATE products SET status=?, active=0 WHERE id IN ({id_marks})",
                [RETIRED, *ids])
            self.conn.execute(
                f"UPDATE alerts SET enabled=0 WHERE product_id IN ({id_marks})", ids)
            log.info("retired %d built-in product(s)", len(ids))
        self._mark_done(RETIRED_META_KEY)

    def close(self, for_good: bool = False) -> None:
        """This thread's connection; the next use opens another, unless `for_good`."""
        self._closed = self._closed or for_good
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    def tally(self) -> dict:
        """How much of what only you have is in here, for the question before it goes:
        from every country, shown or not, as all of it goes."""
        def one(sql: str):
            return self.conn.execute(sql).fetchone()[0]
        return {
            "prices": one("SELECT COUNT(*) FROM prices"),
            "first_price": one("SELECT MIN(ts) FROM prices"),
            "products": one("SELECT COUNT(*) FROM products"),
            "priced": one("SELECT COUNT(*) FROM price_summary"),
            "crawls": one("SELECT COUNT(*) FROM crawls WHERE state='done'"),
            "watched": one("SELECT COUNT(*) FROM products WHERE active != 0 AND watched = 1 "
                           "AND category != 'unclassified'"),       # as watchlists have it
            "alerts": one("SELECT COUNT(*) FROM alerts"),
            "reviewed": one("SELECT COUNT(*) FROM products "
                            "WHERE reviewed IN ('assigned', 'ignored') "
                            "AND decided_by IS NOT 'shipped' "
                            f"AND COALESCE(review_reason, '') NOT LIKE '{BY_RULE}%'"),
            "added": one("SELECT COUNT(*) FROM products WHERE custom=1 AND active != 0"),
        }

    # -- meta -------------------------------------------------------------
    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._write_lock:
            self.conn.execute(
                "INSERT INTO meta(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            self.conn.commit()

    # -- products ---------------------------------------------------------
    def upsert_product(self, p: dict) -> int:
        """Insert a product, or refresh its descriptive fields if the SKU exists. One from
        elsewhere than the first country says so in `country`."""
        p = dict(p)
        p["country"] = p.get("country") or countries.first()
        p["active"] = countries.mark(countries.get(p["country"]).code)
        if not self._has_country and p["active"] != 1:
            raise ValueError("this database can't hold another country's products yet")
        country, its = (", country", ", :country") if self._has_country else ("", "")
        p.setdefault("custom", 0)
        p.setdefault("baseline", None)
        p.setdefault("surge_scale", None)
        with self._write_lock:
            cur = self.conn.execute(
                f"""INSERT INTO products
                   (sku,name,category,brand,capacity_gb,form_factor,interface,baseline,
                    surge_scale,custom,active{country})
                   VALUES(:sku,:name,:category,:brand,:capacity_gb,:form_factor,:interface,
                          :baseline,:surge_scale,:custom,:active{its})
                   ON CONFLICT(sku) DO UPDATE SET
                       name=excluded.name, category=excluded.category, brand=excluded.brand,
                       capacity_gb=excluded.capacity_gb, form_factor=excluded.form_factor,
                       interface=excluded.interface,
                       baseline=excluded.baseline, surge_scale=excluded.surge_scale,
                       custom=excluded.custom""",
                p,
            )
            self.conn.commit()
        if cur.lastrowid:
            row = self.conn.execute(
                "SELECT id FROM products WHERE sku=?", (p["sku"],)
            ).fetchone()
            return int(row["id"])
        return 0

    def products(self, country: str, category: Optional[str] = None,
                 watched_only: bool = False, include_delisted: bool = False,
                 with_prices: bool = False) -> List[sqlite3.Row]:
        """A country's products to show and count: active, placed in one of the app's
        categories (an unclassified one awaits review and is in no figure), and
        still listed. Delisted ones come too when asked for, and always on the
        watchlist, where a starred product stays after the shop drops it.
        `with_prices` gives FIGURE_COLUMNS instead of the product's own, NULL
        where it has no price yet."""
        sql = ((f"SELECT {FIGURE_COLUMNS} FROM products "
                "LEFT JOIN price_summary ON product_id = id" if with_prices
                else "SELECT * FROM products")
               + " WHERE active != 0 AND category != 'unclassified' AND " + self._from(country))
        if not (include_delisted or watched_only):
            sql += " AND status != 'delisted'"
        args: list = []
        if category:
            sql += " AND category=?"
            args.append(category)
        if watched_only:
            sql += " AND watched=1"
        sql += " ORDER BY category, brand, capacity_gb, name"
        return list(self.conn.execute(sql, args))

    # -- review -----------------------------------------------------------
    def review_list(self, country: str, ignored: bool = False) -> List[sqlite3.Row]:
        """A country's products the rules could not place: those waiting for you, or those
        you set aside. Only ones a shop still lists; each with its latest price."""
        sql = """
            SELECT p.*, s.last_price AS price
            FROM products p LEFT JOIN price_summary s ON s.product_id = p.id
            WHERE p.active != 0 AND p.category = 'unclassified' AND p.status = 'listed'
              AND """ + self._from(country, "p.") + " AND " + ("p.reviewed = 'ignored'" if ignored
                         else "(p.reviewed IS NULL OR p.reviewed = 'waiting')") + """
            ORDER BY p.review_reason, p.name
        """
        return list(self.conn.execute(sql))

    def review_count(self, country: str) -> int:
        return int(self.conn.execute(
            "SELECT COUNT(*) c FROM products WHERE active != 0 AND category='unclassified' "
            "AND status='listed' AND (reviewed IS NULL OR reviewed='waiting') "
            f"AND {self._from(country)}").fetchone()["c"])

    def assign_category(self, product_id: int, category: str, attrs: dict) -> None:
        """Your verdict: this product is in `category`. attrs: capacity_gb,
        form_factor, interface read from its name. Later crawls keep it."""
        with self._write_lock:
            self.conn.execute(
                "UPDATE products SET category=?, reviewed=?, review_reason=NULL, "
                "decided_by=NULL, decided_name=name, "
                "capacity_gb=?, form_factor=?, interface=? WHERE id=?",
                (category, ASSIGNED, attrs.get("capacity_gb"), attrs.get("form_factor") or "",
                 attrs.get("interface") or "", product_id))
            self.conn.commit()

    def set_ignored(self, product_ids: Sequence[int], ignored: bool = True) -> None:
        """Set aside (or bring back) products waiting for review. They stay
        unclassified, in no figure, and later crawls don't reconsider them -
        nor one you bring back: it is on the list because you want to decide."""
        if not product_ids:
            return
        marks = ",".join("?" * len(product_ids))
        # A reason that names the rules would make your decision pass for theirs.
        yours_now = ("reviewed='ignored', decided_name=name, review_reason = CASE WHEN "
                     f"substr(review_reason, 1, {len(BY_RULE)}) = '{BY_RULE}' "
                     "THEN 'set aside by you' ELSE review_reason END")
        with self._write_lock:
            self.conn.execute(
                f"UPDATE products SET decided_by=NULL, "
                f"{yours_now if ignored else 'reviewed=?, decided_name=NULL'} "
                f"WHERE category='unclassified' AND id IN ({marks})",
                [*([] if ignored else [WAITING]), *product_ids])
            self.conn.commit()

    def send_to_review(self, product_id: int, reason: str) -> None:
        """Take a product out of its category, to wait for you. Nothing read from its
        name but the brand stays, and no crawl or recheck puts it back: only you do."""
        with self._write_lock:
            self.conn.execute(
                "UPDATE products SET category='unclassified', reviewed=?, review_reason=?, "
                "decided_by=NULL, decided_name=NULL, capacity_gb=NULL, form_factor='', interface='' WHERE id=?",
                (WAITING, reason, product_id))
            self.conn.commit()

    # -- decisions that come with the app (decisions.py) --------------------
    def shop_products(self) -> List[sqlite3.Row]:
        """Every product that came from a shop, by its own number there."""
        return self.conn.execute("SELECT * FROM products WHERE shop_id IS NOT NULL").fetchall()

    def apply_shipped(self, rows: Sequence[dict], settled: int, corrected: int) -> bool:
        """Place products by shipped decisions, all of them or none, and keep the counts to
        be said. Before the first that moves a product out of a category, the database is
        copied; if that fails nothing is changed (False), and the next start tries again."""
        with self._write_lock:
            if corrected and not self._backup_once(
                    DECISIONS_BACKUP_SUFFIX, "applying the decisions that come with the app"):
                return False
            try:
                self.conn.executemany(
                    "UPDATE products SET category=:category, reviewed=:reviewed, "
                    "decided_by=:decided_by, decided_name=:decided_name, "
                    "review_reason=:review_reason, capacity_gb=:capacity_gb, "
                    "form_factor=:form_factor, interface=:interface WHERE id=:id", rows)
                self._add_to_notice(settled, corrected)
                self.conn.commit()
            except sqlite3.Error:
                self.conn.rollback()
                raise
        return True

    def note_shipped(self, settled: int, corrected: int) -> None:
        """A crawl did what apply_shipped does: say that too."""
        with self._write_lock:
            self._add_to_notice(settled, corrected)
            self.conn.commit()

    def _add_to_notice(self, settled: int, corrected: int) -> None:
        if settled or corrected:
            before = self.shipped_notice()
            self.conn.execute(
                "INSERT INTO meta(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (SHIPPED_NOTICE_META_KEY, f"{before[0] + settled} {before[1] + corrected}"))

    def shipped_notice(self) -> Tuple[int, int]:
        """(settled, corrected) by shipped decisions and not yet read by you."""
        settled, corrected = (self.get_meta(SHIPPED_NOTICE_META_KEY) or "0 0").split()
        return int(settled), int(corrected)

    def product(self, product_id: int) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()

    def sku_exists(self, sku: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM products WHERE sku=?", (sku,)).fetchone() is not None

    def delete_product(self, product_id: int) -> None:
        """Removes the product and, by cascade, its whole price history."""
        with self._write_lock:
            self.conn.execute("DELETE FROM alerts WHERE product_id=?", (product_id,))
            self.conn.execute("DELETE FROM prices WHERE product_id=?", (product_id,))
            self.conn.execute("DELETE FROM products WHERE id=?", (product_id,))
            self.conn.commit()

    def set_watched(self, product_id: int, watched: bool) -> None:
        with self._write_lock:
            self.conn.execute(
                "UPDATE products SET watched=? WHERE id=?", (1 if watched else 0, product_id)
            )
            self.conn.commit()

    def product_count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) c FROM products").fetchone()["c"])

    # -- discovered products ----------------------------------------------
    def shop_product(self, shop: str, shop_id: str) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM products WHERE shop=? AND shop_id=?",
                                 (shop, shop_id)).fetchone()

    def add_discovered(self, p: dict) -> int:
        """Insert a product first seen in a shop's listing; returns its id.

        p: shop, shop_id, sku, name, url, category, brand, capacity_gb,
        form_factor, interface, review_reason, seen (ISO stamp); and if a shipped
        decision places it, reviewed, decided_by and decided_name.
        """
        with self._write_lock:
            cur = self.conn.execute(
                """INSERT INTO products
                   (sku, name, category, brand, capacity_gb, form_factor, interface,
                    shop, shop_id, url, status, first_seen, last_seen, review_reason,
                    reviewed, decided_by, decided_name, active)
                   VALUES(:sku, :name, :category, :brand, :capacity_gb, :form_factor,
                          :interface, :shop, :shop_id, :url, 'listed', :seen, :seen,
                          :review_reason, :reviewed, :decided_by, :decided_name, :active)""",
                {"reviewed": None, "decided_by": None, "decided_name": None, **p,
                 "active": countries.mark(countries.of_shop(p["shop"]))})
            self.conn.commit()
        return int(cur.lastrowid)

    def update_discovered(self, product_id: int, fields: dict) -> None:
        """Set the given columns on one product. Only discovery's own columns."""
        allowed = {"name", "url", "category", "brand", "capacity_gb", "form_factor",
                   "interface", "status", "last_seen", "missed_crawls", "review_reason",
                   "shop", "shop_id", "first_seen", "reviewed", "decided_by", "decided_name"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"not a discovery column: {sorted(bad)}")
        if not fields:
            return
        assignments = ", ".join(f"{k}=:{k}" for k in fields)
        with self._write_lock:
            self.conn.execute(f"UPDATE products SET {assignments} WHERE id=:_id",
                              {**fields, "_id": product_id})
            self.conn.commit()

    def link_shop_id(self, product_id: int, shop: str, shop_id: str,
                     url: Optional[str] = None) -> Optional[int]:
        """Tie a product to the shop's own id for it; returns the id merged in, if any.

        If a crawl already made a row for that shop id, it is folded into this
        one: its prices move over (where this row has none at that moment), its
        alerts and star carry over, and the duplicate row goes. A product you
        added yourself is never folded into another. Refuses (logs, changes
        nothing) if the shop id belongs to another product of yours, or this
        product is already tied to a different id.
        """
        with self._write_lock:
            conn = self.conn
            me = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
            if me is None:
                return None
            if me["shop_id"] and (me["shop"], me["shop_id"]) != (shop, shop_id):
                log.warning("%s is already tied to %s id %s; not re-linking it to %s",
                            me["sku"], me["shop"], me["shop_id"], shop_id)
                return None
            if countries.of_shop(shop) not in (None, countries.of_product(me)):
                log.warning("%s is from another country than %s; not tied to it", me["sku"], shop)
                return None              # its prices so far are in another currency
            other = conn.execute("SELECT * FROM products WHERE shop=? AND shop_id=? AND id!=?",
                                 (shop, shop_id, product_id)).fetchone()
            merged = None
            try:
                if other is not None:
                    if other["custom"]:
                        log.warning("%s and %s both claim %s id %s; left apart",
                                    me["sku"], other["sku"], shop, shop_id)
                        return None
                    merged = int(other["id"])
                    conn.execute("UPDATE OR IGNORE prices SET product_id=? WHERE product_id=?",
                                 (product_id, merged))
                    conn.execute("DELETE FROM prices WHERE product_id=?", (merged,))
                    conn.execute("UPDATE OR IGNORE sold_out SET product_id=? "
                                 "WHERE product_id=?", (product_id, merged))
                    conn.execute("UPDATE alerts SET product_id=? WHERE product_id=?",
                                 (product_id, merged))
                    conn.execute(
                        "UPDATE products SET watched = MAX(watched, ?), "
                        "first_seen = COALESCE(MIN(first_seen, ?), first_seen, ?), "
                        "last_seen = COALESCE(MAX(last_seen, ?), last_seen, ?) WHERE id=?",
                        (other["watched"], other["first_seen"], other["first_seen"],
                         other["last_seen"], other["last_seen"], product_id))
                    conn.execute("DELETE FROM products WHERE id=?", (merged,))
                conn.execute(
                    "UPDATE products SET shop=?, shop_id=?, url=COALESCE(?, url), status=?, "
                    "missed_crawls=0 WHERE id=?", (shop, shop_id, url, LISTED, product_id))
                conn.commit()
            except sqlite3.Error:
                conn.rollback()
                raise
        if merged:
            log.info("%s: linked to %s id %s; the crawl's row for it was merged in",
                     me["sku"], shop, shop_id)
        else:
            log.info("%s: linked to %s id %s", me["sku"], shop, shop_id)
        return merged

    def page_seen(self, product_id: int, gtin: Optional[str] = None) -> None:
        """Its product page read cleanly: it exists, whatever the listings say.
        Resets the absence count (so a product the listings miss is never
        delisted while its page is live) and keeps the GTIN when the page has it."""
        with self._write_lock:
            self.conn.execute(
                "UPDATE products SET missed_crawls=0, gtin=COALESCE(?, gtin), "
                "status=CASE WHEN status=? THEN ? ELSE status END WHERE id=?",
                (gtin, DELISTED, LISTED, product_id))
            self.conn.commit()

    def _count_absences(self, shop: str, stamp: str, delist_after: int
                        ) -> Tuple[int, List[int]]:
        """Every listed product of that shop not seen at `stamp` has missed one more
        crawl, and those that have now missed `delist_after` in a row become
        delisted. History is kept. Not committed: see end_full_crawl."""
        missed = self.conn.execute(
            "UPDATE products SET missed_crawls = missed_crawls + 1 "
            "WHERE shop=? AND status=? AND (last_seen IS NULL OR last_seen < ?)",
            (shop, LISTED, stamp)).rowcount
        ids = [int(r["id"]) for r in self.conn.execute(
            "SELECT id FROM products WHERE shop=? AND status=? AND missed_crawls >= ?",
            (shop, LISTED, delist_after))]
        if ids:
            marks = ",".join("?" * len(ids))
            self.conn.execute(f"UPDATE products SET status=? WHERE id IN ({marks})",
                              [DELISTED, *ids])
        return missed, ids

    def in_stock_and_gone(self, shop: str, stamp: str) -> List[Tuple[int, str, str, bool]]:
        """(id, category, the shop's id, whether the crawl at `stamp` missed it) for
        each listed product of the shop that counts as in stock. One that no crawl
        ever found is left out - a page of yours outside the lists says nothing by not
        being in them - and one read elsewhere since the crawl began is not missed."""
        return [(pid, category, shop_id, bool(gone)) for pid, category, shop_id, gone in
                self.conn.execute(
                    "SELECT p.id, p.category, p.shop_id, p.last_seen < ? AND s.stock_ts < ? "
                    "FROM products p JOIN price_summary s ON s.product_id = p.id "
                    "WHERE p.shop = ? AND p.status = ? AND p.last_seen IS NOT NULL "
                    "AND s.in_stock = 1", (stamp, stamp, shop, LISTED))]

    # -- crawls -----------------------------------------------------------
    def start_crawl(self, shop: str, kind: str, stamp: str, cursor: str) -> int:
        with self._write_lock:
            cur = self.conn.execute(
                "INSERT INTO crawls(shop, kind, stamp, cursor, report) VALUES(?,?,?,?, '{}')",
                (shop, kind, stamp, cursor))
            self.conn.commit()
        return int(cur.lastrowid)

    def running_crawl(self, shop: str) -> Optional[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM crawls WHERE shop=? AND state='running' ORDER BY id DESC LIMIT 1",
            (shop,)).fetchone()

    def save_crawl(self, crawl_id: int, cursor: str, report: str) -> None:
        with self._write_lock:
            self.conn.execute("UPDATE crawls SET cursor=?, report=? WHERE id=?",
                              (cursor, report, crawl_id))
            self.conn.commit()

    def end_crawl(self, crawl_id: int, state: str, complete: bool, finished: str,
                  report: str, sold_out: Iterable[int] = ()) -> None:
        """Close a crawl. `sold_out`: products that counted as in stock and that it
        did not find so, marked in the same transaction."""
        with self._write_lock:
            try:
                self._mark_sold_out(crawl_id, sold_out)
                self._close_crawl(crawl_id, state, complete, finished, report)
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def _mark_sold_out(self, crawl_id: int, product_ids: Iterable[int]) -> None:
        """By id, from the crawl's stamp on; one removed meanwhile is passed over.
        Not a price, and no absence: missed_crawls stays as it is. Not committed."""
        self.conn.executemany(
            "INSERT OR IGNORE INTO sold_out(product_id, ts) SELECT p.id, c.stamp "
            "FROM products p, crawls c WHERE p.id = ? AND c.id = ?",
            [(pid, crawl_id) for pid in product_ids])

    def _close_crawl(self, crawl_id: int, state: str, complete: bool, finished: str,
                     report: str) -> None:
        shop = self.conn.execute("SELECT shop FROM crawls WHERE id=?", (crawl_id,)).fetchone()
        yes = countries.mark(countries.of_shop(shop["shop"])) if shop else 1
        self.conn.execute(
            "UPDATE crawls SET state=?, complete=?, finished=?, report=?, cursor=NULL "
            "WHERE id=?", (state, yes if complete else 0, finished, report, crawl_id))

    def end_full_crawl(self, crawl_id: int, shop: str, stamp: str, delist_after: int,
                       complete: bool, finished: str, report: dict,
                       sold_out: Iterable[int] = ()) -> Tuple[int, List[int]]:
        """Close a crawl that saw everything the shop lists, and count what it missed,
        in one transaction. Cut off between the two, the crawl would be closed again
        by the next run and count twice towards delisting. The counts go into
        `report`. Returns (products that missed this crawl, ids delisted now)."""
        with self._write_lock:
            try:
                missed, ids = self._count_absences(shop, stamp, delist_after)
                report.update(absent=missed, delisted=len(ids))
                self._mark_sold_out(crawl_id, sold_out)
                self._close_crawl(crawl_id, "done", complete, finished, json.dumps(report))
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
        return missed, ids

    def crawls(self, shop: str, kind: Optional[str] = None, state: Optional[str] = None,
               limit: int = 50) -> List[sqlite3.Row]:
        """Newest first."""
        sql = "SELECT * FROM crawls WHERE shop=?"
        args: list = [shop]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        if state:
            sql += " AND state=?"
            args.append(state)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return list(self.conn.execute(sql, args))

    # -- prices -----------------------------------------------------------
    def insert_prices(self, rows: Iterable[Sequence]) -> int:
        """Rows are (product_id, ts, price, source[, in_stock[, old_price]]).

        in_stock is True, False or None (unknown); a four-field row is unknown.
        Out-of-stock prices are stored like any other - they are flagged, not
        dropped, so history keeps them. A row whose (product, ts, source) is
        already stored is skipped: the first reading at a moment wins.
        """
        prepared = [
            (r[0], r[1], r[2], r[3], _stock_flag(r[4] if len(r) > 4 else None),
             r[5] if len(r) > 5 else None)
            for r in rows
        ]
        if not prepared:
            return 0
        with self._write_lock:
            cur = self.conn.executemany(
                "INSERT OR IGNORE INTO prices(product_id, ts, price, source, in_stock, "
                "old_price) VALUES(?,?,?,?,?,?)",
                prepared,
            )
            self.conn.commit()
        return cur.rowcount or 0

    def price_count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) c FROM prices").fetchone()["c"])

    def history(self, product_id: int, since: Optional[str] = None) -> List[Tuple[datetime, float]]:
        """Cheapest price per timestamp, oldest first."""
        sql = ("SELECT ts, MIN(price) p FROM prices WHERE product_id=? "
               + ("AND ts>=? " if since else "")
               + "GROUP BY ts ORDER BY ts")
        args = [product_id] + ([since] if since else [])
        return [(parse_iso(r["ts"]), float(r["p"])) for r in self.conn.execute(sql, args)]

    def history_marked(self, product_id: int, since: Optional[str] = None
                       ) -> List[Tuple[datetime, float, Optional[bool]]]:
        """history(), with the stock flag of the row each cheapest price came from.

        SQLite fills a bare column next to a single MIN() from the row that
        holds the minimum, so the flag always belongs to the price beside it.
        """
        sql = ("SELECT ts, MIN(price) p, in_stock FROM prices WHERE product_id=? "
               + ("AND ts>=? " if since else "")
               + "GROUP BY ts ORDER BY ts")
        args = [product_id] + ([since] if since else [])
        return [(parse_iso(r["ts"]), float(r["p"]), _stock_bool(r["in_stock"]))
                for r in self.conn.execute(sql, args)]

    def stock_map(self) -> dict:
        """product_id -> (timestamp, in_stock) from the latest row that knew its stock,
        or from a later crawl that no longer found it in stock.

        Rows with unknown stock (generic selectors) are
        ignored, so they can't mask the last real reading. If several shops
        reported at that moment, one having it in stock is enough.
        """
        return {pid: (parse_iso(ts), bool(stock)) for pid, ts, stock in self.conn.execute(
            "SELECT product_id, stock_ts, in_stock FROM price_summary "
            "WHERE stock_ts IS NOT NULL")}

    def latest(self, product_id: int) -> Optional[Tuple[datetime, float]]:
        row = self.conn.execute("SELECT last_ts, last_price FROM price_summary "
                                "WHERE product_id=?", (product_id,)).fetchone()
        return (parse_iso(row["last_ts"]), row["last_price"]) if row else None

    def latest_map(self) -> dict:
        """product_id -> (timestamp, lowest price) for every product, one query."""
        return {pid: (parse_iso(ts), price) for pid, ts, price in self.conn.execute(
            "SELECT product_id, last_ts, last_price FROM price_summary")}

    def came_back(self, since: str) -> List[Tuple[int, str, str, float, str]]:
        """(product, when it was in stock again, since when it had been found out of stock,
        the last price shown before it came back, when) for each product in stock now that
        was found out of stock at some time and in stock again at `since` or later.

        Out of stock is what a shop said, or a crawl that no longer found it; a reading
        that didn't know the stock is neither. Every part is a lookup by product and time,
        so a long history costs no more. MIN(+price): see _summary_of."""
        mine = "FROM prices WHERE product_id = pid"
        return [tuple(row) for row in self.conn.execute(f"""
            WITH away AS MATERIALIZED (
                SELECT product_id AS pid, MAX(
                    COALESCE((SELECT MAX(ts) FROM prices o WHERE o.product_id = s.product_id
                              AND o.in_stock = 0 AND NOT EXISTS (
                                  SELECT 1 FROM prices i WHERE i.product_id = o.product_id
                                  AND i.ts = o.ts AND i.in_stock = 1)), ''),
                    COALESCE((SELECT MAX(ts) FROM sold_out g
                              WHERE g.product_id = s.product_id), '')) AS last_out
                FROM price_summary s WHERE s.in_stock = 1 AND s.stock_ts = s.last_ts),
            back AS MATERIALIZED (
                SELECT pid, (SELECT MIN(ts) {mine} AND ts > last_out AND in_stock = 1) AS back,
                       COALESCE((SELECT MAX(ts) {mine} AND ts < last_out AND in_stock = 1), '')
                           AS had
                FROM away WHERE last_out > ''),
            seen AS MATERIALIZED (
                SELECT pid, back, had, (SELECT MAX(ts) {mine} AND ts < back) AS old_ts
                FROM back WHERE back >= ?)
            SELECT pid, back,
                   MIN(COALESCE((SELECT MIN(ts) {mine} AND ts > had AND in_stock = 0), back),
                       COALESCE((SELECT MIN(ts) FROM sold_out WHERE product_id = pid
                                 AND ts > had), back)),
                   (SELECT MIN(+price) {mine} AND ts = old_ts), old_ts
            FROM seen WHERE old_ts IS NOT NULL""", (since,))]

    def price_between_map(self, oldest: str, newest: str) -> dict:
        """product_id -> (the cheapest price at the latest observation in [oldest, newest],
        whether that was in stock; None: not known).

        Used to find "the price a week ago": a product with nothing reported in
        that window has no entry, rather than borrowing a reading from another
        time and calling it a week.

        The answer moves with the clock, so it is never kept: every call reads
        the prices of that window - by time, so the rest of the history costs
        nothing.
        """
        sql = """
            SELECT pid, price, in_stock, MAX(ts) FROM (
                SELECT product_id AS pid, ts, MIN(price) AS price, in_stock
                FROM prices INDEXED BY ix_prices_ts
                WHERE ts>=? AND ts<=? GROUP BY product_id, ts)
            GROUP BY pid
        """
        return {pid: (price, None if stock is None else bool(stock))
                for pid, price, stock, _ in self.conn.execute(sql, (oldest, newest))}

    def last_ts(self, country: str) -> Optional[datetime]:
        """When a source last reported a price in this country; None if none ever has."""
        newest = self.conn.execute(
            f"SELECT ts, {self._from(country)} its FROM prices JOIN products "
            "ON products.id = product_id ORDER BY ts DESC LIMIT 1").fetchone()
        if newest is None or newest["its"]:          # nearly always: found at once
            return parse_iso(newest["ts"]) if newest else None
        row = self.conn.execute("SELECT MAX(last_ts) m FROM price_summary JOIN products "
                                f"ON id = product_id WHERE {self._from(country)}").fetchone()
        return parse_iso(row["m"]) if row and row["m"] else None

    # -- external index feed ----------------------------------------------
    def replace_index(self, category: str, feed: str,
                      points: Iterable[Tuple[str, float]]) -> None:
        """Put a newly read series in place of the last one, whole: a month the
        feed has withdrawn goes too. All or nothing."""
        rows = [(category, day, float(value), feed) for day, value in points]
        with self._write_lock, self.conn:
            self.conn.execute("DELETE FROM index_points WHERE category=? AND feed=?",
                              (category, feed))
            self.conn.executemany(
                "INSERT INTO index_points(category, day, value, feed) VALUES(?,?,?,?)", rows)

    def index_series(self, category: str, feed: str) -> List[Tuple[str, float]]:
        return [(r["day"], float(r["value"])) for r in self.conn.execute(
            "SELECT day, value FROM index_points WHERE category=? AND feed=? ORDER BY day",
            (category, feed))]

    # -- what complete crawls recorded --------------------------------------
    def complete_crawls(self, country: str) -> List[Tuple[str, str]]:
        """(shop, stamp) of every finished, complete crawl of this country's shops but the
        hidden ones, oldest first."""
        country, first = countries.get(country).code, countries.first()
        hidden = {s.key for s in scrape.shops() if s.hidden}
        return [(shop, stamp) for shop, stamp, complete in self.conn.execute(
            "SELECT shop, stamp, complete FROM crawls WHERE state='done' AND complete != 0 "
            "ORDER BY stamp")
            # A shop the app doesn't know any more: told by its mark, as in whose().
            if (countries.of_shop(shop) or (first if complete == 1 else None)) == country
            and shop not in hidden]

    def crawl_prices(self, shop: str, stamp: str, categories: Sequence[str]) -> dict:
        """category -> {product_id: price} for what one crawl of a shop found in stock.

        Only the crawl's own rows count (its shop, its stamp): a product page
        read at another moment is not part of any crawl, and two shops' crawls
        can share a stamp.
        """
        out: dict = {category: {} for category in categories}
        for category, pid, price in self.conn.execute(
                "SELECT p.category, pr.product_id, pr.price FROM prices pr "
                "JOIN products p ON p.id = pr.product_id "
                "WHERE pr.ts = ?1 AND pr.source = ?2 AND pr.price > 0 AND pr.in_stock = 1 "
                "AND COALESCE(p.shop, ?2) = ?2 "
                f"AND p.category IN ({','.join('?' * len(out))})", (stamp, shop, *out)):
            out[category][pid] = price
        return out

    def last_in_stock_prices(self, shop: str, category: str, stamp: str
                             ) -> List[Tuple[int, str, float]]:
        """(product_id, stamp, price) of the last crawl counted in the stored index, up
        to the one at `stamp`, that found each product of the category in stock. Walks
        back product by product, so most cost one step however long the history is.
        CROSS JOIN: left to itself, SQLite begins with every price there is."""
        return [tuple(r) for r in self.conn.execute(
            "SELECT pr.product_id, pr.ts, pr.price FROM products p CROSS JOIN prices pr "
            "ON pr.product_id = p.id AND pr.source = ?1 AND pr.ts = ("
            "SELECT q.ts FROM prices q WHERE q.product_id = p.id AND q.ts <= ?3 "
            "AND q.source = ?1 AND q.in_stock = 1 AND q.price > 0 AND EXISTS ("
            "SELECT 1 FROM index_links l WHERE l.shop = ?1 AND l.category = ?2 "
            "AND l.stamp = q.ts AND l.value IS NOT NULL) ORDER BY q.ts DESC LIMIT 1) "
            "WHERE p.category = ?2 AND COALESCE(p.shop, ?1) = ?1", (shop, category, stamp))]

    def crawl_offers(self, shop: str, stamp: str, product_ids: Sequence[int]) -> dict:
        """product_id -> (price, in_stock) one crawl of a shop recorded for these."""
        return {pid: (price, _stock_bool(stock)) for pid, price, stock in self.conn.execute(
            "SELECT product_id, price, in_stock FROM prices WHERE ts = ? AND source = ? "
            f"AND product_id IN ({','.join('?' * len(product_ids))})",
            (stamp, shop, *product_ids))}

    def stock_flags(self) -> dict:
        """product_id -> in stock at the latest reading that knew it."""
        return {pid: bool(stock) for pid, stock in self.conn.execute(
            "SELECT product_id, in_stock FROM price_summary WHERE stock_ts IS NOT NULL")}

    def last_in_stock(self, product_ids: Sequence[int]) -> Optional[datetime]:
        """When any of these was last reported in stock; None if never."""
        these = f"product_id IN ({','.join('?' * len(product_ids))})"
        # One that still is gives the answer but for readings even later, of one
        # that has sold out since: seldom any, so the history is left unread.
        since = self.conn.execute("SELECT MAX(stock_ts) FROM price_summary WHERE in_stock = 1 "
                                  f"AND {these}", list(product_ids)).fetchone()[0]
        later = self.conn.execute(f"SELECT MAX(ts) FROM prices WHERE {these} AND ts > ? "
                                  "AND in_stock = 1", [*product_ids, since or ""]).fetchone()[0]
        return parse_iso(later or since) if later or since else None

    # -- the index, link by link ----------------------------------------------
    def index_links(self, rule: str) -> List[Tuple[str, str, str, Optional[float], int]]:
        """(shop, category, stamp, value, matched), oldest first; none if they
        were made by another rule. See DERIVED."""
        if self.get_meta(INDEX_RULE_META_KEY) != rule:
            return []
        return [tuple(r) for r in self.conn.execute(
            "SELECT shop, category, stamp, value, matched FROM index_links ORDER BY stamp")]

    @contextmanager
    def index_update(self, rule: str):
        """For working out links: nobody else can write from the first read in
        here to the last link stored, so a link can't rest on a price, a category
        or a crawl that changed meanwhile. Yields the function that stores them:
        all there are after `stamp` for a shop's category, in place of any there
        were - also those of a crawl that no longer counts."""
        def store(shop, category, stamp, links) -> None:
            self.conn.execute("DELETE FROM index_links WHERE shop=? AND category=? AND stamp > ?",
                              (shop, category, stamp))
            self.conn.executemany("INSERT INTO index_links(shop, category, stamp, value, matched) "
                                  "VALUES(?,?,?,?,?)", [(shop, category, *link) for link in links])

        with self._write_lock:
            before = self.conn.total_changes
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                if self.get_meta(INDEX_RULE_META_KEY) != rule:
                    self.conn.execute("DELETE FROM index_links")
                    self.conn.execute(
                        "INSERT INTO meta(key,value) VALUES(?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (INDEX_RULE_META_KEY, rule))
                yield store
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
            finally:
                self._local.links_stored += self.conn.total_changes - before

    # -- alerts -----------------------------------------------------------
    def alerts(self, country: str, enabled_only: bool = True) -> List[sqlite3.Row]:
        """On products from this country."""
        sql = ("SELECT a.*, p.name, p.sku, p.category, p.status FROM alerts a "
               f"JOIN products p ON p.id=a.product_id WHERE {self._from(country, 'p.')}")
        if enabled_only:
            sql += " AND a.enabled=1"
        return list(self.conn.execute(sql))

    def add_alert(self, product_id: int, direction: str, threshold: float,
                  reference: Optional[float]) -> int:
        with self._write_lock:
            cur = self.conn.execute(
                "INSERT INTO alerts(product_id,direction,threshold,reference) VALUES(?,?,?,?)",
                (product_id, direction, threshold, reference),
            )
            self.conn.commit()
        return int(cur.lastrowid)

    def delete_alert(self, alert_id: int) -> None:
        with self._write_lock:
            self.conn.execute("DELETE FROM alerts WHERE id=?", (alert_id,))
            self.conn.commit()

    def touch_alert(self, alert_id: int, reference: float, when: str) -> None:
        with self._write_lock:
            self.conn.execute(
                "UPDATE alerts SET reference=?, last_fired=? WHERE id=?",
                (reference, when, alert_id),
            )
            self.conn.commit()

    # -- export -----------------------------------------------------------
    def export_rows(self, product_ids: Sequence[int]
                    ) -> List[Tuple[str, str, str, float, str, str]]:
        """(sku, name, ts, cheapest price, stock, country) - stock is in_stock, out_of_stock
        or '', and the country whose currency the price is in."""
        if not product_ids:
            return []
        marks = ",".join("?" * len(product_ids))
        sql = (f"SELECT p.sku, p.name, pr.ts, MIN(pr.price) price, pr.in_stock, "
               f"{whose(self._has_country, 'p.')} country FROM prices pr "
               f"JOIN products p ON p.id=pr.product_id WHERE pr.product_id IN ({marks}) "
               f"GROUP BY pr.product_id, pr.ts ORDER BY p.sku, pr.ts")
        labels = {True: "in_stock", False: "out_of_stock", None: ""}
        return [
            (r["sku"], r["name"], r["ts"], float(r["price"]),
             labels[_stock_bool(r["in_stock"])], r["country"])
            for r in self.conn.execute(sql, list(product_ids))
        ]


def _stock_flag(value) -> Optional[int]:
    """True/False/None -> 1/0/NULL for the in_stock column."""
    if value is None:
        return None
    return 1 if value else 0


def _stock_bool(value) -> Optional[bool]:
    return None if value is None else bool(value)
