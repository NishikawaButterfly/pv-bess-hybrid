# 22. Exporting results

Three artifacts exist: the run pair, the sensitivity pair with its optional schedules, and an optional Excel workbook.
This chapter covers what each contains and what you cannot get out of the product.

## The run pair

`pv-bess run` writes `summary.json` and `dispatch.csv` into the output directory. They
belong together and both carry both provenance hashes.

`summary.json` contains, in sorted-key order:

| Block | Contents |
| --- | --- |
| `generated_at_utc` | Wall-clock time of the run — the only non-deterministic field |
| `scenario_name`, `schema_version`, `model_version` | Run identity |
| `dispatch_input_sha256`, `analysis_input_sha256` | Provenance |
| `inputs` | Everything that the run was given except the series itself: see [below](#the-inputs-travel-with-the-results) |
| `solver` | Interface and backend versions, requested gap, per-phase status, message, achieved gap, objective |
| `units` | The unit of every reported quantity |
| `dispatch_summary` | 15 dispatch KPIs |
| `financial_summary` | Cash flows, NPV, IRR, both paybacks, LCOS, `warnings`, and `capacity_fade` when configured |
| `limitations` | Three sentences that should travel with any quoted figure |

`financial_summary.warnings` is always present and usually empty. When it is not, it names
an assumption that validated but is probably mistyped, or a solver phase that
[stopped before its proof](24-solver-status.md), and the Excel export renders it as a
`Warnings` section on the Summary sheet. Treat a non-empty array as something to resolve
before the figures leave your desk.

`dispatch.csv` carries the 15 per-interval columns described in
[chapter 12](12-reading-the-schedule.md), prefixed by the two hashes on every row.

Neither file is overwritten silently:

```text
error: refusing to overwrite summary.json, dispatch.csv; pass --force to replace them
```

The pair is staged and rolled back together on ordinary errors, but fixed-path replacement
of two files is not crash-atomic. **Compare the hashes in the two files before trusting
them as a pair** — that is exactly why the hashes are repeated on every CSV row.

### The inputs travel with the results

`inputs` has the blocks `dataset`, `battery`, `grid` and `financial` of the scenario file,
under the same names and with the defaults filled in. Its block `time_series` has the start,
the end, the number and length of the intervals, and the lowest, mean and highest price.
The PV power and the price of each interval are in `dispatch.csv`.

So the pair is enough to repeat the run, without the files it came from: copy the four
blocks to a new scenario, take `name` from `scenario_name`, and make the time series from
the columns `timestamp`, `pv_power_kw` and `market_price_eur_per_mwh` of `dispatch.csv`.
Both hashes come out the same. Version 0.1.0 did not publish the inputs.

## The Excel workbook

```bash
pv-bess export-xlsx --input results/sample --output results/sample/report.xlsx
```

```text
workbook: ...\results\sample\report.xlsx
```

It needs the optional `xlsx` extra. It re-reads a **completed run directory** — it does not
solve anything — and cross-checks that every `dispatch.csv` row's hashes match
`summary.json` before writing. A mismatched pair is rejected rather than exported.

Three sheets:

| Sheet | Contents |
| --- | --- |
| `Summary` | Run, Provenance, Solver, Dispatch KPIs, Financial KPIs, Capacity fade (when present), Limitations |
| `Inputs` | The inputs of the run, under the names of the scenario file. A run of version 0.1.0 has none, and then there is no such sheet |
| `Cash flows` | Year and cash flow, one row per year including year 0 |
| `Dispatch` | The 15 per-interval columns, without the hash columns |

Verified on the sample: 52 rows on Summary, 17 on Cash flows (year 0 through 15 plus a
header), and 25 rows by 15 columns on Dispatch. Formatting is deliberately sober — bold
headers, number formats, frozen header rows — with no charts and no conditional colours.
Workbook metadata is set to `pv-bess-hybrid` for both creator and last-modified-by, so no
personal identity leaks into a file you circulate.

`null` values render as `n/a`, so a scenario with no IRR shows `n/a` rather than an empty
cell that could be mistaken for zero.

Like `run`, it refuses to overwrite:

```text
error: refusing to overwrite report.xlsx; pass --force to replace it
```

## The sensitivity pair

`pv-bess sensitivity` writes `sensitivity.json` and `sensitivity.csv`. The CSV is flat and
ready for a spreadsheet:

```text
label,parameter,mode,value,dispatch_input_sha256,analysis_input_sha256,market_value_eur,
npv_eur,irr_fraction,simple_payback_years,discounted_payback_years,lcos_eur_per_mwh,
capex_eur,warnings
```

One row per run, base first. Null metrics are empty cells. `capex_eur` is the capital
cost the row was evaluated under — derived for capacity variants, scanned on the
`capex_eur` axis, the base value everywhere else. `warnings` joins the row's warnings
with `; ` in the CSV — the warning texts themselves contain semicolons, so do not split
that cell; read the JSON list when you need them individually. There is no `export-xlsx` equivalent
for sensitivity results.

With `--retain-schedules`, the pair gains an optional third part: `schedules/`, holding one
`<analysis_input_sha256>.csv` per distinct run, each byte for byte the `dispatch.csv` a
standalone `run` of that row writes at the same solver settings. Every row then gains a `schedule_file` field in the
JSON and a last `schedule_file` column in the CSV, relative to the output directory. The
three are published together or not at all when a write or a rename fails; like the run
pair, they are not published crash-atomically. An existing `schedules/` is refused without
`--force` and replaced whole with it. One exception: a read-only file inside it that also
has a hard link elsewhere is left alone, because its read-only attribute belongs to that
other name too; the new output is published as usual, and the old directory, or what
remains of it, stays beside it as a hidden `.schedules.*.backup.tmp`. A run without
`--retain-schedules` leaves an existing `schedules/` untouched, so any files there belong
to an earlier table. Reading one is covered in
[chapter 21](21-sensitivity.md#reading-a-retained-schedule).

## What you cannot export

Worth knowing before you plan a deliverable around this tool.

**No workbook for sensitivity results.** `export-xlsx` handles run directories only.

**No workbook from the web explorer.** It gives the run's `summary.json` and `dispatch.csv`;
the workbook is made from them with `export-xlsx`. See
[chapter 11](11-running-web-explorer.md#downloading-a-run).

**No charts anywhere durable.** The explorer draws SVG charts on screen; the workbook
deliberately contains none. Any figure for a report is drawn by you from `dispatch.csv`.

**No comparison artifact.** Comparing two runs means opening two `summary.json` files. There
is no diff, no multi-run table, and no report that places scenarios side by side. Every
comparison table in this guide was assembled by hand from separate run directories.

## A workable filing habit

Since the product provides no run index, impose one:

```text
studies/
  2026-06-baseline/
    scenario.json
    hourly.csv
    results/
      summary.json
      dispatch.csv
      report.xlsx
```

One directory per scenario, inputs and outputs together, and the dispatch hash recorded
wherever the result is quoted. That hash is the only thing that ties a number in a
presentation back to the files that produced it, and it is the first thing anyone checking
your work will ask for.
