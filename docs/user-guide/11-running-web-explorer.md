# 11. Running a dispatch: the web explorer

The API server also serves a static results page at its root. Open
`http://127.0.0.1:8000/` after `pv-bess serve`, upload the two files, and the page renders
the financial summary next to hand-drawn SVG charts. A public demonstration instance runs
the same page. Use the sample files or invented data there: the
[security policy](../../SECURITY.md#the-live-explorer) says why a real project's data does
not belong on it.

It is plain HTML, CSS, and JavaScript with no frontend dependencies. It calls the same
`/api/v1/dispatch` endpoint you could call yourself.

## What the page does

Two file inputs, one button. The button stays disabled until both files are chosen:

> **Waiting for input files** — Choose a scenario JSON and its time-series CSV to enable
> the run.

Once both are selected it reports readiness, naming the files:

> **Ready to run** — scenario.json and hourly.csv will be posted to the dispatch API.

and on success:

> **Dispatch complete** — Synthetic 5 MW PV plus 5 MW / 20 MWh BESS was solved; the charts
> below show this scenario only.

The result header restates the run's shape, which is a useful check that the file you
uploaded is the one you meant:

> Synthetic 5 MW PV plus 5 MW / 20 MWh BESS · 24 intervals of 1 h · economic phase: proved
> optimal · refinement phase: proved optimal

When the result carries warnings, the status panel turns amber and a **Warnings** panel lists
them between this header and the cards. They are the ones that the CLI prints: an assumption
that was probably mistyped, a cost or a limit that nobody has declared, or a solver phase
that [stopped early](24-solver-status.md).

## The metric cards

Seven cards, with an eighth appearing only when the scenario configures capacity fade.
Running the repository sample through the page produced:

| Card | Displayed | Underlying value |
| --- | --- | ---: |
| NPV | `-3,818,737 EUR` | -3,818,737.07961859 |
| IRR | `-11.25%` | -0.11248640232702162 |
| Simple payback | `Not reached` | `null` |
| Discounted payback | `Not reached` | `null` |
| LCOS | `265.97 EUR/MWh` | 265.9735362230494 |
| Curtailment reduction | `100%` | 1.0 |
| Equivalent full cycles | `0.45 cycles` | 0.45 |
| End-of-life capacity | hidden | no fade configured |

The cards are rounded for display; the API response behind them carries full precision.
**Never transcribe a figure from the page into a report** — take it from the JSON or from
`summary.json`. The NPV card alone drops eight significant figures.

Two label choices are worth knowing. A `null` IRR displays as `Not defined`, and a `null`
payback as `Not reached` — both are real outcomes with specific meanings, covered in
[chapter 17](17-irr.md) and [chapter 18](18-payback.md), not display errors. The cycles
card is explicitly captioned "over the uploaded series, not per year", which is the
distinction most likely to be misread.

## The charts

Three panels, each with a "View as a table" disclosure beneath it:

| Panel | Series |
| --- | --- |
| PV production and market price | PV production, market price |
| Battery charge, discharge, and state of charge | Battery charge (PV plus grid), battery discharge, SOC at interval end |
| Grid export, grid import, and curtailment | Grid export, grid import for charging, curtailed PV |

The tables are the more useful half for checking a schedule, and they carry the same
per-interval numbers to two decimals. They are **truncated at 1,000 rows**, so a monthly
scenario's tables show the first 1,000 of 744 — fine — while a quarterly one silently shows
you a prefix. The charts themselves plot the whole series.

## Client-side limits

The page checks file sizes before uploading and reports the limit in bytes rather than
making you discover a 413. It gives up on a slow solve after 180 seconds — a client
timeout, not a server one; the solve continues server-side.

## What happens to an earlier result

The page never shows figures that could pass for those of another run:

- Starting a run takes the earlier result off the page. Until the new one arrives, its place
  says **Waiting for the result**, and the file inputs and the button are disabled.
- If the run fails, nothing comes back. The status panel says why:

  > **Dispatch failed** — The uploaded files were rejected as defective. CSV header must be
  > exactly: timestamp,pv_power_kw,market_price_eur_per_mwh

  and the place of the result says **No result**.
- Choosing another file after a run keeps the result, under a notice that names the files it
  was run with:

  > The files selected above have changed since this run. The result is that of
  > scenario.json and hourly.csv.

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
The tables can also be copied by hand, at two decimal places and up to 1,000 rows.

## When to use which interface

| Interface | Good for | Poor for |
| --- | --- | --- |
| Web explorer | First look at a scenario, seeing the shape of a schedule, showing someone the model, downloading one run | Precise figures on the page itself, batches |
| API | Integration, scripted runs, getting intervals in one response | Durable evidence — nothing is stored |
| CLI | Everything that must be reproducible or filed | Quick visual inspection |

The explorer is a demonstration surface. Real work goes through the CLI, and every number
that leaves your desk should come from a `summary.json` you still have, wherever it was made.
