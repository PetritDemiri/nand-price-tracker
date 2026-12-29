# NANDTrack

[![Build Windows executable](https://github.com/PetritDemiri/nand-price-tracker/actions/workflows/build-windows.yml/badge.svg)](https://github.com/PetritDemiri/nand-price-tracker/actions/workflows/build-windows.yml)

A Windows desktop app that records PC hardware prices — desktop and laptop
RAM, graphics cards, SATA SSDs and NVMe drives — from what real shops actually
list, on one screen, updating while it runs. Its price history starts the day
you run your first crawl; nothing before that is a price. If you want it, Stanford's
monthly memory prices are drawn behind it as dashed lines, as context only.

Not a console tool: it opens as a proper window with a navigation rail, live
charts you can zoom and pan, a watchlist, threshold alerts in the notification
area, and a dark/light toggle.

---

## Get it

Grab `NANDTrack.exe` from the [Releases](../../releases) page, or from the
latest green run on the [Actions](../../actions) tab if you want the newest
build. One file, nothing to install, no Python needed.

Or build it yourself, as described next.

### Removing NANDTrack completely

There is no uninstaller, as nothing was installed: there is the program, its data
folder and, if you switched it on, one Windows start-up entry.

1. In the app, open **Settings** and scroll to **Delete all data…** at the bottom.
   It tells you what will be lost, with the real numbers, and offers to save a
   backup first. **Price history can never be collected again**: shops only show
   today's prices. Type `DELETE` to unlock the button. The app then stops any
   crawl, deletes its data and the start-up entry, and closes.
2. Delete `NANDTrack.exe`. Its folder opens for you at the end; the app does not
   delete itself. If you run from source, delete the source folder.

It deletes only files it knows are its own, by name: `prices.db` with its `-wal`
and `-shm`, `settings.json`, `sources.json`, your rule overrides in `rules\`,
`nandtrack.log` and its older parts, `nandtrack.lock`, and the backups the app made
itself (`prices.db.pre-split.bak`, `prices.db.pre-discovery.bak`, `prices.db.pre-decisions.bak`,
`prices.db.pre-countries.bak`, `prices.before-recheck-….db`). Anything else in the folder
stays, and so do the charts and CSVs you exported. The data folder goes only if it is empty
afterwards.
Links and junctions are neither followed nor removed. If a file can't be deleted,
it tells you which one and where it is.

By hand instead: switch off **Start with Windows** in Settings, quit NANDTrack from
its tray icon and delete `%APPDATA%\NANDTrack` (your exports are in it too, in
`exports\`). If you ever switched NANDTrack off in Task Manager's Startup tab,
Windows keeps its own note of that; it does nothing, and the app leaves it alone.

To put a backup back, quit NANDTrack, copy the file to `%APPDATA%\NANDTrack\`, name
it `prices.db` and start NANDTrack. There must be no `prices.db-wal` or
`prices.db-shm` of an older database beside it. Settings aren't in a backup, so
switch the shops on again.

If you set the environment variable `NANDTRACK_HOME` to run a second copy on another
data folder, that copy deletes only its own folder's files and never touches the
start-up entry; *Start with Windows* is greyed out there.

---

## Build the .exe

You need 64-bit Python 3.10 or newer on PATH. Nothing else.

```
build_exe.bat
```

About three minutes later you have `dist\NANDTrack.exe` — one file, roughly
70 MB, no installer and no Python needed on the machine you copy it to. It
keeps its database in `%APPDATA%\NANDTrack`, so the exe itself can live on a
USB stick.

To run from source while you edit it: `run_dev.bat`, or `python run.py`.

Tests run offline: `python -m unittest discover -s tests -t .`. Tests that use
real pages read them from `samples/` (gitignored) and skip when it is absent;
the rest use inline pages and a fake clock and always run. The view tests run
Qt offscreen. No test can reach your own data: `tests/guard.py` ends the run at once
if anything is about to write or delete in your real data folder, or to change a
registry key that isn't the tests' own.

If you would rather ship an installer than a loose .exe, point Inno Setup at
`dist\NANDTrack.exe`; nothing in the app assumes an install location.

Every push to `main` builds the same executable on a Windows runner and leaves
it as a downloadable artifact. Push a tag starting with `v` — `git tag v1.0.0
&& git push --tags` — and it publishes a release with the .exe attached. The tests
run first either way: if one fails, nothing is built or released.

---

## Where the prices come from — read this part

Every price the app shows is one a shop reported. Nothing is estimated,
interpolated or modelled into a table, a card or an alert.

The shops are **Gjirafa50** and **Foleja** in Kosovo and **Anhoch** in North Macedonia,
each with its own switch in Settings; all are off until you turn them on.
For a shop that is on, the app reads its category listings for memory, graphics
cards and drives, and keeps every product in them with the price on the listing:
about 3,100 products in the app's five categories at Gjirafa50, 950 at
Foleja and 140 at Anhoch. That is the catalogue: nothing ships with the app, and you don't have to
add anything.

A row is one shop's listing. The same card at both shops is two rows, each with
its own history, stock and alerts, and the Shop column says whose it is. They
are never matched up: names differ, and a wrong match would invent a price.
Foleja is a marketplace, so it can list one product several times, from
different sellers. Its big "Për ty" price is for members of its loyalty
programme; the app records the public one.

Nothing is fetched until you say so. On first start the dashboard explains what
a crawl costs and offers **Start tracking** (Gjirafa50) or **Not now**; Settings
→ Shop discovery has a switch for each shop and **Crawl now**. Switching a shop
off keeps what it recorded; after a week its prices no longer count as the
cheapest, and the index stops following it.

Earlier versions shipped 29 products with a modelled price history back to
September 2025, fitted to published contract-price reports. None of them was
sold where the app looked, so none could ever get a real price, and the model's
numbers ended up standing in for prices. That is gone, and since v2.8.0 so are the
modelled curves that were left behind the real index: every line the app draws comes
from real prices.

### Crawls

| Crawl | When | What it reads | Cost |
|---|---|---|---|
| Gjirafa50, daily | every ~20 hours | each listing filtered to what is in stock | 60 to 90 page loads, 3 to 5 minutes |
| Gjirafa50, weekly | every 7 days, and the very first one | the in-stock pages, then every page | about 300 page loads, 16 minutes |
| Foleja, daily | every ~20 hours | every page; it has no in-stock filter, but each listing says | about 50 page loads, 3 minutes |
| Anhoch, daily | every ~20 hours | its four lists whole, which come as data | about 5 page loads, 15 seconds |

Shops are crawled one after another, and pages are 2–3 seconds apart — roughly
850 page loads a week at Gjirafa50 and 350 at Foleja. A crawl runs in
the background inside the normal polling rounds; if a round runs out of time,
the app is closed or the network drops, the next round carries on from the page
it stopped at. A crawl that can't finish within six hours of starting is
abandoned rather than mix old and new prices under one date, and a new one
starts in its place.

Nothing has a fixed time of day. A crawl is due once enough time has passed
since the last one, so whatever came due while the PC was off runs when the app
next starts: a second or so after you open it, a minute after Windows starts it.
Every start also checks the prices of starred products. If there is no internet
connection yet, it tries again every two minutes, and so it does when the
connection is lost later on. A day the PC never ran has no prices, though: they
can't be read afterwards.

Windows tells NANDTrack within seconds when the connection goes. If it stays
away for ten, a banner across the top says since when, how old the prices on
screen are, and offers a Retry; everything saved can still be browsed, searched,
charted and exported. It goes only when the connection is back, and prices are
then checked at once and an unfinished crawl carried on. The tray icon and its
tooltip show it too, and if the window is out of sight for five minutes of it
there is one notification, which opens the window when clicked (Settings can
switch notifications off). The log gets one line when the connection goes and
one when it is back.

Windows can be wrong, and a shop can be down by itself, so before saying anything
NANDTrack really tries: the front pages of the shops you track, and
`msftconnecttest.com`, the page Windows uses for its own test. One answer is
enough. The app contacts `msftconnecttest.com` only to test whether there is an
internet connection: when a loss is suspected and at each try while offline.

Every price a crawl records carries the crawl's start time, so any two crawls
can be compared product by product. At Gjirafa50, a product found by the
in-stock pass is in stock; one found only by the full pass is out of stock. Its price is still
recorded — it is what the shop is asking — but flagged.

A daily crawl reads only what is in stock at Gjirafa50, so a product that sold out
is one it no longer finds. After a crawl that read every list in full, with nothing
on two pages, those are marked out of stock too. Only the stock changes: no price is
written, since none was seen, and it is no step towards delisting. Any later crawl
or check that finds the product in stock undoes it. If more than 15 % of what was in
stock vanishes at once, or 30 % of one category, the page has changed or the crawl
went wrong: nothing is marked and the log says so. (Between crawls one or two days
apart it has never been more than 4.6 %. The first crawl that does this also marks
what sold out before it, so its share is higher.)

Foleja's lists say of each product whether it is in stock, but one that is taken off
them says nothing more, so there the same rule applies, with the same limits, to
what is no longer listed. After every complete crawl of either shop the log says
what share went missing, in all and by category, however small, and each crawl's
report in the database keeps it: that is what the limits can be checked against.

Products you starred and the latest crawl did not price have their own product
page read in between, so the watchlist stays fresh.

### What counts as RAM, a GPU or an SSD

The shop's categories are mixed: the "memory" listing has laptop batteries and
a washing machine in it. So a product's category is decided **by its name
alone**, never by the listing it came from, with rules kept as data in
`nandtrack/rules/classify.json`:

- a name that says what it is (`Memorie RAM ... DDR5`, `Kartelë grafike ... RTX
  5070`, `Disk SSD ... M.2 NVMe`) goes in that category, with brand, capacity,
  DDR generation or GPU chip read from the name;
- a memory module's part number counts as part of its name. `Crucial CT32G48C40S5`
  says neither laptop nor desktop, but S5 is Crucial's code for a SO-DIMM. The known
  codes are data too (`part_numbers`), each with its brand and its evidence: the
  maker's own pages, or names in the shops that say it. What another listing of
  exactly the same number says (SO-DIMM, DIMM, ECC, registered) counts as well, and when
  listings contradict each other the product waits for review;
- desktop memory is never assumed. It needs the word (desktop, DIMM, UDIMM), a part number
  that means it, or a line sold only as desktop modules, such as Trident Z or Fury Beast
  (`lines`, also with brand and evidence). A line that also has laptop modules, such as
  Corsair Vengeance, doesn't count, and a laptop line such as Fury Impact rules it out;
- a name that is confidently something else, named by its own type (a hard
  drive, a memory card, a cable, a laptop or printer part), is not kept. Nor are
  server memory and datacentre drives, which are priced on other contracts; NAS
  drives for home and small offices are kept;
- anything else — a name that looks like RAM but names no DDR generation, or doesn't
  say desktop or laptop, an
  SSD that doesn't say SATA or NVMe and quotes no speed beyond SATA's, DDR5 that
  says "ECC" (often just the on-die ECC all DDR5 has) — is **never guessed at**.
  It is kept as *unclassified*, out of every figure, and listed under
  **To review** with the reason.

Hundreds of products can't be placed by their names alone. Those listed when a version
came out were looked at by hand - the shop's page, the maker's part number - and the
decisions ship with the app (`nandtrack/rules/decisions.json`), so **To review** holds
only what is new since. The order is always: your own decision, then a shipped one, then
the rules. A shipped decision is for one product of one shop, by the shop's own number,
and only while the name is the one it was decided under, as a shop can give a number to
something else. In an existing installation it settles what waits for review and corrects
what only the rules had placed, after a backup, and the app says once how many; what you
decided stays. You can change a shipped decision like any other. The file also lists
memory the rules place by its part number, marked as such: an earlier version that didn't
know the number put it in Desktop RAM, and this moves it, still as the rules' doing. `python -m
nandtrack.decisions` makes the file from a database, before a release.

In **To review** you put products in a category or set them aside, several at
a time. Your verdict is kept: later crawls leave reviewed products alone.
Changed your mind? In a category view, select products and use **Move to…** to
put them in another category or set them aside; something set aside by mistake
can be put in a category straight from the review list's *Set aside* view.
Either way it counts as your decision, and no crawl or recheck moves it back. A product
sent back to review, or brought back from *Set aside*, stays there until you decide. Rule
changes only ever reach unclassified products — a product with a category
keeps it. When a rule turns out to have been wrong, correcting what it filed
is a deliberate step: `python -m nandtrack.recheck` lists every categorised
product today's rules would file differently, or send back to review because of its part
number, with counts, and changes only
the moves you name (`--apply FROM:TO`), after backing the database up. It
refuses to run while NANDTrack is open, so quit the app first.

### Delisting

A product missing from the listings is not assumed gone. Its absence counts
only on a crawl of the full listings (weekly at Gjirafa50, daily at Foleja) whose every page was read, with no more than 10 % of a
page's tiles unreadable, and that found at least 80 % of what the last clean
crawl found — so a broken selector or a half-read crawl removes nothing. After
three such absences in a row (seven at Foleja) the product is *delisted*: out of every table,
count and figure, its alerts paused, its history kept. If the shop lists it
again, it comes back under the same row.

Nor does absence count in a crawl that met a product on two pages, because
pages that overlap can also leave a product out. Gjirafa50's default order
does this in its long lists, so the crawler asks for newest first, which
doesn't.

While full crawls count no absences, for either reason, nothing is ever
delisted. Settings says so under the last crawl, with the reason, from the
first such crawl on; from the second in a row the status bar does too. A shop's
first full crawl is never one of them: nothing was known before it, so nothing could
be missing.

---

## The price index

Each category has a real price index, built from the crawls: a chained
geometric mean. Only products in stock count, each compared with its own last
price in stock, so products arriving, leaving or the mix shifting to bigger
drives never moves it — only the same products changing price do.

- It starts at 100 on the first complete crawl with at least 10 products in the
  category, and moves with each crawl after that.
- A crawl with fewer than 10 products to compare is a gap; the next crawl links
  across it.
- Each shop's crawls make an index of their own. With two shops the category's
  index combines them, each weighing the same however many products it lists. A
  shop that misses a day counts as unmoved until its next crawl; one that joins
  doesn't move the index; one silent for a week stops counting.
- The index is of what people can really pay. A sold-out product's page can keep an
  old price for months, so it doesn't count, and neither does one whose stock isn't
  known. Product-page reads between crawls and unfinished crawls are left out.
- A product that comes back in stock is compared with its last price in stock,
  moved along with that shop's index since. If everything rose 10 % while it was
  away and it did too, the index has that rise already and stays where it is; only
  what it moved beyond the others counts.
- A product seen in stock for the first time has nothing to be compared with, so it
  counts from the next crawl on, however far its price is from what its page said before.

So the index is empty on day one, has one point after the first crawl, and its
first 7-day change needs crawls a week apart. A category that has not reached 10
products stays without one. Until there is a change to show, the card says so in words:
"First prices saved. Changes appear after the next crawl."

### Monthly memory prices, as context

The dashboard chart opens on **Real prices**: just the period the crawls
cover. Settings → Monthly memory prices can put monthly prices behind them, dashed and faded,
to show the shape of the shortage since September 2025: the cheapest new DDR5 and DDR4
memory and the cheapest consumer NVMe drive per GB on Amazon, in US dollars. They are
[compiled by David Shim](https://dam.stanford.edu/memory-prices.html) for Stanford's DAM project,
short for Differentiated Access Memories, which researches the memory of future computers. With them
come buttons for longer spans: 3M, 1Y and All. Without them there is a button only once it has
more to show: 3M when the real prices go back more than three months, 1Y after more than a year.

- **None unless you choose it.** [Stanford's terms](https://www.stanford.edu/site/terms/)
  allow downloads for personal, non-commercial use, so whether to fetch the file is your
  decision. Chosen, it is looked for once a day; you can change that.
- **One point a month.** Each price covers a whole month and is published once
  it is over, so the chart marks each month and only joins the marks. Nothing is
  filled in between or carried past the last one. The marks are 100 in the month
  the real index starts, or in the last month before it.
- **What follows what.** Each RAM category follows the DDR5 or the DDR4 series,
  whichever most of its listings are, and the note under the chart gives the share: "DDR5
  for Desktop RAM (61% of its listings)". If both follow the same one, their lines lie over
  each other. It is counted again with every crawl, so the series can
  change. NVMe SSDs follow the NVMe series. SATA SSDs show it too, as a
  **stand-in** drawn with diamonds instead of rings, as the file leaves SATA SSDs
  out. It has no graphics cards, so they have no dashed line yet.
- **It is a lowest price, so it jumps** when one cheap listing comes or goes.
- **When the file can't be had or has changed,** the chart keeps the last good
  copy and Settings says what is wrong. Before the first copy there are only the real
  indexes, and the note says so. A series is found by its name, and one
  that is lost doesn't take the other with it.

None of this ever enters a price, a card figure, a mover or an alert.

---

## What's in the window

**Dashboard** — where the app always starts: how many products are listed and in
stock, and when the last shop price came in. One card per category: the index's
change since it began, its 7-day change, a sparkline, and "N listed · M in stock · cheapest X".
A category with too few products in stock for an index says so, "9 in stock, an index needs 10". A chart
of every category's real index, opening on the period your crawls cover. Once
two shops have an index, the solid lines are the two combined and a button for
each shop adds its own as thin lines. The monthly prices, if you chose them, are
behind in its 3M, 1Y and All views. The products that moved most in the last 7 days, from one price in stock to another,
each after a dot in its category's colour, and a double-click from its row in its category or a button from its page at
the shop. A line under them says how many products are **back in stock this week** and how much dearer
or cheaper on average, and *Show them* lists them all in the same table: those in stock now that came
back in the last 7 days after two days or more out of stock, each against the last price its shop showed
before, in stock or not. Two days are counted to the nearest, as a daily crawl runs at another hour each day;
the average is the geometric mean, and the index has its own rule for these products (below). The chart can be saved as a PNG and the real indexes exported as CSV,
never the dashed lines. And a mid-range build's memory bill: the cheapest
in-stock 2×16 GB DDR5 kit, 2 TB NVMe drive and RTX 5070 at any shop, with its
30-day change. Every "cheapest" names the shop.

**The switch between countries** appears in the sidebar once shops from both are on. It
changes the dashboard and the five categories, and the line above it names that country's
shops. The watchlist, the alerts and *To review* always have both, each price in its own
currency. **Show in euro**, for a country with another currency, writes its prices in whole
euros with "≈" in front, at a fixed rate of 61.5 denars. That is for the screen alone: what
is stored, exported and compared with an alert stays in denars, and the price cell's tooltip
says what the shop asks.

**Category views** (Desktop RAM, Laptop RAM, Graphics cards, SATA SSDs, NVMe
SSDs) — a sortable table with the latest price, the change since the product was
first seen, its 7-day change and its peak. *Since first seen* compares prices as the shop
listed them, in stock or not. *7 days* follows the rule of the price index and of "Moved
most this week": it needs a price in stock both now and a week ago, and otherwise shows a
dash that says why when you hover over it. Filter by name, shop, brand, capacity
and by what the names say: DDR generation for RAM, GPU chip for graphics cards,
form factor for drives. *No longer listed* shows delisted products too, greyed
in italic. *In stock only* hides what was out of stock at the last check: one
choice for all five categories, kept after a restart, that changes the table and
no figure. Beside it stands how much is shown, "1,008 of 1,901". Select up to ten
rows and the chart overlays their prices (on the watchlist, products in different currencies
are drawn as changes in percent, unless *Show in euro* is on); switch between price and change since
the first price, turn on a log scale (kept, for every chart), drag to pan, scroll
to zoom, double-click to fit everything back in, hover for the nearest price. A price
that never moved is a flat line with 5 % to spare on either side, and a tiny change
stays a small step; scroll to look closer.
Export the prices as CSV or save the chart as a PNG. *Open shop page*, or a
double-click on a row, opens the product at its shop.

**Watchlist** — the products you starred, same view. A starred product the
shop no longer lists stays here, marked.

**To review (N)** — the products the rules couldn't place, with why. Filter,
put in a category, set aside, bring back, or double-click to open the shop's
page.

**Settings** — polling interval, close-to-tray, start with Windows, theme,
currency symbol, notifications, shop discovery, `sources.json`, the monthly
memory prices, your armed alerts, and *Delete all data…*.

Out of stock: a price that was out of stock at the last check is marked in the
tables with a small ring with a slash through it, drawn as a hollow marker on
the chart, carries a `stock` column in CSV exports, and is left out of
"cheapest" everywhere. A pre-order counts as out of stock.

Alerts: select one product, press *Alert me when this moves*, and set a
percentage; it starts at the default from Settings. It fires a Windows notification when the price moves that far from
where it was when you set it, then re-arms from the new price — so a drifting
price notifies you once per threshold crossed rather than once per poll. An
alert on a delisted product is paused, shown as such in Settings, and picks up
again if the product returns.

---

## Other shops

Settings → Price sources → **Create a starter sources.json**, fill in the
product pages you want, and tick *Use sources.json for live prices*. Or use
**Add product** in any category view: a name, a category and a shop page.
`sources.example.json` in this folder shows the format:

```json
{
  "retailer": "my-retailer",
  "timeout": 12,
  "products": {
    "nvme-sn850x-2tb": {
      "url": "https://shop.example/wd-black-sn850x-2tb",
      "selector": "span.product-price",
      "regex": "([0-9][0-9.,]*)"
    }
  }
}
```

`selector` is any CSS selector; `regex` is optional and runs on whatever the
selector matched (or the whole page if you leave the selector out). Prices are
parsed in both `1.299,00` and `1,299.00` styles. Check the shop's terms before
you point it anywhere — some allow this, some don't, and that call is yours.

For a shop with a rules file in `nandtrack/rules/`, give `"adapter"` instead of
a selector — Add product does this for you when you paste such a URL and leave
the price element empty:

```json
"nvme-990pro-2tb": { "url": "https://gjirafa50.com/...", "adapter": "gjirafa50" }
```

The Gjirafa50 adapter reads the name, price, old price, stock and canonical URL
from a product page, preferring the page's schema.org microdata and
cross-checking the price against what the page shows. A product you added this
way is linked to the shop's own product id, which its page carries, so when a
crawl lists the same product the two become one row — never matched by name or
URL, which a shop can reuse.

Polling rounds are paced (2–3 seconds between requests to a shop) and capped at
three quarters of the polling interval; a round that runs out of time stops,
and the next one — even after a restart — picks up at the next product.
`round_budget_seconds` in `sources.json` overrides the cap. Products you added
yourself can be removed again with **Remove**; crawled ones can't.

To add a source that isn't a web page at all — an affiliate API, a price feed,
a CSV a colleague maintains — write a class with `available()`, `fetch()` and
`describe()` in `nandtrack/sources.py` and add it to `build_sources()`.

### When the shop changes its pages

The selectors and classification rules are data, not code. If the shop
restyles a page and a rule stops matching, put a file with the same name in
`%APPDATA%\NANDTrack\rules\` containing only the rule that changed — it is
merged over the shipped one, so the fix needs no new release:

```json
{ "product": { "fields": { "price": { "select": "span.new-price-class" } } } }
```

A rule that matches nothing is never skipped quietly: it is written to
`%APPDATA%\NANDTrack\nandtrack.log` with the page, the field and the selector,
and the status bar reports how many pages could not be read. A broken override
file is logged and ignored rather than allowed to take the shop offline. And
because of the delisting guard above, a broken listing selector costs you a
crawl's prices, never your catalogue.

If a shop changes its markup, its part of the catalogue stops updating until the
rules are fixed. Nothing is made up to fill the gap.

---

## How it fits together

```
run.py                  launcher
nandtrack/
  app.py                startup: open the database, show the window
  parts.py              slow work in small parts, so the window keeps answering
  paths.py              where data lives (%APPDATA%\NANDTrack)
  config.py             settings, saved as JSON in %APPDATA%
  db.py                 SQLite: products, prices, crawls, alerts (WAL, one conn per thread)
  catalog.py            the five categories (and, frozen, the SKUs older versions shipped)
  classify.py           a product's category and attributes from its name, never guessed
  countries.py          which country a shop, a product and a price are from, and its money
  partnumbers.py        listings that share a part number, compared with each other
  discovery.py          crawls: daily and weekly passes, resumable, guarded delisting
  review.py             your verdicts on unclassified products
  decisions.py          decisions that ship with the app, and the command that makes the file
  recheck.py            deliberate re-filing of categorised products, counted first
  autostart.py          start with Windows (the per-user Run key)
  wipe.py               Delete all data: the app's own files by name, and a backup first
  single.py             one running copy per data folder; a second raises the first
  scrape.py             rule-driven extraction: loads rules, logs every miss
  rules/gjirafa50.json  Gjirafa50 pages and listings (data, overridable)
  rules/foleja.json     Foleja's, with the few names only it uses
  rules/anhoch.json     Anhoch's, whose lists come as data
  rules/countries.json  the countries: currency, number format, highest price, euro rate
  rules/classify.json   what product names mean, the same for every shop (data, overridable)
  art/                  the arrows, the tick and the clear cross, per theme
  sources.py            product-page polling and the plug-in point for other sources
  fetcher.py            QThread worker: polls on a timer, carries crawls forward
  net.py                tells being offline from a shop not answering, by really trying
  netwatch.py           hears from Windows when the connection goes or comes
  analytics.py          what each view shows: product stats, the chained index, the bill
  alerts.py             threshold rules
  market.py             the monthly prices the chart is using now, as context only
  marketdata.py         reads and keeps those prices, from Stanford's file
  logsetup.py           nandtrack.log in %APPDATA%, rotated at 1 MB
  ui/
    theme.py            the one Qt style, and palette and stylesheet for both themes
    icon.py             the app's icon, drawn for each size: window, tray and .exe
    widgets.py          sparkline, category card, change pill, drawn stars and stock mark
    names.py            shortens long product names so they still differ
    focus.py            the ring around what the keyboard is on
    charts.py           pyqtgraph chart: overlay, crosshair, log/percent modes
    dashboard.py        the landing view and the first-run panel
    category.py         table + chart, used for all five categories and the watchlist
    review.py           the To review list
    add_product.py      the Add product dialog
    settings_view.py    settings and alert management
    delete_data.py      the Delete all data dialog, and what follows once the app has closed
    main_window.py      shell, navigation, status strip, tray
    country.py          the switch between countries in the sidebar, and "Show in euro"
    pages.py            when a page is made, laid out and shown; the others in advance
    place.py            where the window goes: whole on its screen, at any size and scaling
    dialogs.py          the windows over it: never higher than the screen, the buttons in sight
    banner.py           the strips shown without a connection, and to say something once
```

Design notes, since the colours carry meaning: rising prices read copper-warm
and falling prices read mint-cool — deliberately the opposite of a stock
ticker, because on this screen a rising line is the bad news. Prices and
percentages are set in a tabular monospace so decimal points line up down a
column; everything else uses the system UI face.

Every colour of text is at least 4.5 to 1 against every background it lies on, in both
themes; only what is switched off is fainter (`ink_off`). Hints in
empty boxes (`ink_hint`) and out-of-stock prices are kept apart from the text beside them. The tests work it out from
`theme.py` and from the open window, so a new colour that is too faint fails them. A
category's colour is for dots, lines and bars, never for words.

The look doesn't depend on the version of Windows. Left alone, Qt takes a different
style on 10 and 11; NANDTrack always runs on Qt's own (Fusion) and gives every kind of
control its look in `theme.py`. `tests/test_look.py` fails for a control that takes a
colour from Windows, or a new kind without rules. Qt's sliding pop-ups are off, and
drop-downs are the `DropDown` in `widgets.py`: up to 20 entries, then a scroll bar, and as
wide as its longest entry needs. Its list fades in and slides 10 pixels into place, unless
Windows' animations are off, and `tests/test_dropdown.py` says how. Tick boxes are its `TickBox` and `TickGroup`, which draw
their tick from the svg's lines: as a stylesheet's `image`, Qt blurs it at 125 and 150%.
Number boxes are its `NumberBox`: like a closed drop-down, it lets the mouse wheel through to
the page.

The database grows by one row per product per crawl, about a million a year for
both shops. Opening a view doesn't slow down with it: two small tables hold what
the views need — each product's first, latest, lowest and highest price, and
each index link, from prices in stock — and SQLite triggers keep them right inside the transaction
that changes a price or a category. They are derived: drop them and the next
start works them out again from `prices`.

Network failures, unreadable pages, a missing `sources.json` and a read-only
profile are all handled quietly: the views keep the last real prices, the status
bar, or the banner when there is no internet connection, says why there are no
new ones, and nothing is made up to fill the gap.

### Countries

Every price belongs to a country and is in its currency; two countries never share a
figure, an index or a price axis. A country is shown while one of its shops is switched on,
and gets a dashboard and category pages of its own, kept ready like all the others, so that
switching is only a change of page. Another country is data, not code:

1. An entry in `nandtrack/rules/countries.json`: its name, its currency and how that is
   written, the highest price to believe, how its shops write numbers ("1,234.56" or
   "1.234,56"), and how many products the index needs in common to move. With `per_euro`,
   a fixed rate, it gets "Show in euro".
2. A rules file for each of its shops, saying `country`, `currency` and `numbers`. A price
   that doesn't fit the shop's numbers is refused and logged, never guessed at.

A shop whose rules file says `"hidden": true` is being tried out. The app doesn't show it or
offer it in Settings, and asks it for nothing unless `collect_unseen` in `settings.json`
names it. Its crawl then runs after the others', and only the log tells of it. Once it is
offered, being named there counts as switched on, until you switch it yourself.

Prices are stored as the shop gave them, without a currency: it is the shop's, and so it can
never be changed later. A shop's product is from its shop's country, and one you added
yourself has its own in `products.country`. A file exported with one country's prices names
the currency in its price column; with several, it has the columns `price`, `currency` and
`country`.

### Upgrading from v2.8.1 or earlier

At its first start the app copies the database to `prices.db.pre-countries.bak`, then adds
one column to it, for the country of the products you added yourself. Your prices are not
touched. If the copy can't be written, nothing is changed and it tries again next time.
Versions up to 2.8.1 still open the database afterwards, so there is no need to restore the
backup to go back to one.

### Upgrading from v1.2 or earlier

Your database migrates on first start, in two one-off steps, each after a
backup next to it:

- `prices.db.pre-split.bak`: the model's points, which older versions wrote
  into the price table, are removed; real prices stay.
- `prices.db.pre-discovery.bak`: the products table is rebuilt for discovered
  products, and the 29 shipped products are retired — hidden, with their
  history kept. Products you added yourself stay, and link up with the crawled
  ones by shop id.

If a backup can't be written, nothing is changed and it tries again next time.
To go back to v1.2, restore the backup.

Licence: MIT. Do what you like with it.
