"""Background polling.

A QObject worker lives on its own QThread so the UI never blocks on a socket.
It polls every source in turn, writes whatever came back, and reports which
products moved. With shop discovery on, each poll also carries the crawl
schedule forward (discovery.run_due): a due crawl runs within the poll's time
budget and resumes on the next poll if it doesn't finish. Nothing touches the
network for discovery until you switch it on. Shops the app doesn't show yet come after
the round, on their own, and only the log hears of them (_crawl_unseen). Polling continues while the
window is minimised or in the tray.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot

from . import countries, discovery, net, scrape
from .db import Database
from .netwatch import NetWatch
from .sources import apply_page_reads, build_sources

log = logging.getLogger("nandtrack.fetcher")

# With no internet connection - the PC may have just started - try again this
# soon instead of a whole interval later. Nothing reaches a shop meanwhile.
OFFLINE_RETRY_SECONDS = 120
# Windows says the connection is back, but names may not be found for a moment yet.
SOON_AFTER_HINT = (3, 7, 15, 30)
# Windows says it is gone: give it this long to change its mind before trying.
HINT_SETTLES_MS = 2000
# What the shops nobody sees may take of a round; the rest of their crawl waits for the next.
UNSEEN_BUDGET_SECONDS = 180


# Threads that were still waiting for a page when the app quit. Destroying one
# that runs takes the process down with an error, so they are kept until the end.
left_running: List[tuple] = []


def spell(seconds: float) -> str:
    """How long something lasted: '40 s', '12 min', '1 h 7 min', '2 days 3 h'."""
    seconds = max(0, round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    days, hours = divmod(hours, 24)
    return f"{days} day{'s' if days > 1 else ''}" + (f" {hours} h" if hours else "")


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
    connection_changed = Signal(str)          # when the connection was lost; "" once it is back
    stopped = Signal()                        # stop() has run: the thread may end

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
        # This round: a request that never left; one that got no page; pages read since.
        self._offline = self._failed = self._reached = False
        self._lost_since: Optional[datetime] = None
        self._soon: List[int] = []                 # quick tries left, in seconds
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
        self._db.close()                         # see poll: each call opens its own
        self._timer = QTimer()
        self._timer.setInterval(self._interval * 1000)
        self._timer.timeout.connect(self.poll)
        self._timer.start()
        log.info("started; the first check is in %d s, then one every %d min",
                 round(self._first_round_ms / 1000), self._interval // 60)
        QTimer.singleShot(self._first_round_ms, self.poll)   # catch up shortly after launch

    @Slot()
    def stop(self) -> None:
        """Runs on the worker's own thread, the only one that may stop its timer.
        The thread ends after it, not before."""
        if self._timer:
            self._timer.stop()
            self._timer = None
        self._db = None                          # poll closed its connection
        self.stopped.emit()

    @Slot(int)
    def set_interval(self, seconds: int) -> None:
        self._interval = max(60, seconds)
        if self._timer:
            self._timer.setInterval(self._next_wait() * 1000)

    @Slot(bool)
    def set_live(self, use_live: bool) -> None:
        self._use_live = use_live

    @Slot()
    def crawl_now(self) -> None:
        """Run a crawl of every shop switched on, on this poll, even if none is
        due (a daily one, unless the weekly is due anyway)."""
        self._force_crawl = self._shops()
        self.poll()

    # -- the connection -----------------------------------------------------
    def _next_wait(self) -> int:
        """Seconds to the next round: soon while there is no connection."""
        if self._lost_since is not None:
            return min(self._interval, OFFLINE_RETRY_SECONDS)
        return self._interval

    def _really_reachable(self) -> bool:
        sites = [scrape.load_rules(shop).get("base_url", "") for shop in self._shops()]
        return net.reachable(sites, self._cancel)

    @Slot()
    def doubt_connection(self) -> None:
        """Windows says the connection went. Try it, and say so only if that fails."""
        if self._db is None or self._lost_since is not None or self._really_reachable() \
                or self._cancel.is_set():
            return
        self._connection_lost()
        self._timer.start(self._next_wait() * 1000)

    @Slot()
    def expect_connection(self) -> None:
        """Windows says it is back: a round now, and a few quick ones if that is early."""
        if self._lost_since is not None:
            self._soon = list(SOON_AFTER_HINT)
            self.poll()

    def _connection_lost(self) -> None:
        if self._lost_since is None:
            self._lost_since = datetime.now(timezone.utc)
            log.warning("no internet connection; trying again every %s",
                        spell(self._next_wait()))
            self.connection_changed.emit(self._lost_since.isoformat())

    def _connection_back(self) -> None:
        if self._lost_since is not None:
            away = (datetime.now(timezone.utc) - self._lost_since).total_seconds()
            self._lost_since, self._soon = None, []
            log.info("the internet connection is back after %s", spell(away))
            self.connection_changed.emit("")

    def _judge_connection(self) -> None:
        """What the round says about the connection: with no page read at the end of
        it, a real try elsewhere decides. A shop that is down is only that."""
        if (self._offline or self._failed) and not self._reached \
                and not self._really_reachable():
            if not self._cancel.is_set():
                self._connection_lost()
        elif self._offline:
            log.warning("a shop's address could not be reached, though the internet "
                        "connection works; trying again in %s", spell(self._interval))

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
                read = result.requests > (1 if result.unreachable else 0)
                self._offline |= result.offline
                self._failed |= result.unreachable
                if not result.unreachable:
                    self._reached |= read
                elif read:       # its own pages came until now: the connection may have gone
                    self._reached = False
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

    def _crawl_unseen(self) -> None:
        """Crawl the shops the app doesn't show yet, once the round is over and said so.
        Whatever happens here stays here: it is no word on the connection, no note, no
        reason to redraw a page, and the next round comes when it would have."""
        try:
            if self._settings is None or self._db is None or self._cancel.is_set() \
                    or self._lost_since is not None:
                return
            shops = self._settings.unseen_shops()
            if not shops:
                return
            try:
                discovery.run_shops(self._db, shops, budget_seconds=UNSEEN_BUDGET_SECONDS,
                                    cancel=self._cancel)
            finally:
                self._db.close()                 # see poll
        except Exception:                        # noqa: BLE001
            log.exception("a shop that isn't shown could not be crawled")

    # -- work -------------------------------------------------------------
    @Slot()
    def _maybe_refresh_index(self) -> str:
        """Fetch the monthly prices when they are due, and have the chart redrawn."""
        settings = self._settings
        if self._db is None or settings is None or settings.index_provider == "off":
            return ""
        from . import marketdata

        if not marketdata.due(self._db, settings) or not marketdata.refresh(self._db, settings):
            return ""
        self.catalog_changed.emit()              # the chart may be on screen
        return marketdata.FEED_NAME

    @Slot()
    def poll(self) -> None:
        if self._busy or self._db is None:
            return
        self._busy = True
        self._offline = self._failed = self._reached = False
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
            if self._lost_since is not None:         # first of all, is it back?
                if not self._really_reachable():
                    error = "still no internet connection"
                    return
                if self._cancel.is_set():
                    return
                self._connection_back()              # and on with the round it held up
            rows = [(country, r) for country in countries.every()     # shown or not
                    for r in self._db.products(country, include_delisted=True)]
            products = [
                {"id": int(r["id"]), "sku": r["sku"], "category": r["category"],
                 "name": r["name"], "url": r["url"], "shop": r["shop"],
                 "shop_id": r["shop_id"], "watched": bool(r["watched"]),
                 "last_seen": r["last_seen"], "country": country}
                for country, r in rows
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
                offline = getattr(source, "offline", False)
                self._offline |= offline
                self._failed |= bool(getattr(source, "error", None)) and not batch
                if batch:
                    self._reached = not offline       # offline: it went between two pages
                    quotes.extend(batch)
                    labels.append(source.describe())
                if getattr(source, "error", None):
                    error = str(source.error)

            stock = self._db.stock_flags() if quotes else {}
            self._db.insert_prices(quotes)
            if quotes and self._db.stock_flags() != stock:
                self.catalog_changed.emit()      # a table may be showing what is in stock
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

            self._judge_connection()
            if self._lost_since is not None:
                error = "no internet connection"
            index_note = self._maybe_refresh_index()
            if index_note:
                labels.append(index_note)
        except Exception as exc:                               # noqa: BLE001
            error = str(exc)
        finally:
            # Here, not in stop(): Qt's thread is a new one to Python at every call, so
            # a later one can't find this connection, and it kept the file open.
            self._db.close()
            self._busy = False
            if self._timer and not self._cancel.is_set():
                soon = self._lost_since is not None and self._soon
                self._timer.start((self._soon.pop(0) if soon else self._next_wait()) * 1000)
            if not self._cancel.is_set():        # quitting: nobody is listening any more
                self.finished_cycle.emit(movements, " + ".join(dict.fromkeys(labels)), error)
        self._crawl_unseen()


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
    connection_changed = Signal(str)

    _poll_requested = Signal()
    _stop_requested = Signal()
    _interval_requested = Signal(int)
    _live_requested = Signal(bool)
    _crawl_requested = Signal()
    _doubted = Signal()
    _expected = Signal()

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
        self.worker.connection_changed.connect(self.connection_changed)
        # stop() ends the thread, from inside it. Asking for the end from here
        # as well would overtake the queued stop(), which then never runs: the
        # timer outlived its thread, and Qt complained when this one freed it.
        self.worker.stopped.connect(self.thread.quit, Qt.ConnectionType.DirectConnection)

        self._poll_requested.connect(self.worker.poll)
        self._stop_requested.connect(self.worker.stop)
        self._interval_requested.connect(self.worker.set_interval)
        self._live_requested.connect(self.worker.set_live)
        self._crawl_requested.connect(self.worker.crawl_now)
        self._doubted.connect(self.worker.doubt_connection)
        self._expected.connect(self.worker.expect_connection)

        self._watch: Optional[NetWatch] = None
        self._settle = QTimer(self)                # a drop of a moment asks for nothing
        self._settle.setSingleShot(True)
        self._settle.setInterval(HINT_SETTLES_MS)
        self._settle.timeout.connect(self._doubted)

    def start(self) -> None:
        self.thread.start()
        self._watch = NetWatch(self)
        self._watch.changed.connect(self._on_windows_says)
        if self._watch.online() is False:          # started without a connection
            self._on_windows_says(False)

    def _on_windows_says(self, online: bool) -> None:
        if online:
            self._settle.stop()
            self._expected.emit()
        else:
            self._settle.start()

    def poll_now(self) -> None:
        self._poll_requested.emit()

    def crawl_now(self) -> None:
        self._crawl_requested.emit()

    def apply_settings(self, interval_seconds: int, use_live: bool) -> None:
        self._interval_requested.emit(int(interval_seconds))
        self._live_requested.emit(bool(use_live))

    def shutdown(self, patience_ms: int = 3000) -> None:
        """End the round after what it is doing now, then the thread. A page that
        doesn't answer can hold it for 20 s; then the thread is left to itself, and
        goes with the process (app.main). It is not killed: that crashed the app on
        its way out. Every write is one transaction, so nothing is half-saved."""
        if not self.thread.isRunning() or any(self.thread is t for t, _ in left_running):
            return
        self.worker.cancel()                      # direct call: reaches a busy round
        self._stop_requested.emit()
        if not self.thread.wait(patience_ms):
            left_running.append((self.thread, self.worker))
            log.info("closing without waiting for a page that has not answered")
