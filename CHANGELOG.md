# Changelog

## Not released yet

Shops in a second country, North Macedonia. In short:

- **Anhoch can be switched on** in Settings, where the shops are now grouped by country. It is
  off until you do, and nothing else changes as long as only Kosovo's shops are on.
- **A switch between Kosovo and North Macedonia** appears in the sidebar once shops from both
  are on. It changes the dashboard and the five categories. The watchlist, the alerts and
  To review have both, each price in its own currency.
- **Show in euro** writes denars as whole euros with "≈" in front, at a fixed rate of 61.5. Only
  on screen: stored prices, exports and alerts stay in denars.

In detail:

- The window opens with the country shown last, as quickly as with one. The other's pages are
  made ready afterwards, in steps too short to hold up scrolling or typing.
- To review has a column for the country while two are shown.
- Products in different currencies share a chart as changes in percent, not as prices.
- A category with too few products in stock for an index says so: "9 in stock, an index needs 10".
- The dashboard's chart is called "Price index across Kosovo". The shorter title leaves more
  room for the names in "Moved most this week".
- An Anhoch product can be added by its page, like any other shop's.
- "Kit (2x16)", without GB, is read as two sticks of 16 GB where that fits the size in the name,
  so the memory bill finds Anhoch's kits.
- Every figure, list, alert and export is for one country, in its own currency. Two countries'
  prices never meet in an index, a cheapest price or the memory bill.
- A country and its currency are entries in a rules file, not code.
- A price is read the way its shop writes numbers. One that doesn't fit is refused and logged,
  where it was guessed at before.
- **Your database gets one new column at the first start**, after a backup to
  `prices.db.pre-countries.bak`. Prices are not touched, and v2.8.1 can still open it.
- Adapter cards that take an SSD are no longer filed as SSDs.
- A shop's lists can come as data instead of as a page. Anhoch's do.

## v2.8.1

The monthly memory prices are credited to the right source. In short:

- **The right name for the source.** The app and the README had it wrong: the monthly prices come
  from Stanford's **DAM project**, short for Differentiated Access Memories, and are compiled by
  David Shim.
- **A shorter note under the dashboard's chart**, so that the page no longer scrolls on a
  1920x1080 screen at 125 % scaling.

In detail:

- The note still says where the monthly prices come from, that they are in dollars, that diamonds
  are a stand-in and that graphics cards have none. It names each category's share of listings
  once, and no longer says when a split is almost even or which lines lie over each other.
- Settings calls these prices **Monthly memory prices** instead of Market index: they are prices
  by the month, not an index.
- The reason SATA SSDs are drawn with NVMe prices was put wrongly, too: the file does have SATA hard
  disks, but no SATA SSDs.
- Nothing changes in your prices, your settings or what the chart draws.

## v2.8.0

Everything on screen is now a real price, and the app is easier to look at. In short:

- **The estimated price curves are gone.** The dashboard draws what the shops asked, and, if
  you want, Stanford's real monthly memory prices behind it.
- **See what came back in stock this week**, and how much dearer or cheaper it is.
- **The dashboard's chart is easier to read**, and drop-down lists open smoothly.
- **Small screens**: the chart on the category pages is never too low to read.

In detail:

- **No more modelled curves.** The dashed lines behind the dashboard's chart were estimates
  unless you had switched on Stanford's prices. Settings → Market index now offers **Stanford
  memory prices** or **None**. It is None until you choose, as Stanford allows downloads for
  personal, non-commercial use, and what you had chosen stays. Graphics cards have no dashed
  line, as there are no monthly prices for them yet.
- **No more almost empty charts.** The buttons above the dashboard's chart are there only while
  they have more to show. With monthly prices there are all four, as before. Without them, or
  until they have been read, 3M comes once your real prices go back more than three months and
  1Y after more than a year; until then there is just the title, and the chart shows all your
  real prices. The note under it says how to add the monthly ones.
- **A new month of those prices is looked for once a day** instead of every 12 hours. An
  interval you changed stays.
- **Shorter notes** under the chart and in Settings, and no numbers on the axes of a chart
  that is still empty.
- **"Back in stock this week" on the dashboard.** A line under "Moved most this week" says how
  many products came back in the last 7 days after two days or more out of stock, and how much
  dearer or cheaper they are on average than the last price the shop showed before. **Show
  them** turns the table into the list of all of them, the newest first and then the largest
  change, and **Show moved most** turns it back. Pointing at a product shows its old price, when
  that was last seen and when it came back; pointing at the line shows each category. New
  prices leave the list and your place in it as they are, and the app always starts on "Moved
  most this week". The price index and "Moved most this week" count as before.
- **New prices no longer move your selection** in "Moved most this week" to whatever product
  took that row.
- **The dashboard's chart is easier to see**: thicker index lines, thicker lines for each
  shop, and stronger dashed lines with larger circles and diamonds. The samples on
  the Gjirafa50 and Foleja buttons are thicker too, and show each pattern whole. Save chart
  shows the same. From 46 days on, a shop's own line is drawn without dots, which would hide
  its pattern. The charts on the category pages are as before.
- **That chart draws faster** in nearly every view, in about half the time with "Real prices"
  and both shops switched on.
- **Drop-down lists open smoothly**: they fade in and slide a little way out of their box,
  upwards where they open upwards, in 0.15 seconds. Clicks, keys and the mouse wheel work from
  the first moment, and closing is instant as before. With "Show animations in Windows" off,
  they open at once.
- **A message that the app can't start is in your theme**, light or dark, instead of always
  light. If the settings can't be read, it follows Windows.
- **The chart on the category pages is never too low to read.** On a small screen the names of
  many products left it as little as 90 pixels. The plot is now always at least 180 pixels
  high, and the page scrolls instead. The box with the prices at the pointer covers half of
  the plot at most: with too many products for that, it lists those nearest to the pointer and
  says how many more there are. At the window's normal size nothing changes.

## v2.7.0

The price index is right about what you can really buy, products land in the right
category, and the app looks the same on Windows 10 and 11. In short:

- **The index and the weekly changes count only products in stock**, so an old price on a
  sold-out page no longer looks like a rise. The first start works the past out again;
  your recorded prices stay as they are.
- **Memory is in the right place**: laptop and server modules no longer pass for desktop
  memory.
- **A new user has hardly anything to review**: 615 decisions made by hand come with the app.
- **Text, tick boxes, lists and charts are easier to read**, in both themes.
- **Closing the window really ends the app** when it isn't set to stay in the notification area.
- **The window always fits your screen**, and the mouse wheel no longer changes settings.

In detail:

- **The window opens whole on every screen.** It was always 1360x860, so with Windows'
  scaling at 150% on a 1920x1080 screen its lower edge lay behind the taskbar, with the
  status line and Check now. It still opens at that size where there is room, and otherwise
  as large as the screen allows, centred. When it comes back from the notification area
  it checks again, as the screen or its scaling may have changed, and keeps the size you gave
  it where that fits. On a very small screen the pages and the sidebar scroll, and the
  status line stays in sight.
- **Every other window fits too.** At 175% scaling on a 1920x1080 screen, Add product was
  higher than the screen and its buttons lay behind the taskbar. Now what doesn't fit scrolls
  and the buttons stay in sight, there, in Delete all data and in every message. A long
  product name no longer makes the alert question wider than the screen.
- **The mouse wheel never changes a drop-down or a number box.** Turned over one in Settings,
  it changed and saved it, theme and currency included, and the page stopped there. Now the
  page scrolls on. An open list still scrolls, and the arrow keys, typing and the small
  arrows work as before.
- **The product names stand above the chart** in the categories too, as on the dashboard. They
  lay over the plot, where a price line could run through a name. They take four rows at
  most: with more products the last row says how many more there are, and pointing at it
  lists them. Pointing at a shortened name still shows it whole. Save chart writes every
  name into the picture.
- **No gaps in the top corners** of the table under "Moved most this week", no white line at
  the right edge of a chart at 125% and 175% scaling, and no sideways scroll bar on the
  dashboard for the sake of a few pixels at 150%, nor one up and down at 125%.
- **"7 days" in the category tables counts only what was in stock too**, both now and a week
  ago, like "Moved most this week". Otherwise it shows a dash, and hovering over it says why.
  "Since first seen" still compares prices as the shop listed them, and says so.
- **The app says what a crawl of Gjirafa50 costs today**: 60 to 90 pages a day and about 300
  a week, as the shop lists more than it did.
- **The X no longer leaves the app running unseen.** With "Close to the notification area
  instead of quitting" off, or with no notification area to go to, the X closed the window
  but the app ran on: it collected nothing, and starting it again only brought up the closed
  window. Now it ends, as with Quit in the tray menu, and its tray icon goes at once. A crawl
  under way is paused and carried on at the next start. With the setting on, the X still
  only hides the window.
- **A capacity right after a comma is read**, as in "NVIDIA,16 GB". The next crawl fills it in
  where it was missing.
- **Memory is placed by its part number too.** "Crucial CT32G48C40S5, 32GB DDR5" says
  neither laptop nor desktop, and was filed as desktop memory; S5 is Crucial's code for
  a SO-DIMM. Laptop, server and ECC part numbers are now known for 15 brands, each tied
  to its brand and to the evidence for it: the maker's own pages, or names in the shops
  that say so. Laptop modules go to Laptop RAM; server and ECC modules are set aside.
- **Desktop memory is never assumed.** Memory that didn't say laptop was filed as Desktop
  RAM, and laptop and server modules came with it. A module now goes there only when its
  name says desktop, DIMM or UDIMM, its part number means that, or it belongs to a line
  sold only as desktop modules, such as Trident Z or Fury Beast. A line that also has
  laptop modules doesn't count, and a laptop line such as Fury Impact rules it out.
  Everything else waits under To review.
  The lines are in the rules file, each with its evidence.
- **What is sent to review stays there.** A product sent back to review, or brought back
  from Set aside, was placed again by the next crawl. Now only you decide it.
- **Decisions come with the app.** Hundreds of products can't be placed by their names,
  and every new user had to review them all. Each has now been looked at by hand, and
  the decisions ship with NANDTrack: 615 of them, by the shop's own product number. Your
  own decision always comes first, then a shipped one, then the rules, and a shipped one
  counts only while the product still has the name it was decided under. In an existing
  installation they settle what waits under To review and correct what only the rules had
  placed, after a backup (`prices.db.pre-decisions.bak`); the app says once how many, and
  the log names each one corrected. Nothing you decided is touched, and you can change a
  shipped decision like any other.
- **Memory that v2.6.0 took for Desktop RAM is moved too.** Laptop and server modules known
  only by their part number stayed there in an existing installation, as a crawl never
  moves a product that has a category. The same file lists them, marked as placed by part
  number and not by anyone's decision.
- **Listings of one part number are compared.** When another listing of exactly the same
  number says SO-DIMM, ECC or registered, that counts for a new product as well. If they
  contradict each other, or something already decided, the product waits under To review.
- **recheck can send a product back to review** when its part number contradicts its
  name or another listing: `--apply ram:unclassified`.
- **The same look on Windows 10 and 11.** The app took its style from Windows, and on
  Windows 11 the number boxes had two blank squares for arrows, a selected row was bright
  blue blocks, the entry marked in a drop-down list couldn't be read, and the tray menu's
  text touched its edge. It now has one style of its own and draws every kind of control
  itself.
- **Drop-down lists open at once.** They slid down, vanished for a moment and came back a
  few pixels lower. Lists, menus and tooltips no longer slide. Lists and menus no longer
  have Windows' shadow either, which appeared a moment before them.
- **Long lists show 20 entries and a scroll bar.** They stopped at 10, with nothing to say
  that more followed. All scroll bars are easier to see, in both themes.
- **The product column is as wide on Windows 11**, which has wider fonts that Windows 10
  lacks. The numbers are in Consolas and the text in Segoe UI on both.
- **Workstation cards keep their model number** when a name is cut short: "...AMD...W7600
  8GB..." where two different cards both read "...AMD Radeon PRO...8GB...".
- **No stray arrow over the stars.** The sort arrow shows only over a column with a title.
- **A sharp icon at every size.** The .exe held one large picture that Windows shrank. It
  now holds each size Windows uses from 100% to 200% scaling, each drawn for that size,
  with the line as a smooth curve. The window, taskbar and tray icons too, also offline.
- **The first day says what to expect.** After the first crawl the category cards showed
  only a dash; now "First prices saved. Changes appear after the next crawl." With two
  shops, the first crawl of the second no longer counts as a change of 0.0%. Figures over
  7 and 30 days are left out until there are any.
- **No warning after a shop's first full crawl** that products may be missing from it, when
  nothing was known before. Later on it is in plain words instead of "Delisting paused".
- **Category subtitles match what is listed**: older graphics cards, PCIe 3.0 drives, and
  M.2 and mSATA drives under SATA were left out.
- **Delete all data** no longer counts what the rules set aside among your review decisions.
- **Grey text can be read.** The greys were too faint in both themes, most of all in small
  print, which Windows draws with thin strokes. Every colour of text now
  has a contrast of at least 4.5 to 1 on every background it lies on, and a test works it
  out. In the light theme the orange and green of changes are darker too, as are "shortage
  begins" and Remove in the alerts list; in the dark theme the words on a blue button are
  dark. What is switched off keeps its fainter grey, now a colour of its own.
- **Names in "Moved most this week" are in the normal text colour**, after a dot in their
  category's colour. In the light theme the coloured names could hardly be read. A shortened
  name has "..." only where something is missing in the middle, and shows at least as much as
  before. Hovering over it also says the category.
- **Chart legends and out-of-stock prices follow the theme.** Their grey was the dark theme's
  in both.
- **A ticked box has a tick in it**, not just a blue square: dark in the dark theme, white in
  the light one, also when it can't be changed. It is sharp at 125 and 150% scaling too.
- **Drop-downs have an arrow**, the one of the number boxes and in line with theirs. They
  looked like text boxes. Each is as wide as its longest entry needs, so long graphics
  chips are no longer cut off in the filters.
- **The numbers beside a chart are the real ones.** While everything shown was under about
  1 %, a change of 0.4 % read 400, with "(x0.001)" after the title, which was cut off in a
  small window. On a log scale the axis now says 200 rather than 2·10², and has numbers
  close up too.
- **A price that never moved is a calm flat line.** The chart fitted itself to ten cents
  around it, or kept the range of the product before. It now shows at least 10 % of the
  price, 10 points in percent, and one point on the dashboard's index. Zooming by hand
  goes as close as you like.
- **Empty tick boxes can be seen.** Their edge was barely lighter than what they lie on.
- **The price index counts only what is in stock.** Two in three Gjirafa50 listings are
  sold out, and their pages can keep an old price for months; some of those prices got
  into the index. And a product that sold out and came back at another price was never
  compared with anything, so its change was missed. Now it is compared with its last price
  in stock, moved along with the shop's index since, so a rise the others showed
  meanwhile isn't counted twice. The first start works the whole index out again from
  the recorded prices, which stay as they are, so its past points change a little.
- **"Moved most this week" follows the same rule.** It lists a product only if its price now
  and its price a week ago were both in stock. An old price on a sold-out page made a
  return to stock look like a rise of 150 %.

## v2.6.0

One button that removes everything NANDTrack made, and controls that look switched off
when they are.

- **Delete all data…**, at the bottom of Settings, removes everything NANDTrack made
  on this computer and closes it: the database, settings, rule overrides, logs, the
  app's own backups and the Windows start-up entry. It says first what will be lost,
  in real numbers, offers to save a backup outside the data folder, and needs the
  word DELETE typed out. Only files the app knows by name go; your exports and
  anything it doesn't know stay, and a file that can't be deleted is named. The
  README explains how to remove NANDTrack completely.
- **What can't be used looks it.** Tick boxes, text and number fields, drop-downs, the
  labels beside them and the blue buttons kept their normal look when they were
  switched off; "Put in this category" with nothing selected was one. They are greyed
  now, in both themes.
- **Start with Windows says why it can't be changed** in a copy that runs on another
  data folder. The reason was only in a tooltip.
- **A crawl closes the database when it stops.** Its connection could stay open until
  the app had ended.

## v2.5.0

Pages that open finished and at once, stock that is right the same day, and a filter
for what can be bought now.

- **Pages open in one piece.** The first time a page was opened it was drawn before
  it had been laid out: squashed, with buttons and the count cut short, and a moment
  later it jumped into place. It is now finished before it is shown, at every size
  and in both themes.
- **The sidebar and the page change together, and at once.** The button lit up
  first and the page followed 0.1 to 0.4 seconds later. A page that would look the
  same is now shown as it was, and after the start, new prices, a theme switch or a
  resize the others are made ready in the background, in short steps. A change to
  the database, the settings or a review decision is always taken up before a page
  is shown.
- **The app always starts on the dashboard.** It opened the page that was open last.
  Coming back from the tray still shows the page you left.
- **A zoomed chart stays zoomed** when you leave a page and return and nothing has
  changed.
- **What sells out at Gjirafa50 is out of stock the same day.** Only the weekly crawl
  could tell; until then a product no longer among those in stock kept counting as
  buyable: 71 of 1,162 on 22 December. A complete daily crawl that no longer finds it
  now marks it. Only its stock changes: no price is written, the index and delisting
  are as before, and any crawl or check that finds it in stock undoes it. If more
  than 15 % of the products vanish at once, or 30 % of a category, nothing is marked
  and the log says why.
- **The same at Foleja**, for a product that is no longer in its lists: it kept
  counting as in stock until it was delisted, a week later. 17 did on 22 December.
- **The log says after every complete crawl what share of the products in stock went
  missing**, in all and by category, even when it is far below those limits, so they
  can be checked against more crawls. Each crawl's report in the database keeps it.
- **In stock only, in every category.** A tick beside the other filters hides the
  products marked as out of stock at the last check. It works together with the
  search and the other filters, is one choice for all five categories and is kept
  after a restart. It changes what the table lists and nothing else: no index,
  card, "cheapest available" or memory bill. The watchlist has none.
- **How much the table shows**, as "1,008 of 1,901", beside the filters, and a short
  message where nothing matches instead of an empty table.
- **A product whose stock changed but not its price shows at once.** The open table
  and the dashboard used to wait for the next crawl or for the view to be opened again.
- **Opening one of the dashboard's movers always shows that product.** Where a
  filter hid it, its category selected the first row instead. The filter in the way
  is now taken off, and the status bar says so.
- **Smaller windows give the category buttons a row of their own**, so no filter or
  button is cut short.

## v2.4.0

A banner for a lost internet connection, shop pages one click away, and names that
stay readable when shortened.

- **Open shop page in the categories, the watchlist and the dashboard's movers**,
  as the review list has it: a button for the one product selected, and in the
  categories and the watchlist a double-click on its row (not on the star). On
  the dashboard a double-click still opens the product in its category.
- **The out-of-stock mark is drawn, sharp at any display scaling.** It was a
  character (⊘) that neither of the app's fonts has, so Windows borrowed a
  Japanese font's: a 6-pixel ring with a one-pixel line, unreadable in grey.
  It is now a 12-pixel ring and slash drawn in the screen's own pixels, with
  its own line in the table's key.
- **The watchlist stars are drawn too**: gold and filled for a product you
  follow, a grey outline for the rest, on selected rows as well, where both
  used to turn the colour of the text. A darker gold in the light theme, where
  the old one hardly showed. The whole cell still takes the click.
- **Prices in tables are in Consolas**, or Cascadia Mono where it is installed.
  Only the first font of the list was ever asked for, so on a PC without it
  Windows chose Courier New, and Tahoma in the chart's hover box. The cards and
  the memory bill already had the right one.
- **Long product names are cut without two of them looking the same.** At the
  smallest window the start of "cheapest available" was cut off a category's
  header, and long names ran out of the chart's legend. Only the name is
  shortened now, never the price or the shop, and only where it doesn't fit: it
  keeps the maker and model, and whatever tells it from the others in the chart
  (a capacity, a colour, the end of a part number). The pointer on it shows it
  whole. The chart's hover box follows the same rule.
- **The product table, "Moved most this week" and the dashboard's watchlist line
  shorten names too.** At the end is where they differ, so rows in a row read
  "Kartelë grafike PNY …". Words like "Kartelë grafike" and "Memorie RAM" now go
  first, and the maker, model, capacity and speed stay as long as there is room;
  the names' column is wider where today's price stays in view beside it. Pointing
  at a name in either list now shows it in full. Sorting, search and exports use
  the full name, as before.
- **A banner says when there is no internet connection.** It runs across the top of
  every view, with since when, how old the prices on screen are and a Retry
  button, and goes only when the connection is back. Browsing, searching, charts
  and exports go on working under it. Windows tells the app within seconds when
  the connection goes, instead of the next hourly check finding out; a drop of
  under ten seconds shows nothing. Retry and Check now really try to connect,
  whatever Windows says, and tell how it went. The tray icon and its tooltip show
  the outage too, with one notification if it lasts five minutes with the window
  out of sight; clicking a notification opens the window.
- **Back online, prices are checked at once** and a paused crawl carries on.
- **One shop that is down is never taken for the connection.** Before saying there
  is none, the app tries every shop you track and the page Windows itself tests with.
- **Losing the connection is one line in the log**, and one more when it is back,
  saying how long it was away; it used to be the same long warning every two
  minutes. A crawl it interrupts is paused once in the log and in its own record.
  The two-minute retry also holds when the connection goes in the middle of a crawl
  or a setting is changed meanwhile; both used to put it off to the next full check.
- **A power cut can't make one crawl count twice towards delisting.** Counting
  the products a full crawl missed and closing that crawl are now saved in one
  step; cut off between the two, the next start counted them again.
- **Quitting stops the price checker in its own thread.** Its timer was left
  running and freed from another thread, which Qt complained about in the
  console. Quitting while a shop's page did not answer also ended the app with an
  error after everything was saved; it now closes cleanly.
- **An SSD quoting more than 600 MB/s is placed as NVMe**, since SATA III can't
  go faster. Foleja names many drives only by speed ("SSD Lexar NM620, 1 TB,
  M.2, 3300 MB/s"); they no longer wait for review. A name saying SATA and a
  faster speed goes to review. SAS drives pass 600 MB/s too, so their line
  rates (12, 22.5 and 24 Gbit/s) now mark them as SAS, set aside as before.
- **2666 MHz names DDR4**, like 3200: DDR5 has no such grade. As with every
  speed, it gives the generation only; desktop or laptop still has to be said.

## v2.3.2

Charts fit closely on a double-click, and the dashboard saves and exports its chart.

- **Double-click a chart to fit everything back into view**, on the dashboard
  and in every category. The small "A" button that did this sat over the axis
  and is gone. Right-click offers the same, as "View all (double-click)".
- **Small moves are no longer drawn flat.** Fitting a chart, and the dashboard's
  Real prices view, padded the price axis by a share of the price: an index
  moving between 99.9 and 100.4 was shown from 95 to 105. The axis now fits the
  lines as closely as the "A" button did, 99.9 to 100.4.
- **The dashboard's chart has Save chart and Export data**, as the categories
  do. Save chart keeps the legend above the plot. Export data writes the real
  index only - each category across the shops, and each shop's own - never the
  dashed modelled or outside-price lines.
- **The status bar has room around Check now**: 8 px taller, so the button sits
  in it rather than filling it.

## v2.3.1

Start with Windows stays on, every start and every crawl pause leaves a line in the log.

- **Start with Windows stays on.** Running NANDTrack on another data folder
  (NANDTRACK_HOME), as the tests do, removed it: that copy has no settings, so it
  took "off" for your choice. It now leaves Windows start-up alone, and Settings
  greys the option out there. The tests have registry keys of their own.
- **An entry found missing is put back** when NANDTrack starts, and the log says
  it was missing. If Task Manager's Startup tab has NANDTrack switched off, that
  is left as you set it, and ticking the option in Settings says so.
- **Every start leaves a line in the log**, including one that ends early: a copy
  started at sign-in that finds NANDTrack already running, and one that fails.
  Started by Windows there is no console, so an error used to end it without a
  trace. Errors now go to the log, and one that stops the start is also shown on
  screen.
- **A crawl that pauses says so.** When a page timed out, the time ran out or
  NANDTrack was closed, the crawl stopped for the round with nothing in the log,
  and the next shop's began as if it had ended. The log now says where it paused
  and why, the run that carries it on says so, and the "done" line counts the
  pauses. A run that ended without a word (closed hard, or the computer went off)
  is noticed by the next. Each crawl keeps the same record in its report.

## v2.3.0

The market index follows real monthly memory prices, and the charts hold still.

- **The market index reads Stanford's monthly memory prices**: the cheapest DDR5,
  DDR4 and NVMe per GB on Amazon, from Stanford's DAM project. The dashboard's 3M, 1Y
  and All views ring each month where memory and SSDs had the modelled curve;
  nothing is filled in between or carried on past the last month. Graphics cards
  aren't in the file and keep the model. As before it is context only, and off
  until you choose it.
- **The chart says where each dashed line comes from**, in its caption and when you
  point at it. Desktop and Laptop RAM each follow DDR5 or DDR4, whichever most of
  their listings are, and the caption gives the share, or says the split is almost
  even. SATA SSDs are drawn as diamonds, not rings: they show the NVMe prices as a
  stand-in.
- **The chart stays still when you add a shop's own index.** The legend went missing
  for a moment, so the plot grew into its place and back, and the value axis was
  refitted: two jumps a click. The axes now have room for both shops' lines from the
  start, and a zoom you made is kept. In the categories the plot no longer shifts
  sideways just after you pick another product.
- **Labels on the charts' axes no longer run into each other** when you zoom in or
  out: a month and the day after it, a year and its neighbouring months, and prices
  on the log scale. Where two would touch, the month, the year or the rounder
  number stays.
- **FRED is gone**, with its key and series: its index stayed flat through the last
  shortage. Settings that used it are switched off.
- **A source can't be left without an address.** Source could say CSV with none, and
  Settings just said "Not fetched yet". The address is filled in, an empty or wrong
  one is put back, and choosing the source fetches it at once. A CSV source without
  an address becomes Stanford's. An address of your own is kept, but the file there
  now has to have Stanford's columns.
- When the file can't be reached or has changed, the chart keeps the last good copy
  and Settings says what went wrong.
- **Clicking a button no longer leaves a dotted rectangle on it.** The sidebar, all
  other buttons, tick boxes and drop-downs take focus from Tab, not from a click, and
  clicking a table no longer outlines a cell.
- **Tab shows where it is.** A blue ring marks the control it reaches, in both themes
  and in Add a product. The dotted rectangle was black on dark around the tick boxes
  and white on white around most of the light theme's buttons.
- Tab gets past a table that has products in it; it used to go round its cells for
  ever. It no longer stops where nothing can be done: the charts and the scrolling
  page. In the sidebar it stops at the view that is open, and the arrow keys move on.

## v2.2.5

The views open and change theme without freezing, and the tables sort by number.

- **Switching between dark and light no longer freezes the window.** With some
  3,800 products listed it took 19 seconds on a 2008 processor and now takes
  under a tenth of one; views you aren't looking at follow in the background.
  Every switch measured the columns of every table again, rebuilt every view from
  the database, and restyled hundreds of chart menus the app never shows.
- **The dashboard and the categories open several times faster, and stay fast as
  the history grows.** Every open read the whole price history again, the
  dashboard seven times over, and a category built 15,000 table cells to show
  twenty rows. On the same processor the dashboard went from 1.3 seconds to 0.2
  (0.3 the first time) and Desktop RAM from 1.5 to 0.1; after a year of crawls it
  would have been 37 and 5, and is now 0.3 and 0.15. What the views need is
  kept in the database, by the database: the same transaction that writes a
  price or moves a product brings it up to date. The first start after updating
  prepares it, once.
- **Capacity sorts by size**, in every category and the watchlist, and **Price in To
  review by amount**. Both were compared as text: 128 GB came before 16 GB and
  1 TB before 512 GB, and €1,008.50 before €95.50.
- **Drives show their real size**: a 1.92 TB drive said "1 TB". The capacity filter
  has one entry per size; it listed "1 TB" four times.
- Sorting by Since first seen or 7 days puts products whose change isn't known yet
  at the bottom, in both directions, not among those at 0%.
- The memory bill counts NVMe drives listed as 2.05 TB: they are 2,048 GB drives,
  which already counted as 2 TB. No bill so far changes.
- The dashboard's "Real prices" button no longer cuts the edge off its first and
  last letters. Selecting a range or a shop no longer moves the button's label, and
  changing the range no longer moves the row: at some window sizes it brought up a
  scroll bar.
- Several selected products stay selected, and drawn, when a crawl refreshes the
  category. Only the last one did.
- With "No longer listed" on, only the names of those products are in italics,
  not also the prices of the products below them.

## v2.2.4

What came due while the PC was off is caught up, even after an interrupted crawl
or a start without internet.

- **A crawl cut off by shutting the PC down is replaced at the next start.** If
  the PC was off for more than six hours the unfinished crawl was dropped, but
  its replacement waited until 20 hours after it had begun (an hour, for a
  weekly one).
- **Starting without an internet connection**: the app tries again every two
  minutes instead of after a whole interval, and being offline no longer uses up
  the three tries each page gets. Three such starts used to end a crawl with
  pages missing.
- The log says when the app started.

## v2.2.3

The dashboard fits small windows, and the status bar names the shops.

- **The dashboard fits small windows.** It needs about 1,450 px for everything side
  by side, more than the window's default width and many laptop screens, and cut
  text off below that. Now the cards wrap their text; where the chart and "Moved
  most this week" don't fit side by side they stack, and the cards drop their
  trend lines; where the height runs out, the page scrolls.
- The dashboard chart's legend sits above the plot instead of over it.
- To review and the category views no longer cut off buttons at the smallest size.
- **The status bar says which shops are tracked**, "Tracking Gjirafa50 and Foleja",
  instead of what the last check happened to read. That is in its tooltip.

## v2.2.2

Settings that do what they say, DDR5 "ECC" names sent to review, and tests
before every release.

- **Recheck and the app never run at once**: `python -m nandtrack.recheck`
  refuses while NANDTrack is open on the same data folder, and the app waits
  for a recheck that is under way. A crawl could otherwise change products
  between the count you read and the move.
- **Removed "Keep checking while the window is minimised"**: it did nothing. The
  app kept checking with it on or off, and still does.
- **DDR5 that says "ECC" goes to review** instead of being dropped, whatever the
  maker. Shops print it for the on-die ECC all DDR5 has, so ordinary modules such
  as GoodRam IRDM and ADATA Premier were vanishing unseen. Older ECC memory,
  registered memory and known server part numbers stay out. This replaces a list
  of gaming lines. DDR5 modules already set aside stay so until you bring them
  back from the review list's Set aside view.
- **The default alert threshold in Settings works**: a new alert starts at it. It
  was saved but ignored, and every alert started at 5 %.
- **Market index "Off" means off**: a curve fetched earlier is dropped at once and
  stays dropped after a restart, as the page already said. It had stayed behind
  the dashed line. Switching the index on again uses it until the next fetch.
- A product in Laptop RAM is recorded as SO-DIMM even when its name doesn't say so,
  whether you or the rules placed it; it was recorded as DIMM.
- **"Charts open in" takes effect without a restart**, and the **log scale** choice
  is kept, one for every chart.
- Removed entries nothing read: `window_geometry` and `extra` in `settings.json`,
  `currency` in `sources.json` and the shop rules. Files that have them still work.
- The GitHub build runs the tests first, so a release can't ship with one
  failing.

## v2.2.1

Datacentre drives leave the SSD categories, and two display fixes.

- **Datacentre drives** (Ultrastar, Kioxia CD/CM, Micron 5400/7500/7600, Solidigm
  D-series, Samsung PM893/PM9A3/PM9D3a, Kingston DC, Exos, and server drives from
  HPE, Dell, Lenovo and Fujitsu) are set aside, like server memory. NAS drives for
  home and small offices (WD Red, SN700, IronWolf) stay. Drives that already have
  a category keep it until you apply the move with `python -m nandtrack.recheck`.
- Run from source, the app shows its own icon in the taskbar instead of Python's.
- The chart's readout no longer covers the legend: it moves to a free side of the
  cursor, and where there is no room for both the legend hides until you move on.

## v2.2.0

A second shop, weekly crawls that no longer miss products, and a way to change
your mind about a product's category.

### Foleja, and more than one shop
- **Foleja** can be tracked beside Gjirafa50. It is off until you switch it on
  in Settings → Shop discovery, where each shop now has its own switch, crawl
  cost and last crawl. Its public prices are recorded, never its members'
  prices. It has no in-stock filter, so it is read in full once a day: about 50
  page loads, 3 minutes.
- **Shop column** in category views, the watchlist and the review list, and a
  shop filter in category views. Every "cheapest" names its shop. The same
  product at two shops stays two rows, each with its own history.
- **One index across the shops**: with both on, a category's index combines
  them, each weighing the same, and a button per shop adds its own index as
  thin lines. With Gjirafa50 alone every figure is as before.
- A shop not heard from for over a week no longer counts as the cheapest.
- Shops are crawled one after another; one that can't be reached doesn't hold
  up the other.
- The classification rules moved from `rules/gjirafa50.json` to
  `rules/classify.json`, shared by every shop. An override you wrote for the old
  place still works.

### Crawling
- **Skipped products fixed**: the weekly crawl missed about 20 products each
  time. In Gjirafa50's default order the pages of its long lists overlap, so
  some products came twice and others not at all. Crawls now read newest
  first, which read every list without a repeat.
- A crawl that still meets a product on two pages no longer counts towards
  delisting, since it may have missed others.
- **Delisting warning**: when full crawls can't count what is gone, because of
  repeats or lists not read in full, Settings says so with the reason, and the
  status bar does from the second such crawl in a row.
- A price like "80 00" is refused instead of being read as 8000.

### Categories
- **Move to…** in category views and the watchlist: put selected products in
  another category or set them aside, whether the rules or you placed them. It
  is kept as your decision, so no crawl or recheck moves them back. A product
  set aside by mistake can be put in a category straight from the review list's
  Set aside view.
- **Server and workstation memory by part number** (Kingston KSM, G.Skill T5
  Neo / Zeta R5, Samsung M393/M386/M321…, Micron, SK hynix, HPE -B21) is set
  aside even when the name doesn't say "server".
- **Recheck fix**: `python -m nandtrack.recheck` now takes a product it sets
  aside out of its category; it used to leave it there.

### The app
- **One copy per data folder**: starting a second brings up the first one's
  window and exits. Two copies would crawl everything twice and count each
  absent product twice. If Windows starts the second, it just exits.
- Products with the same name no longer replace each other in the chart.
- Category views fit the default window: filters and buttons have a row each.
- Bringing the window up from the notification area keeps it maximised.

## v2.1.1

- Say plainly what data the app has: price history starts with your first
  crawl, and only the dashed curve goes back to September 2025. The window
  title is now "real PC hardware prices from Gjirafa50"; the first-run panel
  and README say where the history starts.
- A name that mentions DDR is no longer set aside as a memory card (the shop
  calls an HP DDR4 module "Kartë memorie").

## v2.1.0

The first real crawls, put to use: the app keeps collecting while you're away,
the dashboard leads with the real index, and the rules now settle most of
what the first crawl left for review.

### Running unattended
- **Start with Windows** (Settings → Updates, off by default): NANDTrack opens
  at sign-in in the notification area and keeps crawling. It is one value
  under the per-user Run key - no administrator rights, listed in Task
  Manager's Startup tab - rewritten at each launch so a moved .exe keeps
  starting, and removed when you switch it off.
- **Catch-up at launch**: a crawl that fell due while the app was closed (daily
  after 20 hours, weekly after 7 days) starts in the first round instead of
  waiting for the timer. Started at sign-in, that round waits a minute for
  the network.
- **Polling fix**: a timer tick that fell due during a long round (a crawl,
  Check now, the launch round) fired the moment it ended, so rounds ran far
  more often than the interval. The timer now pauses for a round and the next
  one comes a full interval after it.

### Dashboard
- The chart opens on **Real prices**: the period the shop's crawls cover, with
  the modelled curve hidden. 3M, 1Y and All bring the modelled curve back as
  context; the real lines are drawn heavier and the modelled ones fainter.
  With no real index yet, the modelled curve is shown, as it's all there is.
- **Theme fix**: in the dark theme, labels and sparklines painted the window
  colour over their lighter panels, so text sat on dark rectangles. Only
  windows paint the background now.

### Classification
- From the first crawl's 332 products waiting for review: server and ECC
  memory, SAS/SCSI/IDE drives and DDR2/DDR3-era display cards are out of
  scope; hard drives named "Disk ... 7200rpm / 7.2K / LFF / 3.5''", parts
  named by their own type, older memory however it is spelt, and non-hardware
  are set aside. Gaming kits that print "ECC" for DDR5's on-die ECC (Lancer,
  Viper Venom, XPOWER, ARES RGB, Crucial Pro) stay for a reviewer.
- New placements: a DDR4/DDR5 + DIMM spec without a "Memorie" word, "Ramë",
  "Serial ATA", and "Disk ... TLC/QLC/NAND" as an SSD.
- An audit of every name the shop has shown for separator variants: "SO DIMM"
  with a space had put 41 laptop modules in Desktop RAM, and "R-DIMM" six
  registered workstation kits; CSODIMM and "SO‑DIMM" with a unicode hyphen
  were missed too. All are matched now, and unicode hyphens read as hyphens.
- A speed names the DDR generation when the name doesn't: 1600 is DDR3 (out
  of scope), 3200/3600 DDR4, 5600 and up DDR5. Generation only - a speed
  can't tell desktop from laptop, so such a name goes to Desktop RAM only with
  a desktop word (DIMM, UDIMM, desktop, PC) and otherwise waits for review.
- NVMe counts inside a model code ("G3NVME512G").

### Recheck
- Crawls still never move a product that has a category. When a rule was
  wrong, `python -m nandtrack.recheck` lists every categorised product
  today's rules would file differently, counted per move, and applies only
  the moves you name (`--apply ram:ram_sodimm`), after copying the database
  beside it. Products you reviewed or added are never touched.

## v2.0.0

Every price the app shows is now one a shop reported. The catalogue is
discovered from a real shop's listings instead of shipped, and the modelled
history is only context.

### Shop discovery
- With shop discovery on, the app crawls Gjirafa50's memory, graphics card and
  drive listings and keeps every product in them: about 2,900 in the app's
  categories. A daily crawl reads what is in stock (about 60 page loads, 3
  minutes); a weekly one, and the first, reads every page (about 260 page
  loads, 15 minutes). Pages are 2–3 seconds apart.
- Nothing is fetched until you opt in: the dashboard's first-run panel offers
  Start tracking or Not now, and Settings → Shop discovery switches it on or
  off and has Crawl now. While a crawl runs, the status bar shows which list
  and page it is on.
- Crawls are resumable across rounds, restarts and network drops, and one that
  can't finish within six hours is abandoned rather than mix old and new
  prices.
- Stock comes from the shop's own in-stock filter: a product only the full
  pass finds is out of stock.
- A product is delisted only after three clean weekly crawls without it; a
  crawl with an unread page, unreadable tiles or a sudden shrink counts for
  nothing. Delisted products leave every table, count and figure and their
  alerts pause; their history stays, and they come back if relisted. Category
  views can show them ("No longer listed"), and a starred one stays on the
  watchlist.

### Classification and review
- A product's category comes from its name alone, by rules kept as data in
  `rules/gjirafa50.json`, never from the listing it was in. Brand, capacity,
  DDR generation and GPU chip are read from the name too.
- What the rules can't place is never guessed at: it is kept as unclassified,
  out of every figure, and listed under **To review (N)** with the reason.
  Put products in a category or set them aside, several at a time; later
  crawls keep your verdict. Rule changes only reach unclassified products.
- Laptop RAM (SO-DIMM) is its own category, so Desktop RAM's figures stay
  desktop-only. Five categories in all.

### Figures
- Each category has a real price index: a chained geometric mean over
  consecutive crawls, comparing only the products priced in both, so products
  arriving or leaving never move it. It starts at 100 on the first complete
  crawl with at least 10 products.
- Cards show the index's change since it began and over 7 days, a sparkline,
  and "N listed · M in stock · cheapest X". The average price and "since
  September 2025" are gone.
- Product tables show the latest price, change since first seen, 7-day change
  and peak. The third filter is now what the names say: DDR generation, GPU
  chip or form factor.
- The memory bill is the cheapest in-stock 2×16 GB DDR5 kit, 2 TB NVMe drive
  and RTX 5070 the shop lists, with its 30-day change.
- Movers are real 7-day moves only.
- The modelled category curve is drawn dashed behind the real index on the
  dashboard, rebased to 100 on the day the index starts. It never enters a
  price, a figure or an alert.

### Removed
- The 29 shipped products, their modelled baselines and the per-product model
  (estimates, "~" markers, the product chart's modelled backdrop).
- Calibration ("Learning from real prices"), the ◉ marker and the
  auto-calibrate setting.
- Add product no longer asks for a price or a trend: it is a name, a category
  and a shop page. For a Gjirafa50 page the price element can be left empty.

### Other changes
- Gjirafa50 adapter for product pages (name, price, old price, stock and
  canonical URL, from schema.org microdata cross-checked against the page).
  Products you added are linked to crawled ones by the shop's product id.
- Extraction and classification rules are data in `nandtrack/rules/`,
  overridable field by field from `%APPDATA%\NANDTrack\rules\` without a new
  release. Every rule that matches nothing is logged to
  `%APPDATA%\NANDTrack\nandtrack.log`.
- Out-of-stock prices are kept and flagged: ⊘ in tables, hollow markers on
  charts, a `stock` column in CSV exports, and left out of "cheapest".
- Polling rounds resume where the last one stopped and are capped at 75 % of
  the polling interval. Closing the app ends a running round promptly.
- Switching the chart to or from log scale no longer overflows.
- A product with a single price no longer zooms the chart into seconds or
  cents.
- Category tables keep names readable and scroll sideways in a narrow window;
  refiltering a large category no longer freezes the window.
- Offline tests in `tests/`.

### Upgrading
- On first start the database is migrated in two one-off steps, each after a
  backup: `prices.db.pre-split.bak` (the model's points are removed from the
  price table) and `prices.db.pre-discovery.bak` (the products table is
  rebuilt and the shipped products retired, hidden with their history kept).
  If a backup can't be written, nothing changes. Restore a backup to go back
  to v1.2.

## v1.2.0

- The curve can now be driven by a live market index instead of stopping at its
  hardcoded anchors. FRED (free, official, with a free API key) and any CSV
  address are both supported, configured under Settings → Market index.
- Rather than substituting the fetched index for the curve, the app fits how far
  each category moved per point of index movement over the overlapping window,
  and extrapolates on that. History before 15 September 2026 is unaffected.
- Products are re-fitted against prices your own sources report, replacing the
  baseline and trend factor you typed in with measured ones. Marked with ◉ in
  the tables.
- The fit refuses to claim a trend factor when the curve has not moved enough to
  separate it from the baseline, and says so, instead of returning a confident
  wrong answer.
- Observed prices are never rewritten by a re-fit; only modelled points are
  redrawn.
- The dashboard now states where its numbers came from and up to what date.
- Databases from v1.0.0 and v1.1.0 migrate in place.

## v1.1.0

- Add and remove products from inside the app, in any category view. You give it
  the price today and it works the September 2025 baseline backwards off the
  category curve, then backfills the history so the new line starts alongside
  the others. Optionally registers a shop URL in `sources.json` at the same time.
- Fixed the hover readout being clipped at the right-hand edge of a chart. The
  box now flips to whichever side has room.
- Existing databases are migrated in place on first launch; nothing is lost.

## v1.0.0

- First release. Dashboard, four category views, watchlist, threshold alerts,
  dark and light themes, CSV and PNG export, background polling.
- Ships with a modelled reconstruction of the memory shortage from 1 September
  2025, anchored to published DRAM and NAND contract pricing.
- Optional live prices from retailers you nominate in `sources.json`.
