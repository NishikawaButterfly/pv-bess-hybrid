# PV-BESS Dispatch Model

[![CI](https://github.com/NishikawaButterfly/pv-bess-hybrid/actions/workflows/ci.yml/badge.svg)](https://github.com/NishikawaButterfly/pv-bess-hybrid/actions/workflows/ci.yml)

A Python model for dispatch of solar-plus-battery plants. It reads hourly PV production and market prices, computes a battery dispatch schedule (a mixed-integer program solved with HiGHS), and works out NPV, IRR, payback and LCOS for the scenario. Early alpha.

[**Try the live explorer**](https://pv-bess-hybrid.fly.dev/) - upload the
sample scenario and hourly CSV from [sample-data/](sample-data/) and read the
result as charts. Nothing you upload is stored, but it is a public
demonstration: do not send it [the data of a real project](SECURITY.md#the-live-explorer).
There is also a
[short demo video](https://github.com/NishikawaButterfly/pv-bess-hybrid/releases/download/v0.1.0/pvbess-demo.mp4)
of version 0.1.0, with the sample scenario going in and the charts coming out.
The page has changed since.

The scope is dispatch plus unlevered, pre-tax investment math. Results are scenario calculations, not forecasts, grid-code studies, equipment certifications, or investment advice.

## Background

The original prototype mixed dispatch, electrical design, thermal estimates, equipment selections, and hard-coded report claims in two scripts. An independent audit found material dimensional and reconciliation errors, so those scripts were removed from the tree. [`legacy/README.md`](legacy/README.md) marks the migration boundary; the old prototype is not distributed in this repository.

## What it does

- Loads a JSON scenario plus a CSV of hourly PV power and prices, with strict validation (schema, timezone, ordering, gaps, size limits).
- Solves battery dispatch as a mixed-integer program via `scipy.optimize.milp` (HiGHS backend). The model covers PV export, PV and optional grid charging, battery export, curtailment, and SOC accounting with separate charge and discharge efficiencies, all under shared grid limits. Energy from the grid can pay a fee on top of its market price, and the battery can have a limit on its cycles per year, as a warranty sets; the schedule takes both into account. A second solve then minimizes battery throughput without changing the economic optimum. A full year of hourly data takes about ten seconds on a laptop, with a proof that both solves reached the best schedule; [docs/benchmarks.md](docs/benchmarks.md) has the times, and the case in which it takes longer.
- Compares against a PV-only baseline and reports curtailment reduction, market value, import fees, a degradation reserve, and equivalent full cycles.
- Turns the incremental operating value into cash flows and computes NPV, IRR, simple and discounted payback, and LCOS.
- Optionally models multi-year battery capacity fade (calendar aging plus cycling wear): each project year's operating benefit and discharged energy are scaled by the same per-year capacity fraction in both the NPV cash flows and the LCOS ratio, and a validated minimum-capacity floor rejects parameter sets that would cross it within the project life. The defaults are zero, so existing scenarios and their hashes are untouched; the dispatch schedule itself is not re-solved per year (see [docs/limitations.md](docs/limitations.md)).
- Reruns a scenario over bounded one-at-a-time sensitivities (price level, battery size and power, efficiency, import fee, limit on cycles, degradation cost) and tabulates the financial metrics per variant.
- Writes SHA-256 hashes of its inputs and the solver metadata into the output, so a run can be checked later.

The full detail lives in [docs/methodology.md](docs/methodology.md) and [docs/architecture.md](docs/architecture.md).

If you are sizing a project rather than reading the formulation, start with the [user guide](docs/user-guide/README.md). Its thirty chapters walk from preparing PV and price data through configuring a scenario and running the dispatch to reading NPV, IRR, payback and LCOS without over-claiming, and they close with two worked examples, a troubleshooting catalogue, and a glossary. Every figure, error message and solver status in it was produced by running the software.

## Quick start

Python 3.12 or 3.13 is supported.

Bash:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install --no-deps -e .
```

PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install --no-deps -e .
```

Or install the package of the [latest release](https://github.com/NishikawaButterfly/pv-bess-hybrid/releases/latest), without a clone. The sample is in [`sample-data/`](sample-data/):

```bash
python -m pip install "pv-bess-hybrid[api,xlsx] @ https://github.com/NishikawaButterfly/pv-bess-hybrid/releases/download/v0.2.0/pv_bess_hybrid-0.2.0-py3-none-any.whl"
```

CI builds and signs the files of a release, with the list of its dependencies (SBOM) and checksums. [docs/releases.md](docs/releases.md) says how to check them.

Validate the sample without solving:

```bash
pv-bess validate --scenario sample-data/scenario.json
```

Run the optimization and financial calculation:

```bash
pv-bess run \
  --scenario sample-data/scenario.json \
  --output results/sample
```

PowerShell equivalent:

```powershell
pv-bess run --scenario sample-data/scenario.json --output results/sample
```

This writes `summary.json` (provenance, solver metadata, units, KPIs, cash flows) and `dispatch.csv` (per-interval flows, SOC, market value, degradation cost). Existing files are not overwritten unless you pass `--force`.

To see how the result moves when one input changes, run the bounded sensitivity layer:

```bash
pv-bess sensitivity \
  --scenario sample-data/scenario.json \
  --spec sample-data/sensitivity-spec.json \
  --output results/sensitivity
```

It writes `sensitivity.json` and a flat `sensitivity.csv` with one row per variant, each carrying its own input hashes. See [docs/sensitivity.md](docs/sensitivity.md) for the spec format and a worked example.

`pv-bess export-xlsx --input results/sample --output results/sample/report.xlsx` re-reads a completed run directory and writes the same evidence as an Excel workbook with Summary, Cash flows, and Dispatch sheets. It needs the optional `xlsx` extra (`python -m pip install -r requirements-xlsx.txt`) and, like `run`, refuses to overwrite an existing file without `--force`.

`pv-bess compare --input results/base results/larger --output results/comparison` puts completed runs side by side: the inputs that differ, every result, and its change from the first run, as `comparison.json` and `comparison.csv`. It also says what makes a comparison doubtful, such as runs that cover different lengths of time.

The bundled sample is a synthetic 24-hour day annualized with an explicit factor of 365. It demonstrates the calculation flow and nothing more; see [`sample-data/README.md`](sample-data/README.md). A larger deterministic fixture, a synthetic 744-hour month, lives in [`sample-data/monthly/`](sample-data/monthly/README.md); measured solver timings per horizon are published in [docs/benchmarks.md](docs/benchmarks.md).

## Input format

`scenario.json` holds the equipment, grid, provenance, and financial assumptions. Its `time_series_csv` path must be relative and stay inside the scenario directory.

The CSV header must be exactly:

```text
timestamp,pv_power_kw,market_price_eur_per_mwh
```

Timestamps are interval starts with an explicit UTC offset, and the intervals have to be uniform with no gaps. Power is AC-side kW at the modeled point of connection, stored energy is DC-side kWh, prices are EUR/MWh. Short samples are never silently treated as a full year — the `annualization_factor` is yours to set.

See the [data contract](docs/data-contract.md) and the [validation notes](docs/validation.md).

## API

The same calculation is available over HTTP as an optional extra. The kernel does not depend on it; FastAPI is only imported by `pv_bess.api`.

```bash
python -m pip install -r requirements-api.txt
python -m pip install --no-deps -e .
pv-bess serve --host 127.0.0.1 --port 8000
```

`POST /api/v1/dispatch` takes the same two files the CLI reads and returns the `summary.json` payload; `GET /health` reports kernel and solver versions. Bad files get a 400, valid files with impossible values a 422, and uploads beyond the documented size limits a 413.

```bash
curl -F scenario=@sample-data/scenario.json \
  -F time_series=@sample-data/hourly.csv \
  http://127.0.0.1:8000/api/v1/dispatch
```

The server also has a page at its root: open `http://127.0.0.1:8000/`, choose the two files or use the sample day, and it shows the financial figures, the price, the power flows and the state of charge of each interval on the dates of the file, and the cash flow of each year. [Chapter 11](docs/user-guide/11-running-web-explorer.md) of the user guide describes it. The page is plain HTML, CSS, and JavaScript from `src/pv_bess/web/` with no frontend dependencies, and it reads the per-interval series that the API returns under `dispatch_intervals`.

## Tests

If NumPy and SciPy are already installed, nothing else is needed:

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

CI additionally runs formatting, lint, strict typing, branch coverage, a package build, and a dependency audit on both supported Python versions.

## Layout

```text
sample-data/        fictional input fixtures (daily and monthly)
src/pv_bess/        models, dispatch MILP, finance, I/O, CLI, provenance, optional API
src/pv_bess/web/    static results page served by the optional API
tests/              unit tests
tools/              deterministic fixture generator
docs/               data contract, methodology, sensitivity, limitations, benchmarks, threat model
legacy/             migration note about the retired prototype
```

The library itself has no required web framework or database dependency; the HTTP layer is an optional extra on top of the unchanged kernel. See [architecture](docs/architecture.md) and [ADR 0001](docs/decisions/0001-kernel-first.md).

## What it doesn't do

This is a dispatch model, nothing more. It does no electrical design — no protection, short-circuit, cable, transformer, EMF, or thermal calculations. It doesn't check grid-code compliance or certify equipment. There is no price forecasting and no live market connection. The financials ignore taxes, debt, and grants, and there is no probabilistic analysis. No persistence, no accounts, no multi-user anything: just the CLI, an optional single-process HTTP API, and the static results page it serves.

See [known limitations](docs/limitations.md) and the [roadmap](ROADMAP.md).

## Security and data

Only fictional or explicitly redistributable data belongs in this public repository. Imported time series are processed locally and the package makes no network calls. Report vulnerabilities through the process in [SECURITY.md](SECURITY.md).

## Contributing

[Contributing](CONTRIBUTING.md) says how to report a wrong result and how to propose a
change.

## License

Source code is available under the [MIT License](LICENSE). The synthetic CSV fixture is released under CC0-1.0 as documented in [`sample-data/README.md`](sample-data/README.md).
