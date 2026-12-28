"""Part numbers: what a maker's code says when the name doesn't, and what other
listings of the same number say. Names are real ones from both shops (2026-12-24).

Run from the project root:  python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import copy
import re
import unittest

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import classify, partnumbers, recheck, review, scrape  # noqa: E402
from nandtrack.catalog import CATEGORIES  # noqa: E402
from nandtrack.classify import CLASSIFIED, IGNORED, UNCLASSIFIED  # noqa: E402
from nandtrack.discovery import DAILY  # noqa: E402
from tests.test_discovery_crawl import CrawlTest, FakeShop  # noqa: E402

RULES = scrape.load_rules("gjirafa50")
C = classify.build(RULES, set(CATEGORIES))

LAPTOP = (
    "Memorie RAM Kingston KVR26S19S8/16, 16GB DDR4, 2666MHz, jeshile",
    "Memorie RAM Kingston KCP432SS8/16, 16GB, DDR4, 3200MHz",
    "Memorie RAM Kingston Fury Impact KF432S20IB/32, 32GB, DDR4, e zezë",
    "Memorie RAM Crucial CT8G4SFRA32A, 8GB, DDR4",
    "RAM Memorje Crucial CT32G48C40S5, 32 GB, DDR5, 4800 MHz",
    "Memorie RAM Crucial CB16GS3200, 16GB DDR4, 3200MHz",
    "Memorie RAM Transcend TS3200HSB-16G, 16GB, DDR4",
    "Memorie RAM GoodRam GR2666S464L19/16G, 16GB, DDR4",
    "Memorie RAM ADATA Premier AD4S32008G22, 16GB DDR4 3200MHz, 2 x 8GB, e gjelbër",
    "Memorie RAM Patriot Signature PSD416G266681S, 16GB DDR4, 2666 MHz",
    "RAM Memorje G.Skill Ripjaws F4-3200C22D-16GRS, 16 GB, 2 x 8 GB, DDR4, 3200 MHz",
    "Memorie RAM PNY MN16GSD55600, 16GB, DDR5, e zezë",
    "Memorie RAM AFOX AFSD48FK1P, 8GB, DDR4, 2666MHz",
    "Memorie RAM V7 V73840016GBS DDR5, 16GB, 4800MHz, jeshile",
    "Memorie RAM Samsung M471A2K43DB1-CTD, 16GB DDR4, 2666MHz",
    "RAM Memorje Synology D4NESO-2666-4G, 4 GB, DDR4, 2666 MHz",
    "Memorie RAM Dell AB949335, 32GB DDR5, 1 x 32GB",
    "Memorie RAM Dell SNPVNY72C/16G, 16GB, DDR5",
    "Memorie RAM Dell SNP0X1C3C/32G, 32GB, DDR5",
    "Memorie RAM Lenovo 01AG711, 8GB DDR4, 2400MHz, e gjelbër",
    "Memorie RAM Lenovo DDR4 16GB, 2400MHz, Model 4X70N24889",
    "Memorie RAM HP L34199-683, 16GB DDR4, 3200MHz",
)
SERVER = (
    "Memorie RAM Kingston KTD-PE432S8/16G, 16GB DDR4, 3200MHz",
    "Memorie RAM Kingston KTH-PL432E/16G, 16GB, DDR4",
    "Memorie RAM Kingston KTL-TS424S/16G, 16GB DDR4, 2400MHz, jeshile",
    "Memorie RAM Kingston KTL-TN548T-32G, 32GB DDR5, SO-DIMM, e gjelbër",
    "Memorie Kingston Fury Renegade Pro, DDR5, 16 GB, 6400 MHz, CL32, KF564R32RBE-16",
    "Memorie RAM Synology DDR4 D4EC-2666-8G, 8GB, 2666MHz, e gjelbër",
    "Memorie Synology DDR4, 32 GB, 0 MHz, D4ER01-32G",
    "Memorie RAM Dell AC830716, 16GB DDR5, 5600 MT/s",
    "Memorie Ram Dell DDR4, 32GB, 3200MHz, (AB257620)",
    "Memorie RAM Dell SNP1R8CRC/16G RFB, 16GB, DDR4 2133MHz",
    "Memorie RAM Dell SNPM04W6C, 16GB DDR4, 1 x 16GB",
    "Memorie RAM Dell A9654877, 16GB DDR4, 2400MHz",
    "Memorie RAM Lenovo TruDDR4 4ZC7A15122, 32GB, DDR4, jeshile",
)
# Desktop codes; many are one letter away from a laptop one.
DESKTOP = (
    "Memorie RAM Kingston KVR32N22S8/8, 8GB DDR4, 3200MHz",
    "Memorie RAM Kingston KCP556US8-16, 16GB DDR5",
    "Memorie RAM Kingston FURY Beast KF560C30BBE-16, 16GB DDR5",
    "Memorie RAM Crucial CT16G56C46U5, 16GB DDR5",
    "Memorie RAM Crucial CT8G4DFRA32A, 8GB DDR4",
    "Memorie RAM Transcend JM3200HLB-8G, 8GB DDR4",
    "Memorie RAM GoodRam GR3200D464L22S/8G, 8GB DDR4",
    "Memorie RAM Patriot Viper Steel PVS416G320C6K, 16GB DDR4",
    "Memorie RAM Crucial CB16GU3200, 8GB DDR4, 3200 MT/s",
    "RAM Memorje Crucial CP2K16G56C46U5, 32 GB, 2 x 16 GB, DDR5, 5600 MHz",
    "Memorie RAM Corsair CMK5X8G1A52Z40B2, DDR5, 8GB",
    "Memorie RAM G.Skill DDR5 16GX2-RM5RW, 32GB (2x16GB), 6000, CL38",
    "Memorie RAM G.Skill F5 6000J3636F32GX1 IS, 32GB DDR5, 6000MHz",
    "Memorie G.Skill Value, DDR4, 16 GB, 2400 MHz, CL17, F4-2400C17D-16GNT",
    "RAM Memorje Transcend JetRAM JM4800ALG-8G, 8GB, DDR5, 4800MHz",
    "Memorie RAM ADATA Premier AD4U2666W4G19-S, DDR4, 4GB, 2666MHz",
    "Memorie RAM Patriot Signature Premium PSP416G2666KH1, 16GB DDR4, 2666MHz, e zezë",
    "Memorie RAM PNY MD8GSD43200-TB, 8GB DDR4, 3200MHz, e zezë",
    "Memorie Klevv KD5AGUA80-60B280G, 32GB (2x16GB), DDR5",
    "Memorie Samsung M378A1G43DB0-CPB, 8GB DDR4, 2133MHz",
)
# Memory by its name, on numbers whose meaning nothing backs: no guess either way.
UNKNOWN = (
    "Memorie RAM Patriot Signature PSD48G320081, 8GB DDR4",   # ...82 is listed as a SO-DIMM
    "Memorie RAM Lexar LD5U16G56C46ST-BGS, 16GB DDR5",        # listed as both
    "Memorie RAM Dell AB883075, 32GB DDR5",
    "Memorie RAM HP L06334-971, 8GB DDR4, 3200MHz",
    "Memorie RAM HP L34199-371, 16GB DDR4, 3200MHz",
)


class KnownNumberTests(unittest.TestCase):
    def test_a_laptop_code_is_a_so_dimm(self) -> None:
        for name in LAPTOP:
            with self.subTest(name=name):
                self.assertEqual(C.classify(name),
                                 classify.Classification(CLASSIFIED, "ram_sodimm"))
                self.assertEqual(C.attributes(name, "ram_sodimm").form_factor, "SO-DIMM")

    def test_a_server_or_ecc_code_is_set_aside(self) -> None:
        for name in SERVER:
            with self.subTest(name=name):
                result = C.classify(name)
                self.assertEqual((result.status, result.reason), (IGNORED, "server memory"))

    def test_a_desktop_code_is_the_evidence_desktop_ram_needs(self) -> None:
        for name in DESKTOP:
            with self.subTest(name=name):
                self.assertEqual(C.classify(name), classify.Classification(CLASSIFIED, "ram"))

    def test_a_number_nothing_backs_settles_nothing(self) -> None:
        for name in UNKNOWN:
            with self.subTest(name=name):
                self.assertEqual(C.part_means(name), [])
                self.assertEqual(C.classify(name).status, UNCLASSIFIED)

    def test_a_laptop_name_on_a_desktop_number_waits_for_review(self) -> None:
        # Listing 188: Crucial's barcode for it is CB8GS3200, the SO-DIMM.
        result = C.classify("Memorie RAM Crucial BASIC CB8GU3200, 8GB, DDR4 3200MHz, SO DIMM")
        self.assertEqual((result.status, result.conflict), (UNCLASSIFIED, True))
        self.assertIn("a desktop module's", result.reason)

    def test_every_rule_is_used_here(self) -> None:
        for part in C.part_numbers:
            with self.subTest(number=part.number.pattern):
                self.assertTrue(any(part.number.search(classify.normalise(n))
                                    and part.brand.search(classify.normalise(n))
                                    for n in LAPTOP + SERVER + DESKTOP))

    def test_a_code_counts_only_with_its_brand(self) -> None:
        for name in LAPTOP + SERVER + DESKTOP:
            other = re.sub(r"Kingston|Crucial|Transcend|GoodRam|ADATA|Patriot|G\.Skill|PNY|AFOX"
                           r"|V7(?= )|Samsung|Synology|Dell|Lenovo|HP|Corsair|Klevv", "Acme", name,
                           flags=re.IGNORECASE)
            with self.subTest(name=other):
                self.assertEqual(C.part_means(other), [])

    def test_a_code_places_nothing_that_is_not_memory(self) -> None:
        self.assertNotEqual(C.classify("Adapter Kingston KVR26S19S8/16").status, CLASSIFIED)

    def test_a_desktop_name_on_a_laptop_number_waits_for_review(self) -> None:
        result = C.classify("Memorie RAM desktop Samsung M471A2K43DB1-CTD, 16GB DDR4, 2666MHz, jeshile")
        self.assertEqual(result.status, UNCLASSIFIED)
        self.assertTrue(result.conflict)

    def test_an_entry_needs_its_evidence(self) -> None:
        for missing in ("brand", "number", "means", "because"):
            rules = copy.deepcopy(RULES)
            del rules["classify"]["part_numbers"]["known"][0][missing]
            with self.subTest(missing=missing), self.assertRaises(classify.ClassifyRulesError):
                classify.build(rules, set(CATEGORIES))

    def test_rules_without_part_numbers_still_work(self) -> None:
        rules = copy.deepcopy(RULES)
        del rules["classify"]["part_numbers"]
        plain = classify.build(rules, set(CATEGORIES))
        for name in (LAPTOP[0], DESKTOP[0]):
            self.assertEqual(plain.classify(name).status, UNCLASSIFIED)
            self.assertEqual(partnumbers.Listings(plain).classify(name).status, UNCLASSIFIED)
        self.assertEqual(plain.classify("Memorie RAM Kingston 8GB DDR4 DIMM").category, "ram")


class NumbersTests(unittest.TestCase):
    def test_one_number_however_it_is_spelled(self) -> None:
        self.assertEqual(partnumbers.numbers("Kingston KCP432SD8/32, 32GB, DDR4"), {"KCP432SD832"})
        self.assertEqual(partnumbers.numbers("Kingston (KCP432SD8-32) 32GB"), {"KCP432SD832"})

    def test_sizes_speeds_and_timings_are_not_part_numbers(self) -> None:
        self.assertEqual(partnumbers.numbers(
            "Memorie RAM 32GB (2x16GB) DDR5-5600MT/s PC5-44800 CL30-36-36-76 1.35V 288-pin "
            "5600MT/s 6000MHz 2x16GB/6000 Synology RS2423RP+"), set())


class SameNumberTests(unittest.TestCase):
    """What one listing of a part number says holds for the others."""

    def setUp(self) -> None:
        self.listings = partnumbers.Listings(C)

    def test_so_dimm_on_another_listing(self) -> None:
        self.listings.add(1, "Memorie RAM Acme ZX8842K16, 16GB DDR5 SO-DIMM")
        self.assertEqual(self.listings.classify("RAM Acme ZX8842K16, 16GB, DDR5").category,
                         "ram_sodimm")
        self.assertEqual(self.listings.classify("RAM Acme ZX8842K17, 16GB, DDR5").status,
                         UNCLASSIFIED)

    def test_dimm_on_another_listing(self) -> None:
        for key, says in enumerate(("DIMM", "UDIMM", "për desktop", "288-pin")):
            self.listings.add(key, f"Memorie RAM Acme ZX884{key}K16, 16GB DDR5 {says}")
            with self.subTest(says=says):
                self.assertEqual(
                    self.listings.classify(f"RAM Acme ZX884{key}K16, 16GB, DDR5").category, "ram")
        self.listings.add(9, "Memorie RAM Acme ZX8849K16, 16GB DDR5, për kompjuter")
        self.assertEqual(self.listings.classify("RAM Acme ZX8849K16, 16GB, DDR5").status,
                         UNCLASSIFIED)

    def test_registered_or_ecc_on_another_listing(self) -> None:
        self.listings.add(1, "Memorie RAM Acme ZX8842K16, 16GB DDR4 ECC")
        self.listings.add(2, "Memorie RAM Acme ZX9942K16, 16GB DDR5 RDIMM")
        for number, ddr in (("ZX8842K16", "DDR4"), ("ZX9942K16", "DDR5")):
            result = self.listings.classify(f"Memorie RAM Acme {number}, 16GB {ddr}")
            self.assertEqual(result.status, IGNORED, number)

    def test_ddr5_ecc_on_another_listing_waits_for_review(self) -> None:
        self.listings.add(1, "Memorie RAM Acme ZX8842K16, 16GB DDR5 ECC")
        self.assertEqual(self.listings.classify("Memorie RAM Acme ZX8842K16, 16GB DDR5").status,
                         UNCLASSIFIED)

    def test_where_another_listing_was_filed_is_no_evidence(self) -> None:
        self.listings.add(1, "Memorie RAM Acme ZX8842K16, 16GB DDR5", "ram")
        self.assertEqual(self.listings.classify("RAM Acme ZX8842K16, 16GB DDR5").status,
                         UNCLASSIFIED)

    def test_its_own_name_is_not_another_listing(self) -> None:
        self.listings.add(1, "Memorie RAM Acme ZX8842K16, 16GB DDR5 SO-DIMM")
        self.assertEqual(self.listings.classify("RAM Acme ZX8842K16, 16GB DDR5", 1).status,
                         UNCLASSIFIED)

    def test_laptop_and_desktop_for_one_number_both_wait(self) -> None:
        names = {1: "Memorie RAM Crucial BASIC CB8GU3200, 8GB, DDR4 3200MHz, SO DIMM",
                 2: "Memorie RAM Crucial CB8GU3200, 4GB DDR4, 3200MHz, DIMM"}
        for key, name in names.items():
            self.listings.add(key, name)
        for key, name in names.items():
            result = self.listings.classify(name, key)
            self.assertEqual((result.status, result.conflict), (UNCLASSIFIED, True), name)

    def test_against_your_decision_it_waits(self) -> None:
        self.listings.add(1, "Memorie RAM Acme ZX8842K16, 16GB DDR5", "ram_sodimm")
        result = self.listings.classify("RAM Acme ZX8842K16, 16GB DDR5 DIMM")
        self.assertEqual((result.status, result.conflict), (UNCLASSIFIED, True))

    def test_an_ssd_is_not_compared(self) -> None:
        self.listings.add(1, "Memorie RAM Acme ZX8842K16, 16GB DDR5 SO-DIMM", "ram_sodimm")
        name = "SSD Acme ZX8842K16, 1TB, M.2 NVMe"
        self.assertEqual(self.listings.classify(name), C.classify(name))


class CrawlAndRecheckTests(CrawlTest):
    def add(self, shop_id: str, name: str, category: str = "ram", **fields) -> int:
        pid = self.db.add_discovered({
            "shop": "gjirafa50", "shop_id": shop_id, "sku": f"gjirafa50:{shop_id}", "name": name,
            "url": f"https://gjirafa50.com/x{shop_id}", "category": category, "brand": "",
            "capacity_gb": 16, "form_factor": "", "interface": "DDR4", "review_reason": None,
            "seen": "2026-12-16T00:00:00+00:00"})
        if fields:
            self.db.update_discovered(pid, fields)
        return pid

    def test_a_crawl_uses_what_is_already_listed_and_what_it_just_read(self) -> None:
        self.add("900", "Memorie RAM Acme ZX8842K16, 16GB DDR4 SO-DIMM", "ram_sodimm")
        self.shop.feeds["memorie-operative-per-kompjuter"] = [
            FakeShop.item(901, "RAM Acme ZX8842K16, 16GB DDR4", 50, True),
            FakeShop.item(902, "Memorie RAM Acme QQ7731B8, 8GB DDR4 SO-DIMM", 50, True),
            FakeShop.item(903, "RAM Acme QQ7731B8, 8GB DDR4", 50, True),
            FakeShop.item(904, "Memorie RAM Kingston KTD-PE432S8/16G, 16GB DDR4", 50, True)]
        self.crawl(DAILY)
        for shop_id in ("901", "902", "903"):
            row = self.product(shop_id)
            self.assertEqual((row["category"], row["form_factor"]), ("ram_sodimm", "SO-DIMM"))
        self.assertIsNone(self.product("904"))

    def test_a_crawl_moves_nothing_that_has_a_category(self) -> None:
        self.add("901", "Memorie RAM Crucial CT8G4SFRA32A, 8GB, DDR4")
        self.shop.feeds["memorie-operative-per-kompjuter"] = [
            FakeShop.item(901, "Memorie RAM Crucial CT8G4SFRA32A, 8GB, DDR4", 50, True)]
        self.crawl(DAILY)
        self.assertEqual(self.product("901")["category"], "ram")

    def test_recheck_moves_by_number_and_never_what_you_decided(self) -> None:
        laptop = self.add("1", "Memorie RAM Crucial CT8G4SFRA32A, 8GB, DDR4")
        server = self.add("2", "Memorie RAM Kingston KTD-PE432S8/16G, 16GB DDR4, 3200MHz")
        one = self.add("3", "Memorie RAM Crucial BASIC CB8GU3200, 8GB, DDR4, SO DIMM", "ram_sodimm")
        two = self.add("4", "Memorie RAM Crucial CB8GU3200, 4GB DDR4, 3200MHz, DIMM")
        self.add("5", "Memorie RAM Kingston KVR32N22S8/8, 8GB DDR4")
        mine = [self.add("6", "Memorie RAM Kingston KVR26S19S8/16, 16GB DDR4", reviewed="assigned"),
                self.add("7", "Memorie RAM Kingston KTH-PL432E/16G, 16GB, DDR4", reviewed="assigned")]
        moves = recheck.plan(self.db)
        self.assertEqual({k: [m.product_id for m in v] for k, v in moves.items()},
                         {("ram", "ram_sodimm"): [laptop], ("ram", "ignored"): [server],
                          ("ram_sodimm", "unclassified"): [one], ("ram", "unclassified"): [two]})
        before = [tuple(self.db.product(p)) for p in mine]
        for move in moves.values():
            recheck.apply(self.db, move)
        self.assertEqual(self.db.product(laptop)["form_factor"], "SO-DIMM")
        for pid in (one, two):
            row = self.db.product(pid)
            self.assertEqual((row["category"], row["reviewed"], row["capacity_gb"]),
                             ("unclassified", "waiting", None))
            self.assertIn("part number", row["review_reason"])
        self.assertEqual([tuple(self.db.product(p)) for p in mine], before)
        self.assertEqual(recheck.plan(self.db), {})

    def test_deciding_one_listing_does_not_free_the_other(self) -> None:
        one = self.add("3", "Memorie RAM Crucial BASIC CB8GU3200, 8GB, DDR4, SO DIMM", "unclassified")
        two = "Memorie RAM Crucial CB8GU3200, 4GB DDR4, 3200MHz"
        review.assign(self.db, [one], "ram")
        result = partnumbers.of(self.db, C, KOSOVO).classify(two)
        self.assertEqual((result.status, result.conflict), (UNCLASSIFIED, True))

    def test_what_the_rules_set_aside_is_not_your_decision(self) -> None:
        self.add("1", "Memorie RAM Acme ZX8842K16, 16GB DDR4", "unclassified", reviewed="ignored",
                 review_reason="set aside by the rules: server memory")
        name = "RAM Acme ZX8842K16, 16GB DDR4 DIMM"
        self.assertEqual(partnumbers.of(self.db, C, KOSOVO).classify(name).category, "ram")
        self.add("2", "Memorie RAM Acme ZX8842K16, 16GB DDR4", "unclassified", reviewed="ignored",
                 review_reason="set aside by you")
        self.assertEqual(partnumbers.of(self.db, C, KOSOVO).classify(name).status, UNCLASSIFIED)


if __name__ == "__main__":
    unittest.main()
