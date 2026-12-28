"""Anhoch: a shop whose lists come as data, in a country the app doesn't show yet.

Its rules, the reader they need, and the words only it uses.

Offline. The sample tests read lists saved in samples/anhoch/ (gitignored, so they skip
in a fresh clone); the rest use small made-up ones.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from collections import Counter
from datetime import timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import classify, countries, discovery, scrape  # noqa: E402
from nandtrack.catalog import CATEGORIES  # noqa: E402
from nandtrack.db import DELISTED, LISTED, Database  # noqa: E402
from nandtrack.discovery import DAILY, WEEKLY, Crawler  # noqa: E402
from tests.test_discovery_crawl import T0, CrawlTest  # noqa: E402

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
            self.assertEqual((got.tiles, got.ok), ([], False), wrong)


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

    def test_its_product_pages_are_never_read(self) -> None:
        self.assertNotIn("product", RULES)
        self.assertIsNone(scrape.adapter_for_url("https://www.anhoch.com/products/x-2383"))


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
