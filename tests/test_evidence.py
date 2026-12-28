"""Desktop RAM is never assumed, and what was sent to review stays there. Names are
real ones from both shops (2026-12-24).

Run from the project root:  python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import copy
import unittest
from datetime import timedelta

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import classify, partnumbers, recheck, review, scrape  # noqa: E402
from nandtrack.catalog import CATEGORIES  # noqa: E402
from nandtrack.classify import CLASSIFIED, IGNORED, UNCLASSIFIED  # noqa: E402
from nandtrack.discovery import DAILY, WEEKLY  # noqa: E402
from tests.test_discovery_crawl import CrawlTest, FakeShop  # noqa: E402

RULES = scrape.load_rules("gjirafa50")
C = classify.build(RULES, set(CATEGORIES))
RAM = classify.Classification(CLASSIFIED, "ram")

# One name per desktop line, none of which says desktop, DIMM or a known part number.
BY_LINE = (
    "Set memorie për kompjuter G. Skill Trident Z Neo, DDR4, 128GB, 3600MHz, CL18",
    "Memorie RAM G.Skill Ripjaws 4, 32GB DDR4 2666MHz, kit 4x8GB, e kuqe",
    "Ram DDR5 G.Skill Flare X5, 16GB 6000MHz, AMD EXPO, i zi",
    "Memorie RAM G.Skill Aegis, 16GB DDR4, 3200MHz",
    "Memorie RAM Kingston FURY Beast, 16GB DDR5 5600MT/s, Kit 2x8GB, e zezë",
    "Memorie Kingston Fury Renegade RGB, 48GB, 8400MHz, e zezë/argjendtë",
    "Memorie Patriot Viper Venom, 32GB (2x16GB), 5600MT/s, CL36, AMD Optimized",
    "Memorie RAM Patriot Viper RGB Xtreme 5 MPower, 32GB DDR5 6000MHz, CL30, argjendtë",
    "Memorie RAM Patriot Viper Steel RGB, 16GB DDR4 3600MHz",
    "Memorie RAM Corsair Vengeance LPX, 16GB DDR4 3200MHz",
    "Memorie RAM Corsair Dominator Platinum RGB, 32GB DDR5",
    "Memorie RAM Goodram IRDM DDR5, 16GB, 7200MHz CL34",
    "Memorie DDR5 GoodRam IRDM, 16GB, 7200MHz CL34",
    "Memorie RAM Goodram IRDM Pro Deep Black, 16GB DDR4 3600MHz",
    "Memorie RAM GoodRam Rival Radiant, DDR4 8GB, 3200MHz CL16, e zezë",
    "RAM Memorje Crucial 32GB (2x16GB) DDR5 6000MHz Pro Overclocking, bardhë",
    "Memorie operative Klevv Bolt X, 8GB, 3600",
    "RAM Memorje KLEVV Urban V RGB 32GB (2x16GB) 6000 CL28, e zezë",
    "Memorie RAM XPG Lancer Blade RGB, 32GB DDR5, 6000MHz",
    "Memorie RAM Team Group T-Force Delta RGB, 32GB DDR5 6000MHz",
    "Memorie RAM Team Vulcan Z Red, 16GB DDR4 3200MHz",
    "Memorie RAM Team Group T-Create Expert, 32GB DDR5 6000MHz",
    "Memorie operative Lexar THOR2.0 Gaming RGB, 32GB (2x16GB), 7600 CL38",
    "Memorie RAM Silicon Power XPOWER Pulse 16GB, DDR5, 6000MHz",
    "Memorie HIKSEMI Future DDR4, 16GB, 3200MHz CL18, gri",
    "Memorie RAM PNY XLR8 Gaming Epic-X RGB, 16GB DDR4 3200MHz",
)
# Nothing in these says which they are; laptop modules share the last six lines.
NOTHING_SAYS = (
    "Memorie RAM Kingston DDR4, 8GB, 3200 MHz, 1.2V, e zezë",
    "Memorie RAM HP DDR4, 8GB, 2133MHz, CL15",
    "Memorie RAM CoreParts MMHP227, 16GB DDR4, 2133MHz",
    "Memorie RAM Lenovo 5M30Z71646, 8GB DDR4, 3200 MHz",
    "Memorie RAM Kingston ValueRAM 16GB DDR5, 5600MHz, për PC, e zezë",
    "Memorie RAM Acme për kompjuter, 16GB DDR4, PC 25600",
    "Memorie RAM Corsair Vengeance, 16GB DDR5, 6000MHz, CL36",
    "Memorie RAM Patriot Viper Steel, 16GB DDR4, 3600MHz, gri",
    "Modul memorie G.SKILL Ripjaws DDR4 8GB, 3200 MHz, CL22, i zi",
    "Memorie RAM Goodram IRDM, 16GB DDR4 3200MHz",
    "Memorie RAM Team T-Force Vulcan DDR5, 32GB 2x16GB, 5200MHz CL40, e kuqe",
    "Memorie RAM Mushkin Redline, 16GB DDR5, 4800MHz",
)
LAPTOP_LINES = (
    "Memorie RAM Kingston Fury Impact, DDR4, 8GB, e zezë",
    "RAM Memorje Kingston FURY Impact 32GB DDR5 5600MT/s, e zezë",
    "Memorie RAM HyperX Impact, 16GB DDR4 2666MHz",
    "Memorie RAM XPG Hunter, 16GB DDR5 5600MHz",
)


class EvidenceTests(unittest.TestCase):
    def test_a_known_desktop_line_is_evidence(self) -> None:
        for name in BY_LINE:
            with self.subTest(name=name):
                self.assertEqual(C.part_means(name), [])            # the line alone does it
                self.assertEqual(C.classify(name), RAM)

    def test_every_line_is_used_here(self) -> None:
        for lines, names in ((C.desktop_lines, BY_LINE), (C.laptop_lines, LAPTOP_LINES)):
            for pattern in {known.line.pattern for known in lines}:
                with self.subTest(line=pattern):
                    self.assertTrue(any(known.line.search(n) and known.brand.search(n)
                                        for known in lines if known.line.pattern == pattern
                                        for n in map(classify.normalise, names)))

    def test_without_evidence_it_waits(self) -> None:
        for name in NOTHING_SAYS:
            with self.subTest(name=name):
                result = C.classify(name)
                self.assertEqual((result.status, result.category), (UNCLASSIFIED, None))
                self.assertIn("doesn't settle which", result.reason)

    def test_the_word_is_evidence(self) -> None:
        for word in ("DIMM", "UDIMM", "U-DIMM", "U DIMM", "CUDIMM", "Long-DIMM", "desktop", "288-pin"):
            with self.subTest(word=word):
                self.assertEqual(C.classify(f"Memorie RAM Acme 16GB DDR5, {word}"), RAM)
                self.assertEqual(C.classify(f"Memorie RAM Acme 16GB 5600MHz, {word}"), RAM)

    def test_a_laptop_line_never_counts_as_desktop(self) -> None:
        for name in LAPTOP_LINES:
            for extra in ("", ", desktop", ", DIMM 288-pin", ", Fury Beast", ", KF556C40BB-16",
                          ", Kingston KVR32N22S8/16"):
                with self.subTest(name=name + extra):
                    result = C.classify(name + extra)
                    self.assertEqual((result.status, result.conflict), (UNCLASSIFIED, True))
                    self.assertIn("is a laptop memory line", result.reason)
            self.assertEqual(C.classify(name + ", SO-DIMM").category, "ram_sodimm")

    def test_nor_through_another_listing(self) -> None:
        listings = partnumbers.Listings(C)
        listings.add(1, "Memorie RAM Kingston ZX8842K16, 16GB DDR5 DIMM")
        result = listings.classify("Memorie RAM Kingston Fury Impact ZX8842K16, 16GB DDR5")
        self.assertEqual(result.status, UNCLASSIFIED)

    def test_a_registered_line_does_not_count(self) -> None:
        result = C.classify("Memorie RAM Kingston Fury Renegade Pro, 64GB DDR5 5600MT/s")
        self.assertEqual(result.status, UNCLASSIFIED)

    def test_a_desktop_line_on_a_laptop_number_waits(self) -> None:
        result = C.classify("Memorie RAM Kingston Fury Beast KVR26S19S8/16, 16GB DDR4")
        self.assertEqual((result.status, result.conflict), (UNCLASSIFIED, True))

    def test_a_line_counts_only_with_its_brand_and_in_memory(self) -> None:
        for name in ("Memorie RAM Acme Trident Z Neo, DDR4, 16GB, 3600MHz",
                     "Memorie RAM Acme Fury Beast, 16GB DDR5"):
            with self.subTest(name=name):
                self.assertEqual(C.classify(name).status, UNCLASSIFIED)
        name = "Disk SSD Kingston Fury Renegade, 1TB, M.2 NVMe"
        self.assertEqual(C.classify(name).category, "nvme_ssd")
        name = "Kartelë grafike PNY GeForce RTX 4070 XLR8 Gaming Epic-X RGB, 12GB"
        self.assertEqual(C.classify(name).category, "gpu")

    def test_server_and_ecc_memory_keep_their_own_verdict(self) -> None:
        self.assertEqual(C.classify("Memorie RAM HPE 16GB DDR4 RDIMM").status, IGNORED)
        self.assertEqual(C.classify("Memorie RAM G.Skill Aegis 5, 64GB DDR5 ECC").status, UNCLASSIFIED)

    def test_a_line_needs_its_evidence(self) -> None:
        for kind in ("desktop", "laptop"):
            for missing in ("brand", "line", "because"):
                rules = copy.deepcopy(RULES)
                del rules["classify"]["lines"][kind][0][missing]
                with self.subTest(kind=kind, missing=missing), \
                        self.assertRaises(classify.ClassifyRulesError):
                    classify.build(rules, set(CATEGORIES))


class SentToReviewTests(CrawlTest):
    """Sent to review on purpose, a product waits for you. Its name would settle it."""

    NAME = "Memorie RAM Acme, 16GB DDR4 3200MHz, DIMM"
    FEED = "memorie-operative-per-kompjuter"

    def setUp(self) -> None:
        super().setUp()
        self.shop.feeds[self.FEED] = [FakeShop.item(901, self.NAME, 50, True)]
        self.crawl(WEEKLY)
        self.pid = int(self.product("901")["id"])
        self.assertEqual(self.product("901")["category"], "ram")

    def later(self, kind: str) -> None:
        self.when += timedelta(days=1)
        self.crawl(kind)

    def state(self) -> tuple:
        row = self.product("901")
        return row["category"], row["reviewed"], row["review_reason"]

    def test_no_crawl_or_recheck_puts_it_back(self) -> None:
        self.db.send_to_review(self.pid, "sellers disagree")
        waiting = ("unclassified", "waiting", "sellers disagree")
        for kind in (DAILY, WEEKLY, DAILY):
            self.later(kind)
            self.assertEqual(self.state(), waiting)
        self.assertEqual(recheck.plan(self.db), {})
        self.assertEqual(self.state(), waiting)
        self.assertIn(self.pid, [r["id"] for r in self.db.review_list(KOSOVO)])
        self.assertNotIn(self.pid, [r["id"] for r in self.db.review_list(KOSOVO, ignored=True)])
        self.assertNotIn(self.pid, [r["id"] for r in self.db.products(KOSOVO)])
        row = self.product("901")
        self.assertEqual((row["capacity_gb"], row["form_factor"], row["interface"]), (None, "", ""))

    def test_its_prices_and_name_are_still_recorded(self) -> None:
        self.db.send_to_review(self.pid, "sellers disagree")
        self.shop.feeds[self.FEED] = [FakeShop.item(901, self.NAME + ", e zezë", 61, True)]
        self.later(DAILY)
        self.assertEqual(self.product("901")["name"], self.NAME + ", e zezë")
        self.assertEqual([r[1] for r in self.rows("gjirafa50:901")], [50, 61])
        self.assertEqual(self.state()[1], "waiting")

    def test_a_name_that_says_server_does_not_set_it_aside(self) -> None:
        self.db.send_to_review(self.pid, "sellers disagree")
        self.shop.feeds[self.FEED] = [FakeShop.item(901, self.NAME + ", server", 50, True)]
        self.later(DAILY)
        self.assertEqual(self.state()[1], "waiting")

    def test_you_can_still_decide_it(self) -> None:
        others = self.db.review_count(KOSOVO)
        self.db.send_to_review(self.pid, "sellers disagree")
        self.assertEqual(self.db.review_count(KOSOVO), others + 1)
        self.assertEqual(review.assign(self.db, [self.pid], "ram_sodimm"), 1)
        self.later(DAILY)
        self.assertEqual(self.state(), ("ram_sodimm", "assigned", None))
        self.assertEqual(self.product("901")["form_factor"], "SO-DIMM")
        self.assertEqual(self.db.review_count(KOSOVO), others)

    def test_it_is_not_counted_as_a_decision(self) -> None:
        self.db.send_to_review(self.pid, "sellers disagree")
        self.assertEqual(self.db.tally()["reviewed"], 0)
        self.db.update_discovered(self.pid, {"name": "Memorie RAM Acme ZX8842K16, 16GB DDR4"})
        result = partnumbers.of(self.db, C, KOSOVO).classify("RAM Acme ZX8842K16, 16GB DDR4 DIMM")
        self.assertEqual(result.category, "ram")
        review.ignore(self.db, [self.pid])
        self.assertEqual(self.db.tally()["reviewed"], 1)

    def test_what_you_bring_back_from_set_aside_waits_too(self) -> None:
        review.recategorise(self.db, [self.pid], review.SET_ASIDE)
        review.restore(self.db, [self.pid])
        self.later(DAILY)
        self.assertEqual(self.state()[:2], ("unclassified", "waiting"))
        self.assertIn(self.pid, [r["id"] for r in self.db.review_list(KOSOVO)])

    def test_what_a_crawl_could_not_place_is_still_placed_later(self) -> None:
        self.db.update_discovered(self.pid, {"category": "unclassified", "review_reason": "older rules"})
        self.later(DAILY)
        self.assertEqual(self.state(), ("ram", None, None))


if __name__ == "__main__":
    unittest.main()
