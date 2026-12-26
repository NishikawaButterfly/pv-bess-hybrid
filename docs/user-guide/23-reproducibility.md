# 23. Reproducibility

A result is reproducible when someone else, later, can get the same numbers and prove it.
This chapter separates what the software fixes for you from what you must fix yourself.

## The two hashes

Every run records two SHA-256 values over a canonical serialization of its inputs.

| Hash | Covers |
| --- | --- |
| `dispatch_input_sha256` | Dataset metadata, battery (excluding fade), grid, and every interval's timestamp, PV, and price |
| `analysis_input_sha256` | All of the above **plus** every financial assumption, plus the fade parameters when non-zero |

Both appear in `summary.json`, on every row of `dispatch.csv`, in the API response, in the
workbook, and in `pv-bess validate` output. Two runs with the same dispatch hash solved the
same optimisation problem.

The split is useful. Change `discount_rate_fraction` and the dispatch hash is unchanged
while the analysis hash moves — a signal that the schedule is the same and only the
financial layer differs. The same holds for the fade parameters.

The dataset metadata change no number either, and they are in the hash on purpose: they say
which data the numbers are. The name of the scenario is a label, and it is in neither hash.

### Hashes of version 0.1.0

Version 0.1.0 hashed the name of the scenario too, so the same inputs have other hashes
there. Compare hashes only between results of the same version, or run the old scenario
again. `model_version` tells them apart: `dispatch-milp-1.0` is version 0.1.0.

## What fixes a result

Run the sample twice into different directories, and `dispatch.csv` is **byte-identical**
while `summary.json` differs in exactly one field: `generated_at_utc`. That is the whole of
the software's non-determinism.

So a result is fixed by:

**The values in the scenario JSON and the CSV.** The hash is over the values that were read,
in a fixed order and notation, and not over the bytes of the files. So a reordered JSON key,
another line ending in the CSV, or `1.50` in place of `1.5` leaves both hashes as they are,
and so does a new scenario `name`. A change of any value that the calculation uses changes
one of them.

**The solver stack.** SciPy's version and the HiGHS backend version are recorded in
`summary.json` and returned by `/health`. A different HiGHS build can select a different
optimal vertex when several are tied.

**NumPy and its BLAS.** `summary.json` and `sensitivity.json` have `numpy_version`,
`numpy_blas_name`, and `numpy_blas_version` in their `solver` block. The BLAS is the library
that NumPy was built with for its products. It can change with a patch release of NumPy, and
another BLAS can add the same numbers in another order, which moves the last digits. The
figures of a result have [six decimals](12-reading-the-schedule.md#six-decimals), so such a
difference reaches the files only where it changes a rounding. The three values are what
`numpy.show_config()` reports, and `null` where it does not say.

**The model version.** `dispatch-milp-1.2` identifies the formulation. Since `1.1` there can be a
fee on energy from the grid and a limit on the cycles of the battery; without them, the problem
and its hash are those of `1.1`. Since `1.0`, PV is no longer curtailed at a price of zero when
the grid can take it, and a different schedule can win among those that tie.

**The refinement phase.** This is the underappreciated one. A MILP often has many schedules
achieving the same optimal value — the battery could take the same energy from different
hours. The second solve minimises battery throughput subject to the economic optimum,
which collapses most of that ambiguity to a single answer. Without it, two runs could
report different schedules with identical economics.

## What does not fix a result

**`--mip-gap` and `--time-limit` are not hashed.** They are stopping criteria, not inputs.
Raising the gap to 0.1 on the sample produced a byte-identical `dispatch.csv`; the only
difference in `summary.json` was the recorded `requested_relative_mip_gap` itself.

That is a convenience and a trap. Two runs with the same dispatch hash *should* produce the
same schedule, but on a scenario where a loose gap stops the solver early, they might not.
The guard is `achieved_relative_mip_gap`, recorded per phase: if it reads 0.0, the solve was
proved optimal and the gap setting did not matter.

A phase that stops at its time limit is the other exception. How far the solver gets in that
time depends on the machine, so the same inputs can give another schedule elsewhere. Such a
run is easy to recognise: one of its phases has a `status` other than `optimal`, and the
result carries a warning.

**`generated_at_utc` is not part of anything.** It records when a file was written and
nothing else.

**The output directory is not recorded.** Nothing in a result names the scenario file that
produced it, or where it was run.

## What would change a result

In descending order of likelihood:

| Change | Dispatch hash | Result |
| --- | --- | --- |
| Any input value | changes | changes |
| Scenario `name` | unchanged | unchanged |
| Dataset metadata text | changes | unchanged |
| Financial assumptions | unchanged | financials change |
| Fade parameters | unchanged | financials change |
| SciPy or HiGHS version | unchanged | may change among tied optima |
| NumPy or BLAS version | unchanged | may change in the last digits |
| `--mip-gap`, `--time-limit` | unchanged | should not change; verify that both phases are `optimal`, and the achieved gap |
| Platform, CPU, thread count | unchanged | may change among tied optima |

The rows where the hash is unchanged but the result can move are the ones worth guarding
against. The versions recorded alongside the hash say which of them can apply.

## The published anchors

The repository publishes expected values for both fixtures, and reproducing them is the
fastest way to validate an installation.

| Fixture | Dispatch hash | Analysis hash |
| --- | --- | --- |
| 24-hour sample | `cc799fc8…8fc004c7` | `e0894bcd…93288749` |
| 744-hour month | `a22b0bd8…308e286f` | `3b1b8510…7d3e0ea5` |

Both reproduced exactly on the guide's environment (SciPy 1.18.1, HiGHS 1.12.0), together
with the documented KPIs: 40.2 MWh PV, 1.6 MWh baseline curtailment, EUR 764.525 incremental
value, 0.45 equivalent full cycles, EUR -3,818,737.08 NPV, and EUR 265.97/MWh LCOS.

Note that the published anchors were originally recorded against SciPy 1.15.2 with HiGHS
1.8.0 and still hold on a much newer stack. That is meaningful evidence of stability, not a
guarantee.

## What to record with a result

The minimum for a number you expect to defend:

1. Both hashes.
2. The `solver` block from `summary.json` — the versions of the interface, the backend, NumPy
   and its BLAS, both phase statuses, and both achieved MIP gaps.
3. `model_version` and `schema_version`.
4. The scenario file and its CSV, archived together.
5. The `annualization_factor` and what period it scales, in words.

Points 4 and 5 are the ones people skip. A hash proves two runs used the same inputs; it
cannot tell you what those inputs were. `summary.json` and `dispatch.csv` together can: the
[`inputs` block](22-exporting-results.md#the-inputs-travel-with-the-results) and the
schedule are enough to repeat the run. A summary of version 0.1.0 has no such block, and
without its scenario file its hash is only a fingerprint of something you no longer have.

## Reproducing someone else's run

1. Get the scenario JSON and CSV.
2. `pv-bess validate` and compare both hashes against the original. If they differ, the
   files differ — stop and find out how.
3. Compare your `/health` or `summary.json` solver block against theirs.
4. Run, and compare `dispatch.csv` byte for byte.

If the hashes match, the solver versions match, and the dispatch differs, you have found
something worth reporting.
