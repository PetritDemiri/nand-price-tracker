"""The crawl runner: two passes, resumable, and delisting only on proof.

Offline: a fake shop serves listing pages built the way Gjirafa50's are, and a
fake clock stands in for time. Run from the project root:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import discovery, review, scrape, sources  # noqa: E402
from nandtrack.db import DELISTED, LISTED, Database  # noqa: E402
from nandtrack.discovery import DAILY, WEEKLY, Crawler  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = Path(os.environ.get("NANDTRACK_SAMPLES", ROOT / "samples")) / "discovery"
RULES = scrape.load_rules("gjirafa50")
T0 = datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc)
PER_PAGE = 3


def ram(i: int) -> str:
    return f"Memorie RAM Kingston FURY Beast, 16GB DDR5 5600MT/s, nr {i}"


def gpu(i: int) -> str:
    return f"Kartelë grafike Palit GeForce RTX 5070 nr {i}, 12GB GDDR7"


class FakeShop:
    """feed path -> products; serves `?pagenumber=N&is=true` like the real site."""

    def __init__(self) -> None:
        self.feeds = {
            "memorie-operative-per-kompjuter": [
                self.item(100 + i, ram(i), 80 + i, in_stock=i % 2 == 0) for i in range(7)]
                + [self.item(190, "Modul Bluetooth Intel AX201, për laptop", 40, True),
                   self.item(191, "Kartë memorie SanDisk microSDXC 128GB", 15, True)],
            "kartela-grafike-per-kompjuter": [
                self.item(200 + i, gpu(i), 600 + i, in_stock=i < 2) for i in range(4)]
                + [self.item(290, "Kartelë grafike e panjohur 8GB", 99, True)],
            "per-kompjuter-disk": [
                self.item(300, "SSD Samsung 9100 PRO, 1TB, PCIe 5.0 NVMe M.2", 249.5, True,
                          old=269.5, slug="ssd-samsung-9100-pro-1tb-pcie-50-nvme-m2"),
                self.item(301, 'Disk HDD WD Blue, 2TB, 3.5" SATA III', 60, True)],
        }
        self.requests = []
        self.fail = {}            # url -> remaining failures
        self.broken = False       # tiles lose their price markup
        self.on_get = None

    @staticmethod
    def item(pid, name, price, in_stock, old=None, slug=None):
        return {"id": str(pid), "name": name, "price": price, "in_stock": in_stock,
                "old": old, "slug": slug or f"p-{pid}"}

    def page(self, items, number, pages) -> bytes:
        tiles = []
        for it in items:
            price = "" if self.broken else f'<span class="price main">{it["price"]:.2f} €</span>'
            old = f'<span class="price old-price">{it["old"]:.2f} €</span>' if it["old"] else ""
            tiles.append(
                f'<div class="product-item" data-productid="{it["id"]}">'
                f'<h3 class="product-title"><a href="/{it["slug"]}">{it["name"]}</a></h3>'
                f'<section class="prices">{price}{old}</section></div>')
        return (f"<html><script>var totalPages = '{pages}';</script>"
                + "".join(tiles) + "</html>").encode("utf-8")

    def get(self, url: str) -> bytes:
        self.requests.append(url)
        if self.on_get:
            self.on_get(url)
        if self.fail.get(url, 0) > 0:
            self.fail[url] -= 1
            raise ConnectionError("connection reset")
        u = urlparse(url)
        q = parse_qs(u.query)
        items = self.feeds[u.path.strip("/")]
        if q.get("is") == ["true"]:
            items = [i for i in items if i["in_stock"]]
        pages = max(1, -(-len(items) // PER_PAGE))
        number = int(q.get("pagenumber", ["1"])[0])
        return self.page(items[(number - 1) * PER_PAGE:number * PER_PAGE], number, pages)


class CrawlTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"
        self.db = Database(str(self.path))
        self.shop = FakeShop()
        self.t = 0.0
        self.when = T0

    def tearDown(self) -> None:
        self.db.close()

    def crawler(self, rules=None) -> Crawler:
        def wait(seconds, cancel):
            if cancel is not None and cancel.is_set():
                return False
            self.t += seconds
            return True

        def get(url):
            self.t += 1.0
            return self.shop.get(url)

        return Crawler(self.db, rules or RULES, get=get, wait=wait, clock=lambda: self.t,
                       now=lambda: self.when)

    def crawl(self, kind: str, **run):
        c = self.crawler()
        c.start(kind)
        return c.run(**run)

    def rows(self, sku: str):
        return [tuple(r) for r in self.db.conn.execute(
            "SELECT pr.ts, pr.price, pr.in_stock, pr.old_price FROM prices pr "
            "JOIN products p ON p.id=pr.product_id WHERE p.sku=? ORDER BY pr.ts", (sku,))]

    def product(self, shop_id: str):
        return self.db.shop_product("gjirafa50", shop_id)

    def stamp(self) -> str:
        return self.when.isoformat()


class PassTests(CrawlTest):
    def test_daily_records_only_what_is_in_stock(self) -> None:
        result = self.crawl(DAILY)
        self.assertTrue(result.finished and result.complete)
        self.assertEqual(self.rows("gjirafa50:100"), [(self.stamp(), 80.0, 1, None)])
        self.assertIsNone(self.product("101"), "out of stock: a daily pass can't see it")
        self.assertEqual(self.rows("gjirafa50:300"), [(self.stamp(), 249.5, 1, 269.5)])

    def test_classification_decides_what_is_kept(self) -> None:
        result = self.crawl(WEEKLY)
        self.assertEqual(self.product("100")["category"], "ram")
        self.assertEqual(self.product("200")["category"], "gpu")
        self.assertEqual(self.product("300")["category"], "nvme_ssd")
        unknown = self.product("290")
        self.assertEqual(unknown["category"], "unclassified")
        self.assertIn("GPU chip", unknown["review_reason"])
        # The Bluetooth module claims nothing: kept, for a reviewer, out of every average.
        self.assertEqual(self.product("190")["category"], "unclassified")
        for ignored in ("191", "301"):          # memory card, hard drive
            self.assertIsNone(self.product(ignored))
        ram = result.report["all/ram"]
        self.assertEqual(ram["unique"], 9)
        self.assertEqual(ram["classified"], {"ram": 7})
        self.assertEqual(ram["unclassified"], 1)
        self.assertEqual(sum(ram["ignored"].values()), 1)
        self.assertTrue(any("Bluetooth" in n for names in ram["examples"].values() for n in names))

    def test_weekly_marks_what_only_the_full_pass_saw_as_out_of_stock(self) -> None:
        result = self.crawl(WEEKLY)
        self.assertTrue(result.complete)
        self.assertEqual(self.rows("gjirafa50:100"), [(self.stamp(), 80.0, 1, None)])
        self.assertEqual(self.rows("gjirafa50:101"), [(self.stamp(), 81.0, 0, None)])
        self.assertEqual(self.rows("gjirafa50:203"), [(self.stamp(), 603.0, 0, None)])

    def test_stock_is_unknown_where_the_in_stock_pass_was_incomplete(self) -> None:
        bad = "https://gjirafa50.com/kartela-grafike-per-kompjuter?is=true&orderby=16"
        self.shop.fail[bad] = 99
        c = self.crawler()
        c.start(WEEKLY)
        result = None
        for _ in range(5):                 # each failed attempt ends a run; then it gives up
            result = c.run()
            if result.finished:
                break
        self.assertTrue(result.finished)
        self.assertFalse(result.complete)
        self.assertEqual(self.shop.requests.count(bad), 3)
        self.assertEqual(self.rows("gjirafa50:200"), [(self.stamp(), 600.0, None, None)])
        self.assertEqual(self.rows("gjirafa50:101"), [(self.stamp(), 81.0, 0, None)],
                         "the RAM feed's in-stock pass was complete, so its stock is known")

    def test_a_tile_that_moves_pages_mid_crawl_is_counted_once(self) -> None:
        items = self.shop.feeds["per-kompjuter-disk"]
        items.extend(self.shop.item(310 + i, f"SSD Lexar NM790 {i}TB, PCIe 4.0 NVMe", 90, True)
                     for i in range(2))                 # 4 tiles in stock: two pages
        added = []

        def new_arrival(url):
            if "per-kompjuter-disk" in url and "pagenumber=2" in url and not added:
                added.append(self.shop.item(320, "SSD Lexar NM990 4TB, PCIe 5.0 NVMe", 300, True))
                items.insert(0, added[0])               # pushes 310 from page 1 onto page 2
        self.shop.on_get = new_arrival
        entry = self.crawl(DAILY).report["in_stock/disk"]
        self.assertEqual((entry["tiles"], entry["unique"]), (5, 4))
        self.assertEqual(len(self.rows("gjirafa50:310")), 1)


class ResumeTests(CrawlTest):
    def test_budget_stops_a_run_and_a_restart_carries_on(self) -> None:
        c = self.crawler()
        c.start(WEEKLY)
        first = c.run(budget_seconds=8)
        self.assertFalse(first.finished)
        self.assertIn("budget", first.stopped)
        made = len(self.shop.requests)
        again = self.crawler()                          # as after a restart
        second = again.run()
        self.assertTrue(second.finished and second.complete)

        reference = FakeShop()
        self.assertEqual(len(self.shop.requests),
                         len(set(self.shop.requests)), "no page was fetched twice")
        self.assertGreater(made, 0)
        expected = sum(max(1, -(-len([i for i in items if i["in_stock"]]) // PER_PAGE))
                       + max(1, -(-len(items) // PER_PAGE))
                       for items in reference.feeds.values())
        self.assertEqual(len(self.shop.requests), expected)

    def test_cancel_keeps_the_work_done(self) -> None:
        cancel = threading.Event()
        self.shop.on_get = lambda url: cancel.set() if len(self.shop.requests) == 2 else None
        c = self.crawler()
        c.start(DAILY)
        result = c.run(cancel=cancel)
        self.assertEqual(result.stopped, "crawling was stopped")
        self.assertIsNotNone(self.product("100"))
        self.assertTrue(self.crawler().run().finished)

    def test_a_failed_fetch_is_retried_on_the_next_run_not_skipped(self) -> None:
        url = "https://gjirafa50.com/memorie-operative-per-kompjuter?pagenumber=2&is=true&orderby=16"
        self.shop.fail[url] = 1
        c = self.crawler()
        c.start(DAILY)
        first = c.run()
        self.assertFalse(first.finished)
        self.assertIn("could not be fetched", first.stopped)
        second = c.run()
        self.assertTrue(second.complete)

    def report(self) -> dict:
        return json.loads(self.db.crawls("gjirafa50", limit=1)[0]["report"])

    def test_a_paused_crawl_says_where_and_why_and_so_does_the_one_carrying_it_on(self) -> None:
        url = "https://gjirafa50.com/memorie-operative-per-kompjuter?pagenumber=2&is=true&orderby=16"
        self.shop.fail[url] = 1
        c = self.crawler()
        c.start(DAILY)
        with self.assertLogs("nandtrack.discovery", "INFO") as said:
            first = c.run()
        self.assertFalse(first.finished)
        paused = [line for line in said.output if "paused" in line]
        self.assertEqual(len(paused), 1, said.output)
        self.assertRegex(paused[0], r"daily crawl \d+ paused at in_stock/ram page 2 of \d+ - "
                                    r"the page could not be fetched \(attempt 1 of 3\)")
        stops = self.report()["stops"]
        self.assertEqual([(s["where"].split(" of ")[0], s["why"][:29]) for s in stops],
                         [("in_stock/ram page 2", "the page could not be fetched")])
        with self.assertLogs("nandtrack.discovery", "INFO") as said:
            self.assertTrue(c.run().complete)
        text = "\n".join(said.output)
        self.assertRegex(text, r"crawl \d+ carried on at in_stock/ram page 2 of \d+")
        self.assertRegex(text, r"done - complete; .*, paused 1 time\(s\) on the way")
        self.assertNotIn("without saying how", text)

    def test_every_way_a_run_stops_short_is_recorded(self) -> None:
        cancel = threading.Event()
        self.shop.on_get = lambda url: cancel.set() if len(self.shop.requests) == 2 else None
        c = self.crawler()
        c.start(WEEKLY)
        c.run(cancel=cancel)                              # Quit, mid-crawl
        self.shop.on_get = None
        c.run(budget_seconds=3)                           # out of time
        self.assertEqual([s["why"] for s in self.report()["stops"]],
                         ["crawling was stopped", "the run's time budget ran out"])
        self.assertEqual(self.report()["runs"], 2)

    def test_a_run_that_ended_without_a_word_is_noticed_by_the_next(self) -> None:
        def power_cut(url):
            if len(self.shop.requests) == 3:
                raise KeyboardInterrupt                   # nothing in the app gets to react
        self.shop.on_get = power_cut
        c = self.crawler()
        c.start(DAILY)
        with self.assertRaises(KeyboardInterrupt):
            c.run()
        self.shop.on_get = None
        with self.assertLogs("nandtrack.discovery", "INFO") as said:
            self.assertTrue(c.run().finished)
        self.assertTrue(any("ended without saying how" in line for line in said.output))

    def test_it_is_noticed_once_not_at_every_run_after(self) -> None:
        self.shop.on_get = lambda url: (_ for _ in ()).throw(KeyboardInterrupt) \
            if len(self.shop.requests) == 3 else None
        c = self.crawler()
        c.start(DAILY)
        with self.assertRaises(KeyboardInterrupt):
            c.run()
        self.shop.on_get = None
        with self.assertLogs("nandtrack.discovery", "INFO") as said:
            c.run(budget_seconds=1)
            c.run(budget_seconds=1)
            c.run()
        self.assertEqual(sum("without saying how" in line for line in said.output), 1)

    def test_an_error_that_ends_a_run_is_recorded_and_still_raised(self) -> None:
        c = self.crawler()
        c.start(DAILY)

        def broken(list_done):
            raise RuntimeError("the database is locked")
        with self.assertRaises(RuntimeError):
            c.run(on_page=broken)
        stops = self.report()["stops"]
        self.assertEqual(stops[-1]["why"], "an error stopped it: the database is locked")
        with self.assertLogs("nandtrack.discovery", "INFO") as said:
            c.run()
        self.assertFalse(any("without saying how" in line for line in said.output))

    def test_a_crawl_too_old_to_finish_is_abandoned(self) -> None:
        c = self.crawler()
        c.start(WEEKLY)
        c.run(budget_seconds=3)
        self.when += timedelta(hours=7)
        result = c.run()
        self.assertTrue(result.finished)
        self.assertFalse(result.complete)
        self.assertEqual(self.db.crawls("gjirafa50", limit=1)[0]["state"], "abandoned")

    def test_only_one_crawl_runs_at_a_time(self) -> None:
        c = self.crawler()
        c.start(DAILY)
        with self.assertRaises(RuntimeError):
            c.start(WEEKLY)

    def test_the_listing_shrinking_mid_read_is_not_a_failure(self) -> None:
        items = self.shop.feeds["memorie-operative-per-kompjuter"]

        def sell_out(url):
            if "memorie" in url and "is=true" in url and "pagenumber" not in url:
                for i in items[:4]:
                    i["in_stock"] = False                # 6 in stock -> 2: two pages -> one
        self.shop.on_get = sell_out
        result = self.crawl(DAILY)
        self.assertTrue(result.report["in_stock/ram"]["complete"])


class DueTests(CrawlTest):
    def test_schedule(self) -> None:
        self.assertEqual(discovery.due(self.db, "gjirafa50", self.when), WEEKLY)
        self.crawl(WEEKLY)
        self.assertIsNone(discovery.due(self.db, "gjirafa50", self.when + timedelta(hours=19)))
        self.assertEqual(discovery.due(self.db, "gjirafa50", self.when + timedelta(hours=21)),
                         DAILY)
        self.assertEqual(discovery.due(self.db, "gjirafa50", self.when + timedelta(days=7)),
                         WEEKLY)

    def test_nothing_is_due_while_a_crawl_runs(self) -> None:
        self.crawler().start(DAILY)
        self.assertIsNone(discovery.due(self.db, "gjirafa50", self.when + timedelta(days=9)))


class InterruptedTests(CrawlTest):
    """The PC is shut down mid-crawl, or starts before its network is up."""

    def run_due(self, hours: float, **run):
        self.when = T0 + timedelta(hours=hours)
        return discovery.run_due(self.db, crawler=self.crawler(), now=self.when, **run)

    def cut_off(self, kind: str, hours: float) -> None:
        result = self.run_due(hours, budget_seconds=0.001)
        self.assertEqual((result.kind, result.finished), (kind, False))

    def test_back_within_six_hours_it_is_carried_on(self) -> None:
        self.crawl(WEEKLY)
        self.cut_off(DAILY, 24)
        result = self.run_due(29)
        self.assertEqual((result.kind, result.complete), (DAILY, True))
        self.assertEqual(len(self.db.crawls("gjirafa50")), 2)

    def test_after_a_longer_shutdown_a_new_one_runs_at_once(self) -> None:
        self.crawl(WEEKLY)
        self.cut_off(DAILY, 24)
        result = self.run_due(38)                        # 14 h on: not 20 h since it began
        self.assertEqual((result.kind, result.complete), (DAILY, True))
        new, old = self.db.crawls("gjirafa50", limit=2)
        self.assertEqual((old["state"], new["state"]), ("abandoned", "done"))
        self.assertEqual(new["stamp"], self.when.isoformat())
        self.assertIsNone(self.run_due(39))

    def test_so_does_a_weekly_one(self) -> None:
        self.cut_off(WEEKLY, 0)
        result = self.run_due(10)
        self.assertEqual((result.kind, result.complete), (WEEKLY, True))

    def test_nothing_replaces_it_when_nothing_is_due(self) -> None:
        self.crawl(WEEKLY)
        self.run_due(8, force=True, budget_seconds=0.001)        # Crawl now, cut off
        result = self.run_due(15)
        self.assertTrue(result.abandoned)
        self.assertEqual(len(self.db.crawls("gjirafa50")), 2)

    def test_being_offline_uses_up_no_tries(self) -> None:
        from socket import gaierror
        self.crawl(WEEKLY)
        online = self.shop.get

        def offline(url):
            raise OSError("Max retries exceeded") from gaierror(11001, "getaddrinfo failed")
        self.shop.get = offline
        for minute in range(0, 20, 2):
            result = self.run_due(24 + minute / 60)
            self.assertEqual((result.offline, result.finished), (True, False))
        self.shop.get = online
        self.assertTrue(self.run_due(24.5).complete)

    def test_an_outage_mid_crawl_is_one_pause_however_long(self) -> None:
        from socket import gaierror
        self.crawl(WEEKLY)
        online, left = self.shop.get, [2]                # two pages, then the connection goes

        def flaky(url):
            if left[0]:
                left[0] -= 1
                return online(url)
            raise OSError("Max retries exceeded") from gaierror(11001, "getaddrinfo failed")
        self.shop.get = flaky
        with self.assertLogs("nandtrack.discovery", "INFO") as said:
            for minute in range(0, 20, 2):
                self.assertTrue(self.run_due(24 + minute / 60).offline)
            self.shop.get = online
            self.assertTrue(self.run_due(24.5).complete)
        for words, times in (("started", 1), ("paused at", 1), ("carried on at", 1),
                             ("done - complete", 1), ("without saying how", 0)):
            self.assertEqual(sum(words in line for line in said.output), times,
                             (words, said.output))
        report = json.loads(self.db.crawls("gjirafa50", limit=1)[0]["report"])
        self.assertEqual(len(report["stops"]), 1)
        self.assertIn("until", report["stops"][0])
        # Requests that never left the computer are not counted as made.
        clean = self.run_due(48.5)
        self.assertEqual(report["requests"], clean.report["requests"])


class PowerCut(BaseException):
    """Nothing in the app catches this, as nothing would."""


class CutConnection:
    """A database connection until the statement that starts with `at`, then
    nothing: not that statement, no commit, not even a rollback."""

    def __init__(self, real, at: str) -> None:
        self.real, self.at, self.dead = real, at, False

    def __getattr__(self, name):
        if self.dead:
            raise PowerCut
        return getattr(self.real, name)

    def execute(self, sql, *args):
        if self.dead or sql.startswith(self.at):
            self.dead = True
            raise PowerCut
        return self.real.execute(sql, *args)


class DelistingTests(CrawlTest):
    def test_a_power_cut_while_closing_a_crawl_counts_it_once(self) -> None:
        self.weekly()
        gone = self.drop("101")
        c = self.crawler()
        c.start(WEEKLY)
        real = self.db.conn
        self.db._local.conn = CutConnection(real, "UPDATE crawls SET state")
        with self.assertRaises(PowerCut):
            c.run()                                  # absences counted, the crawl not closed
        real.close()                                 # what was not committed is gone
        self.db = Database(str(self.path))
        state = "SELECT state FROM crawls ORDER BY id DESC LIMIT 1"
        self.assertEqual(self.db.conn.execute(state).fetchone()[0], "running")
        result = self.crawler().run()                # the next start closes it
        self.assertEqual(self.db.conn.execute(state).fetchone()[0], "done")
        self.assertEqual(self.db.shop_product("gjirafa50", str(gone["id"]))["missed_crawls"], 1)
        self.assertEqual(result.report["absent"], 1)

    def weekly(self, days: int = 7):
        result = self.crawl(WEEKLY)
        self.when += timedelta(days=days)
        return result

    def drop(self, shop_id: str) -> dict:
        for items in self.shop.feeds.values():
            for i in items:
                if i["id"] == shop_id:
                    items.remove(i)
                    return i
        raise KeyError(shop_id)

    def test_three_complete_weekly_crawls_without_it(self) -> None:
        self.weekly()
        gone = self.drop("201")
        self.weekly()
        self.weekly()
        self.assertEqual(self.product("201")["status"], LISTED)
        self.assertEqual(self.product("201")["missed_crawls"], 2)
        self.weekly()
        self.assertEqual(self.product("201")["status"], DELISTED)
        before = self.product("201")["id"]

        self.shop.feeds["kartela-grafike-per-kompjuter"].append(gone)
        self.weekly()
        back = self.product("201")
        self.assertEqual((back["id"], back["status"], back["missed_crawls"]),
                         (before, LISTED, 0))
        self.assertEqual(len(self.rows("gjirafa50:201")), 2, "history kept across the gap")

    def test_daily_crawls_never_count_an_absence(self) -> None:
        self.weekly(days=1)
        self.drop("201")
        for _ in range(5):
            self.crawl(DAILY)
            self.when += timedelta(days=1)
        self.assertEqual(self.product("201")["missed_crawls"], 0)

    def test_a_broken_selector_delists_nothing(self) -> None:
        self.weekly()
        self.shop.broken = True
        for _ in range(4):
            result = self.weekly()
            self.assertFalse(result.complete)
            self.assertIsNone(result.report["absent"])
        self.assertEqual(self.product("200")["missed_crawls"], 0)
        self.assertEqual(self.product("200")["status"], LISTED)

    def test_a_listing_far_shorter_is_doubted_once_then_believed(self) -> None:
        self.weekly()
        del self.shop.feeds["memorie-operative-per-kompjuter"][:5]     # 9 -> 4 products
        doubted = self.weekly()
        self.assertFalse(doubted.report["all/ram"]["complete"])
        self.assertIsNone(doubted.report["absent"])
        self.assertEqual(self.product("100")["missed_crawls"], 0)
        for _ in range(3):                      # the next crawls agree: it really shrank
            believed = self.weekly()
            self.assertTrue(believed.report["all/ram"]["complete"])
        self.assertEqual(self.product("100")["status"], DELISTED)
        self.assertEqual(self.product("105")["status"], LISTED)

    def test_overlapping_pages_delist_nothing_but_still_count_as_complete(self) -> None:
        # What the shop's default order did: one product on two pages, another on none.
        self.weekly()
        gpus = self.shop.feeds["kartela-grafike-per-kompjuter"]
        hidden = gpus.index(next(i for i in gpus if i["id"] == "203"))
        gpus[hidden] = gpus[0]
        for _ in range(4):
            result = self.weekly()
            self.assertEqual(result.report["all/gpu"]["repeats"], 1)
            self.assertTrue(result.complete)                 # its prices still count
            self.assertIsNone(result.report["absent"])
        self.assertEqual((self.product("203")["status"], self.product("203")["missed_crawls"]),
                         (LISTED, 0))

    def test_a_volatile_in_stock_list_never_blocks_delisting(self) -> None:
        self.weekly()
        for i in self.shop.feeds["kartela-grafike-per-kompjuter"]:
            i["in_stock"] = False               # everything sells out at once
        self.drop("203")
        for _ in range(3):
            self.weekly()
        self.assertEqual(self.product("203")["status"], DELISTED)


class CapacityTests(CrawlTest):
    def test_a_capacity_an_older_version_could_not_read_is_filled_in(self) -> None:
        self.crawl(WEEKLY)
        pid = {s: self.product(s)["id"] for s in ("100", "102", "200", "290", "300")}
        review.recategorise(self.db, [pid["102"]], "ram_sodimm")            # yours: final
        with self.db.conn as c:
            c.execute("UPDATE products SET capacity_gb=NULL WHERE shop_id IN ('100','102','300')")
            c.execute("UPDATE products SET capacity_gb=8 WHERE shop_id='200'")
            c.execute("UPDATE products SET custom=1 WHERE shop_id='300'")     # typed in by you
        before = {s: dict(self.product(s)) for s in pid}
        self.when += timedelta(days=1)
        self.crawl(WEEKLY)
        after = {s: dict(self.product(s)) for s in pid}
        self.assertEqual({s: r["capacity_gb"] for s, r in after.items()},
                         {"100": 16, "102": 16, "200": 8, "290": None, "300": None},
                         "only one that was missing; none for what waits for review")
        for s in pid:
            for column in ("category", "reviewed", "decided_by", "form_factor", "interface", "brand"):
                self.assertEqual(after[s][column], before[s][column], (s, column))


class SoldOutTests(CrawlTest):
    """What was in stock and a complete crawl no longer finds is out of stock - the
    stock alone: no price, no absence, nothing in the index."""

    RAM = "memorie-operative-per-kompjuter"

    def setUp(self) -> None:
        super().setUp()
        self.shop.feeds[self.RAM] += [self.shop.item(400 + i, ram(i), 50 + i, True)
                                      for i in range(80)]
        self.crawl(WEEKLY)
        self.when += timedelta(days=1)

    def sell_out(self, *ids: str) -> None:
        for items in self.shop.feeds.values():
            for i in items:
                if i["id"] in ids:
                    i["in_stock"] = False

    def in_stock(self, shop_id: str):
        return self.db.stock_flags().get(self.product(shop_id)["id"])

    def daily(self, **run):
        result = self.crawl(DAILY, **run)
        self.when += timedelta(days=1)
        return result

    def table(self) -> int:
        return self.db.conn.execute("SELECT COUNT(*) FROM sold_out").fetchone()[0]

    def test_a_daily_crawl_that_misses_it_marks_the_stock_and_nothing_else(self) -> None:
        self.assertTrue(self.in_stock("400"))
        had = self.rows("gjirafa50:400")
        self.sell_out("400")
        with self.assertLogs("nandtrack.discovery", "INFO") as logs:
            result = self.daily()
        self.assertEqual(result.report["sold_out"], 1)
        self.assertIn("did not find 1 of ", "\n".join(logs.output))
        self.assertFalse(self.in_stock("400"))
        self.assertTrue(self.in_stock("401"))
        self.assertEqual(self.rows("gjirafa50:400"), had, "no price was seen, none is written")
        self.assertEqual((self.product("400")["missed_crawls"], self.product("400")["status"]),
                         (0, LISTED))
        self.daily()
        self.assertEqual(self.table(), 1, "one row for each time it sells out")

    def test_back_in_stock_by_a_crawl_even_an_incomplete_one(self) -> None:
        self.sell_out("400")
        self.daily()
        for items in self.shop.feeds.values():
            for i in items:
                i["in_stock"] = i["in_stock"] or i["id"] == "400"
        self.shop.feeds["per-kompjuter-disk"].clear()                # that list reads as broken
        result = self.daily()
        self.assertFalse(result.complete)
        self.assertTrue(self.in_stock("400"))

    def test_back_in_stock_by_its_own_page(self) -> None:
        self.sell_out("400")
        self.daily()
        pid = self.product("400")["id"]
        self.db.insert_prices([(pid, self.stamp(), 51.0, "gjirafa50", True)])
        self.assertTrue(self.in_stock("400"))

    def test_a_page_read_since_the_crawl_began_knows_better(self) -> None:
        self.sell_out("400")
        pid = self.product("400")["id"]
        later = (self.when + timedelta(minutes=5)).isoformat()
        self.db.insert_prices([(pid, later, 51.0, "gjirafa50", True)])
        self.daily()
        self.assertTrue(self.in_stock("400"))
        self.assertEqual(self.table(), 0)

    def test_an_incomplete_crawl_marks_nothing(self) -> None:
        self.sell_out("400")
        self.shop.feeds["per-kompjuter-disk"].clear()
        with self.assertLogs("nandtrack.discovery", "INFO") as logs:
            result = self.daily()
        self.assertIn("the share of products gone from stock is not known",
                      "\n".join(logs.output))
        self.assertFalse(result.complete)
        self.assertNotIn("sold_out", result.report)
        self.assertNotIn("missing", result.report, "a share of half a crawl would mislead")
        self.assertTrue(self.in_stock("400"))

    def test_a_crawl_with_a_repeat_marks_nothing(self) -> None:
        self.sell_out("400")
        items = self.shop.feeds[self.RAM]
        items.append(next(i for i in items if i["id"] == "401"))
        with self.assertLogs("nandtrack.discovery", "WARNING") as logs:
            result = self.daily()
        self.assertTrue(result.complete)
        self.assertIsNone(result.report["sold_out"])
        self.assertIn("came up on two pages", logs.output[-1])
        self.assertTrue(self.in_stock("400"))

    def test_a_tile_it_could_not_read_is_not_a_missing_product(self) -> None:
        page = self.shop.page

        def unreadable(items, number, pages) -> bytes:
            html = page(items, number, pages)
            for i in items:
                if i["id"] == "400":                                 # no price on its tile
                    html = html.replace(b'<span class="price main">%.2f' % i["price"],
                                        b'<span class="gone">%.2f' % i["price"], 1) \
                        if items[0]["id"] == "400" else html
            return html
        items = self.shop.feeds[self.RAM]
        first = next(i for i in items if i["id"] == "400")
        items.remove(first)
        items.insert(0, first)
        self.sell_out("401")
        self.shop.page = unreadable
        rules = json.loads(json.dumps(RULES))
        rules["discovery"]["max_bad_tiles"] = 0.6                    # small pages here
        c = self.crawler(rules)
        c.start(DAILY)
        result = c.run()
        self.assertTrue(result.complete)
        self.assertEqual(result.report["in_stock/ram"]["unread"], ["400"])
        self.assertTrue(self.in_stock("400"))
        self.assertFalse(self.in_stock("401"))

    def test_too_many_at_once_marks_none_however_often(self) -> None:
        with self.assertNoLogs("nandtrack.discovery", "WARNING"):
            self.daily()                                             # nothing gone
            items = self.shop.feeds[self.RAM]
            items.append(items[-1])                                  # nor held back: no word
            self.assertIsNone(self.daily().report["sold_out"])
            items.pop()
        self.sell_out(*(str(400 + i) for i in range(16)))            # 16 of 89: 18 %
        for _ in range(2):
            with self.assertLogs("nandtrack.discovery", "WARNING") as logs:
                result = self.daily()
            self.assertTrue(result.complete)
            self.assertIsNone(result.report["sold_out"])
            self.assertIn("more than 15% of what was in stock", logs.output[-1])
            self.assertEqual((self.table(), self.in_stock("400")), (0, True))

    def test_as_many_as_a_long_gap_brings_are_marked(self) -> None:
        self.sell_out(*(str(400 + i) for i in range(12)))            # 12 of 89: 13 %
        self.assertEqual(self.daily().report["sold_out"], 12)

    def test_too_many_of_one_category_marks_none(self) -> None:
        cards = [self.shop.item(600 + i, gpu(i % 4), 700 + i, True) for i in range(30)]
        self.shop.feeds["kartela-grafike-per-kompjuter"] += cards
        self.shop.feeds[self.RAM] += [self.shop.item(700 + i, ram(i % 7), 50 + i, True)
                                      for i in range(60)]
        self.daily()
        rules = json.loads(json.dumps(RULES))
        rules["discovery"]["sane_share"] = 0.5
        self.sell_out(*(str(600 + i) for i in range(12)))            # 12 of 33 cards, 7 % of all
        c = self.crawler(rules)
        c.start(DAILY)
        with self.assertLogs("nandtrack.discovery", "WARNING") as logs:
            result = c.run()
        self.assertTrue(result.complete)
        self.assertIsNone(result.report["sold_out"])
        self.assertIn("in gpu, more than 30% of a category", logs.output[-1])
        self.assertEqual(self.table(), 0)

    def test_a_product_no_crawl_ever_found_is_left_alone(self) -> None:
        """One of yours from the shop, outside the lists it reads."""
        mine = self.db.upsert_product({
            "sku": "mine", "name": "Laptop", "category": "ram", "brand": "", "capacity_gb": None,
            "form_factor": "", "interface": "", "custom": 1})
        self.db.link_shop_id(mine, "gjirafa50", "999")
        self.db.insert_prices([(mine, T0.isoformat(), 900.0, "gjirafa50", True)])
        self.sell_out("400")
        self.assertEqual(self.daily().report["sold_out"], 1)
        self.assertTrue(self.db.stock_flags()[mine])

    def test_a_weekly_crawl_marks_what_is_on_neither_list(self) -> None:
        items = self.shop.feeds[self.RAM]
        items.remove(next(i for i in items if i["id"] == "400"))
        self.sell_out("401")                                         # on the full list still
        result = self.crawl(WEEKLY)
        self.assertEqual((result.report["sold_out"], result.report["absent"]), (1, 1))
        self.assertEqual((self.in_stock("400"), self.in_stock("401")), (False, False))
        self.assertEqual(self.product("400")["missed_crawls"], 1)    # once, as before

    def test_a_power_cut_while_closing_marks_all_or_nothing(self) -> None:
        self.sell_out("400")
        c = self.crawler()
        c.start(DAILY)
        real = self.db.conn
        self.db._local.conn = CutConnection(real, "UPDATE crawls SET state")
        with self.assertRaises(PowerCut):
            c.run()
        real.close()
        self.db = Database(str(self.path))
        self.assertEqual((self.table(), self.in_stock("400")), (0, True))
        self.assertEqual(self.crawler().run().report["sold_out"], 1)
        self.assertFalse(self.in_stock("400"))

    def test_the_index_does_not_change(self) -> None:
        from nandtrack import analytics

        def points():
            return {k: {s: [(p.when, p.value, p.matched) for p in v] for s, v in d.items()}
                    for k, d in analytics.all_shop_indexes(self.db, KOSOVO).items()}
        self.daily()
        before = points()
        self.assertTrue(before["ram"]["gjirafa50"])
        links = self.db.conn.execute("SELECT COUNT(*) FROM index_links").fetchone()[0]
        later = self.db.start_crawl("gjirafa50", DAILY, self.stamp(), "{}")
        self.db.end_crawl(later, "done", False, self.stamp(), "{}", [self.product("400")["id"]])
        self.assertFalse(self.in_stock("400"))
        self.assertEqual(self.db.conn.execute(
            "SELECT COUNT(*) FROM index_links").fetchone()[0], links)
        self.assertEqual(points(), before)

    def test_every_complete_crawl_says_what_share_went_missing(self) -> None:
        def said(kind=DAILY):
            with self.assertLogs("nandtrack.discovery", "INFO") as logs:
                result = self.crawl(kind)
            self.when += timedelta(days=1)
            lines = [r for r in logs.records if "did not find" in r.getMessage()]
            self.assertEqual(len(lines), 1)
            return lines[0].levelname, lines[0].getMessage(), result.report["missing"]

        total = sum(v is True for v in self.db.stock_flags().values())
        ram_ = self.db.conn.execute("SELECT COUNT(*) FROM products p JOIN price_summary s ON "
                                    "s.product_id=p.id WHERE category='ram' AND s.in_stock=1"
                                    ).fetchone()[0]
        level, line, missing = said()                                # nothing gone
        self.assertEqual(level, "INFO")
        self.assertTrue(line.endswith(f"did not find 0 of {total} (0.0%) product(s) that counted "
                                      "as in stock, 24 h after the last complete crawl"), line)
        self.assertEqual((missing["products"], missing["of"], missing["hours"]), (0, total, 24.0))
        self.sell_out("400", "401")                                  # far below the limits
        level, line, missing = said()
        self.assertEqual(level, "INFO")
        self.assertIn(f"did not find 2 of {total} ({2 / total:.1%})", line)
        self.assertIn(f"- ram 2 of {ram_} ({2 / ram_:.1%}); marked out of stock", line)
        self.assertEqual(missing["by_category"]["ram"], [2, ram_])
        self.assertEqual(missing["by_category"]["gpu"][0], 0)
        self.sell_out(*(str(410 + i) for i in range(16)))            # and above them
        level, line, missing = said()
        self.assertEqual(level, "WARNING")
        self.assertIn(f"did not find 16 of {total - 2} ({16 / (total - 2):.1%})", line)
        self.assertEqual((missing["products"], missing["of"]), (16, total - 2))
        self.assertEqual(json.loads(self.db.crawls("gjirafa50")[0]["report"])["missing"], missing,
                         "kept when the log has moved on")
        self.assertIn(" weekly crawl ", said(WEEKLY)[1])

    def test_the_first_crawl_of_all_has_nothing_to_compare(self) -> None:
        report = json.loads(self.db.crawls("gjirafa50")[0]["report"])
        self.assertEqual((report["missing"]["products"], report["missing"]["hours"]), (0, None))

    def test_a_shop_whose_rules_give_no_limit_is_left_as_it_was(self) -> None:
        rules = json.loads(json.dumps(RULES))
        del rules["discovery"]["max_sold_out"]
        self.sell_out("400")
        c = self.crawler(rules)
        c.start(DAILY)
        self.assertNotIn("sold_out", c.run().report)
        self.assertTrue(self.in_stock("400"))


class IdentityTests(CrawlTest):
    def mine(self, sku="nvme-9100pro-1tb", watched=0) -> int:
        pid = self.db.upsert_product({
            "sku": sku, "name": "My Samsung 9100 PRO", "category": "nvme_ssd",
            "brand": "Samsung", "capacity_gb": 1000, "form_factor": "M.2",
            "interface": "PCIe 5.0", "baseline": 250, "surge_scale": 1.0, "custom": 1})
        self.db.insert_prices([(pid, "2026-12-15T05:55:00+00:00", 249.5, "gjirafa50", True)])
        if watched:
            self.db.set_watched(pid, True)
        return pid

    def page_read(self, pid: int, shop_id: str, gtin="8806095811628") -> int:
        return sources.apply_page_reads(self.db, [(pid, "gjirafa50", shop_id, gtin, None)])

    def test_linked_by_shop_id_before_a_crawl_your_row_is_the_one_priced(self) -> None:
        pid = self.mine()
        self.assertEqual(self.page_read(pid, "300"), 1)
        self.crawl(DAILY)
        row = self.product("300")
        self.assertEqual((row["id"], row["name"], row["gtin"]),
                         (pid, "My Samsung 9100 PRO", "8806095811628"))
        self.assertEqual(len(self.rows("nvme-9100pro-1tb")), 2)
        self.assertEqual(self.db.conn.execute(
            "SELECT COUNT(*) FROM products WHERE shop_id='300'").fetchone()[0], 1)

    def test_a_row_the_crawl_made_first_is_merged_into_yours(self) -> None:
        pid = self.mine()
        self.crawl(DAILY)
        crawled = self.product("300")
        self.assertNotEqual(crawled["id"], pid)
        self.db.set_watched(int(crawled["id"]), True)
        self.db.add_alert(int(crawled["id"]), "down", 5, 249.5)
        self.page_read(pid, "300")
        row = self.product("300")
        self.assertEqual(row["id"], pid)
        self.assertTrue(row["watched"], "the star carries over")
        self.assertIsNone(self.db.product(int(crawled["id"])))
        self.assertEqual(len(self.rows("nvme-9100pro-1tb")), 2, "the crawl's price moved over")
        self.assertEqual([a["product_id"] for a in self.db.alerts(KOSOVO)], [pid])
        self.crawl_again_next_day()
        self.assertEqual(self.product("300")["id"], pid)

    def crawl_again_next_day(self) -> None:
        self.when += timedelta(days=1)
        self.crawl(DAILY)

    def test_a_live_page_the_listings_never_show_is_not_delisted(self) -> None:
        # The Samsung case: your page (513094) is live but in no category listing.
        pid = self.mine()
        self.page_read(pid, "513094")
        other = self.mine("someone-else", watched=0)
        self.db.link_shop_id(other, "gjirafa50", "513095")
        for _ in range(4):
            self.crawl(WEEKLY)
            self.page_read(pid, "513094")           # each poll reads its page
            self.when += timedelta(days=7)
        self.assertEqual(self.db.product(pid)["status"], LISTED)
        self.assertEqual(self.db.product(other)["status"], DELISTED,
                         "no page read and not listed: delisted after 3 crawls")

    def test_two_of_your_products_never_share_an_id(self) -> None:
        a, b = self.mine("a"), self.mine("b")
        self.page_read(a, "300")
        with self.assertLogs("nandtrack.db", "WARNING"):
            self.page_read(b, "300")
        self.assertIsNone(self.db.product(b)["shop_id"])

    def test_a_product_tied_to_one_id_is_never_re_linked(self) -> None:
        pid = self.mine()
        self.page_read(pid, "300")
        with self.assertLogs("nandtrack.db", "WARNING"):
            self.page_read(pid, "301")
        self.assertEqual(self.db.product(pid)["shop_id"], "300")

    def test_a_category_once_given_never_flips(self) -> None:
        self.crawl(DAILY)
        self.shop.feeds["kartela-grafike-per-kompjuter"][0]["name"] = \
            "Memorie RAM Kingston 16GB DDR5"
        self.when += timedelta(days=1)
        self.crawl(DAILY)
        row = self.product("200")
        self.assertEqual(row["category"], "gpu")
        self.assertEqual(row["name"], "Memorie RAM Kingston 16GB DDR5")

    def test_an_unclassified_product_is_placed_once_its_name_settles_it(self) -> None:
        self.crawl(DAILY)
        self.assertEqual(self.product("290")["category"], "unclassified")
        self.shop.feeds["kartela-grafike-per-kompjuter"][-1]["name"] = \
            "Kartelë grafike e panjohur RTX 3050 8GB"
        self.when += timedelta(days=1)
        self.crawl(DAILY)
        row = self.product("290")
        self.assertEqual((row["category"], row["review_reason"]), ("gpu", None))


class ReviewTests(CrawlTest):
    """Your verdict on a product the rules couldn't place outlasts later crawls."""

    def next_day(self) -> None:
        self.when += timedelta(days=1)
        self.crawl(DAILY)

    def test_a_category_you_give_is_kept(self) -> None:
        self.crawl(WEEKLY)
        unknown = int(self.product("290")["id"])           # "Kartelë grafike e panjohur"
        self.assertEqual(review.assign(self.db, [unknown], "gpu"), 1)
        self.assertEqual(self.db.review_count(KOSOVO), 1)          # the Bluetooth module is left
        self.next_day()
        row = self.product("290")
        self.assertEqual((row["category"], row["reviewed"], row["review_reason"]),
                         ("gpu", "assigned", None))
        self.assertEqual(row["capacity_gb"], 8)              # read from its name
        self.assertIn(unknown, [int(r["id"]) for r in self.db.products(KOSOVO, category="gpu")])

    def test_set_aside_is_kept_and_can_be_undone(self) -> None:
        self.crawl(WEEKLY)
        module = int(self.product("190")["id"])
        review.ignore(self.db, [module])
        self.assertEqual([int(r["id"]) for r in self.db.review_list(KOSOVO, ignored=True)], [module])
        self.next_day()
        self.assertEqual(self.product("190")["reviewed"], "ignored")
        review.restore(self.db, [module])
        self.assertIn(module, [int(r["id"]) for r in self.db.review_list(KOSOVO)])

    def test_one_the_rules_now_ignore_leaves_the_review_list(self) -> None:
        # Kept as unclassified by older rules; today's rules know it's a memory card.
        self.db.add_discovered({
            "shop": "gjirafa50", "shop_id": "191", "sku": "gjirafa50:191",
            "name": "Kartë memorie SanDisk microSDXC 128GB", "url": "https://x/191",
            "category": "unclassified", "brand": "", "capacity_gb": None, "form_factor": "",
            "interface": "", "seen": self.stamp(), "review_reason": "older rules"})
        self.crawl(WEEKLY)
        row = self.product("191")
        self.assertEqual(row["reviewed"], "ignored")
        self.assertEqual(row["review_reason"], "set aside by the rules: a memory card")
        self.assertNotIn(int(row["id"]), [int(r["id"]) for r in self.db.review_list(KOSOVO)])

    def test_unknown_categories_are_refused(self) -> None:
        self.crawl(WEEKLY)
        with self.assertRaises(ValueError):
            review.assign(self.db, [int(self.product("290")["id"])], "hdd")


class RulesTests(unittest.TestCase):
    def test_bad_discovery_rules_are_rejected(self) -> None:
        for patch in ({"feeds": []}, {"total_pages": "no group"}, {"sane_share": 3},
                      {"feeds": [{"name": "a", "path": "x"}, {"name": "a", "path": "y"}]}):
            rules = copy.deepcopy(RULES)
            rules["discovery"].update(patch)
            with self.subTest(patch=patch), self.assertRaises(scrape.RulesError):
                scrape.validate(rules)

    def test_page_urls(self) -> None:
        cfg = discovery.config(RULES)
        feed = cfg.feeds[0]
        self.assertEqual(discovery.page_url(cfg, feed, 1, False),
                         "https://gjirafa50.com/memorie-operative-per-kompjuter?orderby=16")
        self.assertEqual(discovery.page_url(cfg, feed, 3, True),
                         "https://gjirafa50.com/memorie-operative-per-kompjuter"
                         "?pagenumber=3&is=true&orderby=16")


@unittest.skipUnless((SAMPLES / "ram-p1.html").exists(), "saved listing pages not present")
class SamplePageTests(unittest.TestCase):
    def test_page_counts_read_from_real_pages(self) -> None:
        cfg = discovery.config(RULES)
        expect = {"ram-p1": 142, "ram-instock-p1": 45, "gpu-all-p26": 26,
                  "gpu-instock-p9": 9, "disk-all-p1": 33}
        for name, pages in expect.items():
            html = (SAMPLES / f"{name}.html").read_bytes()
            self.assertEqual(discovery.read_total_pages(cfg, html), pages, name)


    def test_a_weekly_gpu_crawl_over_the_saved_pages(self) -> None:
        """Real markup through the whole runner: the 26 full and 9 in-stock pages."""
        if not (SAMPLES / "gpu-all-p26.html").exists():
            self.skipTest("saved GPU pages not present")
        rules = copy.deepcopy(RULES)
        rules["discovery"]["feeds"] = [{"name": "gpu", "path": "kartela-grafike-per-kompjuter"}]

        def get(url):
            q = parse_qs(urlparse(url).query)
            kind = "instock" if q.get("is") == ["true"] else "all"
            return (SAMPLES / f"gpu-{kind}-p{q.get('pagenumber', ['1'])[0]}.html").read_bytes()

        path = Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"
        db = Database(str(path))
        try:
            c = Crawler(db, rules, get=get, wait=lambda s, c: True)
            c.start(WEEKLY)
            result = c.run()
            self.assertTrue(result.complete, discovery.summary(result.report))
            self.assertEqual(result.report["in_stock/gpu"]["unique"], 213)
            self.assertEqual(result.report["all/gpu"]["unique"], 564)
            self.assertEqual(result.report["all/gpu"]["classified"].get("gpu"), 505)
            stock = {r[0]: r[1] for r in db.conn.execute(
                "SELECT p.shop_id, pr.in_stock FROM prices pr "
                "JOIN products p ON p.id = pr.product_id")}
            self.assertEqual(stock["496608"], 0, "the Palit: listed, not in stock")
            self.assertEqual(stock["496731"], 1)
            # Everything kept from the in-stock pass is in stock; nothing else is.
            ignored_in_stock = sum(result.report["in_stock/gpu"]["ignored"].values())
            self.assertEqual(sum(stock.values()), 213 - ignored_in_stock)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()


class RecheckTests(CrawlTest):
    """Moving a categorised product is deliberate: listed and counted first,
    applied only for the moves asked for, never to what you reviewed."""

    def test_lists_then_applies_only_the_asked_move(self) -> None:
        from nandtrack import recheck
        def add(name, category, **extra):
            return self.db.add_discovered({
                "shop": "gjirafa50", "shop_id": name[-6:], "sku": "gjirafa50:" + name[-6:],
                "name": name, "url": "https://gjirafa50.com/x" + name[-6:],
                "category": category, "brand": "", "capacity_gb": None, "form_factor": "",
                "interface": "", "review_reason": None, "seen": "2026-12-16T00:00:00+00:00",
                **extra})
        laptop = add("Memorie RAM PNY DDR4 16GB, 3200MHz, SO DIMM a00001", "ram")
        server = add("Memorie RAM G.Skill Zeta R5, 64GB DDR5 R-DIMM a00002", "ram")
        mine = add("Memorie RAM Patriot DDR4 SO DIMM 8GB a00003", "ram")
        self.db.update_discovered(mine, {"reviewed": "category"})    # your decision
        fine = add("Memorie RAM Kingston FURY Beast, 16GB DDR5 a00004", "ram")

        moves = recheck.plan(self.db)
        self.assertEqual({k: [m.product_id for m in v] for k, v in moves.items()},
                         {("ram", "ram_sodimm"): [laptop], ("ram", "ignored"): [server]})
        self.assertEqual(self.db.product(laptop)["category"], "ram")     # planning moves nothing

        self.assertEqual(recheck.apply(self.db, moves[("ram", "ram_sodimm")]), 1)
        row = self.db.product(laptop)
        self.assertEqual((row["category"], row["form_factor"]), ("ram_sodimm", "SO-DIMM"))
        self.assertEqual(self.db.product(server)["category"], "ram")     # not asked for
        self.assertEqual(self.db.product(mine)["category"], "ram")
        self.assertEqual(self.db.product(fine)["category"], "ram")
        self.assertEqual(list(recheck.plan(self.db)), [("ram", "ignored")])

        # Setting aside takes it out of its category, so no figure counts it.
        recheck.apply(self.db, recheck.plan(self.db)[("ram", "ignored")])
        row = self.db.product(server)
        self.assertEqual((row["category"], row["reviewed"]), ("unclassified", "ignored"))
        self.assertEqual(recheck.plan(self.db), {})

    def test_an_earlier_set_aside_that_kept_its_category_is_listed(self) -> None:
        from nandtrack import recheck
        pid = self.db.add_discovered({
            "shop": "gjirafa50", "shop_id": "b00001", "sku": "gjirafa50:b00001",
            "name": "Memorie RAM G.Skill Zeta R5, 64GB DDR5 R-DIMM", "url": "https://x/b1",
            "category": "ram", "brand": "", "capacity_gb": None, "form_factor": "",
            "interface": "", "review_reason": None, "seen": "2026-12-16T00:00:00+00:00"})
        self.db.update_discovered(pid, {"reviewed": "ignored",
                                        "review_reason": "set aside by the rules: server memory"})
        moves = recheck.plan(self.db)
        self.assertEqual([m.product_id for m in moves[("ram", "ignored")]], [pid])
        recheck.apply(self.db, moves[("ram", "ignored")])
        self.assertEqual(self.db.product(pid)["category"], "unclassified")


class MovedStaysMovedTests(CrawlTest):
    """A category you change is never undone by a crawl or by recheck."""

    def test_crawls_and_recheck_leave_your_move_alone(self) -> None:
        from nandtrack import recheck, review
        self.crawl(WEEKLY)
        row = self.db.conn.execute(
            "SELECT id FROM products WHERE category='ram' LIMIT 1").fetchone()
        pid = int(row["id"])
        review.recategorise(self.db, [pid], "ram_sodimm")       # against what the rules say
        self.when += timedelta(days=8)
        self.crawl(WEEKLY)
        self.assertEqual(self.db.product(pid)["category"], "ram_sodimm")
        self.assertFalse(any(m.product_id == pid for v in recheck.plan(self.db).values()
                             for m in v))
        review.recategorise(self.db, [pid], review.SET_ASIDE)
        self.when += timedelta(days=8)
        self.crawl(WEEKLY)
        row = self.db.product(pid)
        self.assertEqual((row["category"], row["reviewed"]), ("unclassified", "ignored"))
