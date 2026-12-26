# 24. Solver status and what each means

Every run solves the scenario **twice**, and `summary.json` records both phases separately
under `solver.phases`. Understanding the two-phase structure explains most of what you will
see when a run misbehaves.

## The two phases

**Economic phase.** Maximises operating value — market value less the import fee and the
degradation reserve.
Its objective is reported as a minimised negative, so the sample's `-2664.625` means
EUR 2,664.625 of operating value.

**Refinement phase.** Holds the operating value at the first phase's optimum and minimises
battery throughput. Its objective is in MWh-equivalent throughput: the sample's `18.375`.

The second phase exists because there are usually many schedules achieving the same
optimal value. Without it, the model could report a schedule that cycles the battery for no
gain, and two identical runs could report different schedules. It is what makes the output
[reproducible](23-reproducibility.md).

Each phase starts with a linear solve, which takes seconds even for a full year. That proves
the schedule, unless it pays to lose energy: at very negative prices, with grid charging and a
full battery. Then an integer solve decides, and it can take long.
[Methodology](../methodology.md#how-each-phase-is-solved) says why the linear solve is a proof.

**A result is published when the economic phase returns a schedule** and the post-solve
invariants pass. The refinement can only improve on it. The economic schedule already meets
every constraint of the second solve, so it stands in when that solve gives nothing better.
The `status` of each phase says what was proved.

## Reading a phase block

```json
"economic": {
  "status": "optimal",
  "status_code": 0,
  "message": "Optimization terminated successfully. (HiGHS Status 7: Optimal)",
  "achieved_relative_mip_gap": 0.0,
  "objective_value": -2664.625,
  "objective_unit": "EUR minimized (negative operating value)"
}
```

| Field | What to check |
| --- | --- |
| `status` | **Read this first.** What the phase proved: see the next table |
| `status_code` | The solver's own code: `0` for a proof, `1` for a stop at the time limit |
| `message` | The verbatim SciPy/HiGHS message; when a refined schedule was not used, the reason comes before it |
| `achieved_relative_mip_gap` | How far from the optimum the schedule can still be, in what the phase minimizes. For the refinement that is throughput plus a hundredth of the curtailed energy. `0.0` means proved optimal, `null` that the solver gave no bound |
| `objective_value` | Always that of the schedule in the result. Economic: negative operating value. Refinement: MWh throughput |

| `status` | Meaning | What you have |
| --- | --- | --- |
| `optimal` | The solver proved the schedule within the requested gap | The best schedule, to within the achieved gap |
| `feasible` | It stopped at its time limit with a schedule | Economic phase: the operating value could be higher by up to the gap. Refinement: the same value may be possible with less throughput, by up to the gap |
| `no_solution` | Only the refinement: it gave no schedule that could be used | The economic schedule. Its value stands, and nothing is known about how much less throughput would do |

Anything other than two `optimal` phases is also a warning: on the terminal, in
`financial_summary.warnings`, in the workbook and on the web page.

A gap of `0.0` in both phases means the solver proved optimality and your `--mip-gap`
setting was irrelevant. A non-zero value means the solver stopped at a proved bound rather
than a proved optimum, and the reported schedule may not be the best one.

Small non-zero gaps are normal floating-point residue rather than a real optimality gap.
In refinement, the bundled day reported `1.9334496211159188e-16` and the bundled month
`1.1222896304268438e-13`. Both are numerically zero. A gap of `1e-3` would be a different
matter.

## A phase that stops early

The time limit applies **per phase**, so the worst case is twice what you set.

A phase that needs an integer solve can run out of time, and it is usually the *refinement*
that does. The published [benchmarks](../benchmarks.md) have such a plant: it charges from
the grid, and the price is EUR -200/MWh for six hours on one day in ten. For a month of it,
the economic phase is proved and the refinement is not. Such a run ends with exit code 0,
both artifacts and a warning:

```text
warning: the refinement phase stopped at its time limit: the operating value is that of the
economic phase, but battery throughput was not minimized, and the same value may be possible
with up to 3.28% less.
```

The operating value is not affected. What depends on how much the battery works may be:
equivalent full cycles, LCOS, and a projection with cycling fade. If you quote any of those,
give the refinement more time.

An *economic* phase that stops early is a weaker result, because the money itself is not
settled. The warning says how much higher the operating value could be.

A refined schedule is checked before it is used. If it moves the operating value by more
than EUR 1e-6, which points to very large or very small coefficients, the economic schedule
is kept and the `message` of the phase says by how much it moved.

## The failure statuses

Of the two phases, only the economic one can fail a run. A failed solve raises, and the run
exits 1 with no artifacts written.

### Infeasible, or a solve error

```text
error: dispatch optimization failed with status 2: The problem is infeasible. (HiGHS Status 8:
model_status is Infeasible; primal_status is None); a schedule exists, so the solver failed on
the numbers: check the inputs for a value that is far too large or too small
```

This is a failure of the solver, not a statement about your scenario. The only scenario without
a schedule is one whose battery cannot reach its terminal SOC, and that is refused before the
solve, with the reason. Status 4, `Solve error`, is the same kind of failure and gives the same
advice. [Chapter 25](25-infeasibilities.md) has both cases.

### Time limit reached without a schedule

```text
error: dispatch optimization failed with status 1: Time limit reached.
(HiGHS Status 13: model_status is Time limit reached; primal_status is None)
```

Reproduced by giving the 744-hour month a `--time-limit` of 0.01 seconds. The economic phase
had not found any schedule by then, so there is nothing to publish.

### Post-solve invariant failures

Before publication the result is re-checked against physics, and any of these raises:

```text
optimized dispatch contains a negative flow
optimized SOC states are not continuous
optimized PV allocation does not conserve energy
optimized dispatch exceeds the grid export limit
optimized dispatch exceeds the grid import limit
optimized dispatch exceeds battery charge power
optimized dispatch exceeds battery discharge power
battery charges and discharges simultaneously
grid import and export occur simultaneously
optimized SOC transition does not conserve energy
optimized SOC leaves the operating window
optimized dispatch misses the terminal SOC target
optimized dispatch fails global energy conservation
```

None of these should ever appear. The solver's output is treated as untrusted and
recomputed against the domain rules, so any of these messages means the solver returned
something physically wrong. Report it with the scenario attached.

## What is not a solver failure

**Financial-layer rejections.** These are refused before any solve whenever they are
decidable from the inputs alone — the terminal-SOC equality always is, and the fade floor
is whenever the calendar component alone breaches it, whatever the cycling value:

```text
error: financial evaluation requires terminal SOC to equal initial SOC; inventory
valuation is not implemented

error: the fade parameters drive the year-5 capacity fraction to 0.84, below the validated
minimum_capacity_fraction of 0.85; reduce the fade parameters or shorten project_life_years
```

The fade-floor message still arrives after the solve in one case: a nonzero
`cycling_fade_fraction_per_efc` whose calendar component does not breach the floor on its
own. The breach then depends on the solved dispatch's cycling, which is why `validate`
lists that case in `not_provable_without_solving` instead of checking it. When the
calendar component alone breaches and there is cycling fade as well, the refusal says that its
year is the latest one. With cycling the battery can fall below the floor earlier, so leave
some margin if you shorten `project_life_years`:

```text
error: calendar fade alone drives the year-8 capacity fraction to 0.51, below the validated
minimum_capacity_fraction of 0.55; cycling fade adds to it, so the battery falls below it in
that year or earlier; reduce the fade parameters or shorten project_life_years
```

**Option validation.** Rejected before any solve:

```text
error: time_limit_seconds must be finite and greater than zero
error: relative_mip_gap must be in [0, 1)
```

## Practical timing

Measured on the guide's reference machine, wall clock including interpreter start-up:

| Scenario | Intervals | Wall clock |
| --- | ---: | ---: |
| Sample day | 24 | 3.3 s |
| Synthetic month | 744 | 2.7 s |
| Sensitivity, 11 rows over 24 intervals (7 solves; financial rows share the base solve) | 168 solved | 2.1 s |

The published [benchmarks](../benchmarks.md) give the shape beyond that, without the start-up:
about 2 s at a quarter, 4 s at half a year and 7 s at a full year.

**Practical advice for long horizons:** start with the default 60 s and read the status of
both phases. If only the refinement stopped early, the operating value already stands. More
time narrows the gap of an integer solve, but may not close it.
