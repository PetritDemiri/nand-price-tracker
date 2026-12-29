"""Anhoch: a shop whose lists come as data, in the second country.

Its rules, the reader they need, the words only it uses, and its switch. It also stands
in for a shop that is being tried out: hidden, it is crawled only where the settings
file asks for it, without a word of it on screen, and never in the way of the others.

Offline. The sample tests read lists saved in samples/anhoch/ (gitignored, so they skip
in a fresh clone); the rest use small made-up ones.
"""

from __future__ import annotations

import copy
import html
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from collections import Counter
from datetime import timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import classify, countries, decisions, discovery, scrape  # noqa: E402
from nandtrack.catalog import CATEGORIES  # noqa: E402
from nandtrack.config import Settings  # noqa: E402
from nandtrack.db import DELISTED, LISTED, Database  # noqa: E402
from nandtrack.discovery import DAILY, WEEKLY, Crawler  # noqa: E402
from tests.test_discovery_crawl import T0, CrawlTest  # noqa: E402
from tests.test_ui_views import QApplication, WindowTest  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = Path(os.environ.get("NANDTRACK_SAMPLES", ROOT / "samples")) / "anhoch"
RULES = scrape.load_rules("anhoch")
PAGE = "https://www.anhoch.com/products?page=1"
LISTS = ("desktop-ram-memorii", "memorija-za-laptopi", "grafichki-karti", "interni-ssd")


def entry(number=599882383, name="DIMM 16GB DDR5 5600MHz Kingston Fury Beast CL36", price=20980,
          in_stock=True, **more) -> dict:
    """A product, with what the reader uses of it and something it doesn't."""
    shown = f"{price:,}".replace(",", ".") + ",00 ден."
    money = {"amount": f"{price}.0000", "formatted": shown, "currency": "MKD"}
    return {"id": number, "name": name, "slug": f"x-{number % 10000}", "price": money,
            "selling_price": money, "is_in_stock": in_stock, "qty": 3, **more}


def page(entries, last=1) -> bytes:
    return json.dumps({"products": {"current_page": 1, "data": entries, "last_page": last},
                       "brands": []}, ensure_ascii=False).encode("utf-8")


def product_page(product: dict, offer=None, currency="MKD") -> bytes:
    """A product's own page: itself first, then one that is sold with it."""
    amount = float(product["selling_price"]["amount"])
    other = html.escape(json.dumps(entry(5, "SSD 1TB", 5980)))
    return f"""<html><head>
        <meta property="og:url" content="https://www.anhoch.com/products/{product['slug']}">
        <meta property="product:price:amount" content="{offer or int(amount)}">
        <meta property="product:price:currency" content="{currency}"></head><body>
        <product-show :product="{html.escape(json.dumps(product, separators=(",", ":")))}">
        <h1>{html.escape(product['name'])}</h1></product-show>
        <product-card-vertical :product="{other}"></product-card-vertical>
        </body></html>""".encode("utf-8")


def hidden(test: unittest.TestCase) -> None:
    """Anhoch as a shop that is being tried out, for one test."""
    tmp = tempfile.TemporaryDirectory(prefix="nandtrack-rules-", ignore_cleanup_errors=True)
    test.addCleanup(tmp.cleanup)
    folder = Path(tmp.name) / "rules"
    shutil.copytree(scrape.bundled_rules_dir(), folder)
    path = folder / "anhoch.json"
    path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), "hidden": True}), "utf-8")
    patch = mock.patch.object(scrape, "bundled_rules_dir", lambda: folder)
    patch.start()
    test.addCleanup(patch.stop)


def read(*entries, rules=RULES) -> scrape.ListingPage:
    return scrape.parse_listing(page(entries), rules, PAGE)


class ReadingTests(unittest.TestCase):
    def test_a_list_that_is_data(self) -> None:
        got = read(entry(), entry(747067420, "MSI GeForce RTX 5070", 589980, False))
        self.assertEqual(got.failures, [])
        self.assertEqual([(t.id, t.name, t.url, t.price, t.stock, t.old_price) for t in got.tiles], [
            ("599882383", "DIMM 16GB DDR5 5600MHz Kingston Fury Beast CL36",
             "https://www.anhoch.com/products/x-2383", 20980.0, "in_stock", None),
            ("747067420", "MSI GeForce RTX 5070", "https://www.anhoch.com/products/x-7420",
             589980.0, "out_of_stock", None)])

    def refused(self, field: str, **wrong) -> None:
        with self.assertLogs("nandtrack.scrape", "ERROR"):
            got = read(entry(), entry(5, **wrong))
        self.assertEqual((len(got.tiles), got.excluded, got.unread), (1, 1, ["5"]))
        self.assertIn(field, [f.field for f in got.failures])

    def test_the_price_must_be_the_one_a_visitor_sees(self) -> None:
        def money(amount="20980.0000", formatted="20.980,00 ден.", currency="MKD"):
            return {"amount": amount, "formatted": formatted, "currency": currency}
        self.refused("price", selling_price=money(amount="2098.0000"))
        self.refused("price", selling_price=money(amount="20.980,00"))
        self.refused("price", selling_price=money(amount=None))
        self.refused("price", selling_price=money("6000000.0000", "6.000.000,00 ден."))
        self.refused("shown", selling_price=money(formatted="20,980.00 ден."))
        self.refused("currency", selling_price=money(currency="EUR"))
        self.refused("price", selling_price=None)
        self.assertEqual(read(entry(selling_price=money(amount=20980))).tiles[0].price, 20980.0)

    def test_what_is_paid_is_the_special_price(self) -> None:
        got = read(entry(price=19980, special_price={"amount": "19980.0000"},
                         **{"selling_price": entry(price=19980)["selling_price"]}))
        self.assertEqual(got.tiles[0].price, 19980.0)

    def test_other_things_missing(self) -> None:
        self.refused("name", name="")
        self.refused("url", slug=None)
        self.refused("url", slug="../categories/x")
        with self.assertLogs("nandtrack.scrape", "WARNING"):          # the price still counts
            [tile] = read(entry(is_in_stock=None)).tiles
        self.assertEqual((tile.price, tile.stock), (20980.0, "unknown"))

    def test_a_page_that_is_not_the_data(self) -> None:
        for wrong in (b"<html>Please wait...</html>", b'{"products": {"data": [', b"",
                      b'{"products": {"data": {}}}', b'{"products": {"data": [1]}}', b"[]",
                      b'{"message": "Server Error"}', page([])):
            with self.assertLogs("nandtrack.scrape", "ERROR"):
                got = scrape.parse_listing(wrong, RULES, PAGE)
            self.assertEqual((got.tiles, got.excluded, got.ok), ([], 0, False), wrong)


class RulesTests(unittest.TestCase):
    def check_refused(self, change) -> None:
        rules = copy.deepcopy(RULES)
        change(rules)
        with self.assertRaises(scrape.RulesError):
            scrape.validate(rules)

    def test_bad_rules_are_refused(self) -> None:
        fields = lambda r: r["listing"]["fields"]                          # noqa: E731
        for change in (
                lambda r: r["listing"].update(format="xml"),
                lambda r: fields(r)["name"].pop("select"),
                lambda r: fields(r)["name"].update(attr="href"),
                lambda r: fields(r).update(stock={"type": "presence", "map": {"x": "in_stock"}}),
                lambda r: fields(r)["name"].update(prefix="/"),
                lambda r: fields(r)["url"].update(prefix=5),
                lambda r: r.update(headers=["Accept"]),
                lambda r: r.update(headers={"Accept": 1})):
            self.check_refused(change)

    def test_whose_it_is(self) -> None:
        self.assertEqual([RULES[k] for k in ("country", "currency", "numbers")],
                         ["MK", "MKD", "1.234,56"])
        self.assertEqual(countries.get("MK").min_matched, 10)

    def test_the_addresses(self) -> None:
        cfg = discovery.config(RULES)
        self.assertEqual(len(cfg.feeds), 4)
        for number in (1, 2):
            asked = urlparse(discovery.page_url(cfg, cfg.feeds[3], number, False))
            self.assertEqual((asked.netloc, asked.path), ("www.anhoch.com", "/products"))
            self.assertEqual(parse_qs(asked.query), {
                "categories[]": ["interni-ssd"], "sort": ["latest"], "perPage": ["50"],
                "inStockOnly": ["2"], **({"page": ["2"]} if number == 2 else {})})
        self.assertEqual(cfg.delay, (2.0, 3.0))
        self.assertEqual(discovery.read_total_pages(cfg, page([entry()], 2)), 2)
        self.assertIsNone(discovery.read_total_pages(cfg, b"<html></html>"))

    def test_it_asks_for_data(self) -> None:
        import requests
        sent = []

        def send(session, request, **kwargs):
            sent.append(request.headers["Accept"])
            raise requests.ConnectionError
        with mock.patch.object(requests.Session, "send", send):
            for shop in ("anhoch", "foleja"):
                headers = discovery.config(scrape.load_rules(shop)).headers
                with self.assertRaises(requests.ConnectionError):
                    discovery._default_get(headers=headers)("https://shop.example/")
        self.assertEqual(sent, ["application/json", "*/*"])

    def test_gone_from_its_lists_is_as_at_foleja(self) -> None:
        here, foleja = (discovery.config(scrape.load_rules(s)) for s in ("anhoch", "foleja"))
        for rule in ("delist_after", "max_sold_out", "max_sold_out_category", "sane_share",
                     "max_bad_tiles", "page_attempts", "abandon_after", "passes"):
            self.assertEqual(getattr(here, rule), getattr(foleja, rule), rule)

    def test_a_product_page(self) -> None:
        """The number is the one in the lists, so what you add is tied to its listing; the
        price is the shop's own, given twice; and what is sold beside it isn't read."""
        address = "https://www.anhoch.com/products/x-2383"
        self.assertEqual(scrape.adapter_for_url(address), "anhoch")
        got = scrape.parse_product(product_page(entry()), RULES, address)
        self.assertEqual((got.name, got.price, got.stock, got.url, got.id, got.failures), (
            "DIMM 16GB DDR5 5600MHz Kingston Fury Beast CL36", 20980.0, "in_stock", address,
            "599882383", []))
        got = scrape.parse_product(product_page(entry(in_stock=False)), RULES, address)
        self.assertEqual((got.price, got.stock), (20980.0, "out_of_stock"))

    def test_a_product_page_that_contradicts_itself(self) -> None:
        for wrong in ({"offer": 20900}, {"currency": "EUR"}):
            with self.assertLogs("nandtrack.scrape", "ERROR"):
                got = scrape.parse_product(product_page(entry(), **wrong), RULES,
                                           "https://www.anhoch.com/products/x-2383")
            self.assertTrue(got is None or got.price is None or got.failures, wrong)


class WordsTests(unittest.TestCase):
    PLACED = {
        "DIMM 32GB DDR5 6000MHz Kingston Fury Beast CL30 EXPO Kit (2x16)": "ram",
        "DIMM 16GB DDR5 4800MHz ADATA": "ram",
        "SODIMM Notebook Memory 16GB DDR5 5600Mhz": "ram_sodimm",
        "SODIMM Notebook Memory Kingston Fury Impact 16GB CL40 DDR5 5600MHz": "ram_sodimm",
        "Gigabyte Radeon RX 9070 GRE GAMING OC 12GB GDDR6/2xHDMI 2.1b": "gpu",
        "Zotac GeForce RTX 5080 SOLID CORE OC 16GB GDDR7 HDMI/3xDP": "gpu",
        'SSD 2.5" Kingston A400 Series 480GB 7mm': "sata_ssd",
        'SSD 2.5" Kingston KC600 Series 1024GB 7mm': "sata_ssd",
        'SSD 2.5" Verbatim Vi550 Series 1TB 7mm SATA3 520/500 MB/s': "sata_ssd",
        "SSD M.2 Kingston NV3 2280 NVMe 1TB PCIe 4.0 x4 6000/4000 MB/s": "nvme_ssd",
        # Of these the name doesn't say enough, or says two things.
        "DIMM 48GB DDR5 5600MHz Kingston ECC Unbuffered CL46": "unclassified",
        'SSD 2.5" Acme 480GB 7mm': "unclassified",
        "Gigabyte GeForce RTX 5070 laptop 16GB": "unclassified",
        "Gigabyte GAMING RTX 5070 12GB": "unclassified",
        # And these are something else.
        "DIMM 16GB DDR4 3200MHz Kingston ECC Unbuffered CL22 Server Memory": "ignored",
        'SSD 2.5" Kingston DC600M Series 960GB Data Center Enterprise': "ignored",
        "Thermal Grizzly M2 SSD Cooler": "ignored",
        "Thermal Grizzly WireView 2x8pin PCIe GPU Power Consuption Measuring Normal": "ignored",
        "SSD External Samsung T7 1TB USB 3.2 1050MB/s Blue": "ignored",
        'HDD 3.5" 4TB Seagate Barracuda SATA3 256MB': "ignored"}

    def verdict(self, shop: str, name: str) -> str:
        found = classify.build(scrape.load_rules(shop), set(CATEGORIES)).classify(name)
        return found.category or found.status

    def test_where_its_names_go(self) -> None:
        self.assertEqual({name: self.verdict("anhoch", name) for name in self.PLACED}, self.PLACED)

    def test_its_words_are_its_own(self) -> None:
        """The other shops read names as they did."""
        for name in ("DIMM 16GB Kingston 5600MHz", "Gigabyte GeForce RTX 5070 12GB",
                     'SSD 2.5" Kingston A400 Series 480GB 7mm',
                     "WireView GPU Power Consuption Measuring"):
            for shop in ("gjirafa50", "foleja"):
                self.assertEqual(self.verdict(shop, name), "unclassified", (shop, name))
        with_it = json.loads((scrape.bundled_rules_dir() / "classify.json").read_text("utf-8"))
        self.assertNotIn("Netac", with_it["brands"])


class Site:
    """Anhoch's lists, two products a page, and a way to break them. In place of the network."""
    PAGES, PRODUCTS = 7, 11

    def __init__(self) -> None:
        self.lists = {
            LISTS[0]: [entry(100 + i, f"DIMM 16GB DDR5 5600MHz Kingston Fury Beast nr {i}",
                             20000 + i, i < 2) for i in range(3)],
            LISTS[1]: [entry(200, "SODIMM Notebook Memory Netac 16GB DDR4 3200Mhz", 6280)],
            LISTS[2]: [entry(300, "MSI GeForce RTX 5070 VENTUS 12GB GDDR7", 61980)],
            LISTS[3]: [entry(400 + i, f"SSD M.2 Samsung NVMe 990 1TB PCIe 4.0 nr {i}", 11980)
                       for i in range(6)]}
        self.asked, self.error = [], None

    def get(self, url: str) -> bytes:
        self.asked.append(url)
        if self.error is not None:
            if isinstance(self.error, bytes):
                return self.error
            raise self.error
        asked = parse_qs(urlparse(url).query)
        found = self.lists[asked["categories[]"][0]]
        number = int(asked.get("page", ["1"])[0])
        return page(found[(number - 1) * 2:number * 2], -(-len(found) // 2))


class CrawlTests(CrawlTest):
    """Whole crawls, on a clock of their own."""

    def setUp(self) -> None:
        super().setUp()
        self.shop = Site()

    def day(self, number: int):
        self.when = T0 + timedelta(days=number)
        c = self.crawler(RULES)
        c.start(DAILY)
        return c.run()

    def product(self, shop_id: int):
        return self.db.shop_product("anhoch", str(shop_id))

    def test_one_crawl(self) -> None:
        result = self.day(0)
        self.assertTrue(result.complete)
        self.assertEqual(len(self.shop.asked), Site.PAGES)
        self.assertGreaterEqual(self.t, Site.PAGES + (Site.PAGES - 1) * 2.0)                 # with its pauses
        rows = [tuple(r) for r in self.db.conn.execute(
            "SELECT category, price, in_stock, active, source FROM products JOIN prices "
            "ON product_id = products.id ORDER BY products.id")]
        self.assertEqual(rows[:4], [("ram", 20000.0, 1, 2, "anhoch"), ("ram", 20001.0, 1, 2, "anhoch"),
                                    ("ram", 20002.0, 0, 2, "anhoch"),
                                    ("ram_sodimm", 6280.0, 1, 2, "anhoch")])
        self.assertEqual(len(rows), Site.PRODUCTS)
        self.assertEqual(self.db.products(KOSOVO), [])
        self.assertEqual(len(self.db.products("MK")), Site.PRODUCTS)

    def test_every_crawl_is_a_daily_one(self) -> None:
        self.assertEqual(self.crawler(RULES).cfg.passes, {DAILY: (discovery.ALL,)})
        with self.assertRaises(ValueError):
            self.crawler(RULES).start(WEEKLY)

    def test_sold_out_and_gone(self) -> None:
        """Sold out, it stays in the list and says so. Gone from it, it counts as sold out at
        once, and as no longer listed after a week."""
        self.day(0)
        self.shop.lists[LISTS[0]][0]["is_in_stock"] = False
        gone = self.shop.lists[LISTS[3]].pop()
        self.day(1)
        stock = self.db.stock_flags()
        self.assertEqual((stock[self.product(100)["id"]], stock[self.product(101)["id"]],
                          stock[self.product(gone["id"])["id"]]), (False, True, False))
        prices = "SELECT COUNT(*) FROM prices WHERE product_id=?"
        self.assertEqual([self.db.conn.execute(prices, (self.product(i)["id"],)).fetchone()[0]
                          for i in (100, gone["id"])], [2, 1])
        for number in range(2, 8):
            self.assertEqual(self.product(gone["id"])["status"], LISTED, number)
            self.day(number)
        self.assertEqual(self.product(gone["id"])["status"], DELISTED)
        self.shop.lists[LISTS[3]].append(gone)
        self.day(8)
        self.assertEqual(self.product(gone["id"])["status"], LISTED)

    def test_a_page_to_look_at_leaves_everything_as_it_was(self) -> None:
        self.day(0)
        before = [tuple(r) for r in self.db.conn.execute("SELECT * FROM prices")]
        stock = self.db.stock_flags()
        self.shop.error = b"<html>Please wait...</html>"
        with self.assertLogs("nandtrack", "ERROR"):
            result = self.day(1)
        self.assertEqual((result.finished, result.complete), (True, False))
        self.assertEqual([tuple(r) for r in self.db.conn.execute("SELECT * FROM prices")], before)
        self.assertEqual(self.db.stock_flags(), stock)


class SwitchTests(unittest.TestCase):
    def test_off_for_everyone(self) -> None:
        settings = Settings(discovery=True, shops={"foleja": True})
        self.assertEqual((settings.unseen_shops(), settings.tracked_shops()),
                         ([], ["gjirafa50", "foleja"]))
        settings.track("anhoch", True)
        self.assertEqual((settings.unseen_shops(), settings.tracked_shops()),
                         ([], ["gjirafa50", "foleja", "anhoch"]))

    def test_named_in_the_settings_file_it_is_on_until_you_say_otherwise(self) -> None:
        settings = self.saved()
        self.assertEqual((settings.unseen_shops(), settings.tracked_shops()),
                         ([], ["gjirafa50", "anhoch"]))
        settings.track("anhoch", False)
        settings.save()
        settings = Settings.load()
        self.assertEqual((settings.unseen_shops(), settings.tracked_shops(),
                          settings.collect_unseen), ([], ["gjirafa50"], ["anhoch"]))

    def saved(self) -> Settings:
        from nandtrack.paths import config_path
        self.addCleanup(lambda: config_path().unlink(missing_ok=True))
        config_path().write_text('{"collect_unseen": ["anhoch"], "discovery": true}', "utf-8")
        return Settings.load()

    def test_hidden_no_switch_turns_it_on(self) -> None:
        hidden(self)
        everything = Settings(discovery=True, shops={"foleja": True, "anhoch": True})
        self.assertEqual((everything.unseen_shops(), everything.tracked_shops()),
                         ([], ["gjirafa50", "foleja"]))

    def test_hidden_only_the_settings_file_does(self) -> None:
        hidden(self)
        settings = self.saved()
        self.assertEqual((settings.unseen_shops(), settings.tracked_shops()),
                         (["anhoch"], ["gjirafa50"]))
        settings.save()                              # as the app does at any change in Settings
        self.assertEqual(Settings.load().unseen_shops(), ["anhoch"])

    def test_anything_else_there_is_off(self) -> None:
        for wrong in (None, True, "anhoch", {"anhoch": True}, 1, [], [None, ["x"], "nowhere"]):
            self.assertEqual(Settings(collect_unseen=wrong).tracked_shops(), [], wrong)
        hidden(self)
        for wrong in (None, True, "anhoch", {"anhoch": True}, 1, [], [None, ["x"], "nowhere"],
                      ["foleja"]):                   # which has a switch, in Settings
            self.assertEqual(Settings(collect_unseen=wrong).unseen_shops(), [], wrong)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class RoundTests(unittest.TestCase):
    """A round of the worker with a shop from Kosovo and this one, hidden."""

    def setUp(self) -> None:
        hidden(self)
        from nandtrack import fetcher
        from tests.test_discovery_crawl import RULES as GJIRAFA, FakeShop
        self.fetcher = fetcher
        self.path = Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"
        self.kosovo, self.site, self.heard = FakeShop(), Site(), []
        self.kosovo.on_get = lambda url: self.heard.append("kosovo")
        sites = {"gjirafa50": (GJIRAFA, self.kosovo), "anhoch": (RULES, self.site)}
        build = Crawler.__init__

        def crawler(this, db, rules=None, *, retailer="gjirafa50", **kw):
            build(this, db, sites[retailer][0], get=sites[retailer][1].get,
                  wait=lambda seconds, cancel: not cancel.is_set())
        for target, name, new in (
                (Crawler, "__init__", crawler), (fetcher.net, "reachable", lambda *a: self.online),
                (fetcher, "build_sources", lambda *a, **k: [])):
            patch = mock.patch.object(target, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        self.online = True

    def worker(self, unseen=("anhoch",)):
        worker = self.fetcher.FetchWorker(
            str(self.path), 3600, False, Settings(discovery=True, collect_unseen=list(unseen)))
        worker._db = Database(str(self.path))
        self.addCleanup(worker._db.close)
        for name in ("started_cycle", "finished_cycle", "catalog_changed", "crawl_progress",
                     "connection_changed"):
            getattr(worker, name).connect(
                lambda *said, name=name: self.heard.append((name, *said)))
        self.site.asked = self.asked = Asked(self.heard)
        return worker

    def rows(self, sql: str) -> list:
        db = sqlite3.connect(self.path)
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()

    def test_it_comes_after_the_round_and_says_nothing(self) -> None:
        self.worker(unseen=()).poll()
        without, self.heard = self.heard, []
        self.kosovo.on_get = lambda url: self.heard.append("kosovo")
        self.path = self.path.with_name("other.db")
        self.worker().poll()
        self.assertEqual(self.heard[-Site.PAGES:], ["anhoch"] * Site.PAGES)
        self.assertEqual(self.heard[:-Site.PAGES], without)
        self.assertEqual(without[-1][0], "finished_cycle")
        self.assertNotIn("nhoch", repr(self.heard[:-Site.PAGES]))
        self.assertEqual(self.rows("SELECT shop, state, complete FROM crawls ORDER BY id"),
                         [("gjirafa50", "done", 1), ("anhoch", "done", 2)])

    def test_once_a_day(self) -> None:
        worker = self.worker()
        worker.poll()
        worker.poll()
        worker.crawl_now()                           # Kosovo's, which is what the button says
        self.assertEqual(len(self.asked), Site.PAGES)
        self.assertEqual(self.rows("SELECT shop, COUNT(*) FROM crawls GROUP BY shop"),
                         [("anhoch", 1), ("gjirafa50", 2)])

    def test_nothing_is_asked_while_it_is_off(self) -> None:
        self.worker(unseen=()).poll()
        self.assertEqual(self.site.asked, [])

    def kosovos(self) -> list:
        return [self.rows(sql) for sql in (
            "SELECT kind, state, complete FROM crawls WHERE shop='gjirafa50'",
            "SELECT sku, name, category, status, missed_crawls FROM products "
            "WHERE shop='gjirafa50' ORDER BY sku",
            "SELECT sku, price, in_stock FROM prices JOIN products ON products.id=product_id "
            "WHERE shop='gjirafa50' ORDER BY sku, ts")]

    def test_however_it_fails_only_the_log_knows(self) -> None:
        import requests
        self.worker(unseen=()).poll()
        heard, kosovo = self.heard, self.kosovos()
        for i, wrong in enumerate((
                requests.ConnectionError("refused"), requests.Timeout("slow"), OSError("?"),
                b"<html>Please wait...</html>", b"", RuntimeError("anything"))):
            self.heard, self.path = [], self.path.with_name(f"failed{i}.db")
            self.kosovo.on_get = lambda url: self.heard.append("kosovo")
            worker = self.worker()
            self.site.error = wrong
            with self.assertLogs("nandtrack", "WARNING"):
                worker.poll()
            self.assertEqual([h for h in self.heard if h != "anhoch"], heard, wrong)
            self.assertEqual(self.kosovos(), kosovo, wrong)
            self.assertIsNone(worker._lost_since)
            self.assertFalse(worker._busy)
        # Even a name that isn't found is no sign that the connection is gone.
        self.heard, self.path = [], self.path.with_name("offline.db")
        self.kosovo.on_get = lambda url: self.heard.append("kosovo")
        worker = self.worker()
        self.site.error = requests.ConnectionError()
        with mock.patch.object(discovery, "no_network", lambda exc: True):
            worker.poll()
        self.assertEqual([h for h in self.heard if h != "anhoch"], heard)

    def test_nor_does_an_error_in_the_app_itself(self) -> None:
        for what in ("run_shops", "due"):
            worker = self.worker()
            real = getattr(discovery, what)

            def broken(db, shops, *args, _real=real, **kw):
                if "anhoch" in shops:
                    raise MemoryError("made up")
                return _real(db, shops, *args, **kw)
            with mock.patch.object(discovery, what, broken), \
                    self.assertLogs("nandtrack", "ERROR"):
                worker.poll()
            self.assertEqual(self.heard[-1][0], "finished_cycle")
            self.assertEqual(self.heard[-1][3], "")

    def test_not_without_a_connection_nor_while_closing(self) -> None:
        worker = self.worker()
        worker._connection_lost()
        self.online = False
        worker.poll()
        self.assertEqual(self.site.asked, [])
        self.online = True
        worker.finished_cycle.connect(lambda *a: worker.cancel())
        with mock.patch.object(discovery, "run_shops", wraps=discovery.run_shops) as run:
            worker.poll()
        # Not even the database is opened: Delete all data may just have removed it.
        self.assertEqual([call.args[1] for call in run.call_args_list], [["gjirafa50"]])

    def test_not_when_the_round_finds_the_connection_gone(self) -> None:
        import requests
        worker, self.online = self.worker(), False
        with mock.patch.object(self.kosovo, "get", side_effect=requests.ConnectionError), \
                self.assertLogs("nandtrack", "WARNING"):
            worker.poll()
        self.assertIsNotNone(worker._lost_since)
        self.assertEqual(self.site.asked, [])

    def test_closing_during_it(self) -> None:
        worker = self.worker()
        get = self.site.get

        def close_then(url):
            worker.cancel()
            return get(url)
        with mock.patch.object(self.site, "get", close_then):
            worker.poll()
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.rows("SELECT state FROM crawls WHERE shop='anhoch'"), [("running",)])
        self.path.rename(self.path.with_name("moved.db"))             # nothing holds the file

    def test_it_may_take_a_few_minutes_of_a_round(self) -> None:
        with mock.patch.object(discovery, "run_shops", return_value=[]) as run:
            self.worker().poll()
        unseen = [call for call in run.call_args_list if call.args[1] == ["anhoch"]]
        self.assertEqual([call.kwargs["budget_seconds"] for call in unseen], [180])


class Asked(list):
    """What Anhoch was asked for, noted among what the window heard."""

    def __init__(self, heard: list) -> None:
        super().__init__()
        self.heard = heard

    def append(self, url: str) -> None:
        super().append(url)
        self.heard.append("anhoch")


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class UnseenTests(WindowTest):
    """Hidden, with its products in the database and its crawls on: no page has a word of it."""

    def setUp(self) -> None:
        super().setUp()
        hidden(self)

    def test_no_page_and_no_file_names_it(self) -> None:
        from nandtrack.ui.add_product import AddProductDialog
        from tests.test_countries import PAGES, _all_items
        site = Site()
        site.lists[LISTS[0]].append(entry(190, "DIMM 48GB DDR5 5600MHz ECC", 106980))
        crawler = Crawler(self.db, RULES, get=site.get, wait=lambda s, c: True)
        crawler.start(DAILY)
        self.assertTrue(crawler.run().complete)
        self.assertEqual((self.db.review_count("MK"), self.db.products("MK"),
                          self.db.complete_crawls("MK"), self.db.last_ts("MK")), (0, [], [], None))
        self.settings.collect_unseen = ["anhoch"]
        self.settings.track("anhoch", True)
        window = self.window()
        for key in PAGES:
            window.show_view(key)
            for text in [*_all_items(window), window.windowTitle(), window.tray.toolTip()]:
                self.assertNotRegex(text, r"nhoch|\bden\b|Skopje", key)
                # The switch is there, unseen, with a button for every country there is.
                if "Macedonia" in text:
                    self.assertTrue(window.switch.isHidden())
        dialog = AddProductDialog(self.db, self.settings)
        self.addCleanup(dialog.deleteLater)
        dialog.name.setText("One")
        dialog.url.setText("https://www.anhoch.com/products/x-2383")
        self.assertFalse(dialog._ok.isEnabled())     # it would be gone from sight at once

    def test_the_decisions_that_ship_have_none_of_it(self) -> None:
        site = Site()
        site.lists[LISTS[3]] = [entry(401, 'SSD 2.5" Kingston A400 Series 480GB 7mm', 5980),
                                entry(402, 'SSD 2.5" Acme 480GB 7mm', 5980),
                                entry(403, 'SSD 2.5" Acme 960GB 7mm', 9980)]
        crawler = Crawler(self.db, RULES, get=site.get, wait=lambda s, c: True)
        crawler.start(DAILY)
        crawler.run()
        self.db.set_ignored([self.db.shop_product("anhoch", "402")["id"]])
        found, renamed, _ = decisions.collect(self.db.conn, decisions.Shipped())
        self.assertEqual((found.shops, renamed), ({}, []))
        with mock.patch.object(decisions, "_hidden", set):
            found, _, _ = decisions.collect(self.db.conn, decisions.Shipped())
        self.assertEqual(set(found.shops["anhoch"]), {"401", "402"})
        target, said = Path(tempfile.mkdtemp(dir=_HOME)) / "decisions.json", []
        with mock.patch("builtins.print", lambda text, **k: said.append(text)):
            decisions.main(["--db", self.db.path, "--to", str(target)])
        self.assertNotIn("nhoch", target.read_text("utf-8") + "".join(said))
        self.assertNotIn("still wait", "".join(said))


@unittest.skipUnless(SAMPLES.is_dir(), "no saved lists")
class SampleTests(unittest.TestCase):
    def tiles(self, *names) -> list:
        found = []
        for name in names:
            got = scrape.parse_listing((SAMPLES / f"{name}.json").read_bytes(), RULES, PAGE)
            self.assertEqual((got.excluded, got.failures), (0, []), name)
            found += got.tiles
        return found

    def test_every_product_of_its_four_lists(self) -> None:
        rules = classify.build(RULES, set(CATEGORIES))
        listed, in_stock, review = Counter(), Counter(), []
        for tile in self.tiles("ram-all-1", "laptop-ram-all-1", "gpu-all-1", "ssd-all-1",
                               "ssd-all-2"):
            verdict = rules.classify(tile.name)
            listed[verdict.category or verdict.status] += 1
            if tile.stock == "in_stock" and verdict.category:
                in_stock[verdict.category] += 1
            if verdict.status == classify.UNCLASSIFIED:
                review.append(tile.name)
        self.assertEqual(listed, {"ram": 39, "ram_sodimm": 18, "gpu": 29, "sata_ssd": 22,
                                  "nvme_ssd": 30, "ignored": 7, "unclassified": 1})
        self.assertEqual(in_stock, {"ram": 10, "ram_sodimm": 7, "gpu": 15, "sata_ssd": 8,
                                    "nvme_ssd": 20})
        self.assertEqual(review, ["DIMM 48GB DDR5 5600MHz Kingston ECC Unbuffered CL46"])

    def test_nothing_of_its_other_lists_gets_in(self) -> None:
        rules = classify.build(RULES, set(CATEGORIES))
        for tile in self.tiles("hdd-all-1", "extssd-all-1", "exthdd-all-1", "enclosures-all-1"):
            self.assertIsNone(rules.classify(tile.name).category, tile.name)

    def test_the_prices(self) -> None:
        prices = [t.price for t in self.tiles("gpu-all-1")]
        self.assertEqual((min(prices), max(prices)), (2480.0, 589980.0))


if __name__ == "__main__":
    unittest.main()
