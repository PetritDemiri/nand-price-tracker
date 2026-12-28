"""Foleja: its rules, and what they need from the engine - prices split into
euros and cents, stock shown on the tile, no in-stock filter, and a page count
that is the highest link in the pager.

Offline. The sample tests read pages saved in samples/foleja/ (gitignored, so
they skip in a fresh clone); the rest use small inline pages.
"""

from __future__ import annotations

import copy
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import classify, discovery, scrape  # noqa: E402
from nandtrack.catalog import CATEGORIES  # noqa: E402
from nandtrack.config import Settings  # noqa: E402
from nandtrack.db import DELISTED, LISTED, Database  # noqa: E402
from nandtrack.discovery import DAILY, WEEKLY, Crawler  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = Path(os.environ.get("NANDTRACK_SAMPLES", ROOT / "samples")) / "foleja"
GPU = "Teknologji/Kompjuter-Laptop-Tablet/Pjese-per-kompjuter/Kartela-Grafike/"
T0 = datetime(2026, 12, 19, 3, 0, tzinfo=timezone.utc)

RULES = scrape.load_rules("foleja")
GPU_ONLY = copy.deepcopy(RULES)
GPU_ONLY["discovery"]["feeds"] = [{"name": "gpu", "path": GPU}]


def tile(sku="YLL-1", name="Kartelë grafike Palit GeForce RTX 5070, 12GB GDDR7", euros="80",
         cents="00", member=None, stock="in") -> str:
    mark = {"in": '<div class="product-wishlist"></div>',
            "out": '<div class="no-stock-overlay">NUK KA STOK</div>', "": ""}[stock]
    cents = f'<span class="decimal-rounded-price">{cents}</span>' if cents else ""
    paid = (f'<span class="whole-advanced-price"><span>€</span><span>{member[0]}</span>'
            f'<span>{member[1]}</span></span>') if member else ""
    return (f'<div class="card product-box">{mark}<span class="whole-original-price">'
            f'<span class="currency-symbol">€</span> {euros} {cents}</span>{paid}'
            f'<a class="product-name" href="https://www.foleja.com/{sku}/x">{name}</a></div>')


def read(*tiles: str) -> scrape.ListingPage:
    return scrape.parse_listing("<html>" + "".join(tiles) + "</html>", RULES,
                                "https://www.foleja.com/" + GPU)


class PriceTests(unittest.TestCase):
    def test_split_prices(self) -> None:
        for text, value in {"€ 80 00": 80.0, "€ 1,252 00": 1252.0, "€\xa01,252 99": 1252.99,
                            "9 05": 9.05}.items():
            self.assertEqual(scrape.split_price(text, 100000, "1,234.56"), value, text)
        self.assertEqual(scrape.split_price("€ 1.252 50", 100000, "1.234,56"), 1252.5)

    def test_a_price_not_split_as_expected_is_refused(self) -> None:
        for text in ("€ 80", "€ 80.00", "€ 80 00 € 54 10", "€ 80 0", "€ 80 000", "€ 1,25 00", "€",
                     "€ 1.252 50", "€ 1 252 99", "€ 100,000 00", "€ 0 00"):
            self.assertIsNone(scrape.split_price(text, 100000, "1,234.56"), text)

    def test_the_plain_price_type_never_reads_cents_as_hundreds(self) -> None:
        for text in ("€ 80 00", "80 00", "1,252 00", "1 252 00"):
            self.assertIsNone(scrape.to_float(text, 100000), text)
            self.assertIsNone(scrape.to_float(text, 100000, "1,234.56"), text)
        for text, value in {"1 299,00 €": 1299.0, "1\xa0299 €": 1299.0, "1.299,00": 1299.0,
                            "1,299.00": 1299.0, "249.50 €": 249.5, "80,- €": 80.0}.items():
            self.assertEqual(scrape.to_float(text, 100000), value, text)

    def test_a_mistyped_rule_excludes_the_tile_loudly(self) -> None:
        rules = copy.deepcopy(RULES)
        rules["listing"]["fields"]["price"]["type"] = "price"
        with self.assertLogs("nandtrack.scrape", "ERROR"):
            page = scrape.parse_listing(tile(), rules)
        self.assertEqual((page.tiles, page.excluded), ([], 1))


class TileTests(unittest.TestCase):
    def test_the_public_price_is_read_never_the_members(self) -> None:
        page = read(tile(member=("54", "10")))
        self.assertEqual([t.price for t in page.tiles], [80.0])
        self.assertEqual(page.failures, [])

    def test_the_id_comes_from_the_address(self) -> None:
        self.assertEqual([t.id for t in read(tile("KST-200.17")).tiles], ["KST-200.17"])

    def test_stock_needs_evidence_either_way(self) -> None:
        with self.assertLogs("nandtrack.scrape", "WARNING"):
            page = read(tile("A-1"), tile("A-2", stock="out"), tile("A-3", stock=""))
        self.assertEqual([t.stock for t in page.tiles], ["in_stock", "out_of_stock", "unknown"])
        self.assertEqual([f.field for f in page.failures], ["stock"])


class RulesTests(unittest.TestCase):
    def test_the_shop_is_known_but_off(self) -> None:
        self.assertEqual([s.name for s in scrape.shops("XK")], ["Gjirafa50", "Foleja"])
        self.assertEqual(Settings().tracked_shops(), [])
        self.assertEqual(Settings(discovery=True).tracked_shops(), ["gjirafa50"])
        self.assertEqual(scrape.adapter_for_url("https://www.foleja.com/YLL-1/x"), "foleja")

    def test_its_spelling_is_its_own(self) -> None:
        name = "Kartel grafike Gigabyte AORUS GeForce RTX 5070 Ti Infinity, 16GB GDDR7"
        verdicts = [classify.build(scrape.load_rules(s), set(CATEGORIES)).classify(name)
                    for s in ("foleja", "gjirafa50")]
        self.assertEqual([v.category for v in verdicts], ["gpu", None])

    def check_refused(self, change) -> None:
        rules = copy.deepcopy(RULES)
        change(rules)
        with self.assertRaises(scrape.RulesError):
            scrape.validate(rules)

    def test_bad_rules_are_refused(self) -> None:
        fields = lambda r: r["listing"]["fields"]                          # noqa: E731
        for change in (
                lambda r: fields(r).pop("stock"),               # no filter and no marker
                lambda r: fields(r)["stock"].update(map={}),
                lambda r: fields(r)["stock"].update(map={".x": "sold"}),
                lambda r: fields(r)["stock"].update(select=".x"),
                lambda r: r["discovery"].update(total_pages_match="last"),
                lambda r: r["discovery"].update(in_stock_param=["is"])):
            self.check_refused(change)

    def test_page_addresses(self) -> None:
        cfg = discovery.config(RULES)
        self.assertEqual(discovery.page_url(cfg, cfg.feeds[1], 1, False),
                         "https://www.foleja.com/" + GPU + "?order=name-asc")
        self.assertEqual(discovery.page_url(cfg, cfg.feeds[1], 3, False),
                         "https://www.foleja.com/" + GPU + "?p=3&order=name-asc")

    def test_the_page_count_is_the_highest_link(self) -> None:
        html = b'<a href="/x?p=1"></a><a href="/x?order=a&amp;p=12"></a><a href="/x?p=3"></a>'
        cfg = discovery.config(RULES)
        self.assertEqual(discovery.read_total_pages(cfg, html), 12)
        self.assertIsNone(discovery.read_total_pages(cfg, b"<html></html>"))
        first = copy.deepcopy(RULES)
        del first["discovery"]["total_pages_match"]
        self.assertEqual(discovery.read_total_pages(discovery.config(first), html), 1)


class CrawlTests(unittest.TestCase):
    """A shop with only a full pass: every crawl reads every page."""

    def setUp(self) -> None:
        self.db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))
        self.addCleanup(self.db.close)
        self.when = T0
        self.items = {f"YLL-{i}": "out" if i == 4 else "in" for i in range(1, 6)}
        self.urls = []

    def get(self, url: str) -> bytes:
        self.urls.append(url)
        page = int(parse_qs(urlparse(url).query).get("p", ["1"])[0])
        skus = list(self.items)
        pages = -(-len(skus) // 2)
        links = "".join(f'<a href="/x?p={n}"></a>' for n in range(1, pages + 1))
        return (links + "".join(
            tile(s, f"Kartelë grafike Palit GeForce RTX 5070 {s}, 12GB GDDR7", euros="600",
                 stock=self.items[s]) for s in skus[(page - 1) * 2:page * 2])).encode()

    def crawler(self) -> Crawler:
        return Crawler(self.db, GPU_ONLY, get=self.get, wait=lambda s, c: True,
                       now=lambda: self.when)

    def crawl(self):
        result = discovery.run_due(self.db, crawler=self.crawler(), now=self.when)
        self.when += timedelta(days=1)
        return result

    def test_one_daily_pass_takes_stock_from_the_tiles(self) -> None:
        result = self.crawl()
        self.assertEqual((result.kind, result.complete, result.requests), (DAILY, True, 3))
        self.assertFalse(any("is=true" in u for u in self.urls))
        stock = dict(self.db.conn.execute(
            "SELECT p.shop_id, pr.in_stock FROM prices pr JOIN products p ON p.id=pr.product_id"))
        self.assertEqual(stock, {"YLL-1": 1, "YLL-2": 1, "YLL-3": 1, "YLL-4": 0, "YLL-5": 1})

    def test_a_tile_that_does_not_say_is_stored_as_unknown(self) -> None:
        self.items["YLL-2"] = ""
        with self.assertLogs("nandtrack.scrape", "WARNING"):
            self.crawl()
        self.assertEqual([r[0] for r in self.db.conn.execute(
            "SELECT pr.in_stock FROM prices pr JOIN products p ON p.id=pr.product_id "
            "WHERE p.shop_id='YLL-2'")], [None])

    def test_only_daily_crawls_are_ever_due(self) -> None:
        self.assertEqual({self.crawl().kind for _ in range(10)}, {DAILY})
        self.when -= timedelta(days=1) - timedelta(hours=1)
        self.assertIsNone(self.crawl())
        with self.assertRaises(ValueError):
            self.crawler().start(WEEKLY)

    def test_every_crawl_counts_towards_delisting(self) -> None:
        self.crawl()
        del self.items["YLL-5"]
        for day in range(1, 8):
            self.assertEqual(self.db.shop_product("foleja", "YLL-5")["status"], LISTED, day)
            self.crawl()
        self.assertEqual(self.db.shop_product("foleja", "YLL-5")["status"], DELISTED)
        self.assertEqual(self.db.shop_product("foleja", "YLL-4")["status"], LISTED)

    def in_stock(self, sku: str):
        return self.db.stock_flags()[self.db.shop_product("foleja", sku)["id"]]

    def test_one_gone_from_the_lists_is_out_of_stock_at_once(self) -> None:
        self.crawl()
        pid = self.db.shop_product("foleja", "YLL-5")["id"]
        del self.items["YLL-5"]
        with self.assertLogs("nandtrack.discovery", "INFO") as logs:
            result = self.crawl()
        self.assertEqual((result.report["sold_out"], result.report["absent"]), (1, 1))
        self.assertIn("foleja: daily crawl 2 did not find 1 of 4 (25.0%) product(s) that counted "
                      "as in stock, 24 h after the last complete crawl - gpu 1 of 4 (25.0%); "
                      "marked out of stock", "\n".join(logs.output))
        self.assertEqual((self.in_stock("YLL-5"), self.in_stock("YLL-1")), (False, True))
        row = self.db.shop_product("foleja", "YLL-5")
        self.assertEqual((row["status"], row["missed_crawls"]), (LISTED, 1),
                         "one absence, as for any other: selling out adds none")
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM prices WHERE product_id=?",
                                              (pid,)).fetchone()[0], 1, "no price was seen")
        self.items["YLL-5"] = "in"
        self.crawl()
        self.assertTrue(self.in_stock("YLL-5"))

    def test_the_shops_own_word_is_not_a_product_gone_missing(self) -> None:
        self.crawl()
        self.items["YLL-5"] = "out"
        report = self.crawl().report
        self.assertEqual((report["missing"]["products"], report["sold_out"]), (0, 0))
        self.assertFalse(self.in_stock("YLL-5"))

    def test_the_limits_are_gjirafa50s(self) -> None:
        ours, theirs = (discovery.config(scrape.load_rules(s)) for s in ("foleja", "gjirafa50"))
        self.assertEqual((ours.max_sold_out, ours.max_sold_out_category), (0.15, 0.3))
        self.assertEqual((theirs.max_sold_out, theirs.max_sold_out_category), (0.15, 0.3))

    def test_too_many_gone_at_once_are_left_as_they_were(self) -> None:
        self.items = {f"YLL-{i}": "in" for i in range(1, 61)}
        self.crawl()
        for i in range(1, 11):                                       # 10 of 60, 17 %: the feed
            del self.items[f"YLL-{i}"]                               # itself still passes as read
        with self.assertLogs("nandtrack.discovery", "WARNING") as logs:
            result = self.crawl()
        self.assertTrue(result.complete)
        self.assertIsNone(result.report["sold_out"])
        self.assertIn("10 of 60 (16.7%)", logs.output[-1])
        self.assertIn("stock is left as it was", logs.output[-1])
        self.assertTrue(self.in_stock("YLL-1"))

    def test_a_stopped_crawl_carries_on_where_it_was(self) -> None:
        c = self.crawler()
        c.start(DAILY)
        c._clock = iter(range(0, 10_000, 10)).__next__
        first = c.run(budget_seconds=15)
        self.assertFalse(first.finished)
        rest = self.crawler().run()
        self.assertTrue(rest.complete)
        self.assertEqual(len(self.urls), len(set(self.urls)))


@unittest.skipUnless((SAMPLES / "gpu-06.html").exists(), "saved Foleja pages not present")
class SamplePageTests(unittest.TestCase):
    def test_the_whole_graphics_list(self) -> None:
        def get(url):
            page = int(parse_qs(urlparse(url).query).get("p", ["1"])[0])
            return (SAMPLES / f"gpu-{page:02d}.html").read_bytes()

        db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))
        self.addCleanup(db.close)
        c = Crawler(db, GPU_ONLY, get=get, wait=lambda s, c: True)
        c.start(DAILY)
        result = c.run()
        entry = result.report["all/gpu"]
        self.assertTrue(result.complete, entry["failures"])
        self.assertEqual((entry["pages"], entry["excluded"]), (6, 0))
        asus = db.shop_product("foleja", "ELT-200001564")
        self.assertEqual([r["price"] for r in db.conn.execute(
            "SELECT price FROM prices WHERE product_id=?", (asus["id"],))], [108.0])

    def test_a_tile_with_a_members_price(self) -> None:
        page = scrape.parse_listing((SAMPLES / "ram-members.html").read_bytes(), RULES)
        patriot = next(t for t in page.tiles if t.id == "YLL-200012267")
        self.assertEqual((patriot.price, patriot.stock), (80.0, "in_stock"))      # not 54.10

    def test_product_pages(self) -> None:
        expect = {"YLL-200012267": (80.0, "in_stock", "4711378426250"),
                  "KST-200050168": (1640.0, "out_of_stock", "4710562245547"),
                  "ELT-200004049": (1252.0, "in_stock", "4719331357030")}
        for sku, (price, stock, gtin) in expect.items():
            page = scrape.parse_product((SAMPLES / f"product-{sku}.html").read_bytes(), RULES)
            self.assertEqual((page.ok, page.id, page.price, page.stock, page.gtin, page.failures),
                             (True, sku, price, stock, gtin, []))


if __name__ == "__main__":
    unittest.main()
