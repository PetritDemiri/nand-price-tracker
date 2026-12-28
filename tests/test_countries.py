"""Countries: every price belongs to one, and two never meet.

The app shows Kosovo alone for now. A made-up shop in North Macedonia, with prices in
denars and the same part numbers, stands in for the ones to come, and an invented
third country for whatever comes after.

Offline. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import countries, scrape  # noqa: E402

SHIPPED = scrape.bundled_rules_dir()
SKOPJE = "skopje"                       # the made-up shop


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

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="nandtrack-rules-", ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.rules = Path(tmp.name) / "rules"
        shutil.copytree(SHIPPED, self.rules)
        add_shop(self.rules, SKOPJE, "Skopje", "MK", "MKD", "1.234,56")
        patch = mock.patch.object(scrape, "bundled_rules_dir", lambda: self.rules)
        patch.start()
        self.addCleanup(patch.stop)

    def edit(self, name: str, **changes) -> None:
        """Change a rules file. The app reads each folder once, so this comes first."""
        path = self.rules / f"{name}.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **changes}),
                        encoding="utf-8")


class CountryTests(ElsewhereCase):
    def test_the_countries(self) -> None:
        self.assertEqual(countries.every(), ("XK", "MK"))
        self.assertEqual(countries.first(), "XK")
        self.assertEqual([countries.get(c).name for c in countries.every()],
                         ["Kosovo", "North Macedonia"])
        with self.assertRaises(ValueError):
            countries.get("AL")

    def test_only_the_first_is_shown_for_now(self) -> None:
        self.assertEqual((countries.shown(), countries.on_pages()), (("XK",), "XK"))

    def test_how_money_is_written(self) -> None:
        euro, denar = (countries.get(c).currency for c in ("XK", "MK"))
        self.assertEqual([euro.write(1008.5), euro.write(1008.5, 0), euro.write(5, 2, "$")],
                         ["€1,008.50", "€1,008", "$5.00"])
        # Never cents, and never the symbol chosen for euros.
        self.assertEqual([denar.write(20980), denar.write(20980, 0), denar.write(129980, 2, "$")],
                         ["20,980 den", "20,980 den", "129,980 den"])

    def test_a_shop_is_in_one(self) -> None:
        self.assertEqual({s.key: s.country for s in scrape.shops()},
                         {"gjirafa50": "XK", "foleja": "XK", SKOPJE: "MK"})
        self.assertEqual([s.key for s in scrape.shops("XK")], ["gjirafa50", "foleja"])
        self.assertEqual([s.key for s in scrape.shops("MK")], [SKOPJE])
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
        for shop in ("gjirafa50", "foleja"):
            rules = scrape.load_rules(shop)
            self.assertEqual([rules[k] for k in ("country", "currency", "numbers")],
                             ["XK", "EUR", "1,234.56"], shop)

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


if __name__ == "__main__":
    unittest.main()
