# 25. Common infeasibilities and how to fix the scenario

A scenario is infeasible when no schedule meets every constraint. In this model there is one
way to get there: a terminal SOC that the battery cannot reach. A battery that stands still
while all PV is curtailed meets every other constraint, whatever its power, its efficiency, or
the limits of the grid connection.

## The command line and the API refuse it first

The financial layer needs the terminal SOC to be equal to the initial one. `validate`, `run`,
`sensitivity`, and the API therefore refuse any other value before they solve anything:

```text
error: financial evaluation requires terminal SOC to equal initial SOC; inventory
valuation is not implemented
```

Set the two fractions equal, or omit `terminal_soc_fraction`. A scenario that passes
`validate` always has a schedule. So does every variant of a sensitivity: less capacity,
power, or efficiency can make a result worse, but not infeasible.

## From Python

`optimize_dispatch` accepts a terminal SOC that differs from the initial one. If no schedule
can reach it, the function raises `DispatchOptimizationError`, and the message says how much
energy that needs and what stands in the way. These are the messages for the guide's sample
day with some of its values changed:

| Changed values | Message |
| --- | --- |
| Only the first four hours, before sunrise; `terminal_soc_fraction` 0.9 | `no schedule ends at terminal_soc_fraction = 0.9: it needs 8,000 kWh more in the battery than at the start, and the PV of the horizon can add 0 kWh at most` |
| `initial_soc_fraction` 0.2, `terminal_soc_fraction` 0.95, `max_charge_power_kw` 400 | `no schedule ends at terminal_soc_fraction = 0.95: it needs 15,000 kWh more in the battery than at the start, and max_charge_power_kw = 400 lets the battery add 4,704 kWh at most` |
| `initial_soc_fraction` 0.9, `terminal_soc_fraction` 0.2, `export_limit_kw` 500 | `no schedule ends at terminal_soc_fraction = 0.2: it needs 14,000 kWh less in the battery than at the start, and export_limit_kw = 500 lets it give 12,500 kWh at most` |
| `initial_soc_fraction` 0.9, `terminal_soc_fraction` 0.2, `max_equivalent_full_cycles_per_year` 200 | `no schedule ends at terminal_soc_fraction = 0.2: it needs 14,000 kWh less in the battery than at the start, and max_equivalent_full_cycles_per_year = 200 lets it give 10,958.9 kWh at most` |

All the energy is DC energy in the battery: what is charged counts after the charging losses,
and what is given counts before the discharging losses.

A longer horizon helps against every one of these. Otherwise change the value that the message
names, or, if it is the PV that is short, allow grid charging if the project permits it.

This refusal needs no solve. A battery that charges, or discharges, as much as it can in every
interval goes as far as any schedule can, so a sum over the horizon settles the question.

## When the solver itself says infeasible

```text
error: dispatch optimization failed with status 2: The problem is infeasible. (HiGHS Status 8:
model_status is Infeasible; primal_status is None); a schedule exists, so the solver failed on
the numbers: check the inputs for a value that is far too large or too small
```

By then the terminal SOC is known to be within reach, so the constraints are not the cause.
The solver works with a limited number of digits, and it can also stop with status 4, `Solve
error`, and the same advice. Over the API both arrive as a 422.

It takes sizes that no plant has. In about 4,600 solves with random sizes, from 0.000001 to
1,000,000,000,000 kWh, 19 failed, every one with a battery above 30,000,000,000 kWh. The message
above is from one of them. Look for a wrong unit first.

## Failures that are not infeasibility

```text
error: the fade parameters drive the year-5 capacity fraction to 0.84, below the validated
minimum_capacity_fraction of 0.85; reduce the fade parameters or shorten project_life_years
```

This comes before the solve when calendar fade alone goes below the floor. It names the year,
the value, and the two ways out. With a nonzero `cycling_fade_fraction_per_efc` it can still
arrive after the solve, because the fade rate then depends on how hard the solved dispatch
cycles the battery. [Chapter 24](24-solver-status.md#what-is-not-a-solver-failure) has both
texts.

```text
error: dispatch optimization failed with status 1: Time limit reached.
```

The problem may be perfectly feasible; the solver ran out of time. Different status, and a
completely different remedy — see [chapter 24](24-solver-status.md).
