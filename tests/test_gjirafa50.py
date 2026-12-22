"""Gjirafa50 adapter tests. Offline: nothing here touches the live site.

Sample tests read the pages saved in samples/ (gitignored, so absent in a fresh
clone - they skip with a reason). The failure-path tests use small inline pages
and run anywhere.

Run from the project root:  python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import json
import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import scrape, sources  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = Path(os.environ.get("NANDTRACK_SAMPLES", ROOT / "samples"))

PRODUCTS = {
    # file: (name, price, old_price, stock, url)
    "gpu-nostock": (
        "Kartelë grafike Palit GeForce RTX 4070 Ti SUPER JetStream OC, 16GB GDDR6X, "
        "8448 CUDA, e zezë",
        1099.50, None, "out_of_stock",
        "https://gjirafa50.com/kartele-grafike-palit-geforce-rtx-4070-ti-super-jetstream"
        "-oc-16gb-gddr6x-8448-cuda-e-zeze"),
    "nvme-discount": (
        "SSD Samsung 9100 PRO, 1TB, PCIe 5.0 NVMe M.2",
        249.50, 295.50, "in_stock",
        "https://gjirafa50.com/ssd-samsung-9100-pro-1tb-pcie-50-nvme-m2"),
    "ram-discount": (
        "Memorie RAM Corsair Vengeance RGB, 16GB DDR5, 6000MHz, CL38, e zezë",
        519.50, 609.50, "in_stock",
        "https://gjirafa50.com/memorie-ram-corsair-vengeance-rgb-16gb-ddr5-6000mhz-cl38-e-zeze"),
    "expensive": (
        "Memorie RAM Corsair DDR5, 64GB KIT 2x32GB, 5600MT/s",
        1521.50, None, "in_stock",
        "https://gjirafa50.com/memorie-ram-corsair-ddr5-64gb-kit-2x32gb-5600mts"),
}
LISTINGS = {
    "listing-p1": ("https://gjirafa50.com/per-kompjuter-disk", 21),
    "listing-p2": ("https://gjirafa50.com/per-kompjuter-disk?pagenumber=2&orderby=&hls=false"
                   "&is=false", 22),
}


def sample(name: str) -> bytes:
    path = SAMPLES / f"{name}.html"
    if not path.exists():
        raise unittest.SkipTest(f"{path} not found - fetch the samples first")
    return path.read_bytes()


def page(price: str = "249.50", old: str = "295.50", visible: str = "249.50 €",
         availability: str = "https://schema.org/InStock", canonical: bool = True,
         offers: bool = True) -> str:
    """A minimal product page in the shape Gjirafa50 serves."""
    old_span = (f'<span class="non-discounted-price line-through">{old} €</span>'
                if old else "")
    offer = (f'<div itemprop="offers" itemscope itemtype="https://schema.org/Offer">'
             f'<meta itemprop="price" content="{price}" />'
             f'<meta itemprop="availability" content="{availability}" /></div>'
             if offers else "")
    link = '<link rel="canonical" href="https://gjirafa50.com/test-item" />' if canonical else ""
    return f"""<html><head>{link}</head><body><div data-productid="513094">
      <div class="prices product-price">
        <span class="hidden non-discounted-price price-without-discount-value-1"></span>
        {old_span}
        <span id="price-value-1" class="product-price-1">{visible}</span>
      </div>
      <div itemtype="https://schema.org/Product" itemscope>
        <meta itemprop="name" content="Test item" />
        <div itemprop="brand" itemscope><meta itemprop="name" content="Brand" /></div>
        {offer}
      </div></div></body></html>"""


def tile(pid: str = "1", price: str = "10.50 €", old: str = "", title: bool = True) -> str:
    old_span = f'<span class="price old-price">{old}</span>' if old else ""
    head = (f'<h3 class="product-title"><a href="/item-{pid}">Item {pid}</a></h3>'
            if title else "")
    return f"""<div class="product-item" data-productid="{pid}">{head}
      <section class="prices"><span class="price main">{price}</span>{old_span}</section></div>"""


class RulesTests(unittest.TestCase):
    def setUp(self) -> None:
        shutil.rmtree(Path(_HOME) / "rules", ignore_errors=True)

    def test_shipped_rules_are_valid(self) -> None:
        rules = scrape.load_rules("gjirafa50")
        self.assertEqual(rules["retailer"], "gjirafa50")
        self.assertNotIn("_override", rules)

    def test_every_rule_names_its_source(self) -> None:
        rules = scrape.load_rules("gjirafa50")
        for section in ("product", "listing"):
            for name, spec in rules[section]["fields"].items():
                self.assertTrue(spec.get("source"), f"{section}.{name} has no 'source'")

    def test_url_maps_to_adapter(self) -> None:
        self.assertEqual(scrape.adapter_for_url("https://gjirafa50.com/x"), "gjirafa50")
        self.assertEqual(scrape.adapter_for_url("https://www.gjirafa50.com/x"), "gjirafa50")
        self.assertIsNone(scrape.adapter_for_url("https://notgjirafa50.com/x"))
        self.assertIsNone(scrape.adapter_for_url("https://example.com/x"))

    def test_override_fixes_one_rule_and_keeps_the_rest(self) -> None:
        folder = Path(_HOME) / "rules"
        folder.mkdir()
        (folder / "gjirafa50.json").write_text(json.dumps(
            {"product": {"fields": {"price": {"select": "span.new-price"}}}}), encoding="utf-8")
        rules = scrape.load_rules("gjirafa50")
        price = rules["product"]["fields"]["price"]
        self.assertEqual(price["select"], "span.new-price")
        self.assertEqual(price["type"], "price")              # merged, not replaced
        self.assertIn("stock", rules["product"]["fields"])
        self.assertIn("_override", rules)

    def test_broken_override_is_logged_and_ignored(self) -> None:
        folder = Path(_HOME) / "rules"
        folder.mkdir()
        (folder / "gjirafa50.json").write_text("{ not json", encoding="utf-8")
        with self.assertLogs("nandtrack.scrape", "ERROR") as logs:
            rules = scrape.load_rules("gjirafa50")
        self.assertIn("ignoring rules override", logs.output[0])
        self.assertNotIn("_override", rules)

    def test_invalid_override_is_logged_and_ignored(self) -> None:
        folder = Path(_HOME) / "rules"
        folder.mkdir()
        (folder / "gjirafa50.json").write_text(json.dumps(
            {"product": {"fields": {"price": {"type": "money"}}}}), encoding="utf-8")
        with self.assertLogs("nandtrack.scrape", "ERROR") as logs:
            rules = scrape.load_rules("gjirafa50")
        self.assertIn("unknown type", logs.output[0])
        self.assertEqual(rules["product"]["fields"]["price"]["type"], "price")


class SampleProductTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = scrape.load_rules("gjirafa50")

    def test_product_pages(self) -> None:
        for name, (title, price, old, stock, url) in PRODUCTS.items():
            with self.subTest(name):
                result = scrape.parse_product(sample(name), self.rules, url)
                self.assertTrue(result.ok, result.failures)
                self.assertEqual(result.failures, [])
                self.assertEqual(result.name, title)
                self.assertEqual(result.price, price)
                self.assertEqual(result.old_price, old)
                self.assertEqual(result.stock, stock)
                self.assertEqual(result.url, url)

    def test_discounted_price_is_not_the_analytics_value(self) -> None:
        # The analytics block near the top holds 295.50 - the old price.
        html = sample("nvme-discount")
        self.assertIn(b"value: 295.50", html)
        result = scrape.parse_product(html, self.rules, PRODUCTS["nvme-discount"][4])
        self.assertEqual(result.price, 249.50)


class SampleListingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = scrape.load_rules("gjirafa50")

    def test_listing_pages(self) -> None:
        seen = {}
        for name, (url, discounted) in LISTINGS.items():
            with self.subTest(name):
                result = scrape.parse_listing(sample(name), self.rules, url)
                self.assertEqual(result.failures, [])
                self.assertEqual(result.excluded, 0)
                self.assertEqual(len(result.tiles), 24)
                self.assertEqual(sum(t.old_price is not None for t in result.tiles), discounted)
                for t in result.tiles:
                    self.assertEqual(t.stock, scrape.UNKNOWN)
                    self.assertTrue(t.id.isdigit())
                    self.assertTrue(t.name)
                    self.assertTrue(t.url.startswith("https://gjirafa50.com/"))
                    self.assertGreater(t.price, 0)
                    if t.old_price is not None:
                        self.assertGreater(t.old_price, t.price)
                ids = [t.id for t in result.tiles]
                self.assertEqual(len(ids), len(set(ids)))
                seen[name] = set(ids)
        if len(seen) == 2:
            self.assertFalse(seen["listing-p1"] & seen["listing-p2"])

    def test_tile_price_matches_its_data_attribute(self) -> None:
        # Independent cross-check against data-discountedprice="149,5000".
        from bs4 import BeautifulSoup
        for name, (url, _) in LISTINGS.items():
            with self.subTest(name):
                html = sample(name)
                attrs = {n["data-productid"]: float(n["data-discountedprice"].replace(",", "."))
                         for n in BeautifulSoup(html, "html.parser")
                         .select("div.product-item[data-productid]")}
                for t in scrape.parse_listing(html, self.rules, url).tiles:
                    self.assertEqual(t.price, attrs[t.id], t.name)

    def test_first_tile_exactly(self) -> None:
        result = scrape.parse_listing(sample("listing-p1"), self.rules, LISTINGS["listing-p1"][0])
        first = result.tiles[0]
        self.assertEqual(first.id, "190474")
        self.assertEqual(first.name, 'Disk HDD WD Blue, 2TB, 3.5" SATA III (WD20EARZ)')
        self.assertEqual(first.url, "https://gjirafa50.com/disk-hdd-wd-blue-2tb-35-sata-iii-wd20earz")
        self.assertEqual((first.price, first.old_price), (149.50, 203.50))


class FailureTests(unittest.TestCase):
    """A rule that matches nothing is always reported, never skipped quietly."""

    def setUp(self) -> None:
        shutil.rmtree(Path(_HOME) / "rules", ignore_errors=True)
        self.rules = scrape.load_rules("gjirafa50")

    def test_happy_inline_page(self) -> None:
        result = scrape.parse_product(page(), self.rules, "https://gjirafa50.com/test-item")
        self.assertTrue(result.ok)
        self.assertEqual((result.price, result.old_price, result.stock), (249.5, 295.5, "in_stock"))

    def test_missing_price_fails_and_is_logged(self) -> None:
        with self.assertLogs("nandtrack.scrape", "ERROR") as logs:
            result = scrape.parse_product(page(offers=False), self.rules, "https://gjirafa50.com/t")
        self.assertFalse(result.ok)
        self.assertIsNone(result.price)
        failed = {f.field for f in result.failures if f.severity == "fail"}
        self.assertEqual(failed, {"price"})
        text = "\n".join(logs.output)
        self.assertIn("'price'", text)
        self.assertIn("matched nothing", text)
        self.assertIn("meta[itemprop=price]", text)              # the selector is named
        self.assertIn("https://gjirafa50.com/t", text)           # and the page

    def test_missing_stock_keeps_price_and_says_unknown(self) -> None:
        html = page().replace('<meta itemprop="availability" content="https://schema.org/InStock" />', "")
        with self.assertLogs("nandtrack.scrape", "WARNING") as logs:
            result = scrape.parse_product(html, self.rules, "https://gjirafa50.com/t")
        self.assertTrue(result.ok)
        self.assertEqual(result.stock, scrape.UNKNOWN)
        self.assertIn("'stock'", logs.output[0])

    def test_unmapped_stock_value_is_reported(self) -> None:
        with self.assertLogs("nandtrack.scrape", "WARNING") as logs:
            result = scrape.parse_product(page(availability="https://schema.org/Teleported"),
                                          self.rules, "https://gjirafa50.com/t")
        self.assertEqual(result.stock, scrape.UNKNOWN)
        self.assertIn("'Teleported' is not in the map", logs.output[0])

    def test_absent_old_price_is_normal_and_silent(self) -> None:
        with self.assertNoLogs("nandtrack.scrape"):
            result = scrape.parse_product(page(old=""), self.rules, "https://gjirafa50.com/t")
        self.assertTrue(result.ok)
        self.assertIsNone(result.old_price)

    def test_unreadable_old_price_is_reported(self) -> None:
        with self.assertLogs("nandtrack.scrape", "WARNING") as logs:
            result = scrape.parse_product(page(old="call us"), self.rules, "https://gjirafa50.com/t")
        self.assertTrue(result.ok)
        self.assertIsNone(result.old_price)
        self.assertIn("'old_price'", logs.output[0])

    def test_old_price_below_price_is_dropped_and_reported(self) -> None:
        with self.assertLogs("nandtrack.scrape", "WARNING") as logs:
            result = scrape.parse_product(page(old="199.00"), self.rules, "https://gjirafa50.com/t")
        self.assertTrue(result.ok)
        self.assertIsNone(result.old_price)
        self.assertIn("should be greater than price", logs.output[0])

    def test_visible_price_disagreeing_with_microdata_fails(self) -> None:
        with self.assertLogs("nandtrack.scrape", "ERROR") as logs:
            result = scrape.parse_product(page(visible="999.00 €"), self.rules,
                                          "https://gjirafa50.com/t")
        self.assertFalse(result.ok)
        self.assertIn("should equal price", logs.output[0])

    def test_missing_canonical_fails(self) -> None:
        with self.assertLogs("nandtrack.scrape", "ERROR"):
            result = scrape.parse_product(page(canonical=False), self.rules, "https://gjirafa50.com/t")
        self.assertFalse(result.ok)
        self.assertEqual([f.field for f in result.failures], ["url"])

    def test_listing_with_no_tiles_fails(self) -> None:
        with self.assertLogs("nandtrack.scrape", "ERROR") as logs:
            result = scrape.parse_listing("<html><body>redesigned</body></html>", self.rules,
                                          "https://gjirafa50.com/c")
        self.assertFalse(result.ok)
        self.assertEqual(result.tiles, [])
        self.assertIn("matched no product tiles", logs.output[0])

    def test_broken_tile_is_excluded_loudly_and_others_kept(self) -> None:
        html = "<html><body>" + tile("1") + tile("2", price="") + tile("3", title=False) \
            + tile("4", old="12.00 €") + "</body></html>"
        with self.assertLogs("nandtrack.scrape", "ERROR") as logs:
            result = scrape.parse_listing(html, self.rules, "https://gjirafa50.com/c")
        self.assertEqual([t.id for t in result.tiles], ["1", "4"])
        self.assertEqual(result.excluded, 2)
        text = "\n".join(logs.output)
        self.assertIn("tile 2 (id 2)", text)
        self.assertIn("tile 3 (id 3)", text)
        self.assertIn("excluded", text)
        self.assertEqual(result.tiles[1].old_price, 12.0)
        self.assertTrue(all(t.stock == scrape.UNKNOWN for t in result.tiles))


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.content = body
        self.text = body.decode("utf-8", "replace")
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class HttpSourceTests(unittest.TestCase):
    """The adapter wired into the polling source, with the network faked."""

    def setUp(self) -> None:
        shutil.rmtree(Path(_HOME) / "rules", ignore_errors=True)
        self.pages = {PRODUCTS[n][4]: sample(n) for n in ("nvme-discount", "gpu-nostock")}
        self.products = [
            {"id": 1, "sku": "nvme", "name": "nvme"},
            {"id": 2, "sku": "gpu", "name": "gpu"},
            {"id": 3, "sku": "broken", "name": "broken"},
            {"id": 4, "sku": "unmapped", "name": "unmapped"},
        ]
        config = {"retailer": "mine", "products": {
            "nvme": {"url": PRODUCTS["nvme-discount"][4], "adapter": "gjirafa50"},
            "gpu": {"url": PRODUCTS["gpu-nostock"][4], "adapter": "gjirafa50"},
            "broken": {"url": "https://gjirafa50.com/redesigned", "adapter": "gjirafa50"},
        }}
        (Path(_HOME) / "sources.json").write_text(json.dumps(config), encoding="utf-8")

    def tearDown(self) -> None:
        (Path(_HOME) / "sources.json").unlink(missing_ok=True)

    def fake_get(self, url, **_kw):
        return FakeResponse(self.pages.get(url, b"<html><body>redesigned</body></html>"))

    def test_fetch_records_prices_and_stock_and_logs_the_failure(self) -> None:
        source = sources.HttpSource()
        sleeps = []
        with mock.patch("requests.get", side_effect=self.fake_get) as get, \
                mock.patch.object(sources.time, "sleep", side_effect=sleeps.append), \
                self.assertLogs("nandtrack", "ERROR") as logs:
            quotes = source.fetch(self.products)
        self.assertEqual(get.call_count, 3)                    # unmapped is never requested
        # The out-of-stock GPU is recorded, flagged False - not dropped.
        self.assertEqual([(q[0], q[2], q[3], q[4]) for q in quotes],
                         [(1, 249.50, "gjirafa50", True), (2, 1099.50, "gjirafa50", False)])
        self.assertEqual(source.stock, {"nvme": "in_stock", "gpu": "out_of_stock"})
        self.assertEqual(len(sleeps), 2)                       # between the three requests
        self.assertTrue(all(2.0 <= s <= 3.0 for s in sleeps))
        self.assertIn("1 page(s) could not be read", source.error)
        text = "\n".join(logs.output)
        self.assertIn("broken: no price recorded", text)
        self.assertIn("https://gjirafa50.com/redesigned", text)

    def test_offline_it_stops_at_the_first_page_and_skips_none(self) -> None:
        from socket import gaierror
        import requests
        failed = requests.ConnectionError("Max retries exceeded")
        failed.__context__ = gaierror(11001, "getaddrinfo failed")
        source = sources.HttpSource()
        with mock.patch("requests.get", side_effect=failed) as get, \
                self.assertNoLogs("nandtrack", "INFO"):        # the fetcher says it, once
            self.assertEqual(source.fetch(self.products), [])
        self.assertEqual((source.offline, get.call_count, source.cursor), (True, 1, None))
        # A shop that answers, however badly, is not us being offline.
        with mock.patch("requests.get", side_effect=requests.ConnectionError("reset")), \
                mock.patch.object(sources.time, "sleep"), self.assertLogs("nandtrack"):
            source.fetch(self.products)
        self.assertFalse(source.offline)

    def test_write_rule_picks_the_adapter_for_gjirafa50(self) -> None:
        sources.write_rule("new-sku", "https://gjirafa50.com/some-ssd")
        sources.write_rule("custom", "https://gjirafa50.com/other", selector="span.x")
        sources.write_rule("elsewhere", "https://example.com/x")
        rules = json.loads((Path(_HOME) / "sources.json").read_text(encoding="utf-8"))["products"]
        self.assertEqual(rules["new-sku"].get("adapter"), "gjirafa50")
        self.assertNotIn("adapter", rules["custom"])           # an explicit selector wins
        self.assertNotIn("adapter", rules["elsewhere"])


if __name__ == "__main__":
    unittest.main()
