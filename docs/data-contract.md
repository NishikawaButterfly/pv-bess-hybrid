# Data contract

## Scenario JSON

The root object requires:

- `schema_version`: currently `1.0`;
- `name`: non-blank scenario name, a label that is not part of the input hashes;
- `time_series_csv`: relative companion path that cannot escape the scenario directory;
- `dataset`: provenance and currency metadata;
- `battery`: AC power, DC energy, SOC, efficiency, and degradation-reserve assumptions;
- `grid`: import/export limits, grid-charging feature flag, and import fee;
- `financial`: explicit project and annualization assumptions.

Texts must not contain control characters, such as a line break or a tab, or half of a surrogate pair. Unknown properties and duplicate keys are rejected at every JSON object level. This prevents misspelled assumptions from falling back silently. Additive contract changes require a schema update and coordinated reader change; incompatible changes require a new schema version.

## Time-series CSV

The header and order are exact:

| Column | Type | Unit | Rule |
| --- | --- | --- | --- |
| `timestamp` | ISO 8601 string | explicit UTC offset | interval start; unique, increasing, uniform, gap-free |
| `pv_power_kw` | finite number | kW AC | greater than or equal to zero |
| `market_price_eur_per_mwh` | finite number | EUR/MWh | negative values are allowed |

The interval duration is inferred in UTC from the first two timestamps. The last row represents an interval with the same duration as its predecessors. At least two and at most 100,000 rows are accepted.

## Battery convention

- `energy_capacity_kwh`: nominal DC stored energy;
- charge/discharge power: AC-side magnitude at the modeled bus;
- SOC limits: fractions of nominal DC capacity;
- charge efficiency: AC charging energy to stored DC energy;
- discharge efficiency: stored DC energy to exported AC energy;
- `degradation_cost_eur_per_mwh_dc_discharged`: economic reserve applied to DC energy removed from storage, not a physical degradation model;
- `max_equivalent_full_cycles_per_year`: optional; the most cycles that the schedule may take from the battery in a year, for example because of its warranty. A cycle is DC energy discharged equal to `energy_capacity_kwh`. The horizon gets its share of the 8,760 hours of a year, whatever `annualization_factor` is. Without it there is no limit, and a schedule of more than one cycle a day on average gives a warning. It enters the input hashes only when it is given;
- `calendar_fade_fraction_per_year` and `cycling_fade_fraction_per_efc`: optional multi-year usable-capacity fade as fractions of the original usable energy per year and per equivalent full cycle; zero (the default) reproduces earlier results and hashes exactly;
- `minimum_capacity_fraction`: validated capacity floor; crossing it within the project life fails with a clear error — before any solve when the calendar component alone implies the crossing, after the solve when it needs the cycling contribution the solved dispatch determines;
- terminal SOC defaults to initial SOC when omitted; the financial layer requires equality until explicit inventory valuation is implemented, and `validate` and every run surface refuse an unequal pair before any solve.

If only round-trip efficiency is known, it must not be copied into both directional fields. A derived split such as the square root requires an explicit documented assumption.

## Grid convention

- `export_limit_kw` and `import_limit_kw`: AC limits at the point of connection, the same for the whole horizon;
- `allow_grid_charging`: whether the battery may be charged from the grid, the only use of an import;
- `import_fee_eur_per_mwh`: optional; what each MWh from the grid costs on top of the market price, such as network charges, taxes, and the margin of a supplier. It cannot be negative. Without it nothing is charged, as with zero, but energy that is bought then gives a warning. It enters the input hashes only when it is above zero, so the hashes of scenarios without a fee are those of 0.2.0.

## Financial convention

- cash flows are nominal EUR, unlevered, and pre-tax;
- CAPEX occurs at time zero;
- annual operating benefits occur at each year end;
- the discount and escalation rates are fractions, not percentages. `discount_rate_fraction` accepts `[-0.95, 10]` for numerical conditioning and because IRR is searched over the same interval; a value above `1.0` is almost always a percentage typed as a fraction, so it is reported as a warning rather than refused. `annual_opex_escalation_fraction` accepts `[-0.95, 1]`; a value above `0.25` (25% a year) is beyond any plausible sustained escalation of a fixed operating-cost line, so it too is reported as a warning rather than refused. Both remain legal above their thresholds and are calculated as given;
- `annualization_factor` explicitly scales the modeled period to one year;
- `annual_benefit_degradation_fraction` is a financial haircut on incremental operating value only; it is not a battery capacity-fade model and does not alter LCOS energy. Physical fade is the battery's fade parameters, which scale each year's benefit, variable cost, and discharged energy together;
- `yearly_schedule`: optional; `"first_year_scaled"` (the default) gives each project year the schedule of year 1 scaled by its capacity, and `"solved_each_year"` solves each project year at its capacity. The second needs fade, is for `pv-bess run`, and makes one solve for each project year; the command prints that number before the first. It enters the analysis hash and `inputs.financial` only when it is `"solved_each_year"`, so earlier hashes and results stay valid. `financial_summary.capacity_fade` then has `yearly_schedule` and `years`: for each year its `capacity_fraction`, its `annualized_equivalent_full_cycles` of the nominal capacity, its `annualized_incremental_operating_value_eur` before the benefit haircut and fixed OPEX, the `dispatch_input_sha256` of its problem, and the `economic_phase_status` and `refinement_phase_status` of its solve. A `capacity_fade` block without `yearly_schedule` comes from the scaled first year. `dispatch_summary`, `dispatch.csv` and `capacity_fade.annualized_equivalent_full_cycles` are those of year 1;
- IRR is returned only for a conventional cash-flow sequence with exactly one sign change.

## Warnings

Some inputs are inside their validated domain yet are almost certainly mistyped. Rejecting them would be wrong, because the same values are occasionally intended; staying silent is what produced a confident wrong answer. Such inputs are reported as warnings. So are a cost that nobody has declared, and a solver phase that stopped before it had proved its part of the result.

Warnings are generated once, by the calculation that they are about, and carried on the financial result. Every surface reads the same list, so the text cannot diverge between them:

| Surface | Where the warnings appear |
| --- | --- |
| `pv-bess run` | `warning:` lines on stdout, before the artifact paths |
| `summary.json` | `financial_summary.warnings`, always present, empty when there are none |
| HTTP API | `financial_summary.warnings` of the `/api/v1/dispatch` response |
| `pv-bess sensitivity` | `warning:` lines on stdout (the base case's, plus variant-labelled lines for warnings a scanned value introduced), `warnings` beside the table in `sensitivity.json`, and `warnings` on every row of both table files |
| `export-xlsx` | A `Warnings` section on the Summary sheet, present only when non-empty |
| Web page | A `Warnings` panel above the metric cards, present only when non-empty |

A warning never changes a calculated value, never changes either provenance hash, and never fails a run. The current list is:

| Condition | Warning |
| --- | --- |
| `discount_rate_fraction` above `1.0` | The rate was read as a percentage per year; a percentage was probably typed as a fraction |
| `annual_opex_escalation_fraction` above `0.25` | The escalation was read as a percentage per year; a percentage was probably typed as a fraction |
| The horizon times `annualization_factor` is more than 10% away from 8,760 hours | The annual figures stand for less or more than a year; the factor that would cover it is named |
| The battery is charged from the grid and `import_fee_eur_per_mwh` is not given | The energy was bought at the market price alone; `0` states that it costs nothing else |
| The battery works more than one equivalent full cycle a day on average and `max_equivalent_full_cycles_per_year` is not given | Nothing checks whether the warranty of the battery allows that. A horizon shorter than a day counts as a day |
| The economic phase stopped at its time limit | The schedule is the best one that was found; the text says how much higher the operating value could be |
| The refinement phase stopped early or failed | The operating value is that of the economic phase, but battery throughput was not minimized |

## Limits

| Resource | Limit |
| --- | ---: |
| Scenario JSON | 1 MB |
| Time-series CSV | 25 MB |
| One field of the CSV | 131,072 characters |
| Request to the API, with both files | 26 MB |
| Intervals | 100,000 |
| Interval duration | 24 hours |
| Default solve time | 60 seconds |

Finite numeric values are also bounded for conditioning: power at 1 billion kW, stored energy at 1 trillion kWh, absolute price/degradation cost at EUR 1 million/MWh, monetary inputs at EUR 1 quadrillion, project life at 100 years, cycles at 100,000 a year, and annualization at 1 million. These are safety ceilings, not statements about realistic project scale.

The figures of a result are rounded to six decimals, and a zero has no sign. The inputs that the files repeat, and the figures of the `solver` block, keep every digit.

The CLI does not silently overwrite `summary.json` or `dispatch.csv`. Both artifacts include the dispatch and complete-analysis SHA-256 values, are fully staged before publication, and restore the prior pair if a replace operation fails. Fixed-path replacement of multiple files is not guaranteed to survive a process or host crash atomically; consumers must compare the embedded hashes before accepting a pair.
