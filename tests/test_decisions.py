"""Decisions that ship with the app: your own first, then a shipped one, then the rules.

Run from the project root:  python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import io
import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from pathlib import Path
from unittest import mock

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import classify, decisions, partnumbers, recheck, review, scrape  # noqa: E402
from nandtrack.catalog import CATEGORIES  # noqa: E402
from nandtrack.db import BY_RULE, DECISIONS_BACKUP_SUFFIX, Database, yours  # noqa: E402
from nandtrack.decisions import Decision, Shipped  # noqa: E402
from nandtrack.discovery import DAILY, WEEKLY, Crawler  # noqa: E402
from nandtrack.ui.theme import palette  # noqa: E402
from tests.test_discovery_crawl import CrawlTest, FakeShop  # noqa: E402
from tests.test_ui_views import WindowTest  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FEED = "memorie-operative-per-kompjuter"

# What the rules make of each, by its name alone.
UNSURE = "Memorie RAM HP DDR4, 8GB, 2133MHz, CL15"                   # waits for review
SURE = "Memorie RAM Kingston FURY Beast, 16GB DDR5 5600MT/s"        # Desktop RAM
SERVER = "Memorie RAM Acme 16GB DDR4 3200MHz, server"              # set aside, not stored


class ShippedTest(CrawlTest):
    def setUp(self) -> None:
        super().setUp()
        self.shipped = Shipped()

    def crawler(self, rules=None) -> Crawler:
        c = super().crawler(rules)
        c._shipped = self.shipped
        return c

    def ship(self, **found) -> None:
        """ship(p901=("ram", NAME)): what comes with the app from now on."""
        self.shipped = Shipped({"gjirafa50": {k[1:]: Decision(*d) for k, d in found.items()}})

    def list(self, **names) -> None:
        self.shop.feeds[FEED] = [FakeShop.item(int(k[1:]), n, 50, True) for k, n in names.items()]

    def next_crawl(self, kind: str = WEEKLY) -> None:
        self.when += timedelta(days=1)
        self.crawl(kind)

    def at(self, shop_id: str) -> tuple:
        row = self.product(shop_id)
        return row and (row["category"], row["reviewed"], row["decided_by"])


IN_LAPTOP = ("ram_sodimm", "assigned", "shipped")
ASIDE = ("unclassified", "ignored", "shipped")


class NewUserTests(ShippedTest):
    """A first crawl, with nothing decided here."""

    def test_the_rules_alone_do_as_the_names_above_say(self) -> None:
        self.list(p901=UNSURE, p902=SURE, p903=SERVER)
        self.crawl(WEEKLY)
        self.assertEqual((self.at("901"), self.at("902"), self.at("903")),
                         (("unclassified", None, None), ("ram", None, None), None))

    def test_a_shipped_decision_comes_before_the_rules(self) -> None:
        self.ship(p901=("ram_sodimm", UNSURE), p902=("ignored", SURE), p903=("ram", SERVER))
        self.list(p901=UNSURE, p902=SURE, p903=SERVER)
        waiting = self.crawl(WEEKLY) and self.db.review_list(KOSOVO)
        self.assertEqual((self.at("901"), self.at("902"), self.at("903")),
                         (IN_LAPTOP, ASIDE, ("ram", "assigned", "shipped")))
        self.assertNotIn("901", [r["shop_id"] for r in waiting])
        self.assertEqual(self.product("901")["form_factor"], "SO-DIMM")
        self.assertEqual(self.product("901")["capacity_gb"], 8)
        self.assertEqual(self.product("901")["brand"], "HP")
        self.assertEqual(len(self.rows("gjirafa50:902")), 1)        # priced all the same
        self.assertIn("902", [r["shop_id"] for r in self.db.review_list(KOSOVO, ignored=True)])

    def test_it_is_for_one_product_under_one_name_at_one_shop(self) -> None:
        self.ship(p901=("ram_sodimm", UNSURE + ", e zezë"), p902=("ignored", SURE))
        self.shipped.shops["foleja"] = {"904": Decision("ram_sodimm", UNSURE)}
        self.list(p901=UNSURE, p903=SURE, p904=UNSURE)
        self.crawl(WEEKLY)
        self.assertEqual(self.at("901"), ("unclassified", None, None))
        self.assertEqual(self.at("903"), ("ram", None, None))
        self.assertEqual(self.at("904"), ("unclassified", None, None))

    def test_a_spelling_the_app_evens_out_is_the_same_name(self) -> None:
        self.ship(p901=("ram_sodimm", UNSURE))
        self.list(p901=UNSURE.replace(" ", "  ") + "\u200b")
        self.crawl(WEEKLY)
        self.assertEqual(self.at("901"), IN_LAPTOP)

    def test_nothing_is_said_about_it(self) -> None:
        self.ship(p901=("ram_sodimm", UNSURE))
        self.list(p901=UNSURE)
        self.crawl(WEEKLY)
        self.assertEqual(decisions.notice(self.db), "")
        self.assertEqual(self.db.tally()["reviewed"], 0)           # none of them is yours

    def test_another_listing_of_its_part_number_is_compared_with_it(self) -> None:
        number = "Memorie RAM Acme ZX8842K16, 16GB DDR4"
        self.ship(p901=("ram_sodimm", number))
        self.list(p901=number, p902="RAM Acme ZX8842K16, 16GB DDR4 DIMM")
        self.crawl(WEEKLY)
        self.assertEqual(self.at("902")[0], "unclassified")
        self.assertIn("ZX8842K16 was put in ram_sodimm", self.product("902")["review_reason"])
        again = partnumbers.of(self.db, self.crawler().classifier, KOSOVO)
        self.assertTrue(again.classify("RAM Acme ZX8842K16, 16GB DDR4 DIMM").conflict)


class ExistingInstallTests(ShippedTest):
    """A database a version without shipped decisions filled."""

    def setUp(self) -> None:
        super().setUp()
        self.list(p901=UNSURE, p902=SURE, p903=UNSURE + ", e zezë", p904=SURE + ", e zezë")
        self.crawl(WEEKLY)
        self.ship(p901=("ram_sodimm", UNSURE), p902=("ram_sodimm", SURE),
                  p903=("ignored", UNSURE + ", e zezë"), p904=("ram", SURE + ", e zezë"))

    def pid(self, shop_id: str) -> int:
        return int(self.product(shop_id)["id"])

    def test_start_up_settles_what_waits_and_corrects_what_the_rules_placed(self) -> None:
        with self.assertLogs("nandtrack.decisions", "INFO") as log:
            self.assertEqual(decisions.apply_to(self.db, self.shipped), (2, 1))
        self.assertEqual([self.at(i) for i in ("901", "902", "903", "904")],
                         [IN_LAPTOP, IN_LAPTOP, ASIDE, ("ram", "assigned", "shipped")])
        self.assertEqual(self.product("902")["form_factor"], "SO-DIMM")
        text = "\n".join(log.output)
        self.assertIn(f"{SURE!r} was in Desktop RAM and is in Laptop RAM now", text)
        self.assertEqual(text.count(" was in "), 1)
        self.assertEqual(decisions.apply_to(self.db, self.shipped), (0, 0))      # and that is it
        self.assertEqual(recheck.plan(self.db), {})

    def test_what_you_decided_is_never_touched(self) -> None:
        review.assign(self.db, [self.pid("901")], "ram")
        review.ignore(self.db, [self.pid("903")])
        review.recategorise(self.db, [self.pid("902")], "ram")          # agreed with the rules
        review.recategorise(self.db, [self.pid("904")], review.SET_ASIDE)
        mine = [tuple(r) for r in self.db.shop_products()]
        self.ship(p901=("ram_sodimm", UNSURE), p902=("ram_sodimm", SURE),
                  p903=("ram", UNSURE + ", e zezë"), p904=("ram", SURE + ", e zezë"))
        self.assertEqual(decisions.apply_to(self.db, self.shipped), (0, 0))
        self.assertEqual([tuple(r) for r in self.db.shop_products()], mine)
        for kind in (DAILY, WEEKLY):
            self.next_crawl(kind)
            self.assertEqual([self.at(i) for i in ("901", "902", "903", "904")],
                             [("ram", "assigned", None), ("ram", "assigned", None),
                              ("unclassified", "ignored", None), ("unclassified", "ignored", None)])
        self.assertEqual(decisions.notice(self.db), "")

    def test_what_you_sent_to_review_still_waits_for_you(self) -> None:
        self.db.send_to_review(self.pid("902"), "sellers disagree")
        decisions.apply_to(self.db, self.shipped)
        self.next_crawl()
        self.assertEqual(self.at("902"), ("unclassified", "waiting", None))

    def test_a_product_you_typed_in_is_yours(self) -> None:
        self.db.conn.execute("UPDATE products SET custom=1 WHERE shop_id='902'")
        self.db.conn.commit()
        decisions.apply_to(self.db, self.shipped)
        self.next_crawl()
        self.assertEqual(self.at("902"), ("ram", None, None))

    def test_what_the_rules_set_aside_is_not_yours(self) -> None:
        for shop_id in ("902", "904"):
            self.db.update_discovered(self.pid(shop_id), {
                "category": "unclassified", "reviewed": "ignored",
                "review_reason": "set aside by the rules: server memory"})
        review.ignore(self.db, [self.pid("904")])                      # you agree: now it is
        self.assertEqual(decisions.apply_to(self.db, self.shipped), (2, 1))
        self.assertEqual(self.at("902"), IN_LAPTOP)
        self.assertEqual(self.at("904"), ("unclassified", "ignored", None))

    def test_another_name_is_left_to_the_rules(self) -> None:
        self.ship(p902=("ram_sodimm", "Something else"))
        self.assertEqual(decisions.apply_to(self.db, self.shipped), (0, 0))
        self.next_crawl()
        self.assertEqual(self.at("902"), ("ram", None, None))

    def test_a_crawl_does_it_too_when_the_name_comes_to_match(self) -> None:
        self.ship(p901=("ram_sodimm", UNSURE + " X"), p902=("ram_sodimm", SURE + " X"))
        self.list(p901=UNSURE + " X", p902=SURE + " X")
        with self.assertLogs("nandtrack.decisions", "INFO") as log:
            self.next_crawl()
        self.assertEqual((self.at("901"), self.at("902")), (IN_LAPTOP, IN_LAPTOP))
        self.assertEqual(len(log.output), 1)
        self.assertEqual(self.db.shipped_notice(), (1, 1))
        self.next_crawl()
        self.assertEqual(self.db.shipped_notice(), (1, 1))

    def test_the_database_is_copied_before_anything_is_moved(self) -> None:
        copy = Path(self.db.path + DECISIONS_BACKUP_SUFFIX)
        with mock.patch.object(Database, "_backup_once", return_value=False):
            self.assertEqual(decisions.apply_to(self.db, self.shipped), (0, 0))
        self.assertEqual(self.at("901"), ("unclassified", None, None))
        decisions.apply_to(self.db, self.shipped)
        saved = sqlite3.connect(copy)
        self.addCleanup(saved.close)
        self.assertEqual(saved.execute("SELECT category FROM products WHERE shop_id='902'")
                         .fetchone()[0], "ram")

    def test_all_or_nothing(self) -> None:
        self.db.conn.execute(
            "CREATE TRIGGER no BEFORE UPDATE ON products WHEN NEW.shop_id='904' "
            "BEGIN SELECT RAISE(ABORT, 'no'); END")
        with self.assertRaises(sqlite3.Error):
            decisions.apply_to(self.db, self.shipped)
        self.assertEqual(self.at("901"), ("unclassified", None, None))
        self.assertEqual(decisions.notice(self.db), "")

    def test_the_app_does_it_before_it_shows_anything(self) -> None:
        from nandtrack import app
        seen = []

        def window(db, *_, **__):
            seen.append((self.at("901"), self.at("902"), decisions.notice(db)))
            raise KeyboardInterrupt                           # far enough
        with mock.patch.object(app, "Database", lambda: self.db), \
                mock.patch.object(app, "MainWindow", window), \
                mock.patch.object(decisions, "load", lambda: self.shipped), \
                mock.patch("nandtrack.autostart.supported", lambda: False), \
                self.assertRaises(KeyboardInterrupt):
            app._run(None, None, False)
        self.assertEqual(seen[0][:2], (IN_LAPTOP, IN_LAPTOP))
        self.assertIn("2 products no longer wait", seen[0][2])

    def test_a_database_of_v2_6_0_gets_the_columns(self) -> None:
        review.assign(self.db, [self.pid("901")], "ram")
        self.db.conn.executescript("ALTER TABLE products DROP COLUMN decided_by;"
                                   "ALTER TABLE products DROP COLUMN decided_name;")
        self.db.close()
        self.db = Database(str(self.path))
        self.assertEqual(self.product("901")["decided_name"], UNSURE)
        self.assertIsNone(self.product("902")["decided_name"])
        decisions.apply_to(self.db, self.shipped)
        self.assertEqual((self.at("901"), self.at("902")), (("ram", "assigned", None), IN_LAPTOP))


class ChangedTests(ShippedTest):
    """After a shipped decision placed them."""

    def setUp(self) -> None:
        super().setUp()
        self.ship(p901=("ram_sodimm", UNSURE), p902=("ignored", SURE))
        self.list(p901=UNSURE, p902=SURE)
        self.crawl(WEEKLY)
        self.ids = {i: int(self.product(i)["id"]) for i in ("901", "902")}

    def later(self) -> None:
        decisions.apply_to(self.db, self.shipped)
        self.next_crawl()

    def test_you_can_change_one_like_any_other(self) -> None:
        review.recategorise(self.db, [self.ids["901"]], "ram")
        review.assign(self.db, [self.ids["902"]], "ram")
        self.later()
        self.assertEqual((self.at("901"), self.at("902")), (("ram", "assigned", None),) * 2)
        review.recategorise(self.db, [self.ids["901"]], review.SET_ASIDE)
        self.later()
        self.assertEqual(self.at("901"), ("unclassified", "ignored", None))
        self.assertEqual(self.db.tally()["reviewed"], 2)

    def test_set_aside_from_its_category_it_stays_there(self) -> None:
        review.recategorise(self.db, [self.ids["901"]], review.SET_ASIDE)
        self.later()
        self.assertEqual(self.at("901"), ("unclassified", "ignored", None))

    def test_brought_back_it_waits_for_you(self) -> None:
        review.restore(self.db, [self.ids["902"]])
        self.later()
        self.assertEqual(self.at("902"), ("unclassified", "waiting", None))
        review.ignore(self.db, [self.ids["902"]])
        self.assertEqual(self.at("902"), ("unclassified", "ignored", None))

    def test_choosing_the_same_place_makes_it_yours(self) -> None:
        self.assertEqual(review.recategorise(self.db, [self.ids["901"]], "ram_sodimm"), 1)
        self.ship(p901=("ram", UNSURE))
        self.later()
        self.assertEqual(self.at("901"), ("ram_sodimm", "assigned", None))

    def test_a_newer_version_may_decide_differently(self) -> None:
        self.ship(p901=("ram", UNSURE), p902=("ram", SURE))
        self.assertEqual(decisions.apply_to(self.db, self.shipped), (0, 2))
        self.assertEqual((self.at("901"), self.at("902")), (("ram", "assigned", "shipped"),) * 2)

    def test_a_number_given_to_something_else_is_the_rules_business(self) -> None:
        gpu = "Kartelë grafike Palit GeForce RTX 5070, 12GB GDDR7"
        self.list(p901=gpu, p902=UNSURE)
        self.next_crawl()
        self.assertEqual((self.at("901"), self.at("902")),
                         (("gpu", None, None), ("unclassified", None, None)))
        self.assertEqual(self.product("901")["interface"], "GDDR7")
        self.assertIn("doesn't settle", self.product("902")["review_reason"])
        self.assertEqual(self.product("902")["decided_name"], None)

    def test_or_the_rules_set_it_aside(self) -> None:
        self.list(p901=SERVER)
        self.next_crawl()
        self.assertEqual(self.at("901"), ("unclassified", "ignored", None))
        self.assertTrue(self.product("901")["review_reason"].startswith("set aside by the rules"))

    def test_nor_does_the_rules_view_matter_while_it_holds(self) -> None:
        for _ in range(2):
            self.next_crawl()
        self.assertEqual((self.at("901"), self.at("902")), (IN_LAPTOP, ASIDE))


# Desktop RAM to a version that knows no part numbers; the rules know both now.
NUMBERED = "Memorie RAM Crucial CT32G48C40S5, 32GB DDR5"             # Laptop RAM
NUMBERED_SERVER = "Memorie RAM Kingston KTD-PE432E, 16GB DDR4"      # server memory


class ByPartNumberTests(ShippedTest):
    """What the rules place by part number and an earlier version put in Desktop RAM."""

    def setUp(self) -> None:
        super().setUp()
        self.list(p901=NUMBERED, p902=NUMBERED_SERVER, p903=NUMBERED + ", e zezë")
        self.crawl(WEEKLY)
        self.new_install = {i: self.at(i) for i in ("901", "902", "903")}
        # What v2.6.0 leaves behind.
        self.db.conn.execute("DELETE FROM prices")
        self.db.conn.execute("DELETE FROM products")
        self.db.conn.commit()
        for shop_id, name in (("901", NUMBERED), ("902", NUMBERED_SERVER),
                              ("903", NUMBERED + ", e zezë")):
            self.db.add_discovered({
                "shop": "gjirafa50", "shop_id": shop_id, "sku": f"gjirafa50:{shop_id}",
                "name": name, "url": f"/p-{shop_id}", "category": "ram", "brand": "Crucial",
                "capacity_gb": 32, "form_factor": "", "interface": "DDR5", "review_reason": None,
                "seen": "2026-12-01T03:00:00Z"})
        by = decisions.BY_PART_NUMBER
        self.ship(p901=("ram_sodimm", NUMBERED, by), p902=("ignored", NUMBERED_SERVER, by),
                  p903=("ram_sodimm", NUMBERED + ", e zezë", by))

    def test_start_up_puts_them_where_the_rules_do_and_nobody_decided(self) -> None:
        self.assertEqual(self.new_install, {"901": ("ram_sodimm", None, None), "902": None,
                                            "903": ("ram_sodimm", None, None)})
        with self.assertLogs("nandtrack.decisions", "INFO") as log:
            self.assertEqual(decisions.apply_to(self.db, self.shipped), (0, 3))
        self.assertEqual((self.at("901"), self.at("902")),
                         (("ram_sodimm", None, None), ("unclassified", "ignored", None)))
        for shop_id in ("901", "902"):
            row = self.product(shop_id)
            self.assertFalse(yours(row))
            self.assertIsNone(row["decided_name"])
        self.assertEqual(self.product("901")["form_factor"], "SO-DIMM")
        self.assertTrue(self.product("902")["review_reason"].startswith(BY_RULE))
        self.assertIn(f"{NUMBERED!r} was in Desktop RAM and is in Laptop RAM now, by its part "
                      "number", "\n".join(log.output))
        self.assertEqual(self.db.tally()["reviewed"], 0)
        self.assertEqual(recheck.plan(self.db), {})
        written = self.db.conn.total_changes
        self.assertEqual(decisions.apply_to(self.db, self.shipped), (0, 0))
        self.assertEqual(self.db.conn.total_changes, written)        # nothing at every start
        self.assertTrue(Path(self.db.path + DECISIONS_BACKUP_SUFFIX).exists())

    def test_your_own_decision_stays(self) -> None:
        ids = {i: int(self.product(i)["id"]) for i in ("901", "902", "903")}
        review.recategorise(self.db, [ids["901"]], "ram")
        self.db.send_to_review(ids["902"], "sellers disagree")
        self.db.conn.execute("UPDATE products SET custom=1 WHERE id=?", (ids["903"],))
        self.db.conn.commit()
        self.assertEqual(decisions.apply_to(self.db, self.shipped), (0, 0))
        self.next_crawl()
        self.assertEqual([self.at(i) for i in ("901", "902", "903")],
                         [("ram", "assigned", None), ("unclassified", "waiting", None),
                          ("ram", None, None)])

    def test_a_crawl_leaves_it_to_the_rules(self) -> None:
        self.db.conn.execute("DELETE FROM products")
        self.db.conn.commit()
        self.next_crawl()
        self.assertEqual({i: self.at(i) for i in ("901", "902", "903")}, self.new_install)

    def test_the_command_finds_them_and_marks_them(self) -> None:
        decisions.apply_to(self.db, self.shipped)
        self.list(p901=NUMBERED, p902=NUMBERED_SERVER, p903=NUMBERED + ", e zezë", p904=SURE,
                  p905="Memorie RAM Kingston FURY Impact SO-DIMM, 16GB DDR5",   # its name says it
                  p906="Memorie RAM Crucial CT16G48C40U5, 16GB DDR5")            # desktop anyway
        self.next_crawl()
        review.recategorise(self.db, [int(self.product("903")["id"])], "ram_sodimm")
        file = Path(tempfile.mkdtemp(dir=_HOME)) / "decisions.json"
        for _ in range(2):
            out = io.StringIO()
            with redirect_stdout(out):
                decisions.main(["--db", str(self.path), "--to", str(file)])
            self.assertIn("1 decisions", out.getvalue())
            self.assertIn("2 product(s) the rules place by part number", out.getvalue())
            self.assertEqual(decisions.read(file).shops, {"gjirafa50": {
                "901": Decision("ram_sodimm", NUMBERED, "part number"),
                "902": Decision("ignored", NUMBERED_SERVER, "part number"),
                "903": Decision("ram_sodimm", NUMBERED + ", e zezë")}})
        self.assertEqual((self.at("905")[0], self.at("906")[0]), ("ram_sodimm", "ram"))


class ExportTests(ShippedTest):
    def setUp(self) -> None:
        super().setUp()
        self.list(p901=UNSURE, p902=SURE, p903=UNSURE + ", B", p904=SURE + ", B", p905=SURE + ", C",
                  p906=SURE + ", D", p907=UNSURE + ", E")
        self.crawl(WEEKLY)
        self.ids = {str(i): int(self.product(str(i))["id"]) for i in range(901, 908)}
        review.assign(self.db, [self.ids["901"]], "ram_sodimm")
        review.recategorise(self.db, [self.ids["902"]], review.SET_ASIDE)
        self.db.send_to_review(self.ids["903"], "sellers disagree")
        self.db.update_discovered(self.ids["904"], {
            "category": "unclassified", "reviewed": "ignored",
            "review_reason": "set aside by the rules: server memory"})
        self.db.conn.execute("UPDATE products SET custom=1, reviewed='assigned' WHERE shop_id='906'")
        self.db.conn.commit()
        self.ship(p907=("ram", UNSURE + ", E"))
        decisions.apply_to(self.db, self.shipped)
        self.file = Path(tempfile.mkdtemp(dir=_HOME)) / "decisions.json"

    def export(self) -> str:
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(decisions.main(["--db", str(self.path), "--to", str(self.file)]), 0)
        return out.getvalue()

    def test_every_decision_and_nothing_else(self) -> None:
        said = self.export()
        self.assertEqual(decisions.read(self.file).shops, {"gjirafa50": {
            "901": Decision("ram_sodimm", UNSURE), "902": Decision("ignored", SURE),
            "907": Decision("ram", UNSURE + ", E")}})
        self.assertIn("3 decisions", said)
        self.assertRegex(said, r"\d+ product\(s\) still wait")
        first = self.file.read_bytes()
        self.assertIn("0 added, 0 removed, 0 changed", self.export())
        self.assertEqual(self.file.read_bytes(), first)
        self.assertNotIn(b"\r", first)

    def test_the_name_is_the_one_you_saw(self) -> None:
        self.list(p901=UNSURE + " (new)")
        self.next_crawl()
        said = self.export()
        self.assertEqual(self.product("901")["name"], UNSURE + " (new)")
        self.assertEqual(decisions.read(self.file).shops["gjirafa50"]["901"].name, UNSURE)
        self.assertIn("1 renamed by the shop since", said)
        review.recategorise(self.db, [self.ids["901"]], "ram")          # looked at again
        self.export()
        self.assertEqual(decisions.read(self.file).shops["gjirafa50"]["901"],
                         Decision("ram", UNSURE + " (new)"))

    def test_an_empty_database_loses_no_decision(self) -> None:
        self.export()
        kept = decisions.read(self.file).shops
        empty = Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"
        Database(str(empty)).close()
        self.path = empty
        self.assertIn("3 kept from the file", self.export())
        self.assertEqual(decisions.read(self.file).shops, kept)

    def test_one_you_took_back_goes(self) -> None:
        self.export()
        review.restore(self.db, [self.ids["902"]])
        self.assertIn("1 removed", self.export())
        self.assertNotIn("902", decisions.read(self.file).shops["gjirafa50"])

    def test_it_only_reads_the_database_and_an_older_one_too(self) -> None:
        self.db.conn.executescript("ALTER TABLE products DROP COLUMN decided_by;"
                                   "ALTER TABLE products DROP COLUMN decided_name;")
        before = self.db.changes()
        self.export()
        self.assertEqual(self.db.changes(), before)
        self.assertEqual(decisions.read(self.file).shops["gjirafa50"]["901"].name, UNSURE)

    def test_no_database_changes_nothing(self) -> None:
        with redirect_stderr(io.StringIO()):
            self.assertEqual(decisions.main(["--db", str(self.path) + "x", "--to", str(self.file)]), 1)
        self.assertFalse(self.file.exists())


class ShippedFileTests(unittest.TestCase):
    """The file itself."""

    def test_it_can_be_read_and_every_entry_is_sound(self) -> None:
        path = scrape.bundled_rules_dir() / decisions.FILE
        raw = json.loads(path.read_text(encoding="utf-8"))
        shipped = decisions.read(path)
        self.assertGreater(len(shipped), 500)
        self.assertEqual(set(raw), {"about"} | {s.key for s in scrape.shops(KOSOVO)})
        for shop, found in shipped.shops.items():
            for shop_id, d in found.items():
                self.assertRegex(shop_id, r"^[\w.-]+$")
                self.assertEqual(d.name, classify.normalise(d.name))
                self.assertEqual(shipped.find(shop, shop_id, d.name), d)
                self.assertEqual(shipped.get(shop, shop_id, d.name), None if d.by else d.where)
                # Nothing else goes along but the mark of what nobody decided.
                self.assertIn(raw[shop][shop_id][2:], ([], [decisions.BY_PART_NUMBER]))

    def test_the_app_goes_on_without_it(self) -> None:
        self.addCleanup(decisions.load.cache_clear)
        for content in (None, "{", '{"gjirafa50": {"1": ["fridges", "X"]}}', '{"gjirafa50": 3}', "[]",
                        '{"gjirafa50": {"1": ["ram", "X", "a guess"]}}'):
            folder = Path(tempfile.mkdtemp(dir=_HOME))
            if content is not None:
                (folder / decisions.FILE).write_text(content, encoding="utf-8")
            decisions.load.cache_clear()
            with mock.patch.object(scrape, "bundled_rules_dir", lambda: folder), \
                    self.assertLogs("nandtrack.decisions", "ERROR"):
                self.assertEqual(len(decisions.load()), 0, content)

    def test_the_exe_carries_it(self) -> None:
        spec = (ROOT / "nandtrack.spec").read_text(encoding="utf-8")
        taken = dict(re.findall(r'\("([^"]+)", "([^"]+)"\)', re.search(r"datas=\[(.*)\]", spec).group(1)))
        self.assertEqual(taken, {"nandtrack/rules/*.json": "rules", "nandtrack/art/*.svg": "art"})
        self.assertIn(scrape.bundled_rules_dir() / decisions.FILE,
                      set(ROOT.glob("nandtrack/rules/*.json")))
        self.assertIn('"rules/decisions.json"', spec)              # or the build stops

    def test_a_crawler_reads_it(self) -> None:
        db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))
        self.addCleanup(db.close)
        self.assertIs(Crawler(db)._shipped, decisions.load())
        self.assertLessEqual({d.where for f in decisions.load().shops.values() for d in f.values()},
                             {*CATEGORIES, "ignored"})


class NoticeTests(WindowTest):
    """What was corrected is said once, until you have read it."""

    def test_it_stays_until_ok_and_never_comes_back(self) -> None:
        self.db.note_shipped(184, 1)
        window = self.window()
        self.addCleanup(window.hide)
        self.app.processEvents()
        self.assertTrue(window.notice_bar.isVisible())
        text = window.notice_bar.text.text()
        self.assertIn("184 products no longer wait under To review and 1 product moved out of the "
                      "wrong place", text)
        self.assertIn("What you decided yourself is unchanged", text)
        again = self.window()                                  # closed without OK
        self.addCleanup(again.hide)
        self.assertTrue(again.notice_bar.isVisible())
        again.notice_bar.button.click()
        self.assertFalse(again.notice_bar.isVisible())
        third = self.window()
        self.addCleanup(third.hide)
        self.assertFalse(third.notice_bar.isVisible())

    def test_it_can_be_read_in_both_themes(self) -> None:
        self.db.note_shipped(184, 1)
        window = self.window()
        self.addCleanup(window.hide)
        for theme in ("dark", "light"):
            window.apply_theme(theme)
            self.app.processEvents()
            self.assertEqual(window.notice_bar.text.palette().windowText().color().name().upper(),
                             palette(theme)["ink"])
            self.assertEqual(window.notice_bar.grab().toImage().pixelColor(3, 3).name().upper(),
                             palette(theme)["panel"])

    def test_nothing_changed_nothing_said(self) -> None:
        window = self.window()
        self.addCleanup(window.hide)
        self.assertFalse(window.notice_bar.isVisible())
        self.db.note_shipped(0, 2)                              # a crawl corrected two
        window._on_catalog_changed()
        self.assertTrue(window.notice_bar.isVisible())
        self.assertNotIn("To review", window.notice_bar.text.text())


# Imported to build on, not to run again here.
del CrawlTest, WindowTest, ShippedTest

if __name__ == "__main__":
    unittest.main()
