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
    rules = json.loads((SHIPPED / "foleja.json").read_text(encoding="utf-8"))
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


if __name__ == "__main__":
    unittest.main()
