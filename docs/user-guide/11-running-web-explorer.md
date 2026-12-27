# 11. Running a dispatch: the web explorer

The API server also serves a page at its root. Open `http://127.0.0.1:8000/` after
`pv-bess serve`, choose the two files or press **Use the sample day**, and the page shows the
figures, the schedule, and the cash flow of that one run. A public demonstration instance
serves the page of the version that it runs. Use the sample files or invented data there: the
[security policy](../../SECURITY.md#the-live-explorer) says why a real project's data does
not belong on it.

It is plain HTML, CSS, and JavaScript with no frontend dependencies, and it asks no other host
for anything. It calls the same `/api/v1/dispatch` endpoint you could call yourself. It needs
Chrome or Edge 123, Firefox 121, Safari 17.5, or a later version, and it is tested in Chromium.

The links at the top open in a new tab. **API** is the reference that the server makes of its
own endpoints. Unlike this page, it loads its viewer from a public host, and stays empty where
that one cannot be reached.

## Choosing the files and running

The inputs are at the left, or at the top of a narrow screen. Each of the two fields takes a
file that you choose, or drop on it. Drop both files at once anywhere on the page, and their
endings say where each one goes. **Run** stays disabled until both are there, and the status
below it says where you are:

> **Waiting for input files** — Choose a scenario JSON and its time-series CSV to enable
> the run.

> **Ready to run** — scenario.json and hourly.csv are chosen.

> **Dispatch complete** — Synthetic 5 MW PV plus 5 MW / 20 MWh BESS, answered in 0.2 s.

**Use the sample day** puts the two files of [`sample-data/`](../../sample-data/) into the
fields and runs them. The server has its own copy of them, so there is nothing to download.

When the result carries warnings, the status is **Dispatch complete, with warnings**, and a
**Warnings** panel lists them above the figures. They are the ones that the CLI prints: an
assumption that was probably mistyped, a cost or a limit that nobody has declared, or a solver
phase that [stopped early](24-solver-status.md).

## Checking what was run

The header of a result restates the shape of the run, which is a useful check that the file
you uploaded is the one you meant: the first and the last interval, the time zone, the number
and the length of the intervals, whether the data set is declared synthetic, and what the
solver proved in each phase. It also has the first characters of the two
[hashes](23-reproducibility.md#the-two-hashes); **Copy** takes the whole one.

**Inputs of this run** lists the battery, the grid, and the financial values that the model
used, with their units and with the defaults filled in. `Not declared` marks a cost or a limit
that the scenario does not state, such as an
[import fee](15-grid-charging.md#what-a-fee-does) or a
[limit on cycles](06-battery-parameters.md#the-limit-on-cycles).

## The figures

Running the repository sample through the page produced:

| Figure | Displayed | Underlying value |
| --- | --- | ---: |
| Net present value (NPV) | `-3,818,737 EUR` | -3,818,737.079619 |
| Internal rate of return (IRR) | `-11.25%` | -0.112486 |
| Payback, simple | `Not reached` | `null` |
| Payback, discounted | `Not reached` | `null` |
| Levelized cost of storage (LCOS) | `265.97 EUR/MWh` | 265.973536 |
| Added operating value | `765 EUR` | 764.525 |
| Curtailment reduction | `100%` | 1.0 |
| Equivalent full cycles | `0.45 cycles` | 0.45 |
| End-of-life capacity | not shown | no fade configured |

They are rounded for display; the API response behind them has six decimals. **Never
transcribe a figure from the page into a report** — take it from the JSON or from
`summary.json`.

A `null` IRR displays as `Not defined`, a `null` payback as `Not reached`, and a `null`
curtailment reduction as `No baseline curtailment`. These are real outcomes with specific
meanings, covered in [chapter 17](17-irr.md), [chapter 18](18-payback.md), and
[chapter 14](14-curtailment.md), not display errors, and the line below the figure gives the
reason. The added operating value and the cycles are captioned "In this horizon", which is the
distinction most likely to be misread: neither is a figure per year.

## The charts of the dispatch

Three charts stand one above the other over the same time axis, which has the dates and the
times of the file, whatever the time zone of your computer is:

| Chart | What it shows |
| --- | --- |
| Market price | The price of each interval |
| Power | Above zero, what goes to the grid from PV and from the battery. Below zero, what goes into the battery from PV and from the grid. Curtailed PV is hatched, on top of the exports. A line has the PV production, and a dashed one the export limit, if the chart reaches that far |
| State of charge | The stored energy through each interval, and dashed lines at the lowest and the highest that the scenario allows |

To read one interval, move the pointer over any of the charts. A line marks the interval in
all three, and its values stand beside them. The **Interval** slider does the same from the
keyboard: the arrow keys go to the next interval, and Home and End to the first and the last.
After a click on a chart the arrow keys go on from there.

**Table** at each chart lists the same numbers, to two decimals. The tables are the more
useful half for checking a schedule.

### Long series

A series of more than one day can also be seen by day, by week, or by month, as far as it is
long enough, and **Previous** and **Next** move through it. Weeks have seven days from the
first day of the series, and the last week ends with the series. Every view that has all of
its intervals uses the same scales, so two weeks can be compared by eye.

Where a view holds more intervals than the chart has room for, each step is an average, in the
chart and in its table, and the page says so:

> Each step is an average over 2 hours. The light bands reach from the lowest to the highest
> value in it. A shorter view shows every interval.

Read a peak or a limit from a view without that sentence, or from `dispatch.csv`. The steps
follow the clock of the file: on the day on which it goes back, the step that holds the
repeated hour is an hour longer.

## The cash flow

The last chart has the cash flow of each project year as a bar, from year 0 with the
investment, and two lines: the running total, and the running total of the discounted flows.
Where there is a payback, a dashed line marks the point at which that total crosses zero. The
page adds up both totals from the cash flows and the discount rate of the answer. The last
discounted total is the NPV.

## Theme and print

The page is light or dark like your system, or as you choose at the top. Your browser
remembers that choice, and it is the only thing that the page stores.

**Print** makes a report of the run without the form: the header with both hashes in full, the
warnings, the figures, the charts over the period that you have on the screen, the tables that
are open, the limitations, and the inputs. The charts are drawn again for the width of the
paper, and the tables keep the rows that you see. Your browser can save it as a PDF.

## Client-side limits

The page checks file sizes before uploading and reports the limit in bytes rather than
making you discover a 413. It gives up on a slow solve after 180 seconds — a client
timeout, not a server one; the solve continues server-side.

## What happens to an earlier result

The page never shows figures that could pass for those of another run:

- Starting a run takes the earlier result off the page. Until the new one arrives, its place
  says **Waiting for the result**, and the file fields and the buttons are disabled.
- If the run fails, nothing comes back. The status says why:

  > **Dispatch failed** — The uploaded files were rejected as defective. CSV header must be
  > exactly: timestamp,pv_power_kw,market_price_eur_per_mwh

  and the place of the result says **No result**.
- A file is read when you run it. If it changed on your disk after you chose it, the run fails
  and names it, and you choose it again.
- Choosing another file after a run keeps the result, under a notice that names the files it
  was run with:

  > The selected files have changed since this run. The result is that of scenario.json and
  > hourly.csv.

## Downloading a run

Beside the title of the result, **Download summary.json** and **Download dispatch.csv** save
the two files that `pv-bess run` writes for the same inputs:

- `dispatch.csv` is that file byte for byte, so its checksum is the same too;
- `summary.json` has the same contents except the time of the run. Some numbers are written
  in another way, such as `365` for `365.0`.

Put both in one folder, under those names, and it is a run directory like any other:
`pv-bess export-xlsx` makes a workbook from it, and its
[inputs block](22-exporting-results.md#the-inputs-travel-with-the-results) and schedule are
enough to repeat the run. The browser makes the files from the answer that it already has,
so a download sends nothing. If you have chosen other input files since, the downloads are
still those of the run on the page.

A result that you do not download is gone when you leave the page or run another scenario.

## When to use which interface

| Interface | Good for | Poor for |
| --- | --- | --- |
| Web explorer | First look at a scenario, seeing the shape of a schedule, showing someone the model, downloading or printing one run | Precise figures on the page itself, batches |
| API | Integration, scripted runs, getting intervals in one response | Durable evidence — nothing is stored |
| CLI | Everything that must be reproducible or filed | Quick visual inspection |

The explorer is a demonstration surface. Real work goes through the CLI, and every number
that leaves your desk should come from a `summary.json` you still have, wherever it was made.
