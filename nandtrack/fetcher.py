"""Background polling.

A QObject worker lives on its own QThread so the UI never blocks on a socket.
It polls every source in turn, writes whatever came back, and reports which
products moved. With shop discovery on, each poll also carries the crawl
schedule forward (discovery.run_due): a due crawl runs within the poll's time
budget and resumes on the next poll if it doesn't finish. Nothing touches the
network for discovery until you switch it on. Polling continues while the
window is minimised or in the tray.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from . import discovery, scrape
from .db import Database
from .sources import apply_page_reads, build_sources

log = logging.getLogger("nandtrack.fetcher")

# With no internet connection - the PC may have just started - try again this
# soon instead of a whole interval later. Nothing reaches a shop meanwhile.
OFFLINE_RETRY_SECONDS = 120


@dataclass
class Movement:
    product_id: int
    name: str
    category: str
    previous: float
    current: float

    @property
    def change_pct(self) -> float:
        if not self.previous:
            return 0.0
        return (self.current - self.previous) / self.previous * 100.0


class FetchWorker(QObject):
    """Runs on the worker thread. Never touch widgets from in here."""

    finished_cycle = Signal(list, str, str)   # movements, source label, error or ""
    started_cycle = Signal()
    catalog_changed = Signal()                # a crawl added or re-priced products
    crawl_progress = Signal(str, str)         # the shop, and where its crawl is, after each page

    def __init__(self, db_path: str, interval_seconds: int, use_live: bool,
                 settings=None, first_round_ms: int = 1200) -> None:
        super().__init__()
        # The launch round catches up: a crawl that fell due while the app was
        # closed starts in it. At Windows logon it waits a minute, so the
        # network is up before the first page is asked for.
        self._first_round_ms = first_round_ms
        self._db_path = db_path
        self._interval = max(60, interval_seconds)
        self._use_live = use_live
        self._settings = settings
        self._timer: Optional[QTimer] = None
        self._db: Optional[Database] = None
        self._busy = False
        self._offline = self._reached = False      # this round: no connection; any page read
        self._force_crawl: List[str] = []          # shops still owed a Crawl now
        # Set from the UI thread on shutdown. A queued stop() slot cannot run
        # while poll() is busy on this thread, so the round checks this instead
        # and ends between two products rather than being killed mid-write.
        self._cancel = threading.Event()

    def cancel(self) -> None:
        """Thread-safe: ask a running round to finish after its current product."""
        self._cancel.set()

    def _round_budget(self) -> float:
        """Live rounds end well inside the polling interval; the rest wait their turn."""
        return max(30.0, self._interval * 0.75)

    # -- lifecycle --------------------------------------------------------
    @Slot()
    def start(self) -> None:
        self._db = Database(self._db_path)
        self._timer = QTimer()
        self._timer.setInterval(self._interval * 1000)
        self._timer.timeout.connect(self.poll)
        self._timer.start()
        log.info("started; the first check is in %d s, then one every %d min",
                 round(self._first_round_ms / 1000), self._interval // 60)
        QTimer.singleShot(self._first_round_ms, self.poll)   # catch up shortly after launch

    @Slot()
    def stop(self) -> None:
        if self._timer:
            self._timer.stop()
        if self._db:
            self._db.close()

    @Slot(int)
    def set_interval(self, seconds: int) -> None:
        self._interval = max(60, seconds)
        if self._timer:
            self._timer.setInterval(self._interval * 1000)

    @Slot(bool)
    def set_live(self, use_live: bool) -> None:
        self._use_live = use_live

    @Slot()
    def crawl_now(self) -> None:
        """Run a crawl of every shop switched on, on this poll, even if none is
        due (a daily one, unless the weekly is due anyway)."""
        self._force_crawl = self._shops()
        self.poll()

    def _shops(self) -> List[str]:
        """The shops switched on, in crawling order."""
        return self._settings.tracked_shops() if self._settings is not None else []

    def _crawl(self) -> str:
        """Carry every shop's crawl schedule forward; a status note, or ''."""
        shops = self._shops()
        if self._db is None or not shops:
            return ""

        def on_page(crawler, list_done: bool) -> None:
            self.crawl_progress.emit(scrape.shop_name(crawler.shop),
                                     discovery.progress(self._db, crawler))
            if list_done:                       # a category has new prices to show
                self.catalog_changed.emit()

        # A shop the budget left out keeps its Crawl now for the next round.
        forced = [s for s in self._force_crawl if s in shops]
        outcomes = discovery.run_shops(self._db, shops, budget_seconds=self._round_budget(),
                                       cancel=self._cancel, force=forced, on_page=on_page)
        reached = {shop for shop, _, _ in outcomes}
        self._force_crawl = [s for s in forced if s not in reached]
        notes = []
        for key, crawler, result in outcomes:
            shop = scrape.shop_name(key)
            if result is not None:
                self._offline |= result.offline
                self._reached |= result.requests > (1 if result.unreachable else 0)
            if result is None:
                notes.append(f"{shop}: the crawl failed - details in nandtrack.log")
            elif result.abandoned:
                notes.append(f"{shop}: an unfinished crawl was dropped")
            elif not result.finished:
                notes.append(f"{shop} {discovery.progress(self._db, crawler)}")
            elif not result.complete:
                notes.append(f"{shop} {result.kind} crawl done, some lists incomplete")
            else:
                notes.append(f"{shop} {result.kind} crawl done")
        if any(result and result.requests for _, _, result in outcomes):
            self.catalog_changed.emit()
        return " + ".join(notes)

    # -- work -------------------------------------------------------------
    @Slot()
    def _maybe_refresh_index(self) -> str:
        """Pull the market index when it has gone stale, and reshape the tail."""
        settings = self._settings
        if self._db is None or settings is None:
            return ""
        if getattr(settings, "index_provider", "off") == "off":
            return ""
        from . import marketdata
        from .market import ANCHORS  # noqa: F401  (import guard for frozen builds)

        last = self._db.get_meta("index_refreshed")
        if last:
            try:
                age = datetime.now(timezone.utc) - datetime.fromisoformat(last)
                if age < timedelta(hours=max(1, int(getattr(settings, "index_refresh_hours", 12)))):
                    return ""
            except ValueError:
                pass

        written, problem = marketdata.refresh(self._db, settings)
        if not written:
            return ""
        # Installing the extension is all it takes: the curve is computed when
        # it is drawn, so there is no stored history to redraw.
        report = marketdata.load_into_curve(self._db, settings)
        if not report:
            return ""
        return self._db.get_meta("index_feed") or "index"

    @Slot()
    def poll(self) -> None:
        if self._busy or self._db is None:
            return
        self._busy = True
        self._offline = self._reached = False
        # The timer is stopped for the round and restarted when it ends, so the
        # next automatic round is a full interval after this one finished. A
        # tick falling due mid-round was otherwise delivered the moment the
        # round ended: any long round - a crawl, or one started by Crawl now,
        # Check now or the launch - was followed at once by another.
        if self._timer:
            self._timer.stop()
        self.started_cycle.emit()
        error = ""
        labels: List[str] = []
        movements: List[Movement] = []
        try:
            rows = self._db.products(include_delisted=True)
            products = [
                {"id": int(r["id"]), "sku": r["sku"], "category": r["category"],
                 "name": r["name"], "url": r["url"], "shop": r["shop"],
                 "shop_id": r["shop_id"], "watched": bool(r["watched"]),
                 "last_seen": r["last_seen"]}
                for r in rows
            ]
            previous: Dict[int, float] = {
                pid: price for pid, (_, price) in self._db.latest_map().items()
            }
            quotes = []
            shops = self._shops()
            covered = {s.key: discovery.covered_since(self._db, s.key)
                       for s in scrape.shops()}
            live = build_sources(self._use_live, shops, covered)
            if not live and not shops:
                labels.append("No live sources")
            for source in live:
                if self._cancel.is_set():
                    break
                try:
                    if hasattr(source, "fetch_round"):
                        batch = source.fetch_round(products, self._db,
                                                   self._round_budget(), self._cancel)
                    else:
                        batch = source.fetch(products)
                except Exception as exc:                       # noqa: BLE001
                    error = f"{source.name}: {exc}"
                    continue
                self._offline |= getattr(source, "offline", False)
                if batch:
                    self._reached = True
                    quotes.extend(batch)
                    labels.append(source.describe())
                if getattr(source, "error", None):
                    error = str(source.error)

            self._db.insert_prices(quotes)
            for source in live:
                linked = apply_page_reads(self._db, getattr(source, "page_reads", []))
                if linked:
                    labels.append(f"{linked} product(s) linked to their shop listing")

            by_name = {p["id"]: p for p in products}
            best: Dict[int, float] = {}
            for quote in quotes:
                pid, price = quote[0], quote[2]
                best[pid] = min(price, best.get(pid, price))
            for pid, price in best.items():
                before = previous.get(pid)
                if before and abs(price - before) / before >= 0.0005:
                    info = by_name.get(pid, {})
                    movements.append(Movement(
                        product_id=pid,
                        name=info.get("name", ""),
                        category=info.get("category", ""),
                        previous=before,
                        current=price,
                    ))
            self._db.set_meta("last_poll", datetime.now(timezone.utc).isoformat())
            if self._cancel.is_set():
                return                              # shutting down: skip the slow extras

            crawl_note = self._crawl()
            if crawl_note:
                labels.append(crawl_note)
            if self._cancel.is_set():
                return

            if self._offline and not self._reached:
                error = "no internet connection, trying again every " \
                        f"{OFFLINE_RETRY_SECONDS // 60} min"
            index_note = self._maybe_refresh_index()
            if index_note:
                labels.append(index_note)
        except Exception as exc:                               # noqa: BLE001
            error = str(exc)
        finally:
            self._busy = False
            if self._timer and not self._cancel.is_set():
                wait = self._interval
                if self._offline and not self._reached:
                    wait = min(wait, OFFLINE_RETRY_SECONDS)
                self._timer.start(wait * 1000)
        self.finished_cycle.emit(movements, " + ".join(dict.fromkeys(labels)), error)


class FetchController(QObject):
    """UI-thread handle for the worker: owns the thread, forwards signals.

    Every instruction to the worker goes out as a signal. Qt queues those onto
    the worker's own thread, which matters because a QTimer may only be started
    or stopped from the thread that owns it.
    """

    cycle_finished = Signal(list, str, str)
    cycle_started = Signal()
    catalog_changed = Signal()
    crawl_progress = Signal(str, str)

    _poll_requested = Signal()
    _stop_requested = Signal()
    _interval_requested = Signal(int)
    _live_requested = Signal(bool)
    _crawl_requested = Signal()

    def __init__(self, db_path: str, interval_seconds: int, use_live: bool,
                 settings=None, parent: Optional[QObject] = None,
                 first_round_ms: int = 1200) -> None:
        super().__init__(parent)
        self.thread = QThread()
        self.thread.setObjectName("nandtrack-fetch")
        self.worker = FetchWorker(db_path, interval_seconds, use_live, settings,
                                  first_round_ms)
        self.worker.moveToThread(self.thread)

        self.thread.started.connect(self.worker.start)
        self.worker.finished_cycle.connect(self.cycle_finished)
        self.worker.started_cycle.connect(self.cycle_started)
        self.worker.catalog_changed.connect(self.catalog_changed)
        self.worker.crawl_progress.connect(self.crawl_progress)

        self._poll_requested.connect(self.worker.poll)
        self._stop_requested.connect(self.worker.stop)
        self._interval_requested.connect(self.worker.set_interval)
        self._live_requested.connect(self.worker.set_live)
        self._crawl_requested.connect(self.worker.crawl_now)

    def start(self) -> None:
        self.thread.start()

    def poll_now(self) -> None:
        self._poll_requested.emit()

    def crawl_now(self) -> None:
        self._crawl_requested.emit()

    def apply_settings(self, interval_seconds: int, use_live: bool) -> None:
        self._interval_requested.emit(int(interval_seconds))
        self._live_requested.emit(bool(use_live))

    def shutdown(self) -> None:
        if not self.thread.isRunning():
            return
        self.worker.cancel()                      # direct call: reaches a busy round
        self._stop_requested.emit()
        self.thread.quit()
        if not self.thread.wait(3000):
            self.thread.terminate()
            self.thread.wait(1000)
