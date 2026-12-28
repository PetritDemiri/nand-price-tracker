"""The monthly memory prices: one series picked out of Stanford's file, drawn by the month.

Offline: the rows below are copied from the real file (1 December 2026), cut
down. The Settings and chart tests need Qt and skip without it.
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import requests

from tests import HOME as _HOME, KOSOVO  # sets NANDTRACK_HOME before nandtrack loads
from nandtrack import analytics, config, market, marketdata
from nandtrack.config import INDEX_URL, Settings
from nandtrack.db import Database

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QApplication
    from nandtrack.fetcher import FetchWorker
    from nandtrack.ui.charts import PriceChart, Series
    from nandtrack.ui.dashboard import Dashboard
    from nandtrack.ui.settings_view import SettingsView
except ImportError:                              # pragma: no cover
    QApplication = None

HEADER = ("date,category,series,metric,value,unit,source,n_samples,representative,notes,"
          "capacity_gb,unit_price_usd,generation")
ROWS = """\
2024-07-01,DRAM,McCallum DRAM (historical),usd_per_gb,1.4,USD/GB,mccallum,1,DIMM,"Historical, via IA",32,44.8,DDR4
2025-08-01,DRAM,DDR5 (Keepa),usd_per_gb,2.329,USD/GB,keepa,86,"Kit, 2 x 16GB",Cheapest,32.0,74.5,DDR5
2025-09-01,HBM,HBM $/GB,usd_per_gb,15.0,USD/GB,trendforce,1,HBM3E,,,,
2025-09-01,DRAM,DDR4 (Keepa),usd_per_gb,2.116,USD/GB,keepa,200,Kit,Cheapest,32.0,67.7,DDR4
2025-09-01,DRAM,DDR5 (Keepa),usd_per_gb,2.177,USD/GB,keepa,120,Kit,Cheapest,32.0,69.7,DDR5
2025-09-01,DRAM,DRAM cheapest (Keepa),usd_per_gb,2.116,USD/GB,keepa,611,Kit,Cheapest,32.0,67.7,DDR4
2025-09-01,HDD,HDD cheapest (Keepa),usd_per_gb,0.0125,USD/GB,keepa,30,Disk,Cheapest,20000,250,SATA-3
2025-09-01,NAND,NAND cheapest (Keepa),usd_per_gb,0.046,USD/GB,keepa,117,SSD,Cheapest,1000,46,PCIe Gen4
2026-10-01,DRAM,DDR5 (Keepa),usd_per_gb,14.061,USD/GB,keepa,190,Kit,Cheapest,32.0,450,DDR5
2026-10-01,NAND,NAND cheapest (Keepa),usd_per_gb,0.093,USD/GB,keepa,119,SSD,Cheapest,1000,93,
2026-11-01,DRAM,DDR5 (Keepa),usd_per_gb,15.202,USD/GB,keepa,101,Kit,Cheapest,32.0,486.47,DDR5
2026-10-01,DRAM,DDR4 (Keepa),usd_per_gb,6.249,USD/GB,keepa,174,Kit,Cheapest,32.0,200,DDR4
2026-11-01,DRAM,DDR4 (Keepa),usd_per_gb,6.451,USD/GB,keepa,77,Kit,Cheapest,32.0,206.44,DDR4
2026-11-01,DRAM,DRAM cheapest (Keepa),usd_per_gb,4.175,USD/GB,keepa,198,DDR3 server,Cheapest,16.0,66.8,DDR3
2026-11-01,NAND,NAND cheapest (Keepa),usd_per_gb,0.072,USD/GB,keepa,146,SSD,Cheapest,1000,72,"""
FILE = HEADER + "\n" + ROWS + "\n"
DDR5 = [("2025-09-01", 2.177), ("2026-10-01", 14.061), ("2026-11-01", 15.202)]
DDR4 = [("2025-09-01", 2.116), ("2026-10-01", 6.249), ("2026-11-01", 6.451)]
NAND = [("2025-09-01", 0.046), ("2026-10-01", 0.093), ("2026-11-01", 0.072)]


def answer(body: str = FILE, status: int = 200) -> mock.Mock:
    return mock.Mock(status_code=status, content=body.encode("utf-8"))


class ReadFileTests(unittest.TestCase):
    def test_it_picks_the_dollars_per_gb_series(self) -> None:
        points, problems = marketdata.read_file(FILE)
        self.assertEqual(points, {"DDR5": DDR5, "DDR4": DDR4, "NVMe": NAND})
        self.assertEqual(problems, [])

    def test_columns_are_found_by_name(self) -> None:
        added = "\n".join(line + (",region" if i == 0 else ",US")
                          for i, line in enumerate(FILE.splitlines()))
        self.assertEqual(marketdata.read_file(added), marketdata.read_file(FILE))
        moved = "\n".join(("new," if i == 0 else "9.9,") + line
                          for i, line in enumerate(FILE.splitlines()))
        self.assertEqual(marketdata.read_file(moved), marketdata.read_file(FILE))

    def test_other_measures_of_a_series_are_not_prices(self) -> None:
        more = FILE + ("2026-11-01,DRAM,DDR5 (Keepa),percent_share,55,%,keepa,1,,,,,\n"
                       "2026-11-01,DRAM,DDR5 (Keepa),usd_per_gb,13,EUR/GB,keepa,1,,,,,\n")
        self.assertEqual(marketdata.read_file(more)[0]["DDR5"], DDR5)

    def test_a_file_of_another_shape_is_refused_by_name(self) -> None:
        for body, named in (("<!DOCTYPE html>\n<html>moved</html>", "date"), ("", "date"),
                            ("2026-11-01,15.2\n2026-12-01,15.9\n", "date"),
                            (FILE.replace("value", "price", 1), "value"),
                            (FILE.replace("unit,", "units,", 1), "unit")):
            with self.subTest(body=body[:20]), \
                    self.assertRaisesRegex(marketdata.FeedError, f"no \u201c{named}\u201d column"):
                marketdata.read_file(body)

    def test_one_lost_series_costs_only_itself(self) -> None:
        points, problems = marketdata.read_file(FILE.replace("DDR5 (Keepa)", "DDR5"))
        self.assertEqual(sorted(points), ["DDR4", "NVMe"])
        self.assertEqual(problems, ["The file has no \u201cDDR5 (Keepa)\u201d series any more"])

    def test_a_series_in_another_unit_is_not_used(self) -> None:
        points, problems = marketdata.read_file(FILE.replace("USD/GB", "USD/Gb"))
        self.assertEqual((points, len(problems)), ({}, 3))

    def test_two_prices_for_a_month_are_not_guessed_between(self) -> None:
        points, problems = marketdata.read_file(
            FILE + "2026-11-15,DRAM,DDR5 (Keepa),usd_per_gb,16,USD/GB,keepa,9,,,,,\n")
        self.assertNotIn("DDR5", points)
        self.assertIn("more than one price for Nov 2026", problems[0])

    def test_unreadable_rows_are_left_out(self) -> None:
        bad = "".join(f"{day},DRAM,DDR5 (Keepa),usd_per_gb,{value},USD/GB,keepa,9,,,,,\n"
                      for day, value in (("2026-12-01", ""), ("2026-12-01", "n/a"),
                                         ("2026-12-01", "nan"), ("2026-12-01", "0"),
                                         ("2026-12-01", "-3"), ("soon", "4")))
        self.assertEqual(marketdata.read_file(FILE + bad + "2026-12-01,DRAM,DDR5 (Keepa)")[0]
                         ["DDR5"], DDR5)


class DatabaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(str(Path(tempfile.mkdtemp(dir=_HOME)) / "prices.db"))
        self.addCleanup(self.db.close)
        self.addCleanup(market.set_monthly, {})
        market.set_monthly({})
        self.settings = Settings(index_provider="stanford")

    def listings(self, category: str, **kinds: int) -> None:
        """So many listings of each kind: DDR5=3, DDR4=2, other=1."""
        for kind, n in kinds.items():
            for _ in range(n):
                self._ids = getattr(self, "_ids", 0) + 1
                self.db.add_discovered({
                    "shop": "gjirafa50", "shop_id": str(self._ids), "sku": f"g:{self._ids}",
                    "name": f"Memorie {self._ids}", "url": "", "category": category, "brand": "",
                    "capacity_gb": 16, "form_factor": "",
                    "interface": "CL36" if kind == "other" else f"{kind}-5600",
                    "review_reason": None, "seen": "2026-12-16T00:00:00+00:00"})

    def refresh(self, **get) -> bool:
        with mock.patch("requests.get", **get) as self.get:
            return marketdata.refresh(self.db, self.settings)


class RefreshTests(DatabaseTest):
    OFFLINE = requests.ConnectionError(socket.gaierror(11001, "getaddrinfo failed"))

    def test_it_is_fetched_once_for_all_categories(self) -> None:
        self.assertTrue(self.refresh(return_value=answer()))
        self.assertEqual([c.args for c in self.get.call_args_list], [(INDEX_URL,)])
        self.assertEqual([m for m, _ in market.monthly("DDR5")],
                         [date(2025, 9, 1), date(2026, 10, 1), date(2026, 11, 1)])
        self.assertEqual(market.monthly("gpu"), [])
        self.assertIn("to Nov 2026", marketdata.status(self.db, self.settings))

    def test_whatever_goes_wrong_the_last_good_copy_stays_and_says_why(self) -> None:
        self.refresh(return_value=answer())
        before = {s: market.monthly(s) for s in marketdata.SERIES}
        for get, why in (({"side_effect": self.OFFLINE}, "no internet connection"),
                         ({"side_effect": requests.Timeout()}, "did not answer in time"),
                         ({"side_effect": requests.ConnectionError()}, "could not be reached"),
                         ({"side_effect": ValueError("odd")}, "ValueError"),
                         ({"return_value": answer("", 404)}, "not at that address"),
                         ({"return_value": answer(status=503)}, "error 503"),
                         ({"return_value": answer("<html></html>")}, "\u201cdate\u201d column"),
                         ({"return_value": answer(HEADER)}, "no \u201cDDR5 (Keepa)\u201d")):
            with self.subTest(why=why):
                self.assertFalse(self.refresh(**get))
                marketdata.load_into_chart(self.db, self.settings)       # the next start
                self.assertEqual({s: market.monthly(s) for s in marketdata.SERIES}, before)
                text = marketdata.status(self.db, self.settings)
                self.assertIn(why, text)
                self.assertIn("keeps the last good copy, which runs to Nov 2026", text)
        self.refresh(return_value=answer())
        self.assertIn("Fetched", marketdata.status(self.db, self.settings))

    def test_with_no_copy_there_are_no_dashes_and_the_reason_shows(self) -> None:
        self.refresh(side_effect=requests.Timeout())
        stat = analytics.category_stats(self.db, KOSOVO)[0]
        self.assertEqual(stat.context_source, "")
        self.assertEqual(stat.context, [])
        self.assertRegex(marketdata.status(self.db, self.settings),
                         "did not answer in time.*no dashed lines")

    def test_a_lost_series_keeps_its_copy_while_the_other_moves_on(self) -> None:
        self.refresh(return_value=answer())
        later = FILE.replace("DDR5 (Keepa)", "DDR5") + \
            "2026-12-01,NAND,NAND cheapest (Keepa),usd_per_gb,0.08,USD/GB,keepa,9,,,,,\n"
        self.assertTrue(self.refresh(return_value=answer(later)))
        self.assertEqual((len(market.monthly("DDR5")), len(market.monthly("NVMe"))), (3, 4))
        self.assertIn("DDR5 (Keepa)", marketdata.status(self.db, self.settings))

    def test_a_month_taken_out_of_the_file_goes(self) -> None:
        self.refresh(return_value=answer())
        self.refresh(return_value=answer(FILE.replace("2026-10-01,DRAM", "2023-10-01,DRAM")))
        self.assertEqual(len(market.monthly("DDR5")), 2)


class MonthlyContextTests(DatabaseTest):
    def test_a_point_a_month_and_nothing_between_or_after(self) -> None:
        self.refresh(return_value=answer())
        start = datetime(2026, 12, 16, tzinfo=timezone.utc)
        points = analytics.monthly_context("DDR5", start)
        self.assertEqual([when.strftime("%Y-%m") for when, _ in points],
                         ["2025-09", "2026-10", "2026-11"])
        self.assertAlmostEqual(points[-1][1], 100.0)       # the last month before the start
        self.assertAlmostEqual(points[0][1], 2.177 / 15.202 * 100)

    def test_it_is_100_in_the_month_the_index_starts(self) -> None:
        self.refresh(return_value=answer())
        points = analytics.monthly_context("DDR5", datetime(2026, 10, 3, tzinfo=timezone.utc))
        self.assertAlmostEqual(points[1][1], 100.0)
        early = analytics.monthly_context("DDR5", datetime(2025, 1, 3, tzinfo=timezone.utc))
        self.assertAlmostEqual(early[0][1], 100.0)


class SettingsFileTests(unittest.TestCase):
    """No settings file can hold a source with nowhere to fetch from."""

    def load(self, **content) -> Settings:
        path = Path(tempfile.mkdtemp(dir=_HOME)) / "settings.json"
        path.write_text(json.dumps(content), encoding="utf-8")
        with mock.patch("nandtrack.config.config_path", return_value=path):
            return Settings.load()

    def test_a_csv_source_with_no_address_becomes_stanford(self) -> None:
        for urls in ({}, {"all": ""}, None):
            s = self.load(index_provider="csv", index_csv_urls=urls, fred_api_key="",
                          fred_series={"all": "PCU334413334413"})
            self.assertEqual((s.index_provider, s.index_url), ("stanford", INDEX_URL))

    def test_your_own_address_is_kept(self) -> None:
        s = self.load(index_provider="csv", index_csv_urls={"all": "https://example.com/a.csv"})
        self.assertEqual(s.index_url, "https://example.com/a.csv")

    def test_fred_and_anything_unknown_is_off(self) -> None:
        for provider in ("fred", "x", None, 3):
            self.assertEqual(self.load(index_provider=provider, fred_api_key="k")
                             .index_provider, "off")

    def test_an_address_that_is_none_is_replaced(self) -> None:
        for url in ("", "  ", "prices.csv", "ftp://a.b/c", "https://", "https://a b/c", None, 5,
                    "http://[bad"):
            with self.subTest(url=url):
                self.assertEqual(self.load(index_provider="stanford", index_url=url).index_url,
                                 INDEX_URL)

    def test_no_dashed_lines_unless_you_choose_them(self) -> None:
        self.assertEqual(Settings().index_provider, "off")
        self.assertEqual(self.load().index_provider, "off")
        for provider in ("off", "stanford"):         # an older file, and one of this version
            for more in ({}, {"version": 2}):
                self.assertEqual(self.load(index_provider=provider, **more).index_provider,
                                 provider)

    def test_the_old_interval_goes_to_a_day_once_and_yours_stays(self) -> None:
        self.assertEqual(Settings().index_refresh_hours, 24)
        for saved, now in ((12, 24), (6, 6), (24, 24), (168, 168)):
            self.assertEqual(self.load(index_refresh_hours=saved).index_refresh_hours, now)
        path = Path(tempfile.mkdtemp(dir=_HOME)) / "settings.json"
        path.write_text(json.dumps({"index_refresh_hours": 12}), encoding="utf-8")
        with mock.patch("nandtrack.config.config_path", return_value=path):
            settings = Settings.load()
            settings.save()
            self.assertEqual(Settings.load().index_refresh_hours, 24)
            settings.index_refresh_hours = 12                       # chosen in this version
            settings.save()
            self.assertEqual(Settings.load().index_refresh_hours, 12)

    def test_fred_is_gone(self) -> None:
        self.assertFalse([f for f in Settings.__dataclass_fields__ if "fred" in f or "csv" in f])
        self.assertFalse([n for n in dir(marketdata) if "fred" in n.lower()])


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class QtTest(DatabaseTest):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, done) -> None:
        until = time.monotonic() + 10
        while not done() and time.monotonic() < until:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(done())


class SettingsPageTests(QtTest):
    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch("requests.get", return_value=answer())
        self.get = patch.start()
        self.addCleanup(patch.stop)

    def page(self) -> "SettingsView":
        page = SettingsView(self.db, self.settings)
        self.addCleanup(page.deleteLater)
        return page

    def choose(self, page, provider: str) -> None:
        page.index_provider.setCurrentIndex(page.index_provider.findData(provider))

    def test_settings_names_the_source(self) -> None:
        from PySide6.QtWidgets import QGroupBox, QLabel
        box, = [b for b in self.page().findChildren(QGroupBox)
                if b.title() == "Monthly memory prices"]
        said = " ".join(label.text() for label in box.findChildren(QLabel))
        for words in ("from Stanford's DAM project.", "in dollars", "NVMe as a stand-in",
                      "no graphics cards", "personal, non-commercial use"):
            self.assertIn(words, said)

    def test_choosing_the_source_fetches_it_there_and_then(self) -> None:
        self.settings.index_provider = "off"
        page = self.page()
        self.assertEqual([page.index_provider.itemData(i)
                          for i in range(page.index_provider.count())], ["stanford", "off"])
        self.assertEqual([page.index_provider.itemText(i) for i in range(2)],
                         ["Stanford memory prices", "None"])
        self.choose(page, "stanford")
        self.assertEqual(page.index_status.text(), "Fetching\u2026")
        self.wait(lambda: not page._fetching_index)
        self.assertIn("to Nov 2026", page.index_status.text())
        self.assertEqual(len(market.monthly("DDR5")), 3)
        self.assertEqual(self.get.call_count, 1)

    def test_a_failure_says_why_at_once(self) -> None:
        self.settings.index_provider = "off"
        self.get.return_value = answer("", 404)
        page = self.page()
        self.choose(page, "stanford")
        self.wait(lambda: not page._fetching_index)
        self.assertIn("not at that address", page.index_status.text())
        self.assertTrue(page.index_test.isEnabled())

    def test_the_address_cannot_be_left_empty_or_wrong(self) -> None:
        page = self.page()
        for typed in ("", "   ", "my prices.csv", "dam.stanford.edu/x.csv"):
            with self.subTest(typed=typed):
                page.index_url.setText(typed)
                page.live.click()                          # saves while it is half typed
                self.assertEqual(self.settings.index_url, INDEX_URL)
                page.index_url.editingFinished.emit()
                self.assertEqual((self.settings.index_url, page.index_url.text()),
                                 (INDEX_URL, INDEX_URL))
                self.assertEqual("is not a web address" in page.index_status.text(),
                                 bool(typed.strip()))
        self.assertEqual(self.get.call_count, 0)

    def test_a_new_address_is_fetched_and_emptying_it_goes_back(self) -> None:
        page = self.page()
        for typed, url in (("https://example.com/a.csv", "https://example.com/a.csv"),
                           ("", INDEX_URL)):
            page.index_url.setText(typed)
            page.index_url.editingFinished.emit()
            self.wait(lambda: not page._fetching_index)
            self.assertEqual(self.get.call_args.args, (url,))
            self.assertEqual(self.settings.index_url, url)


class BackgroundFetchTests(QtTest):
    def worker(self) -> "FetchWorker":
        worker = FetchWorker(self.db.path, 600, False, self.settings)
        worker._db = self.db
        self.changed = []
        worker.catalog_changed.connect(lambda: self.changed.append(1))
        return worker

    def rounds(self, worker, n: int, **get) -> int:
        with mock.patch("requests.get", **get) as calls:
            for _ in range(n):
                worker._maybe_refresh_index()
        return calls.call_count

    def test_a_round_fetches_only_when_due(self) -> None:
        worker = self.worker()
        self.assertEqual(self.rounds(worker, 3, return_value=answer()), 1)
        self.assertEqual(len(self.changed), 1)             # the chart redraws itself
        old = datetime.now(timezone.utc) - timedelta(hours=25)
        self.db.set_meta("index_tried", old.isoformat())
        self.assertEqual(self.rounds(worker, 3, return_value=answer("", 500)), 1)
        self.assertEqual(len(self.changed), 1)

    def test_a_series_never_asked_for_is_fetched_without_waiting(self) -> None:
        worker = self.worker()
        self.rounds(worker, 1, return_value=answer())
        self.db.replace_index("DDR4", marketdata.FEED, [])       # as after an update
        self.assertEqual(self.rounds(worker, 3, return_value=answer()), 1)
        self.db.replace_index("DDR4", marketdata.FEED, [])
        lost = answer(FILE.replace("DDR4 (Keepa)", "DDR4"))      # asked for, and not there
        self.assertEqual(self.rounds(worker, 3, return_value=lost), 1)

    def test_offline_is_tried_again_next_round(self) -> None:
        self.assertEqual(self.rounds(self.worker(), 3, side_effect=RefreshTests.OFFLINE), 3)

    def test_off_fetches_nothing(self) -> None:
        self.settings.index_provider = "off"
        self.assertEqual(self.rounds(self.worker(), 2, return_value=answer()), 0)


class MonthlyChartTests(QtTest):
    def chart(self) -> "PriceChart":
        chart = PriceChart()
        self.addCleanup(chart.deleteLater)
        chart.resize(800, 500)
        chart.show()
        months = [(datetime(2026, m, 15, 12, tzinfo=timezone.utc), 50.0 + m) for m in range(1, 12)]
        chart.set_series([Series("RAM", [(datetime(2026, 12, 16, tzinfo=timezone.utc), 100.0)],
                                 backdrop=months)])
        chart.reset_view()
        self.app.processEvents()
        return chart

    def readout(self, chart, when: datetime) -> str:
        view = chart.plot.getPlotItem().vb
        chart._on_move(view.mapViewToScene(QPointF(when.timestamp(), 80.0)))
        return chart.readout.textItem.toPlainText() if chart.readout.isVisible() else ""

    def test_every_month_is_marked_and_only_months(self) -> None:
        curve = self.chart()._curves["__behind__RAM"]
        self.assertEqual((len(curve.getData()[0]), curve.opts["symbol"]), (11, "o"))

    def test_the_readout_names_the_month_and_stops_after_the_last(self) -> None:
        chart = self.chart()
        self.assertIn("~57.00  (Jul 2026)".replace("57.00", chart._money(57.0)),
                      self.readout(chart, datetime(2026, 7, 4, tzinfo=timezone.utc)))
        self.assertNotIn("04 Jul", chart.readout.textItem.toPlainText())
        self.assertEqual(self.readout(chart, datetime(2026, 12, 8, tzinfo=timezone.utc)), "")

    def test_the_dashboard_says_what_the_rings_are(self) -> None:
        self.refresh(return_value=answer())
        self.listings("ram", DDR5=6, DDR4=3, other=1)
        self.listings("ram_sodimm", DDR5=1, DDR4=3)
        dash = Dashboard(self.db, self.settings)
        self.addCleanup(dash.deleteLater)
        dash.refresh()
        self.assertNotIn("Graphics cards", dash.chart._series)     # nothing real either yet
        note = dash.legend_note.text()
        self.assertTrue(note.endswith(
            " Dashed, as context: the cheapest price per GB on Amazon each month, in dollars, to "
            "Nov 2026, from Stanford's DAM project. Rings: DDR5 for Desktop RAM (60% of its "
            "listings), DDR4 for Laptop RAM (75%), NVMe for NVMe SSDs. Diamonds, a stand-in: NVMe "
            "for SATA SSDs. None for Graphics cards yet."), note)
        marks = {k[10:]: (c.opts["symbol"], c.opts["symbolSize"], c.zValue())
                 for k, c in dash.chart._curves.items() if k.startswith("__behind__")}
        self.assertEqual({label: mark[0] for label, mark in marks.items()},
                         {"Desktop RAM": "o", "Laptop RAM": "o",
                          "SATA SSDs": "d", "NVMe SSDs": "o"})
        # On the same points as the line it repeats: it must show around its rings.
        # The diamond is 0.4 of its size wide to each side, the ring half its size and half its
        # outline.
        self.assertGreater(0.4 * marks["SATA SSDs"][1], 0.5 * marks["NVMe SSDs"][1] + 1)
        self.assertLess(marks["SATA SSDs"][2], marks["NVMe SSDs"][2])

        dash.resize(1200, 900)
        dash.show()
        dash.set_range("all")
        self.app.processEvents()
        said = self.readout(dash.chart, datetime(2026, 10, 15, tzinfo=timezone.utc))
        for label, source in (("Desktop RAM", "(DDR5, Oct 2026)"),
                              ("Laptop RAM", "(DDR4, Oct 2026)"),
                              ("SATA SSDs", "(NVMe standing in, Oct 2026)"),
                              ("NVMe SSDs", "(NVMe, Oct 2026)")):
            line = next(x for x in said.splitlines() if x.startswith(label))
            self.assertTrue(line.endswith(source), line)

    def test_without_the_file_there_are_only_the_real_indexes(self) -> None:
        """None chosen, or not read yet: nothing dashed, no longer range, and the note says so."""
        self.real_index()
        for provider, problem, said in (
                ("off", "", "Settings can add monthly memory prices as dashed lines."),
                ("stanford", "", "The monthly prices haven\u2019t been read yet."),
                ("stanford", "Offline", "haven\u2019t been read yet: Settings says why.")):
            self.settings.index_provider = provider
            self.db.set_meta("index_problem", problem)
            marketdata.load_into_chart(self.db, self.settings)
            dash = Dashboard(self.db, self.settings)
            self.addCleanup(dash.deleteLater)
            dash.refresh()
            with self.subTest(provider=provider, problem=problem):
                self.assertTrue(all(b.isHidden() for b in dash._range_buttons.values()))
                self.assertEqual([k for k in dash.chart._curves if k != "__zero__"],
                                 ["Graphics cards"])
                note = dash.legend_note.text()
                self.assertIn("Solid lines are real price indexes", note)
                self.assertIn(said, note)
                self.assertNotIn("iamond", note)
                self.assertNotIn("3M, 1Y and All add", note)
                low, high = dash.chart.plot.getPlotItem().vb.viewRange()[0]
                self.assertLess(high - low, 9 * 86400)        # what there is, not 16 months

    def test_a_category_the_file_lacks_keeps_its_real_line(self) -> None:
        self.real_index()
        self.refresh(return_value=answer())
        dash = Dashboard(self.db, self.settings)
        self.addCleanup(dash.deleteLater)
        dash.refresh()
        self.assertIn("3M, 1Y and All add monthly prices", dash.legend_note.text())
        self.assertIn("Graphics cards", dash.chart._curves)
        self.assertNotIn("__behind__Graphics cards", dash.chart._curves)
        self.assertIn("__behind__Desktop RAM", dash.chart._curves)
        self.assertEqual(dash.chart._curves["Graphics cards"].opts["pen"].widthF(), 3.2)

    def real_index(self) -> None:
        """Two crawls of ten graphics cards."""
        self.listings("gpu", other=10)
        for day, price in ((15, 500.0), (16, 510.0)):
            stamp = f"2026-12-{day}T00:00:00+00:00"
            crawl = self.db.start_crawl("gjirafa50", "daily", stamp, "{}")
            self.db.insert_prices([(i, stamp, price, "gjirafa50", True) for i in range(1, 11)])
            self.db.end_crawl(crawl, "done", True, stamp, "{}")

    def caption(self, **listings: dict) -> str:
        for category, kinds in listings.items():
            self.listings(category, **kinds)
        self.refresh(return_value=answer())
        dash = Dashboard(self.db, self.settings)
        self.addCleanup(dash.deleteLater)
        dash.refresh()
        self.drawn = {c.key: c.context for c in dash._cats}
        return dash.legend_note.text()

    def test_memory_follows_what_most_of_its_listings_are(self) -> None:
        note = self.caption(ram={"DDR5": 1, "DDR4": 4}, ram_sodimm={"DDR5": 4, "DDR4": 1})
        self.assertIn("Rings: DDR4 for Desktop RAM (80% of its listings), "
                      "DDR5 for Laptop RAM (80%), NVMe for NVMe SSDs.", note)
        self.assertAlmostEqual(self.drawn["ram"][0][1], 2.116 / 6.451 * 100)
        self.assertAlmostEqual(self.drawn["ram_sodimm"][0][1], 2.177 / 15.202 * 100)

    def test_two_that_follow_the_same_are_named_together(self) -> None:
        note = self.caption(ram={"DDR5": 10, "DDR4": 11, "other": 1},
                            ram_sodimm={"DDR5": 9, "DDR4": 11})
        self.assertIn("Rings: DDR4 for Desktop RAM (50% of its listings) and Laptop RAM (55%), "
                      "NVMe for NVMe SSDs.", note)

    def test_with_no_listings_no_share_is_claimed(self) -> None:
        note = self.caption()
        self.assertIn("Rings: DDR5 for Desktop RAM and Laptop RAM, NVMe for NVMe SSDs.", note)
        self.assertNotIn("%", note)

    def test_losing_its_series_does_not_switch_a_category_to_the_other(self) -> None:
        self.listings("ram_sodimm", DDR4=3)
        self.refresh(return_value=answer(FILE.replace("DDR4 (Keepa)", "DDR4")))
        stats = {c.key: c.context_source for c in analytics.category_stats(self.db, KOSOVO)}
        self.assertEqual((stats["ram"], stats["ram_sodimm"]), ("DDR5", ""))

    def test_a_series_the_file_lost_is_not_credited_to_it(self) -> None:
        self.refresh(return_value=answer(FILE.replace("DDR5 (Keepa)", "DDR5")))
        dash = Dashboard(self.db, self.settings)
        self.addCleanup(dash.deleteLater)
        dash.refresh()
        note = dash.legend_note.text()
        self.assertIn("Rings: NVMe for NVMe SSDs.", note)
        self.assertIn("None for Desktop RAM, Laptop RAM and Graphics cards yet.", note)
        self.assertNotIn("DDR5", note)


if __name__ == "__main__":
    unittest.main()
