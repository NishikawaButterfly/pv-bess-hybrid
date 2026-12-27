# 29. Troubleshooting

Every message below was produced by running the software. Errors go to stderr with an
`error: ` prefix and exit code 1; over the API they arrive as `detail` with the status code
noted.

## Time-series CSV

`N` is the number of the line in the file. The header is line 1, and empty lines count too.

| Message | Cause | Fix |
| --- | --- | --- |
| `CSV header must be exactly: timestamp,pv_power_kw,market_price_eur_per_mwh` | Renamed, reordered, or semicolon-delimited header; also an empty file | Use the exact header, comma-delimited, in that order |
| `invalid CSV row N: could not convert string to float: ''` | Blank cell | Night hours are `0`, never blank |
| `invalid CSV row N: could not convert string to float: 'n/a'` | Text placeholder | Remove placeholders; use `0` where zero is meant |
| `invalid CSV row N: pv_power_kw must be greater than or equal to zero` | Negative PV, often night-time self-consumption | Clamp to zero |
| `invalid CSV row N: timestamp must include an explicit UTC offset` | Naive timestamp | Add `+00:00` or `Z` to every row |
| `invalid CSV row N: row contains more fields than the declared header` | Extra column, or an unquoted comma | Remove the extra field |
| `invalid CSV: field larger than field limit (131072)` | A quote that is never closed, or a file that is not a CSV | Remove the quotes: no field needs them |
| `timestamps must have a uniform interval with no gaps` | Missing row, or a DST spring-forward in local time | Fill the gap; carry real UTC offsets across DST |
| `timestamps must be strictly increasing` | Unsorted rows, or a DST fall-back duplicate | Sort; use real offsets |
| `at least two intervals are required to infer interval duration` | Single data row | Provide at least two |
| `CSV exceeds the 100000-row limit` | Too many rows | Shorten the horizon. A year of quarter hours has 35,040 rows |
| `hourly.csv exceeds the 25000000-byte limit` | File too large | Shorten or reduce precision |
| `interval duration must not exceed 24 hours` | Spacing over one day | Use 24-hour intervals or finer |

## Scenario JSON

| Message | Cause | Fix |
| --- | --- | --- |
| `unknown scenario key(s): X` | Extra root key | Remove it; there is no free-text field |
| `unknown battery key(s): round_trip_efficiency` | Field that does not exist | Use `charge_efficiency` and `discharge_efficiency` |
| `unknown financial key(s): discount_rate` | Misspelling | Use `discount_rate_fraction` |
| `duplicate JSON key: name` | Same key twice | Remove the duplicate |
| `schema_version must be '1.0'; received '1.1'` | Wrong version | Set the string `"1.0"` |
| `invalid scenario JSON: Illegal trailing comma ...` | Malformed JSON | Fix at the reported line and column |
| `invalid scenario JSON: its values are nested too deeply` | Not a scenario, or a damaged file | Start again from the sample |
| `scenario must be a JSON object` | Top level is an array or scalar | Wrap in an object |
| `energy_capacity_kwh must be a JSON number` | Number quoted as a string | Remove the quotes |
| `project_life_years must be a JSON integer` | `15.0` instead of `15` | Use an integer literal |
| `yearly_schedule must be 'first_year_scaled' or 'solved_each_year'` | Another word in `yearly_schedule` | Use one of the two, or remove the key |
| `source must be a non-blank string` | Empty provenance field | Fill it in |
| `name must not contain control characters or halves of surrogate pairs` | A line break or a tab (`\n`, `\t`), or an escape such as `\ud800` alone | Remove it |
| `the current model supports EUR market and financial inputs only` | Non-EUR currency | Convert everything to EUR |
| `time_series_csv must be a relative path` | Absolute path | Use a path relative to the scenario file |
| `time_series_csv must stay inside the scenario directory` | `../` in the path | Move the CSV beside the scenario |
| `cannot access ...: [WinError 2] The system cannot find the file specified` | Missing companion CSV | Check the filename and location |

## Battery and grid values

| Message | Cause | Fix |
| --- | --- | --- |
| `charge_efficiency must be greater than zero and at most one` | Efficiency above 1, or a percentage | Use a fraction in `(0, 1]` |
| `minimum_soc_fraction must be less than maximum_soc_fraction` | Inverted window | Swap them |
| `initial_soc_fraction must be inside the operating window` | Start outside the window | Move it inside |
| `terminal_soc_fraction must be inside the operating window` | End outside the window | Move it inside |
| `energy_capacity_kwh must be greater than zero` | Zero or negative capacity | Positive value |
| `import_limit_kw must be positive when grid charging is enabled` | Flag on, no import capacity | Set an import limit, or turn the flag off |
| `at least one grid limit must be greater than zero` | Both limits zero | Set at least one |
| `discount_rate_fraction must be in [-0.95, 10]` | Rate far out of range | Use a fraction. Between 1 and 10 it is accepted and warned about, not rejected |
| `annual_benefit_degradation_fraction must be in [0, 1)` | Percentage instead of fraction | `0.02`, not `2` |
| `calendar_fade_fraction_per_year must be in [0, 1)` | Out of range | Use a fraction |

## Limits of the server

| Message | Status | Cause | Fix |
| --- | ---: | --- | --- |
| `too many runs are in progress; try again in a moment` | 503 | The server is at its limit of runs | Send it again later, or raise `PV_BESS_MAX_CONCURRENT_RUNS` on your own server |
| `the time series has N intervals and this server accepts M; ...` | 413 | A horizon above `PV_BESS_MAX_INTERVALS` | Use the command line, or raise the limit on your own server |

## After the solve

| Message | Status | Cause | Fix |
| --- | --- | --- | --- |
| `dispatch optimization failed with status 2: The problem is infeasible. (HiGHS Status 8: ...); a schedule exists, so the solver failed on the numbers: check the inputs for a value that is far too large or too small`, or the same with status 4 | 422 | The solver fails on inputs of extreme sizes | Look for a wrong unit; see [chapter 25](25-infeasibilities.md) |
| `no schedule ends at terminal_soc_fraction = X: it needs N kWh more in the battery than at the start, and ... at most` | — | Only from `optimize_dispatch` in Python: the battery cannot reach its terminal SOC | Change the value that the message names, or lengthen the horizon |
| `dispatch optimization failed with status 1: Time limit reached. (HiGHS Status 13: ...)` | 422 | The economic phase ran out of time before it found any schedule | Shorten the horizon; raise `--time-limit`; loosen `--mip-gap` |
| `financial evaluation requires terminal SOC to equal initial SOC; inventory valuation is not implemented` | 422 | Terminal differs from initial — refused before any solve, and by `validate` | Set them equal, or omit `terminal_soc_fraction` |
| `yearly_schedule 'solved_each_year' needs calendar_fade_fraction_per_year or cycling_fade_fraction_per_efc above zero; without fade every project year has the schedule of the first` | 422 | The scenario asks for a solve of each project year, and its battery has no fade — refused before any solve, and by `validate` | Give the battery its fade, or remove `yearly_schedule` |
| `yearly_schedule 'solved_each_year' needs the schedule of every project year; the run command solves them, and the sensitivity command and the web service do not` | 422 | The sensitivity command or the web service received a scenario that asks for a solve of each project year | Use `pv-bess run`; see [chapter 20](20-degradation-multi-year.md#the-limitation-you-must-state) |
| `the fade parameters drive the year-N capacity fraction to X, below the validated minimum_capacity_fraction of Y; reduce the fade parameters or shorten project_life_years` | 422 | Fade crosses the floor — pre-solve whenever calendar fade alone breaches it, post-solve when the breach needs the cycling contribution | Do exactly what the message says. If it begins with `calendar fade alone drives`, the year is the latest one, so leave some margin |
| `warning: the economic phase stopped at its time limit before it proved this schedule the best: ...` | 200 | A schedule was found, but not a proof | Raise `--time-limit`, or quote the gap with the figures |
| `warning: the refinement phase ...` | 200 | The second solve ran out of time, or gave no usable schedule | The operating value stands; see [chapter 24](24-solver-status.md#a-phase-that-stops-early) before quoting cycles or LCOS |
| `warning: the battery takes energy from the grid at the market price alone. ...` | 200 | Grid charging without an `import_fee_eur_per_mwh` | Give the fee, or `0` if there is none; see [chapter 15](15-grid-charging.md#what-a-fee-does) |
| `warning: the battery works more than one equivalent full cycle a day on average, ...` | 200 | No limit on cycles in the scenario | Set `max_equivalent_full_cycles_per_year` from the warranty; see [chapter 6](06-battery-parameters.md#the-limit-on-cycles) |
| `refusing to overwrite summary.json, dispatch.csv; pass --force to replace them` | — | Output directory already used | Use a new directory, or `--force` |
| `the output needs a directory, and ... is a file` | — | `--output`, or a directory above it, is the name of a file | Choose another path |
| `refusing to overwrite report.xlsx; pass --force to replace it` | — | Workbook exists | As above |
| `the results were not written: ...` | — | The system refused to write them: a file is open in another program, the disk is full, or there is no permission | Close the file that the message names, or use another `--output`, and run the command again. Earlier results are as they were |
| `the results were not written: ...; the path has 269 characters, and Windows takes 259 by default` | — | The output directory is too deep for Windows | Use a shorter `--output` |
| `result publication failed and rollback was incomplete; preserve hidden backup files for recovery` | — | Writing failed, and so did putting the earlier results back | They are in the output directory as hidden files that end in `.bak.tmp`. Rename them |
| `warning: the previous ... could not be removed and is now ...` | — | The new results are in place, and an earlier one is still there under the hidden name of the message | Remove it yourself if you do not need it |
| `time_limit_seconds must be finite and greater than zero` | — | Bad `--time-limit` | Positive number |
| `relative_mip_gap must be in [0, 1)` | — | Bad `--mip-gap` | Value in `[0, 1)` |
| `the API dependencies are not installed; install the 'api' extra ...` | — | Missing extra | `pip install -r requirements-api.txt` |
| `the Excel dependencies are not installed; install the 'xlsx' extra ...` | — | Missing extra | `pip install -r requirements-xlsx.txt` |

## Results that are surprising rather than wrong

| Symptom | Likely cause | Check |
| --- | --- | --- |
| **NPV absurdly negative, IRR ordinary** | `discount_rate_fraction` entered as a percentage | Read `warnings` first: any rate above 1.0 is named there. On an older result with no `warnings` field, the pattern itself is diagnostic, because IRR does not depend on the discount rate |
| **NPV absurdly negative, escalation warned** | `annual_opex_escalation_fraction` entered as a percentage — `1` is 100% escalation per year, inside its `[-0.95, 1]` range | Read `warnings` first: any escalation above 0.25 is named there. On an older result with no `warnings` field, check the escalation rate by eye |
| **NPV meaninglessly negative** | Whole-plant CAPEX against battery-only benefit | `capex_eur` must be the battery increment |
| **LCOS in the thousands** | Battery barely discharges | Read `battery_discharge_energy_mwh`; the battery may be too small or the spreads too thin |
| **LCOS is `null`** | Battery never discharges | Expected. Check `equivalent_full_cycles` is 0 |
| **IRR is `null`** | Two sign changes, or no root in `[-0.95, 10]` | Read `cash_flows_eur`; late negative flows are a real finding |
| **Payback `null` but NPV improving** | CAPEX not recovered within the project life | Expected on most scenarios here |
| **Simple payback exists, discounted does not** | Money returned but not the cost of money | Correct behaviour; quote both |
| **`curtailment_reduction_fraction` is `null`** | Baseline curtailment was zero | Not applicable, not 0% |
| **Battery does nothing at all** | No price spread exceeding round-trip losses plus the reserve, and no surplus PV | Check `equivalent_full_cycles`, price range, and whether PV ever exceeds the export limit |
| **Export energy exceeds PV energy** | Grid charging enabled | Bought energy resold; caveat the economics |
| **Battery discharges before dawn** | Making room for negative-price or clipped PV later | Read the SOC curve alongside prices |
| **Battery idle at a high price late in the horizon** | Terminal SOC constraint | Expected; inventory cannot be sold |
| **Annual figures ten times too large or small** | `annualization_factor` wrong for the period | 365 for a day, ≈11.774 for a 31-day month, 1 for a year. The run warns when the horizon times the factor is not about a year |
| **`-0.0` or `4000.0000000000055` in the CSV** | A run of version 0.2.0 or earlier, which published every digit | Cosmetic; later versions [round to six decimals](12-reading-the-schedule.md#six-decimals) |

## Web explorer

| Symptom | Cause | Fix |
| --- | --- | --- |
| "No result" where the figures of an earlier run were | The last run failed, and a run takes the earlier result off the page when it starts | Read the reason in the status panel, correct the file, and run again |
| "The files selected above have changed since this run." | Another file was chosen after the run | Run the dispatch again for the figures of the new selection |
| `The dispatch request timed out after 180 seconds.` | Client-side timeout | Use the CLI for long scenarios; the solve continues server-side |
| Table stops at 1,000 rows | Deliberate truncation | Use `dispatch.csv` |
| A downloaded file is called `summary (1).json` | The browser found a file of that name | Give each run a folder of its own, and the files their names back |

## When nothing above fits

Collect the scenario JSON, the CSV, both hashes from `pv-bess validate`, and the `solver`
block or `/health` payload. Those five things are what anyone diagnosing the problem will
ask for, and the hashes are what make the report reproducible.
