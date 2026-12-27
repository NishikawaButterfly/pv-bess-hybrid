# 4. The data contract in user terms

The [data contract](../data-contract.md) is the normative schema. This chapter is about
living with it: what the validator is trying to protect you from, where it succeeds, and
the two places where a scenario passes validation and still fails.

## The design principle: no silent fallback

The reader rejects anything it does not recognise, at every level of the JSON object. A
misspelled key is an error, not a silently ignored line that leaves a default in place.

```text
error: unknown financial key(s): discount_rate
error: unknown battery key(s): round_trip_efficiency
error: unknown scenario key(s): notes
```

This is deliberate and worth appreciating. In a model where `discount_rate_fraction`
defaults to nothing and `charge_efficiency` defaults to 0.95, a tolerant reader would let
`discount_rate` sit in the file looking authoritative while the calculation used something
else entirely. Here, the file cannot lie to you about which assumptions were used.

Duplicate keys are caught for the same reason — JSON parsers normally keep the last one
silently:

```text
error: duplicate JSON key: name
```

The cost is that you cannot leave comments, notes, or extra metadata in the scenario file.
There is no free-text field beyond `dataset.source`, and anything else you add will be
rejected.

## Two files, one unit

A scenario is always a pair: the JSON and the CSV it names in `time_series_csv`. The path
must be relative and must stay inside the scenario's own directory.

```text
error: time_series_csv must be a relative path
error: time_series_csv must stay inside the scenario directory
```

A missing companion reports the resolved absolute path, which is usually enough to see the
mistake immediately:

```text
error: cannot access C:\...\json-missing-csv\nowhere.csv: [WinError 2] The system cannot
find the file specified
```

Keep the pair in one directory and copy them together. Every hash and every result depends
on both.

## Required, defaulted, and forbidden

Only a handful of fields are genuinely required. The rest carry defaults — and knowing
which is which matters, because an omitted field is an accepted assumption.

| Block | Required | Defaulted |
| --- | --- | --- |
| root | `schema_version`, `name`, `time_series_csv`, `dataset`, `battery`, `grid`, `financial` | — |
| `dataset` | `name`, `source`, `license_id`, `timezone_name` | `currency` = `"EUR"`, `synthetic` = `true` |
| `battery` | `energy_capacity_kwh`, `max_charge_power_kw`, `max_discharge_power_kw` | SOC window 0.10–0.90, initial 0.50, terminal = initial, both efficiencies 0.95, degradation reserve 0, no limit on cycles, all three fade parameters 0 |
| `grid` | `export_limit_kw` | `import_limit_kw` = 0, `allow_grid_charging` = `false`, no `import_fee_eur_per_mwh` |
| `financial` | `capex_eur`, `annual_fixed_opex_eur`, `project_life_years`, `discount_rate_fraction` | `annualization_factor` = 1.0, benefit degradation 0, opex escalation 0, `yearly_schedule` = `"first_year_scaled"` |

The defaults most likely to catch you out are the **battery efficiencies at 0.95 each** —
a 90.25% round trip that you may not have intended to assert — and the
**`annualization_factor` of 1.0**, which means a modelled day is treated as the project's
entire year unless you say otherwise. That default is the safe direction: it under-claims
rather than over-claims, and the model refuses to guess your period's representativeness.

## Types are strict

Numbers must be JSON numbers, not strings, and `project_life_years` must be a JSON
integer rather than a float:

```text
error: energy_capacity_kwh must be a JSON number
error: project_life_years must be a JSON integer
```

The second catches `15.0`, which many templating tools emit for an integer. Booleans are
rejected where numbers are expected, and blank strings are rejected where text is required:

```text
error: source must be a non-blank string
```

Malformed JSON is reported with a position, which is usually faster to act on than the
message itself:

```text
error: invalid scenario JSON: Illegal trailing comma before end of object: line 39 column 1
```

## The bounds

These are conditioning guards, not statements about realistic projects. You will normally
never meet them, but they explain the error if you do.

| Resource | Limit |
| --- | ---: |
| Scenario JSON | 1 MB |
| Time-series CSV | 25 MB |
| One field of the CSV | 131,072 characters |
| Request to the API, with both files | 26 MB |
| Intervals | 100,000 |
| Interval duration | 24 hours |
| Power | 1,000,000,000 kW |
| Stored energy | 1,000,000,000,000 kWh |
| Absolute price and degradation cost | 1,000,000 EUR/MWh |
| Monetary inputs | 1,000,000,000,000,000 EUR |
| Project life | 1 to 100 years |
| Annualization factor | greater than 0, at most 1,000,000 |
| Default solve time | 60 seconds per phase |

A 100,002-row CSV is refused by the reader before any solve is attempted:

```text
error: CSV exceeds the 100000-row limit
```

Accepting a file is not a promise of solving it inside the time limit — see
[benchmarks](../benchmarks.md) and [solver status](24-solver-status.md).

## Validating before you solve

`pv-bess validate` reads and checks both files without solving anything. It is fast, and
it prints the two provenance hashes:

```bash
pv-bess validate --scenario sample-data/scenario.json
```

```json
{
  "analysis_input_sha256": "e0894bcdc5efd26bf1e8dbe64f759f053b68bba6471491cd5be61ec593288749",
  "dispatch_input_sha256": "cc799fc8bd305c7638c331d3edeff725779797d2e0e69706f5d967438fc004c7",
  "interval_count": 24,
  "interval_hours": 1.0,
  "scenario": "Synthetic 5 MW PV plus 5 MW / 20 MWh BESS",
  "status": "valid",
  "warnings": []
}
```

Read `interval_count` and `interval_hours` every time. They are the cheapest possible check
that the file you imported is the file you meant to import: a truncated CSV or a
misinterpreted timestamp column shows up here instantly.

Read `warnings` too. It is empty here, and an empty array is a positive statement that the
assumptions were checked. When it is not empty it names an input that is inside its
validated range but probably mistyped — see the discount rate below.

## Two things `status: valid` does not mean

`status: valid` means the files are well-formed, every value is within its domain, and
every refusal that is decidable from the inputs alone — including the financial layer's —
has been checked. It does **not** mean the solve will finish, and it does not mean the
values are sensible. Validation declares the first in its own output and warns about the
second, but can refuse neither.

### The solve itself, which validate names rather than proves

A refusal that depends on the inputs alone is checked at validation time: a
`terminal_soc_fraction` different from `initial_soc_fraction`, or a fade projection whose
calendar component alone breaches `minimum_capacity_fraction` — decidable whatever the
cycling fade is, since cycling only adds to it — is refused by `validate` with the same
message the run would produce, and the run surfaces refuse it before paying for a solve. What remains genuinely undecidable without solving is listed by `validate` itself,
in the `not_provable_without_solving` array of its output: the solver may stop at its
per-phase time limit without a schedule or without a proof, it may fail numerically, every returned dispatch is re-validated
against the model's invariants and refused if it violates them, and — only when
`cycling_fade_fraction_per_efc` is above zero — the capacity-fade floor depends on the
solved dispatch's cycling. Each entry names a class of failure that only the solve can
rule out; none of them is a property of the scenario file.

### A discount rate entered as a percentage

`discount_rate_fraction` is a fraction, and its accepted range is `[-0.95, 10]`. The value
`8`, meaning someone typed "8%" as `8`, is inside that range. It validates, it solves, and
it changes the answer by orders of magnitude:

| Figure | `discount_rate_fraction: 0.08` | `discount_rate_fraction: 8` |
| --- | ---: | ---: |
| NPV | EUR -3,818,737.08 | EUR -4,977,736.86 |
| LCOS | EUR 265.97/MWh | EUR 12,760.90/MWh |
| IRR | -0.1125 | -0.1125 |

The run is no longer silent. Any rate above `1.0` produces a warning that names the value
and how the model read it:

```text
warning: discount_rate_fraction is 8, which the model read as 800% per year; a value
above 1.0 is usually a percentage entered as a fraction, and 8% would be 0.08. NPV,
discounted payback, and LCOS use 800%.
```

`pv-bess validate` reports the same text in its `warnings` array, so you see it before
paying for a solve. After a run, it appears in `summary.json` under
`financial_summary.warnings` and in the API response, so it travels with the result rather
than only with the terminal you ran it in.

It is a warning and not a rejection, because a rate above 100% is occasionally intended and
refusing it would be wrong. The number is still calculated at the rate you gave.

If you meet an old result with no warning, the tell is that **IRR is unchanged** — IRR does
not depend on the discount rate — while NPV and LCOS move by orders of magnitude. If a
scenario's LCOS looks absurd and its IRR looks ordinary, check the discount rate first.

The same fraction-versus-percentage trap exists for `annual_benefit_degradation_fraction`
and `annual_opex_escalation_fraction`. `annual_benefit_degradation_fraction` has a `[0, 1)`
range that rejects a value of `1` outright. `annual_opex_escalation_fraction: 1` — "1%" typed
as `1` — is inside its `[-0.95, 1]` range and means 100% OPEX escalation per year; that one
is now warned about the same way, on any value above `0.25` (25% a year), which is already
beyond any plausible sustained escalation of a fixed operating-cost line. The warning names
the value and how it was read, and travels on the same `warnings` channel as the discount
rate, so both can appear together when both are mistyped.

## Practical habits

1. Validate before every run, and read `interval_count`, `interval_hours`, and `warnings`.
2. Keep the JSON and CSV together, and version them together.
3. Record the dispatch hash with any result you circulate.
4. Check `discount_rate_fraction < 1` by eye anyway. The warning covers it, but the same
   fraction-versus-percentage habit is what produces the other rate mistakes.
5. Keep `terminal_soc_fraction` equal to `initial_soc_fraction`, or omit it entirely and
   let the default do it.
