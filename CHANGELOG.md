# Changelog

All notable changes are documented here. The format follows Keep a Changelog and releases use Semantic Versioning.

## [Unreleased]

## [0.3.0] - 2026-12-27

### Added

- `pv-bess --version` prints the version that is installed.

- `import_fee_eur_per_mwh` in the grid block: what a MWh from the grid costs on top of its market price, such as network charges, taxes, and the margin of a supplier. The optimizer weighs it, the operating value, the NPV and the LCOS include it, and it is a column of `dispatch.csv`, a figure of the summary, and a sensitivity parameter. Without a fee, the results and the input hashes are those of 0.2.0. `model_version` is `dispatch-milp-1.2`.

- a warning when a run buys energy and the scenario does not say what it costs besides its price. Grid charging looked better than it is, and nothing in the result said so. A fee of `0` states that there is none.

- `max_equivalent_full_cycles_per_year` in the battery block: the most cycles that the schedule may take in a year, for example because of a warranty. The horizon gets its share of the year and spends it where it is worth most. It is a sensitivity parameter too. Without a limit, the results and the input hashes are those of 0.2.0.

- a warning when the battery works more than one equivalent full cycle a day on average and the scenario sets no limit. The optimizer cycled as often as it paid, and the result counted the revenue of cycles that a warranty may not allow.

- the version of NumPy, and the name and version of the BLAS that it was built with, in `summary.json`, `sensitivity.json`, the answer of the API, and the Excel workbook. A new wheel of NumPy can bring another BLAS, and nothing in a result said which one it came from.

- the sample day on the web page. One button puts its two files into the form and runs them; a visitor had to get them from the repository first. The package has its own copy of them.

- the inputs that a run used, and its cash flow by year, on the web page. The cash flow comes with its running total, the discounted one, and the years of payback. The answer of the API had both, and the page did not show them.

- views of a day, a week, or a month on the web page, for a series that is longer. Where a view has more intervals than a chart has room for, the page shows averages and says so.

- a dark theme for the web page, which follows the system or the choice of the reader.

- a button that prints the run on the web page. The printed page has the inputs of the run and its two hashes in full; it had neither.

### Changed

- `dispatch.csv` has one column more, `import_fee_eur`, before `degradation_cost_eur`. `pv-bess compare` and `pv-bess export-xlsx` still read the runs of 0.2.0, with a fee of zero.

- the figures of a result have six decimals in the files and in the answer of the API, and a zero has no minus sign. They had all the digits that the arithmetic left, such as `4000.0000000000055`, and another computer could have others. The inputs that the files repeat keep every digit.

- `optimize_dispatch` refuses a terminal SOC that no schedule can reach without a solve, and says how much energy it needs and which limit is in the way. Every such scenario had the same message from the solver. When the solver itself fails on inputs of extreme sizes, the message says that the scenario has a schedule.

- the web page draws the dispatch as three charts over one time axis: the price, the power to the grid and into the battery, and the state of charge with its limits. The axis has the dates of the file, and the values of one interval follow the pointer or the arrow keys. Two of the earlier charts had two vertical axes, and their time was in hours from the start of the series.

- the form of the web page stays beside the result on a wide screen, the NPV is larger than the other figures, and a figure that does not exist says why.

- the web page needs Chrome or Edge 123, Firefox 121, Safari 17.5, or a later version.

- a browser asks the server again for each file of the page, so that a new version of the page does not run with scripts of the last one.

### Fixed

- An error in the hourly CSV names the line of the file. Empty lines were not counted, so the number was too low after one.
- `pv-bess run` and `pv-bess sensitivity` check the output directory before they solve anything. They refused to overwrite earlier results only after the solve, so the work was thrown away. An `--output` that names a file is refused at the start as well, with a reason.

- the message about a battery that falls below its `minimum_capacity_fraction` says when it counts calendar fade alone. With cycling fade as well, the year it names is the latest one, and shortening the project to the year before could end in a second refusal, after the solve.

- a command that cannot write its results says so in one `error:` line that names the file, for example because it is open in another program. It ended in the traceback of Python. On Windows the message says when the path is too long. The earlier results stay as they were.

- replacing earlier results with `--force` left hidden copies of them in the output directory where a file was read-only, or where the path was the longest that Windows takes. They are removed. If one cannot be, a `warning:` line names it.

- the tables of the web page stopped at 1,000 rows and did not say so. Each has all the rows of the period that its chart shows.

## [0.2.0] - 2026-12-26

### Added

- the inputs of a run in `summary.json`, in the answer of the API, and in a sheet of the Excel workbook. They have the names of the scenario file and the defaults filled in, so the published pair is enough to understand a run and to repeat it with the same hashes.

- `pv-bess compare`, which puts two or more completed runs side by side: the inputs that differ, every result, and its change from the first run, as `comparison.json` and `comparison.csv`. It warns when the runs come from different versions of the model, cover different lengths of time, or have the same inputs.

- two buttons on the page that download the run it shows, as the `summary.json` and `dispatch.csv` of the command line. The CSV is that file byte for byte. The result of the page was gone when the page was closed.

- a warning when the horizon times `annualization_factor` is more than 10% away from the hours of a year. A day at the default factor of 1 passed for a whole year.

- files for each release: the package, its source archive, the list of its dependencies (SBOM), and checksums. CI builds them from the tag and signs where they come from. `docs/releases.md` says how to install and check a release.

- warnings for financial assumptions that validate but are probably mistyped. A `discount_rate_fraction` above `1.0` — most often a percentage typed as a fraction, such as `8` for 8% — is now reported with the value and how the model read it, instead of silently producing an NPV and LCOS wrong by orders of magnitude. Warnings are generated once in the financial kernel and carried on the result, so `pv-bess validate`, `pv-bess run`, `pv-bess sensitivity`, `summary.json` (`financial_summary.warnings`), `sensitivity.json`, the HTTP API, and the Excel Summary sheet all report the same text. A rate above 100% is legal and occasionally intended, so it is warned about and calculated, never refused; no calculated value, provenance hash, or exit status changes.

- a warning for a percentage-typed `annual_opex_escalation_fraction`: a value above `0.25` — most often `1` typed for 1% — is reported with the value and how the model read it, on the same surfaces as the discount-rate warning, and the two coexist when both inputs are mistyped. No calculated value, provenance hash, or exit status changes.

- `capex_eur` and `discount_rate_fraction` as sensitivity parameters. Neither enters the dispatch optimization, so their variants share the base solve: the row keeps the base `dispatch_input_sha256` while `analysis_input_sha256` and the financial metrics move, and nothing is re-solved for effect. Every sensitivity row now also reports the `capex_eur` it was evaluated under and the kernel's `warnings` for its own assumptions (appended `capex_eur` and `warnings` columns in `sensitivity.csv`, matching fields on each row of `sensitivity.json`), and the CLI prints a warning a scanned value introduced labelled with its variant. Existing specs without capacity variants gain only these appended fields; every existing value, threshold, warning text, and provenance hash is unchanged.

- `--retain-schedules` for `pv-bess sensitivity`, keeping the schedule behind every row: each distinct run is published as `schedules/<analysis_input_sha256>.csv`, byte for byte the `dispatch.csv` that `pv-bess run` writes for that row's scenario and financial assumptions at the same `--time-limit` and `--mip-gap`, and every row names its file in a `schedule_file` field of `sensitivity.json` and a last `schedule_file` column of `sensitivity.csv`, relative to the output directory. Files are named by the analysis hash, so rows with the same analysis inputs share one and no two files are identical; a financial-only row keeps its own file over the base dispatch. The table and `schedules/` are published together or not at all when a write or rename fails: an existing `schedules/` is refused without `--force` and replaced whole with it, except for a read-only file inside it that also has a hard link elsewhere, which is left alone, the old directory, or what remains of it, then staying beside the new output as a hidden `.schedules.*.backup.tmp`; a run without the flag leaves it alone. Without the flag nothing changes, and with it no number does.

- a `not_provable_without_solving` array in the `pv-bess validate` output, naming the failure classes only a solve can rule out: the solver's per-phase time limit, its numerical failure modes, the post-solve invariant validation of every returned dispatch, and — only when `cycling_fade_fraction_per_efc` is above zero — the capacity-fade floor that depends on the solved dispatch's cycling. Purely additive to the validate JSON; no calculated value, provenance hash, or exit code changes.

- limits for a server. It works on one run at a time and answers a 503 with `Retry-After` to one more, which it used to start as well: several runs at once could take more memory than the machine has. `PV_BESS_MAX_CONCURRENT_RUNS` allows more. `PV_BESS_MAX_INTERVALS` lowers the longest horizon that a server accepts, and the live explorer allows a leap year of hours. `docs/benchmarks.md` says how much memory a run takes.

- `tools/benchmark_dispatch.py`, which prints the results of `docs/benchmarks.md`: how long the optimizer takes for horizons of up to a year, how many linear and integer solves it needs, and what each phase proves.

### Changed

- a full year is solved and proved in seconds. Each phase now starts with its linear relaxation, and no schedule can be better than the solution of that. If the solution goes one way in every interval, it is the best schedule, and no integer solve is needed. On the published benchmark, 8,760 hours take about ten seconds, with or without grid charging; before, they took 191 seconds at best and often gave no refined schedule. An integer solve remains where it pays to lose energy, which takes grid charging and long spells of very negative prices. If it stops at its time limit, the gap that the result reports is measured against the better of the two bounds. The operating value and the throughput of a proven result are as before, but among schedules that tie in both, another one may be chosen.

- the input hashes no longer cover the name of the scenario. A new name changed both of them, and no number. The same inputs have other hashes than in 0.1.0 for this reason, so compare hashes only between results of one version.

- an `energy_capacity_kwh` sensitivity entry now requires `capex_eur_per_kwh`, the marginal cost of capacity: each variant's CAPEX is derived as the base CAPEX plus the capacity delta times the declared cost, and reported on its row. A capacity entry without the declaration — previously accepted, with every size inheriting the base CAPEX — is refused with a message naming the field, because a sweep that prices a bigger battery the same as a smaller one biases every sizing conclusion toward the larger battery. The bundled `sample-data/sensitivity-spec.json` declares `250` (the linear cost implied by its own base pair) and also scans both new financial axes.

- `pv-bess validate` now refuses two scenarios it previously accepted, with the same message the run produces, because both refusals are decidable from the inputs alone: a `terminal_soc_fraction` different from `initial_soc_fraction` (the financial layer requires equality; previously discovered only after a full solve), and a fade projection whose calendar component alone breaches `minimum_capacity_fraction` within the project life — decidable whatever the cycling fade is, since cycling only adds to the rate, with the pre-solve message reporting the calendar-only year and fraction that the full trajectory breaches at or before. `run`, `sensitivity` (including per-variant, since a capacity variant rescales the SOC endpoints in kWh), and the API refuse the same preconditions before solving instead of after — same error type, text, and status, only earlier — so the most expensive operation in the product is never spent discovering an input-decidable refusal. A consequence worth naming: a scenario that passes `validate` can no longer be mathematically infeasible — every structural infeasibility requires a terminal target different from the initial SOC, and with equality the idle battery satisfies every constraint. The solver's infeasibility message can still appear when it fails numerically on extreme-but-valid magnitudes; that residual path is the solver-numerical-failure class `validate` declares.

- the page is part of the package. A `pv-bess serve` from an installed package had the API alone, and the page needed the source tree.

- the security policy, the threat model, the limitations and the roadmap cover the API, its page and the live explorer, which exist since 0.1.0. They said that there were none. The policy and the page say which data must not be sent to a public server, and ADR 0002 records why the API came before the end of the first release gate.

### Fixed

- PV is no longer curtailed at a price of exactly zero when the grid can take it. Exporting and curtailing are worth the same there, the term that should settle the tie was too small for the solver to notice, and a plant with a battery could report more curtailment than the same plant without one. The operating value was right. `solver.phases.refinement.objective_value` is now battery throughput alone, and `model_version` is `dispatch-milp-1.1`. Among schedules that tie in value and throughput, another one may be chosen: on the bundled day, 1,775 kW are charged at 14:00 instead of 10:00, both at EUR 45/MWh.

- a run no longer throws away a proven economic optimum when the second solve, which minimizes battery throughput, stops at its time limit, fails, or moves the operating value: the economic schedule meets every constraint of that solve, so it is returned in its place, and the result says that throughput was not minimized. An economic phase that stops at its time limit with a schedule now returns it with the gap that was left, instead of failing. `solver.phases` records what each phase proved (`optimal`, `feasible` or `no_solution`, where the status used to read `optimal` always), and anything short of two proofs is a warning on every surface. Results whose two phases finish are unchanged.

- a run could end with the error `battery charges and discharges simultaneously` although the solver had found a schedule. An integer solve takes a direction of 0.9999999 for 1, which leaves room for a flow of up to a few watts in the other direction, and the check after the solve refuses that. The flows are now solved again with the directions rounded to 0 and 1.

- a defective file is refused with a reason where it used to end in a traceback, or in a 500 from the API: JSON that is nested too deeply, a whole number of 400 digits, which no float can hold, a CSV field above 131,072 characters, a time outside the years 1 to 9999 in UTC, and half of a surrogate pair in a text of the scenario. Control characters in those texts, such as a line break or a tab, used to be accepted and are refused now.

- the Excel export writes the texts of a run as texts. A scenario name that begins with `=` became a formula, so the workbook of a scenario from somebody else could hold a link or a calculation of theirs. A damaged run directory is refused with a reason where it used to end in a traceback, or in an empty cell where a figure was `NaN`.

- the API refuses a request above 26 MB while it arrives. It used to write the whole upload to disk before it checked the size. It also reads both files in memory, so a `time_series_csv` that the server cannot use as a file name no longer ends in a 500, and no answer names a directory of the server. The `api` extra now needs FastAPI 0.164 or later.

- the web page takes the earlier result away when a run starts, so a run that fails or takes long no longer leaves the figures of another file on screen under its status. After another file is chosen, a result says which files it was run with. The page is now also tested in a real browser.

- the web page now shows the warnings of a result, above the metric cards, and the status of both solver phases. The API had been returning the warnings, but the page did not show them.

- the test suite on a kernel-only install, without the optional API stack: the web page tests now skip there like the other API tests, instead of erroring on an undefined `TestClient`. The Windows CI job, the only one that installs the kernel alone, had been reporting success over that error, because PowerShell took the step's exit code from its last command only; every CI step now runs under bash with `-e` and `-o pipefail`, so any failing command fails its job. Nothing under `src/` changes.

## [0.1.0] - 2026-08-02

### Added

- optional multi-year battery capacity fade (`calendar_fade_fraction_per_year`, `cycling_fade_fraction_per_efc`, `minimum_capacity_fraction`): per-year capacity fractions scale operating benefit and discharged energy consistently across NPV and LCOS, surface in `summary.json`, the web page, and the Excel Summary sheet, and default to zero so existing scenarios, results, and hashes are byte-identical;

- bounded one-at-a-time sensitivity layer (`pv-bess sensitivity`) with a JSON spec, a 32-run cap, per-variant input hashes, and paired `sensitivity.json`/`sensitivity.csv` outputs (`docs/sensitivity.md`);

- `pv-bess export-xlsx`, an Excel export of a completed run directory (Summary, Cash flows, and Dispatch sheets) behind the optional `xlsx` extra;
- deterministic synthetic monthly sample (`sample-data/monthly/`) generated by the seeded `tools/make_synthetic_year.py`, with byte-for-byte reproducibility and hash-anchored tests;
- published solver benchmarks per horizon, including the 8,760-interval measurement required by the roadmap (`docs/benchmarks.md`);
- typed and validated scenario, battery, grid, dataset, and financial models;
- sparse hourly MILP with SOC, efficiency, power, POI, direction, and terminal constraints;
- PV-only baseline and independently recomputed operating metrics;
- unlevered pre-tax NPV, conventional IRR, payback, and LCOS calculations;
- bounded local ingestion, staged pair publication with rollback, artifact hashing, solver evidence, and a CLI;
- deterministic synthetic example, analytical/invariant tests, CI, and engineering documentation.

### Changed

- public project language is now US English and all supported calculations live under `src/pv_bess/`.

### Removed from supported scope

- historical electrical-design, thermal, EMF, equipment-selection, compliance, and hard-coded report claims. The old source is not distributed in this repository.

[Unreleased]: https://github.com/NishikawaButterfly/pv-bess-hybrid/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/NishikawaButterfly/pv-bess-hybrid/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/NishikawaButterfly/pv-bess-hybrid/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/NishikawaButterfly/pv-bess-hybrid/releases/tag/v0.1.0
