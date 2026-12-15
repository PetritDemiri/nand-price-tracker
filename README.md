# NANDTrack

[![Build Windows executable](https://github.com/PetritDemiri/nand-price-tracker/actions/workflows/build-windows.yml/badge.svg)](https://github.com/PetritDemiri/nand-price-tracker/actions/workflows/build-windows.yml)

A Windows desktop app that tracks what the memory shortage has done to PC
hardware prices since September 2025 — RAM, graphics cards, SATA SSDs and NVMe
drives, on one screen, updating while it runs.

Not a console tool: it opens as a proper window with a navigation rail, live
charts you can zoom and pan, a watchlist, threshold alerts in the notification
area, and a dark/light toggle.

---

## Get it

Grab `NANDTrack.exe` from the [Releases](../../releases) page, or from the
latest green run on the [Actions](../../actions) tab if you want the newest
build. One file, nothing to install, no Python needed.

Or build it yourself, as described next.

---

## Build the .exe

You need 64-bit Python 3.10 or newer on PATH. Nothing else.

```
build_exe.bat
```

About three minutes later you have `dist\NANDTrack.exe` — one file, roughly
60 MB, no installer and no Python needed on the machine you copy it to. It
keeps its database in `%APPDATA%\NANDTrack`, so the exe itself can live on a
USB stick.

To run from source while you edit it: `run_dev.bat`, or `python run.py`.

Tests run offline: `python -m unittest discover -s tests -t .`. The adapter
tests that use real pages read them from `samples/` (gitignored) and skip when
it is absent; the failure-path tests use inline pages and always run.

If you would rather ship an installer than a loose .exe, point Inno Setup at
`dist\NANDTrack.exe`; nothing in the app assumes an install location.

Every push to `main` builds the same executable on a Windows runner and leaves
it as a downloadable artifact. Push a tag starting with `v` — `git tag v1.0.0
&& git push --tags` — and it publishes a release with the .exe attached.

---

## About the price data — read this part

The app ships with a **modelled reconstruction** of the shortage, not scraped
retailer archives. That is a deliberate choice, and it is the one thing about
this build you should know before you trust a number on screen.

No free public API serves a year of per-SKU retail history. PCPartPicker has no
public API and blocks scrapers, Keepa charges for one, and Amazon and Newegg
both forbid scraping in their terms. So `nandtrack/market.py` reconstructs the
period from published contract-price data instead.

The model and real prices are kept apart. The database stores only what a shop
actually reported; the modelled curve is computed when it is drawn and is never
written down. Where a product has a real price, that is the number you see, and
the model is drawn behind it as a faded dashed line for context. Where it has
none yet, the model's estimate stands in and is marked with **~** (dim, with a
tooltip saying so). An estimate never counts as in stock, never fires an alert,
and is never mixed with a real price in one figure: a week's change is real to
real when both ends were seen, otherwise model to model, and marked.

The curves are anchored to real figures:

| Period | What actually happened | Source |
|---|---|---|
| Q4 2025 | NAND contract prices +33–38%; November NAND wafer contracts +60% MoM | TrendForce |
| Q1 2026 | Conventional DRAM +90–95% QoQ; NAND +85–90% | TrendForce |
| Q2 2026 | DRAM +58–63% QoQ; NAND +70–75% QoQ | TrendForce |
| Q3 2026 | DRAM +13–18%; NAND +10–15% — the first real deceleration | TrendForce via Igor's Lab |
| GPUs | Insulated until fixed memory contracts expired, then three 2026 hikes: January +10–15%, a May round aimed at the flagship, July/August +20–30% | Economic Daily News, Tom's Hardware |

Retail checkpoints the model is fitted to: a 32GB DDR5-6000 CL30 kit at roughly
€70–90 in late 2025, ~€127 by December, €282–309 by April 2026; DDR4 32GB kits
landing at €150–210; 1TB entry Gen4 NVMe from about €50 to €140–250; RTX 5090
from a ~€2,000 launch price to €4,300 in June 2026 and past €5,000 by September;
RTX 5080 to about €1,595; RX 9070 XT to about €1,037.

So the shape, the timing and the magnitude are right, and an individual
Tuesday is not a receipt. Which brings us to:

## Making the curve self-updating

Everything above describes a curve baked into `market.py`. Its anchors run to
15 September 2026, which is as far as published contract-price reporting went
when they were written; past that it was a straight line. Settings → Market
index replaces that straight line with fetched data.

**FRED** is the built-in feed: the US Federal Reserve's data service, free, with
a free API key, serving an official producer price index. It is monthly and
lagged a couple of weeks, so it will not tick — but it keeps the curve honest
indefinitely without anyone maintaining it. If the default series id does not
suit, put a different one in the box; the Fetch button reports back exactly what
FRED says about an id it does not recognise.

**CSV** takes any address returning `date,value` rows — an export from a
market-intelligence service you subscribe to, a sheet you maintain yourself,
anything you are allowed to read.

A broad semiconductor index does not move 4.4× when a DDR5 kit does, so the
fetched series is not substituted for the curve. The app measures how far each
category moved for every point the index moved, over the window where both are
known, and carries the curve forward on that ratio. For RAM it works out at
roughly ten times the index; for GPUs, under two. Nothing before the handover
date ever changes, and the two meet exactly at the join.

## Learning from real prices

When you add a product you tell it what the part costs today and roughly how
hard it follows its category. Both are guesses. Once a few days of real quotes
have arrived from your own sources, the app fits

    price = baseline × (1 + scale × (index − 1))

against them and replaces both numbers with measured ones. Products whose
model has been fitted rather than assumed are marked with ◉ in the tables.

Separating the starting price from the trend factor needs the curve to have
moved while the app was watching — a few percent is enough. On a flat month it
corrects the price, leaves the trend alone, and says so rather than returning a
confident wrong answer. The fit only stores the two numbers: the backdrop
curve, the estimates shown before a product's first real price, and the
"since September 2025" change all follow it at once, and the stored prices are
never touched, so a re-fit can't rewrite something a retailer reported.

## Wiring up real prices

Settings → Price sources → **Create a starter sources.json**, then fill in URLs
for the shops you actually buy from. Real quotes are the only thing stored,
replace the model's estimate wherever they exist, and are labelled with the
retailer's name in the status bar. With no live sources a poll fetches nothing
and the status bar says the app is showing the modelled curve.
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

### Retailers with a built-in adapter

For a shop with a rules file in `nandtrack/rules/`, give the product's URL and
`"adapter"` instead of a selector — Add product does this for you when you
paste a URL from a supported shop and leave the selector empty:

```json
"nvme-990pro-2tb": { "url": "https://gjirafa50.com/...", "adapter": "gjirafa50" }
```

**Gjirafa50** (Kosovo) is the first. The adapter reads the name, current price,
old price, stock status and canonical URL from each product page, preferring
the page's schema.org microdata and cross-checking the price against what the
page shows. It can also read product tiles off a category page; tiles carry no
stock marker, so their stock is always reported as unknown.

The selectors are data, not code. If the shop restyles a page and a rule stops
matching, put a file with the same name in `%APPDATA%\NANDTrack\rules\`
containing only the rule that changed — it is merged over the shipped one, so
the fix needs no new release:

```json
{ "product": { "fields": { "price": { "select": "span.new-price-class" } } } }
```

Stock is stored on every price row (`in_stock`: yes, no, or unknown). An
out-of-stock price is still recorded — it is what the shop is asking — but it
is flagged: the price table marks it with ⊘, the chart draws a hollow marker on
those points, CSV exports carry a `stock` column, and "cheapest available" on
the dashboard cards and category summaries leaves it out. A pre-order counts as
out of stock. A real price from a source that does not report stock counts as
available; a model estimate never does. A card reads "none in stock" when every
real price in the category is out of stock, and "model only" when there are no
real prices yet.

Polling rounds are paced (2–3 seconds between Gjirafa50 requests) and capped
at three quarters of the polling interval. When a round runs out of time it
stops, and the next one — even after a restart — picks up at the next product
rather than starting from the top, so every product is sampled equally often.
`round_budget_seconds` in `sources.json` overrides the cap.

A rule that matches nothing is never skipped quietly: it is written to
`%APPDATA%\NANDTrack\nandtrack.log` with the page, the field and the selector,
and the status bar reports how many pages could not be read. A broken override
file is logged and ignored rather than allowed to take the shop offline.

To add a source that isn't a web page at all — an affiliate API, a price-feed,
a CSV a colleague maintains — write a class with `available()`, `fetch()` and
`describe()` in `nandtrack/sources.py` and add it to `build_sources()`.

---

## What's in the window

**Dashboard** — one card per category with the current average, the cheapest
product in stock, the change since 1 September 2025 and a sparkline; a combined
chart of the modelled category index (100 = September 2025) with real prices as
dots on it; the ten products that moved most this week, real moves first; and
what a mid-range build's memory bill now costs against what it cost a year ago.

**Category views** (RAM, graphics cards, SATA SSDs, NVMe SSDs) — a sortable
table with filters for brand, capacity and form factor, and a chart that
overlays every row you select, up to ten at once: real prices solid with a
marker on each, the modelled curve dashed and faded behind them. Switch between
absolute price and change since September 2025, turn on a log scale, drag to
pan, scroll to zoom, and hover for the nearest real price (or the model's value,
marked ~, where there is none close by). Export the real prices as CSV or save
the chart as a PNG.

**Watchlist** — the products you starred, same view.

**Settings** — polling interval, background polling, close-to-tray, theme,
currency symbol, notifications, live sources, and your armed alerts.

Alerts: select one product, press *Alert me when this moves*, and set a
percentage. It fires a Windows notification when the price moves that far from
where it was when you set it, then re-arms from the new price — so a drifting
price notifies you once per threshold crossed rather than once per poll. Alerts
only watch real prices; a product with only a model estimate needs a live
source first.

---

## How it fits together

```
run.py                  launcher
nandtrack/
  app.py                startup: open the database, load the catalogue, show the window
  paths.py              where data lives (%APPDATA%\NANDTrack)
  config.py             settings, saved as JSON in %APPDATA%
  db.py                 SQLite: products, real prices only, alerts (WAL, one conn per thread)
  catalog.py            the 29 tracked SKUs and their September 2025 baselines
  market.py             the modelled curves, computed on demand, and their anchors
  marketdata.py         FRED / CSV index feeds that carry the curve past its anchors
  calibrate.py          fits baseline and trend factor from observed prices
  seed.py               loads the catalogue into the database on every launch
  sources.py            HttpSource and the plug-in point for other real sources
  scrape.py             rule-driven extraction: loads rules, logs every miss
  rules/gjirafa50.json  Gjirafa50 extraction rules (data, overridable)
  logsetup.py           nandtrack.log in %APPDATA%, rotated at 1 MB
  fetcher.py            QThread worker, polls on a timer, reports what moved
  alerts.py             threshold rules
  analytics.py          what each view shows: real price or marked estimate, never mixed
  ui/
    theme.py            palette and Qt stylesheet for both themes
    widgets.py          sparkline, category card, change pill
    charts.py           pyqtgraph chart: overlay, crosshair, log/percent modes
    dashboard.py        the landing view
    category.py         table + chart, used for all four categories and the watchlist
    add_product.py      the Add product dialog: back-solves the baseline from today's price
    settings_view.py    settings and alert management
    main_window.py      shell, navigation, status strip, tray
```

Design notes, since the colours carry meaning: rising prices read copper-warm
and falling prices read mint-cool — deliberately the opposite of a stock
ticker, because on this screen a rising line is the bad news. Prices and
percentages are set in a tabular monospace so decimal points line up down a
column; everything else uses the system UI face.

Nothing is built on first launch. The modelled curve for the whole catalogue is
computed on the first refresh of the day in about a third of a second and
cached until the day, a fit or the index feed changes it; after that a refresh
takes a few tens of milliseconds. The database grows only by real quotes - one
row per product per shop per poll - and pyqtgraph draws ten overlaid year-long
series without dropping frames.

Databases from v1.2 and earlier held the model's points in the same table as
real prices. On first start the app copies the database to
`prices.db.pre-split.bak` and then removes those points, once; real prices are
kept as they are. If the copy cannot be made, nothing is removed and it tries
again next time. To go back to v1.2, restore that file.

Network failures, unreadable pages, a missing `sources.json` and a read-only
profile are all handled quietly: the charts keep showing the model, the status
bar says why there are no new real prices, and nothing is made up to fill the
gap.

---

## Adding your own products

Press **Add product** in any category view. Give it a name and what the part
costs today, and it works the September 2025 baseline backwards off that
category's curve; its modelled history follows from that, so the new line
starts where every other line starts. Paste a shop URL in the optional
live-price box and it registers the scraping rule for you as well, and real
prices replace the estimate as they arrive.

Products you add yourself can be removed again with the **Remove** button next
to it. The ones that ship with the app can't — they're rebuilt from
`catalog.py` on every launch.

If you would rather add a batch of them in code, append to `CATALOG` in
`nandtrack/catalog.py`:

```python
_p("nvme-990evo-1tb", "Samsung 990 EVO 1TB", "nvme_ssd",
   "Samsung", 79.0, 1.00, 1000, "M.2 2280", "PCIe 4.0 x4"),
```

`baseline` is what it cost on 1 September 2025; `surge_scale` is how hard it
rides its category curve — `1.0` tracks it exactly, `0.5` moves half as far
above the baseline, `1.9` nearly twice as far. Restart, and the new entry has
its modelled history like every other.

Licence: MIT. Do what you like with it.
