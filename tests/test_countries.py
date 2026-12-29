"""Countries: every price belongs to one, and two never meet.

A made-up shop in North Macedonia has the names and part numbers of Kosovo's and its prices
in denars, and an invented third country stands for whatever comes after. How you choose
between them is in test_switch.py.

Offline. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import (alerts, analytics, classify, countries, db as db_module,  # noqa: E402
                       decisions, discovery, partnumbers, recheck, scrape)
from nandtrack.catalog import CATEGORIES, CATEGORY_ORDER  # noqa: E402
from nandtrack.config import Settings  # noqa: E402
from nandtrack.db import COUNTRIES_BACKUP_SUFFIX, Database, iso  # noqa: E402
from nandtrack.sources import HttpSource  # noqa: E402
from tests.test_ui_views import QApplication, WindowTest  # noqa: E402

SHIPPED = scrape.bundled_rules_dir()
ROOT = Path(__file__).resolve().parents[1]
SKOPJE = "skopje"                       # the made-up shop
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def add_shop(folder: Path, key: str, name: str, country: str, currency: str, numbers: str,
             order: int = 50) -> None:
    """A shop like Foleja, elsewhere."""
    text = (SHIPPED / "foleja.json").read_text(encoding="utf-8")
    rules = json.loads(text.replace("foleja\\\\.com", f"{key}\\\\.example"))
    rules.update(retailer=key, display_name=name, country=country, currency=currency,
                 numbers=numbers, order=order, domains=[f"{key}.example"],
                 base_url=f"https://www.{key}.example/")
    for part in ("product", "listing"):
        rules[part]["fields"]["price"]["type"] = "price"
    (folder / f"{key}.json").write_text(json.dumps(rules), encoding="utf-8")


class ElsewhereCase(unittest.TestCase):
    """The app's own rules, and one more shop in North Macedonia."""
    MORE = ()                            # shops there besides, by key

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="nandtrack-rules-", ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.rules = Path(tmp.name) / "rules"
        shutil.copytree(SHIPPED, self.rules)
        for key in (SKOPJE, *self.MORE):
            add_shop(self.rules, key, key.title(), "MK", "MKD", "1.234,56")
        self.more_rules()
        patch = mock.patch.object(scrape, "bundled_rules_dir", lambda: self.rules)
        patch.start()
        self.addCleanup(patch.stop)

    def more_rules(self) -> None:
        """What a test adds to the rules files, before the app reads them."""

    def edit(self, name: str, **changes) -> None:
        """Change a rules file. The app reads each folder once, so this comes first."""
        path = self.rules / f"{name}.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **changes}),
                        encoding="utf-8")


class ElsewhereDb(ElsewhereCase):
    """... and a database."""

    def setUp(self) -> None:
        super().setUp()
        self.path = Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"
        self.db = self.open()

    def open(self) -> Database:
        db = Database(str(self.path))
        self.addCleanup(db.close)
        return db

    def product(self, shop: str, n: int, name: str = "", category: str = "ram", **more) -> int:
        return self.db.add_discovered({
            "shop": shop, "shop_id": str(n), "sku": f"{shop}:{n}", "name": name or f"RAM {n}",
            "url": f"https://{shop}.example/{n}", "category": category, "brand": "Kingston",
            "capacity_gb": 16, "form_factor": "DIMM", "interface": "DDR5", "review_reason": None,
            "seen": iso(NOW), **more})

    def crawl(self, shop: str, when: datetime, prices: dict, sold_out: frozenset = frozenset()
              ) -> None:
        """One complete crawl: product -> its price, in stock unless it says otherwise."""
        crawl = self.db.start_crawl(shop, "weekly", iso(when), "{}")
        self.db.insert_prices([(pid, iso(when), price, shop, pid not in sold_out)
                               for pid, price in prices.items()])
        self.db.end_crawl(crawl, "done", True, iso(when), "{}")

    def rows(self, sql: str, *args) -> list:
        return [tuple(r) for r in self.db.conn.execute(sql, args)]


class CountryTests(ElsewhereCase):
    def test_the_countries(self) -> None:
        self.assertEqual(countries.every(), ("XK", "MK"))
        self.assertEqual(countries.first(), "XK")
        self.assertEqual([countries.get(c).name for c in countries.every()],
                         ["Kosovo", "North Macedonia"])
        with self.assertRaises(ValueError):
            countries.get("AL")

    def test_how_money_is_written(self) -> None:
        euro, denar = (countries.get(c).currency for c in ("XK", "MK"))
        self.assertEqual([euro.write(1008.5), euro.write(1008.5, 0), euro.write(5, 2, "$")],
                         ["€1,008.50", "€1,008", "$5.00"])
        # Never cents, and never the symbol chosen for euros.
        self.assertEqual([denar.write(20980), denar.write(20980, 0), denar.write(129980, 2, "$")],
                         ["20,980 den", "20,980 den", "129,980 den"])

    def test_a_shop_is_in_one(self) -> None:
        self.assertEqual({s.key: s.country for s in scrape.shops()},
                         {"gjirafa50": "XK", "foleja": "XK", "anhoch": "MK", SKOPJE: "MK"})
        self.assertEqual([s.key for s in scrape.shops("XK")], ["gjirafa50", "foleja"])
        self.assertEqual([s.key for s in scrape.shops("MK")], ["anhoch", SKOPJE])
        self.assertEqual([countries.of_shop(s) for s in (SKOPJE, "foleja", "gone", None, "")],
                         ["MK", "XK", None, None, None])

    def test_whose_a_product_is(self) -> None:
        def of(shop=None, country=None, active=1):
            return countries.of_product(dict(shop=shop, country=country, active=active))
        self.assertEqual(of(SKOPJE, active=2), "MK")
        self.assertEqual(of("foleja"), "XK")
        self.assertEqual(of(country="MK", active=2), "MK")          # one you added
        self.assertEqual(of(), "XK")                                # ... in v2.8.1
        self.assertEqual(of("gone"), "XK")                          # as ever
        self.assertIsNone(of("gone", active=2))                     # from elsewhere, not Kosovo

    def test_v281_sees_only_the_first(self) -> None:
        self.assertEqual([countries.mark(c) for c in ("XK", None, "MK")], [1, 1, 2])


class ShopCountryRulesTests(ElsewhereCase):
    def test_every_shop_that_ships_says_it(self) -> None:
        for shop, says in (("gjirafa50", ["XK", "EUR", "1,234.56"]),
                           ("foleja", ["XK", "EUR", "1,234.56"]),
                           ("anhoch", ["MK", "MKD", "1.234,56"])):
            rules = scrape.load_rules(shop)
            self.assertEqual([rules[k] for k in ("country", "currency", "numbers")], says, shop)

    def test_a_currency_that_is_not_the_countrys_is_refused(self) -> None:
        self.edit(SKOPJE, currency="EUR")
        with self.assertLogs("nandtrack.scrape", "ERROR"):
            self.assertNotIn(SKOPJE, [s.key for s in scrape.shops()])
        self.assertIsNone(countries.of_shop(SKOPJE))
        with self.assertRaisesRegex(scrape.RulesError, "currency"):
            scrape.load_rules(SKOPJE)

    def test_a_shop_without_a_country_is_refused(self) -> None:
        for wrong in (None, "AL"):
            self.edit(SKOPJE, country=wrong)
            with self.assertRaisesRegex(scrape.RulesError, "country"):
                scrape.load_rules(SKOPJE)

    def test_a_number_format_the_app_does_not_know_is_refused(self) -> None:
        self.edit(SKOPJE, numbers="1 234.56")
        with self.assertRaisesRegex(scrape.RulesError, "numbers"):
            scrape.load_rules(SKOPJE)

    def test_your_own_rules_change_neither(self) -> None:
        """The prices on file have no other mark of what they are in."""
        folder = scrape.user_rules_dir()
        folder.mkdir(exist_ok=True)
        self.addCleanup(shutil.rmtree, folder)
        (folder / "foleja.json").write_text(json.dumps(
            {"country": "MK", "currency": "MKD", "delay_seconds": 5}), encoding="utf-8")
        with self.assertLogs("nandtrack.scrape", "ERROR") as said:
            rules = scrape.load_rules("foleja")
        self.assertEqual(len(said.output), 2)
        self.assertEqual([rules[k] for k in ("country", "currency", "delay_seconds")],
                         ["XK", "EUR", 5])
        self.assertEqual(countries.of_shop("foleja"), "XK")


class NumberTests(ElsewhereCase):
    KOSOVO, SKOPJE = (100000, "1,234.56"), (6000000, "1.234,56")

    def check(self, how, prices) -> None:
        for text, value in prices.items():
            self.assertEqual(scrape.to_float(text, *how), value, text)

    def test_one_text_is_another_number_elsewhere(self) -> None:
        self.check(self.SKOPJE, {"21.119 ден.": 21119.0, "21.119,50 ден": 21119.5,
                                 "589.980 ден": 589980.0, "1.299.980": 1299980.0, "990": 990.0,
                                 "20980,5": 20980.5, "21,119": None, "1,299.00": None,
                                 "129980.0000": None, "21.11": None, "2.11.900": None})
        self.check(self.KOSOVO, {"1,016.50 €": 1016.5, "10054.50": 10054.5, "1252": 1252.0,
                                 "99,999.99 €": 99999.99, "21119.0000": 21119.0, "€ 80": 80.0,
                                 "21.119": None, "1.299,00": None, "80,5": None, "1 299.00": None,
                                 "1,29.00": None, "10,5000": None, "call us": None})

    def test_the_limit_is_the_currencys(self) -> None:
        self.check(self.KOSOVO, {"99,999.99": 99999.99, "100,000.00": None, "0.00": None})
        self.check(self.SKOPJE, {"5.999.999": 5999999.0, "6.000.000": None})
        self.assertEqual([scrape.price_limit(scrape.load_rules(s)) for s in ("foleja", SKOPJE)],
                         [100000, 6000000])

    def tile(self, price: str) -> str:
        return ('<html><div class="card product-box"><span class="whole-original-price">'
                f'<span class="currency-symbol"></span> {price}</span><a class="product-name" '
                'href="https://www.skopje.example/KST-1/x">Memorie</a></div></html>')

    def test_a_shops_pages_are_read_its_way(self) -> None:
        page = scrape.parse_listing(self.tile("589.980 ден."), scrape.load_rules(SKOPJE))
        self.assertEqual([t.price for t in page.tiles], [589980.0])

    def test_what_does_not_fit_is_refused_aloud(self) -> None:
        with self.assertLogs("nandtrack.scrape", "ERROR") as said:
            page = scrape.parse_listing(self.tile("589,980 den"),
                                        scrape.load_rules(SKOPJE))
        self.assertEqual((page.tiles, page.excluded), ([], 1))
        self.assertIn("written like 1.234,56", said.output[0])

    def test_a_field_can_have_a_format_of_its_own(self) -> None:
        """The price shown is 21.119; the one in the page's data 21119.00."""
        rules = scrape.load_rules(SKOPJE)
        self.assertEqual(scrape.parse_listing(self.tile("21119.00"), rules).excluded, 1)
        rules["listing"]["fields"]["price"]["numbers"] = "1,234.56"
        self.assertEqual(scrape.parse_listing(self.tile("21119.00"), rules).tiles[0].price, 21119)
        rules["listing"]["fields"]["price"]["numbers"] = "whatever"
        with self.assertRaisesRegex(scrape.RulesError, "numbers"):
            scrape.validate(rules)


class UpgradeTests(ElsewhereDb):
    """The database of v2.8.1 gets one column, after a backup, or stays as it is."""

    def setUp(self) -> None:
        super().setUp()
        self.shops = self.product("foleja", 1)
        self.mine = self.db.upsert_product({
            "sku": "mine", "name": "Mine", "category": "ram", "brand": "", "capacity_gb": 16,
            "form_factor": "", "interface": "", "custom": 1})
        self.crawl("foleja", NOW - timedelta(days=1), {self.shops: 80.0})
        self.crawl("foleja", NOW, {self.shops: 85.5})
        self.db.set_watched(self.shops, True)
        self.db.add_alert(self.shops, "both", 5, 80.0)
        self.waiting = self.product("foleja", 2, category="unclassified")
        self.db.assign_category(self.waiting, "gpu", {})
        self.db.conn.execute("ALTER TABLE products DROP COLUMN country")
        self.db.conn.commit()
        self.before = self.everything()
        self.db.close()

    def everything(self) -> dict:
        found = {}
        for (table,) in self.rows("SELECT name FROM sqlite_master WHERE type='table'"):
            keep = [r[1] for r in self.rows(f"PRAGMA table_info({table})") if r[1] != "country"]
            found[table] = sorted(self.rows(f"SELECT {', '.join(keep)} FROM {table}"), key=repr)
        return found

    def columns(self, path=None) -> list:
        conn = sqlite3.connect(path or self.path)
        try:
            return [r[1] for r in conn.execute("PRAGMA table_info(products)")]
        finally:
            conn.close()

    @property
    def backup(self) -> Path:
        return Path(str(self.path) + COUNTRIES_BACKUP_SUFFIX)

    def test_one_column_and_nothing_else(self) -> None:
        self.db = self.open()
        self.assertEqual(self.everything(), self.before)
        self.assertEqual(self.rows("SELECT id, country FROM products ORDER BY id"),
                         [(self.shops, None), (self.mine, "XK"), (self.waiting, None)])

    def test_the_backup_is_from_before(self) -> None:
        self.open()
        self.assertNotIn("country", self.columns(self.backup))
        self.assertEqual(sqlite3.connect(self.backup).execute(
            "SELECT price FROM prices ORDER BY ts").fetchall(), [(80.0,), (85.5,)])

    def test_the_next_start_changes_nothing(self) -> None:
        self.open().close()
        made = self.backup.stat().st_mtime_ns
        with mock.patch.object(Database, "_backup_once") as again:
            self.db = self.open()
        again.assert_not_called()
        self.assertEqual(self.backup.stat().st_mtime_ns, made)
        self.assertEqual(self.everything(), self.before)

    def test_a_new_database_needs_none_of_it(self) -> None:
        self.path = Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"
        self.open()
        self.assertIn("country", self.columns())
        self.assertFalse(self.backup.exists())

    def test_without_a_backup_nothing_changes_and_the_app_works(self) -> None:
        connect = sqlite3.connect

        def full(target, *args, **kwargs):
            if COUNTRIES_BACKUP_SUFFIX in str(target):
                raise sqlite3.OperationalError("database or disk is full")
            return connect(target, *args, **kwargs)
        with mock.patch("nandtrack.db.sqlite3.connect", side_effect=full), \
                self.assertLogs("nandtrack.db", "ERROR"):
            self.db = self.open()
        self.assertNotIn("country", self.columns())
        self.assertEqual(self.everything(), self.before)
        self.works()
        with self.assertRaises(ValueError):           # it would pass for one from Kosovo
            self.db.upsert_product(dict(self.OWN, sku="x", country="MK"))
        self.db.close()
        self.open()                                   # the next start tries again
        self.assertIn("country", self.columns())
        self.assertTrue(self.backup.exists())

    OWN = {"name": "x", "category": "ram", "brand": "", "capacity_gb": 8, "form_factor": "",
           "interface": "", "custom": 1}

    def works(self) -> None:
        self.db.upsert_product(dict(self.OWN, sku="another"))
        self.assertEqual(len(self.db.products(KOSOVO)), 4)
        self.assertEqual(self.db.review_count(KOSOVO), 0)

    def test_a_power_cut_between_the_column_and_what_is_in_it(self) -> None:
        """The process ends there and then, as nothing else would: neither is kept."""
        died = subprocess.run([sys.executable, "-B", "-c", (
            "import os, sys; from unittest import mock; from nandtrack import countries, db\n"
            "def cut(*a):\n"
            "    os._exit(9)\n"
            "with mock.patch.object(countries, 'first', cut):\n"
            "    db.Database(sys.argv[1])"), str(self.path)], cwd=ROOT, timeout=60)
        self.assertEqual(died.returncode, 9)
        self.assertNotIn("country", self.columns())
        self.assertTrue(self.backup.exists())
        self.db = self.open()                         # and the next start finishes it
        self.assertEqual(self.everything(), self.before)
        self.assertEqual(self.rows("SELECT country FROM products WHERE custom=1"), [("XK",)])

    def test_v281_finds_its_derived_tables_as_it_left_them(self) -> None:
        """It works them out again, all of them, if these say otherwise."""
        self.assertEqual(db_module.DERIVED_VERSION, "df0fb6c0af94beaa")
        self.assertEqual(analytics.INDEX_RULE, "2, in stock only, at least 10 matched")


class OlderVersionTests(ElsewhereDb):
    """What v2.8.1 asks the database for, word for word: Kosovo's rows alone."""

    def setUp(self) -> None:
        super().setUp()
        self.here, self.there = self.product("foleja", 1), self.product(SKOPJE, 1)
        self.product(SKOPJE, 2, category="unclassified")
        self.db.upsert_product(dict(UpgradeTests.OWN, sku="own", country="MK"))
        for shop, pid in (("foleja", self.here), (SKOPJE, self.there)):
            self.crawl(shop, NOW, {pid: 100.0})

    def test_products(self) -> None:
        self.assertEqual(self.rows("SELECT id FROM products WHERE active=1"), [(self.here,)])
        self.assertEqual(self.rows("SELECT active FROM products WHERE shop=?", SKOPJE),
                         [(2,), (2,)])

    def test_crawls(self) -> None:
        self.assertEqual(self.rows("SELECT shop FROM crawls WHERE state='done' AND complete=1"),
                         [("foleja",)])

    def test_an_incomplete_crawl_is_no_yes(self) -> None:
        crawl = self.db.start_crawl(SKOPJE, "daily", iso(NOW), "{}")
        self.db.end_crawl(crawl, "done", False, iso(NOW), "{}")
        self.assertEqual(self.rows("SELECT complete FROM crawls WHERE id=?", crawl), [(0,)])


class TwoCountries(ElsewhereDb):
    """The same shop twice: once in Kosovo, and once more in North Macedonia, with the same
    names and part numbers and prices that would win everywhere, or lose."""

    KIT = "Memorie Desktop RAM Kingston Fury 32GB (2x16GB) DDR5 6000MHz nr{n}"
    DRIVE = "SSD Samsung 990 PRO 2TB M.2 NVMe PCIe 4.0 nr{n}"
    CARD = "Kartele grafike ASUS GeForce RTX 5070 12GB GDDR7 nr{n}"

    def fill(self, shop: str, times: float) -> None:
        """Twelve products a category; three crawls, 40 and 8 days ago and now."""
        made = {}
        for c, (category, name) in enumerate((("ram", self.KIT), ("nvme_ssd", self.DRIVE),
                                              ("gpu", self.CARD))):
            for n in range(12):
                made[self.product(shop, c * 100 + n, name.format(n=n), category)] = \
                    (100.0 * (c + 1) + n) * times
        gone = frozenset(pid for i, pid in enumerate(made) if i % 12 == 0)
        late = timedelta(minutes=0 if shop == SKOPJE else 5)      # the other's is the newest
        for days, change in ((40, 1.0), (8, 1.1), (0, 1.3)):
            self.crawl(shop, NOW - timedelta(days=days) - late,
                       {pid: price * change for pid, price in made.items()},
                       sold_out=gone if days == 8 else frozenset())
        self.db.set_watched(min(made), True)
        self.db.add_alert(min(made), "both", 5, 1.0 * times)
        unsure = self.product(shop, 900, "Memorie 8GB", category="unclassified")
        self.db.insert_prices([(unsure, iso(NOW - late), 50.0 * times, shop, True)])


class TwoCountriesTests(TwoCountries):
    def figures(self, country: str) -> dict:
        """Everything a page can say of one country."""
        return {
            "products": analytics.product_stats(self.db, country),
            "cards": analytics.category_stats(self.db, country),
            "indexes": analytics.all_shop_indexes(self.db, country),
            "moved": analytics.movers(self.db, country, limit=99),
            "back": analytics.came_back(self.db, country),
            "bill": analytics.memory_bill(self.db, country),
            "watched": [tuple(r) for r in self.db.products(country, watched_only=True)],
            "review": [tuple(r) for r in self.db.review_list(country)],
            "waiting": self.db.review_count(country),
            "alerts": [tuple(r) for r in self.db.alerts(country)],
            "crawls": self.db.complete_crawls(country),
            "last": self.db.last_ts(country)}

    def test_one_is_the_same_with_and_without_the_other(self) -> None:
        self.fill("foleja", 1.0)
        alone = self.figures("XK")
        for times in (0.01, 60.0):                   # cheaper than everything, and dearer
            self.fill(SKOPJE, times)
            now = self.figures("XK")
            for what in alone:
                self.assertEqual(now[what], alone[what], what)
            self.db.conn.execute("DELETE FROM products WHERE shop=?", (SKOPJE,))
            self.db.conn.execute("DELETE FROM crawls WHERE shop=?", (SKOPJE,))
            self.db.conn.commit()

    def test_the_other_has_figures_of_its_own(self) -> None:
        self.fill("foleja", 1.0)
        self.fill(SKOPJE, 60.0)
        kosovo, there = self.figures("XK"), self.figures("MK")
        self.assertEqual(len(there["products"]), 36)
        self.assertEqual({(s.shop, s.country) for s in there["products"]}, {(SKOPJE, "MK")})
        self.assertAlmostEqual(there["bill"].total, 60 * kosovo["bill"].total)
        self.assertGreater(kosovo["bill"].total, 0)
        points = analytics.real_index(self.db, "MK", "ram")
        self.assertEqual(list(there["indexes"]["ram"]), [SKOPJE])
        self.assertAlmostEqual(points[-1].value, 130.0)
        self.assertEqual([len(there[k]) for k in ("watched", "review", "alerts")], [1, 1, 1])
        self.assertEqual((there["waiting"], len(there["back"])), (1, 3))

    def test_every_figure_asks_whose(self) -> None:
        """Forgetting the country is an error, not a figure of all of them."""
        for ask in (analytics.product_stats, analytics.category_stats, analytics.movers,
                    analytics.came_back, analytics.memory_bill, analytics.all_shop_indexes,
                    alerts.evaluate):
            with self.assertRaises(TypeError, msg=ask.__name__):
                ask(self.db)
        for ask in (self.db.products, self.db.review_list, self.db.review_count,
                    self.db.last_ts, self.db.alerts, self.db.complete_crawls):
            with self.assertRaises(TypeError, msg=ask.__name__):
                ask()
            with self.assertRaises((ValueError, KeyError), msg=ask.__name__):
                ask("ram")                           # as some were called before
        with self.assertRaises(TypeError):
            partnumbers.of(self.db, None)

    def test_a_kit_written_the_other_way_is_in_the_bill(self) -> None:
        self.fill("foleja", 1.0)
        self.fill(SKOPJE, 60.0)
        kosovo = analytics.memory_bill(self.db, "XK").total
        cheap = self.product(SKOPJE, 800, "DIMM 32GB DDR5 6000MHz Kingston Fury Beast CL30 "
                                          "EXPO Kit (2x16)")
        self.crawl(SKOPJE, NOW + timedelta(minutes=1), {
            cheap: 10.0, **{int(p["id"]): 9000.0 for p in self.db.products("MK")
                            if p["shop"] == SKOPJE and p["id"] != cheap}})
        bill = analytics.memory_bill(self.db, "MK")
        self.assertIn(cheap, [line.product_id for line in bill.lines])
        self.assertEqual(analytics.memory_bill(self.db, "XK").total, kosovo)

    def test_an_alert_fires_in_its_own_country(self) -> None:
        self.fill("foleja", 1.0)
        self.fill(SKOPJE, 60.0)
        before = [a["reference"] for a in self.db.alerts("MK")]
        [hit] = alerts.evaluate(self.db, "XK")
        self.assertEqual((hit.country, hit.price), ("XK", 130.0))
        # The other's is untouched: moved along unseen, it would never fire.
        self.assertEqual([a["reference"] for a in self.db.alerts("MK")], before)
        [hit] = alerts.evaluate(self.db, "MK")
        self.assertEqual((hit.country, hit.price), ("MK", 7800.0))

    LAPTOP = "Memorie SO-DIMM Acme ZX8842K16 16GB DDR4 3200MHz"
    BARE = "Memorie Acme ZX8842K16 16GB DDR4 3200MHz"

    def test_a_part_number_says_nothing_elsewhere(self) -> None:
        """Kosovo's listing doesn't say what it is; Skopje's of that number does."""
        self.product(SKOPJE, 1, self.LAPTOP, "ram_sodimm")
        rules = classify.build(scrape.load_rules("foleja"), set(CATEGORIES))
        for db in (self.db, self.db.conn):
            self.assertEqual(partnumbers.of(db, rules, "MK").classify(self.BARE).category,
                             "ram_sodimm")
            self.assertEqual(partnumbers.of(db, rules, "XK").classify(self.BARE).status,
                             classify.UNCLASSIFIED)

    def test_nor_in_a_crawl_a_recheck_or_the_shipped_decisions(self) -> None:
        self.product(SKOPJE, 1, self.LAPTOP, "ram_sodimm")
        for shop, category in ((SKOPJE, "ram_sodimm"), ("foleja", "unclassified")):
            crawler = discovery.Crawler(self.db, scrape.load_rules(shop))
            tile = scrape.ListingTile(id="7", name=self.BARE, url="https://x.example/7",
                                      price=50.0)
            pid = crawler._place(tile, discovery._new_entry("all"), iso(NOW), crawler.cfg.feeds[0])
            self.assertEqual(self.db.product(pid)["category"], category, shop)
        # Filed as something else, each: the number says otherwise in one country only.
        self.db.conn.execute("UPDATE products SET category='ram' WHERE shop_id='7'")
        self.db.conn.commit()
        self.assertEqual({shop: sorted(recheck.plan(self.db, shop)) for shop in
                          (SKOPJE, "foleja")}, {SKOPJE: [("ram", "ram_sodimm")], "foleja": []})
        where = decisions._by_part_number(self.db.conn)
        for shop, category in ((SKOPJE, "ram_sodimm"), ("foleja", None)):
            row = dict(self.db.shop_product(shop, "7"), category="ram_sodimm")
            self.assertEqual(where(row), category, shop)

    def test_a_shop_the_app_no_longer_knows(self) -> None:
        """One from elsewhere is nobody's: not Kosovo's, whose euros it hasn't."""
        self.fill("foleja", 1.0)
        alone = self.figures("XK")
        self.fill(SKOPJE, 0.01)
        with mock.patch.object(scrape, "bundled_rules_dir", lambda: SHIPPED):
            now = self.figures("XK")
            for what in alone:
                self.assertEqual(now[what], alone[what], what)
            self.assertEqual(self.figures("MK")["products"], [])

    def test_a_country_can_ask_for_fewer_products(self) -> None:
        self.assertEqual(analytics.index_rule(), analytics.INDEX_RULE)
        few = {self.product(SKOPJE, n): 100.0 for n in range(6)}
        for days in (1, 0):
            self.crawl(SKOPJE, NOW - timedelta(days=days), few)
        self.assertNotIn(6, [p.matched for p in analytics.real_index(self.db, "MK", "ram")])
        other = Path(tempfile.mkdtemp(dir=_HOME)) / "rules"
        shutil.copytree(scrape.bundled_rules_dir(), other)
        table = json.loads((other / countries.FILE).read_text(encoding="utf-8"))
        table["countries"]["MK"]["min_matched"] = 5
        (other / countries.FILE).write_text(json.dumps(table), encoding="utf-8")
        with mock.patch.object(scrape, "bundled_rules_dir", lambda: other):
            self.assertEqual(analytics.index_rule(), analytics.INDEX_RULE + ", 5 in MK")
            self.assertIn(6, [p.matched for p in analytics.real_index(self.db, "MK", "ram")])


PAGES = ("dashboard", *CATEGORY_ORDER, "watchlist", "review", "settings")


def _all_items(widget) -> list:
    """Every text a widget and what is in it can show, tables and tooltips too."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QAbstractItemView, QWidget
    said = []
    for w in [widget, *widget.findChildren(QWidget)]:
        said += [w.text() if callable(getattr(w, "text", None)) else "", w.toolTip()]
        if isinstance(w, QAbstractItemView) and w.model():
            model = w.model()
            for r in range(model.rowCount()):
                for c in range(model.columnCount()):
                    index = model.index(r, c)
                    said += [index.data(role) for role in (Qt.DisplayRole, Qt.ToolTipRole)]
    return [text for text in said if isinstance(text, str) and text]


class MoneyTests(TwoCountries):
    def setUp(self) -> None:
        super().setUp()
        self.settings = Settings()

    def test_how_each_country_writes_it(self) -> None:
        euros, denars = map(self.settings.money_for, ("XK", "MK"))
        self.assertEqual([euros(1008.5), euros(1008.5, 0), euros(None)],
                         ["\u20ac1,008.50", "\u20ac1,008", "\u2014"])
        self.assertEqual([denars(20980.0), denars(20980.0, 0), denars(None)],
                         ["20,980 den", "20,980 den", "\u2014"])
        self.settings.currency = "CHF"               # Settings' symbol is for euros only
        euros, denars = map(self.settings.money_for, ("XK", "MK"))
        self.assertEqual((euros(80), denars(80)), ("CHF 80.00", "80 den"))

    def test_a_file_says_whose_money_it_is(self) -> None:
        here, there = self.product("foleja", 1, "Here"), self.product(SKOPJE, 1, "There")
        self.crawl("foleja", NOW, {here: 85.5})
        self.crawl(SKOPJE, NOW, {there: 20980.0})

        def table(*ids):
            return analytics.price_table(self.db, ids, self.settings.currency_of)
        self.assertEqual(table(here), (
            ["sku", "product", "timestamp_utc", "price_EUR", "stock"],
            [("foleja:1", "Here", iso(NOW), 85.5, "in_stock")]))
        self.assertEqual(table(there), (
            ["sku", "product", "timestamp_utc", "price_MKD", "stock"],
            [("skopje:1", "There", iso(NOW), 20980.0, "in_stock")]))
        self.assertEqual(table(here, there), (
            ["sku", "product", "timestamp_utc", "price", "currency", "country", "stock"],
            [("foleja:1", "Here", iso(NOW), 85.5, "EUR", "Kosovo", "in_stock"),
             ("skopje:1", "There", iso(NOW), 20980.0, "MKD", "North Macedonia", "in_stock")]))
        self.assertEqual(table()[0][3], "price_EUR")
        self.settings.currency = "USD"               # as a file has said it since v1
        self.assertEqual(table(here)[0][3], "price_USD")


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class PagesTests(TwoCountries, WindowTest):
    """Every page, with both countries in the database."""
    MORE = ("bitola",)
    crawled = ("gjirafa50", "foleja", SKOPJE)

    def setUp(self) -> None:
        WindowTest.setUp(self)                       # nothing asks the internet
        self.db.close()
        TwoCountries.setUp(self)
        for shop in self.crawled:
            self.settings.track(shop, True)
        self.fill("foleja", 1.0)
        self.fill(SKOPJE, 60.0)

    def show(self, *shown: str):
        """The window with the shops of these countries on, and the first of them chosen."""
        for shop in scrape.offered():
            self.settings.track(shop.key, shop.country in shown
                                and shop.key in self.crawled)
        self.settings.country = shown[0]
        self.assertEqual(set(self.settings.shown_countries()), set(shown))
        return self.window()

    def pages(self, *shown: str) -> dict:
        """page -> all it says, while these countries are shown."""
        window = self.show(*shown)
        said = {}
        for key in PAGES:
            window.show_view(key)
            self.assertEqual(window.pages.current(), window.pages.name(key))
            said[key] = _all_items(window.stack.currentWidget())
        self.delete_widgets()
        # Settings offers every country's shops, whichever are on.
        said["settings"] = [text for text in said["settings"] if not re.search(
            "Track what|^(Kosovo|North Macedonia|Ruritania)$|crawl|Reads", text)]
        return said

    def test_kosovo_alone_shows_nothing_of_the_other(self) -> None:
        for page, said in self.pages("XK").items():
            for text in said:
                self.assertNotRegex(text, r"\bden\b|Skopje|Macedonia", page)
            if page not in ("ram_sodimm", "sata_ssd"):           # which are empty here
                self.assertTrue(any("\u20ac" in text for text in said), page)

    def test_the_other_alone_shows_its_own_money(self) -> None:
        said = self.pages("MK")
        for page, texts in said.items():
            for text in texts:
                self.assertNotRegex(text, "\u20ac|Foleja|Gjirafa50|Kosovo", page)
        self.assertIn("7,800 den", said["ram"])
        self.assertTrue(any(re.search(r"\d den\b", text) for text in said["dashboard"]))

    def test_the_pages_of_your_own_lists_have_each_in_its_own(self) -> None:
        said = self.pages("XK", "MK")
        for page in ("watchlist", "review", "settings"):
            text = "\n".join(said[page])
            for whose in ("\u20ac\\d", r"\d den\b", "Skopje", "Foleja"):
                if page != "settings" or "den" in whose or "\u20ac" in whose:
                    self.assertRegex(text, whose, page)
        self.assertNotIn("7,800 den", said["ram"])       # a category is one country's

    def one_each(self):
        """The watchlist, with 100 euros and 100 denars in it."""
        self.db.conn.execute("UPDATE products SET watched=0")
        found = [self.product(shop, 950, f"Of {shop}", "gpu") for shop in ("foleja", SKOPJE)]
        for shop, pid in zip(("foleja", SKOPJE), found):
            self.db.insert_prices([(pid, iso(NOW), 100.0, shop, True)])
            self.db.set_watched(pid, True)
        window = self.show("XK", "MK")
        window.show_view("watchlist")
        return window.stack.currentWidget(), found

    def test_the_same_number_in_two_currencies(self) -> None:
        view, _ = self.one_each()
        self.assertEqual(sorted(view.model.texts(4)), ["100 den", "\u20ac100.00"])
        self.assertEqual(sorted(view.model.text(s, 4) for s in view.model.rows),
                         ["100 den", "\u20ac100.00"])
        # Neither is the cheaper one of its country.
        self.assertIn("cheapest available: \u20ac100.00 \u00b7 Foleja and 100 den \u00b7 Skopje",
                      view.summary.text())

    def test_an_alert_is_set_and_told_in_its_own(self) -> None:
        view, (_, there) = self.one_each()
        view._select_rows([[s.id for s in view.model.rows].index(there)])
        said = []
        view.alert_created.connect(said.append)
        with mock.patch("nandtrack.ui.category.ask_number", return_value=(5.0, True)) as asked:
            view._create_alert()
        self.assertIn("from 100 den:", asked.call_args.args[2])
        self.assertIn("from 100 den", said[0])

    def test_an_alert_that_fires(self) -> None:
        window = self.show("XK", "MK")
        with mock.patch.object(window, "flash") as flash:
            window._check_alerts()
        said = " | ".join(call.args[0] for call in flash.call_args_list)
        self.assertRegex(said, r"at \u20ac130\.00 \| .* at 7,800 den")

    def test_only_alerts_of_what_is_shown(self) -> None:
        window = self.show("XK")
        with mock.patch.object(window, "flash") as flash:
            window._check_alerts()
        self.assertEqual(flash.call_count, 1)

    def test_the_dashboard_of_the_other(self) -> None:
        ids = [self.product("bitola", n, f"Card {n}", "gpu") for n in range(12)]
        for days in (8, 0):
            self.crawl("bitola", NOW - timedelta(days=days), dict.fromkeys(ids, 9000.0))
        board = self.show("MK").stack.currentWidget()
        self.assertEqual(board.index_title.text(),
                         "Price index across North Macedonia")
        board._show_back = True
        board._fill_movers()
        said = "\n".join(_all_items(board.movers))
        self.assertRegex(said, r"Old price [\d,]+ den")
        self.assertNotIn("\u20ac", said)

    def test_what_is_shown_follows_from_the_shops_switched_on(self) -> None:
        from nandtrack.ui.add_product import AddProductDialog
        self.assertTrue(self.settings.tracks(SKOPJE))
        for shop in self.settings.tracked_shops()[2:]:
            self.settings.track(shop, False)
        self.assertEqual(self.settings.tracked_shops(), ["gjirafa50", "foleja"])
        self.assertEqual(self.settings.shops_label("XK"), "Gjirafa50 and Foleja")
        self.assertNotIn("Skopje", "".join(_all_items(AddProductDialog(self.db, self.settings))))
        for shop in ("gjirafa50", "foleja"):
            self.settings.track(shop, False)
        self.settings.track(SKOPJE, True)
        self.assertEqual(self.settings.shown_countries(), ("MK",))
        self.assertEqual(self.settings.shops_label("MK"), "Skopje")
        self.settings.track(SKOPJE, False)
        self.assertEqual(self.settings.shown_countries(), ("XK",))
        self.assertEqual(self.settings.shops_label("MK"), "Anhoch")     # the first there is


class OwnProductTests(ElsewhereDb):
    """Products you add yourself, and their pages."""

    def setUp(self) -> None:
        super().setUp()
        self.here, self.there = (self.own(f"own-{c}", c) for c in ("XK", "MK"))

    def own(self, sku: str, country: str) -> int:
        self.db.upsert_product(dict(UpgradeTests.OWN, sku=sku, name=sku, country=country))
        return self.rows("SELECT id FROM products WHERE sku=?", sku)[0][0]

    def read(self, page: str, rules: dict) -> list:
        """[(sku, price)] from a round over both, every page saying the same."""
        source = HttpSource(use_config=True)
        source.config = {"products": rules}
        products = [dict(r) | {"country": c} for c in ("XK", "MK") for r in self.db.products(c)]
        answer = mock.Mock(text=page, content=page.encode("utf-8"))
        with mock.patch("requests.get", return_value=answer) as get:
            quotes = source.fetch(products)
        self.asked = get.call_count
        skus = {r["id"]: r["sku"] for r in products}
        return [(skus[q[0]], q[2]) for q in quotes]

    def test_each_country_has_its_highest_price(self) -> None:
        """589,980 is no price in euros, but one in denars."""
        page = {"url": "https://shop.example/x", "selector": "b"}
        both = {"own-XK": page, "own-MK": page}
        with self.assertLogs("nandtrack.sources", "ERROR"):
            self.assertEqual(self.read("<b>589980</b>", both), [("own-MK", 589980.0)])
        with self.assertLogs("nandtrack.sources", "ERROR"):
            self.assertEqual(self.read("<b>7000000</b>", both), [])
        self.assertEqual(self.read("<b>1.299,00</b>", both),
                         [("own-XK", 1299.0), ("own-MK", 1299.0)])

    def test_a_shop_elsewhere_is_not_read_for_it(self) -> None:
        for sku, adapter, name in (("own-XK", SKOPJE, "North Macedonia"),
                                   ("own-MK", "foleja", "Kosovo")):
            rule = {"url": f"https://{adapter}.example/x", "adapter": adapter}
            with self.assertLogs("nandtrack.sources", "ERROR") as said:
                self.assertEqual(self.read("", {sku: rule}), [])
            self.assertEqual(self.asked, 0)
            self.assertIn(f"{adapter} is in {name}", said.output[0])

    def test_nor_tied_to_it(self) -> None:
        listed = self.product(SKOPJE, 7)
        before = self.rows("SELECT * FROM products ORDER BY id")
        with self.assertLogs("nandtrack.db", "WARNING"):
            self.assertIsNone(self.db.link_shop_id(self.here, SKOPJE, "7"))
        self.assertEqual(self.rows("SELECT * FROM products ORDER BY id"), before)
        self.assertEqual(self.db.link_shop_id(self.there, SKOPJE, "7"), listed)
        self.assertEqual(self.rows("SELECT shop, active FROM products WHERE id=?", self.there),
                         [(SKOPJE, 2)])

    def test_it_counts_in_its_own_country(self) -> None:
        for country, pid in (("XK", self.here), ("MK", self.there)):
            self.assertEqual([p["id"] for p in self.db.products(country)], [pid])

    def test_a_round_knows_each_ones_country(self) -> None:
        from nandtrack import fetcher
        given = []

        class Source:
            name, error, offline = "x", "", False

            def fetch(self, products):
                given.extend((p["sku"], p["country"]) for p in products)
                return []
        worker = fetcher.FetchWorker(str(self.path), 3600, True)
        worker._db = Database(str(self.path))
        self.addCleanup(worker._db.close)
        with mock.patch.object(fetcher, "build_sources", lambda *a, **k: [Source()]):
            worker.poll()
        self.assertEqual(given, [("own-XK", "XK"), ("own-MK", "MK")])


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class AddProductTests(WindowTest, ElsewhereDb):
    def setUp(self) -> None:
        WindowTest.setUp(self)
        self.db.close()
        ElsewhereDb.setUp(self)

    def dialog(self, name: str, page: str = ""):
        from nandtrack.ui.add_product import AddProductDialog
        dialog = AddProductDialog(self.db, self.settings)
        self.addCleanup(dialog.deleteLater)
        dialog.name.setText(name)
        dialog.url.setText(page)
        return dialog

    def added(self, name: str, page: str = "") -> list:
        dialog = self.dialog(name, page)
        with mock.patch("nandtrack.ui.add_product.write_rule"):
            dialog._accept()
        return self.rows("SELECT country, active FROM products WHERE name=?", name)

    def test_it_is_from_the_country_shown(self) -> None:
        self.assertEqual(self.added("One"), [("XK", 1)])
        self.assertEqual(self.added("Two", "https://shop.example/x"), [("XK", 1)])
        self.settings.track(SKOPJE, True)
        self.settings.country = "MK"
        self.assertEqual(self.added("Three"), [("MK", 2)])

    def test_or_from_its_shops(self) -> None:
        for shop in ("foleja", SKOPJE):
            self.settings.track(shop, True)
        self.assertEqual(self.added("One", f"https://{SKOPJE}.example/x"), [("MK", 2)])
        self.assertEqual(self.added("Two", "https://www.foleja.com/x"), [("XK", 1)])

    def test_a_shop_that_is_not_shown_is_said(self) -> None:
        """Added, it would be gone from sight at once."""
        dialog = self.dialog("One", f"https://{SKOPJE}.example/x")
        self.assertFalse(dialog._ok.isEnabled())
        self.assertIn("a shop in North Macedonia", dialog.preview.text())
        self.assertIn("Turn on Anhoch or Skopje in Settings", dialog.preview.text())
        self.assertEqual(self.added("One", f"https://{SKOPJE}.example/x"), [])
        dialog.live_group.setChecked(False)          # no page after all
        self.assertTrue(dialog._ok.isEnabled())


class ThirdCountryTests(PagesTests):
    """Everything above once more, with a country nobody wrote a line of code for: two
    entries in countries.json and the rules files of its shops."""
    STRELSAU = "strelsau"
    crawled = (*PagesTests.crawled, STRELSAU, "zenda")

    def more_rules(self) -> None:
        path = self.rules / countries.FILE
        table = json.loads(path.read_text(encoding="utf-8"))
        table["currencies"]["RKR"] = {"before": "Kr ", "decimals": 1, "limit": 1000}
        table["countries"]["RU-X"] = {"name": "Ruritania", "currency": "RKR",
                                      "numbers": "1.234,56", "min_matched": 7}
        path.write_text(json.dumps(table), encoding="utf-8")
        for key in (self.STRELSAU, "zenda"):
            add_shop(self.rules, key, key.title(), "RU-X", "RKR", "1.234,56")

    def setUp(self) -> None:
        super().setUp()
        for shop in (self.STRELSAU, "zenda"):
            self.fill(shop, 0.5)

    def test_figures_and_money(self) -> None:
        self.assertEqual(countries.every(), ("XK", "MK", "RU-X"))
        stats = analytics.product_stats(self.db, "RU-X")
        self.assertEqual((len(stats), {s.shop for s in stats}), (72, {self.STRELSAU, "zenda"}))
        self.assertAlmostEqual(analytics.real_index(self.db, "RU-X", "gpu")[-1].value, 130.0)
        bill = analytics.memory_bill(self.db, "RU-X")
        self.assertAlmostEqual(
            bill.total, analytics.memory_bill(self.db, "XK").total / 2)
        self.assertEqual(self.settings.money_for("RU-X")(1008.5), "Kr 1,008.5")
        self.assertEqual(analytics.index_rule(), analytics.INDEX_RULE + ", 7 in RU-X")

    def test_its_pages(self) -> None:
        for page, said in self.pages("RU-X").items():
            for text in said:
                self.assertNotRegex(text, r"\u20ac|\bden\b|Kosovo|Foleja|Skopje", page)
            if page not in ("ram_sodimm", "sata_ssd"):
                self.assertTrue(any("Kr " in text for text in said), page)

    def test_its_prices_are_read_and_exported(self) -> None:
        rules = scrape.load_rules(self.STRELSAU)
        self.assertEqual(scrape.to_float("999,90", scrape.price_limit(rules), rules["numbers"]),
                         999.9)
        self.assertIsNone(scrape.to_float("1.000,00", scrape.price_limit(rules),
                                          rules["numbers"]))
        ids = {c: self.db.products(c)[0]["id"] for c in countries.every()}
        header, _ = analytics.price_table(self.db, [ids["RU-X"]], self.settings.currency_of)
        self.assertIn("price_RKR", header)
        _, rows = analytics.price_table(self.db, list(ids.values()), self.settings.currency_of)
        self.assertEqual({row[4:6] for row in rows}, {
            ("EUR", "Kosovo"), ("MKD", "North Macedonia"), ("RKR", "Ruritania")})

    def test_older_versions_see_none_of_it(self) -> None:
        self.assertEqual(self.rows("SELECT DISTINCT shop FROM products WHERE active=1"),
                         [("foleja",)])
        self.assertEqual(self.rows("SELECT DISTINCT shop FROM crawls WHERE complete=1"),
                         [("foleja",)])


class NoCountryInTheCodeTests(unittest.TestCase):
    """A country, its currency and its shops are in the rules files, nowhere in the code."""
    # The symbols Settings offers, and the one it starts with.
    ALLOWED = {("config.py", "EUR"), ("config.py", "\u20ac")}

    def written(self, source: str) -> list:
        """The texts in some code that name a country or its money, docstrings aside."""
        known = [countries.get(code) for code in countries.every()]
        codes = {c.code for c in known} | {c.currency.code for c in known}
        signs = {s.strip() for c in known for s in (c.currency.before, c.currency.after)} - {""}
        names = re.compile("|".join([*(re.escape(c.name) for c in known), "\u20ac",
                                     *(rf"(?<!\w){re.escape(s)}(?!\w)" for s in signs)]))
        tree = ast.parse(source)
        said = {id(node.body[0].value) for node in ast.walk(tree)
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef))
                and node.body and isinstance(node.body[0], ast.Expr)}
        return [node.value for node in ast.walk(tree)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
                and id(node) not in said and (node.value in codes or names.search(node.value)
                                              or re.search(r"_(%s)\b" % "|".join(codes),
                                                           node.value))]

    def test_none(self) -> None:
        for path in sorted((ROOT / "nandtrack").rglob("*.py")):
            found = {(path.name, text) for text in self.written(path.read_text(encoding="utf-8"))}
            self.assertEqual(found - self.ALLOWED, set(), path)

    def test_it_would_be_found(self) -> None:
        for line in ("x = 'XK'", "x = f' across Kosovo {y}'", "x = '\u20ac5'", "x = '5 den'",
                     "x = 'price_MKD'", "def f():\n    return 'EUR'"):
            self.assertEqual(len(self.written(line)), 1, line)
        self.assertEqual(self.written("\'\'\'Kosovo\'\'\'\nx = 'a dent, garden'"), [])


class EverythingGoesTests(ElsewhereDb):
    def test_delete_all_data_counts_every_country(self) -> None:
        """Also one with no shop on: it all goes."""
        self.crawl("foleja", NOW, {self.product("foleja", 1): 80.0})
        kosovo = self.db.tally()
        there = self.product(SKOPJE, 1)
        self.crawl(SKOPJE, NOW - timedelta(days=3), {there: 20980.0})
        self.db.set_watched(there, True)
        self.db.add_alert(there, "both", 5, 20980.0)
        self.db.upsert_product(dict(UpgradeTests.OWN, sku="own", country="MK"))
        self.db.set_ignored([self.product(SKOPJE, 2, category="unclassified")])
        self.assertEqual(Settings().shown_countries(), ("XK",))
        now = self.db.tally()
        self.assertEqual({k: now[k] - kosovo[k] for k in kosovo if k != "first_price"},
                         {"prices": 1, "products": 3, "priced": 1, "crawls": 1, "watched": 1,
                          "alerts": 1, "reviewed": 1, "added": 1})
        self.assertEqual(now["first_price"], iso(NOW - timedelta(days=3)))
        from nandtrack import wipe
        from nandtrack.ui.delete_data import lost_lines
        said = dict(lost_lines(wipe.losses(self.db, self.path.parent)))
        self.assertTrue(said["Price history"].startswith("2 prices of 2 products"), said)
        self.assertEqual([said[k] for k in ("Watchlist", "Alerts", "Review decisions",
                                            "Added by you")],
                         ["1 starred product", "1 alert", "1 decision", "1 product"])


if __name__ == "__main__":
    unittest.main()
