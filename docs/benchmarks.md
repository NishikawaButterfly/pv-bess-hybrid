# Solver benchmarks

This page says how long the optimizer takes for up to a full year, and what it proves in that time. `tools/benchmark_dispatch.py` prints the results.

## Results

| Intervals | Case | Solves | Wall clock | CPU time | Economic phase | Refinement phase |
| ---: | --- | ---: | ---: | ---: | --- | --- |
| 24 | PV only | 2 + 0 | 0.03 s | 0.03 s | optimal | optimal |
| 24 | Grid charging | 2 + 0 | 0.02 s | 0.02 s | optimal | optimal |
| 24 | Paid to burn | 2 + 2 | 0.73 s | 0.73 s | optimal | optimal |
| 168 | PV only | 2 + 0 | 0.15 s | 0.06 s | optimal | optimal |
| 168 | Grid charging | 2 + 0 | 0.10 s | 0.09 s | optimal | optimal |
| 168 | Paid to burn | 2 + 2 | 2.42 s | 2.42 s | optimal | optimal |
| 744 | PV only | 2 + 0 | 0.37 s | 0.36 s | optimal | optimal |
| 744 | Grid charging | 2 + 0 | 0.46 s | 0.47 s | optimal | optimal |
| 744 | Paid to burn | 2 + 2 | 62.83 s | 58.12 s | optimal | feasible, gap 0.00017 |
| 2,190 | PV only | 2 + 0 | 1.49 s | 1.05 s | optimal | optimal |
| 2,190 | Grid charging | 2 + 0 | 2.11 s | 1.66 s | optimal | optimal |
| 2,190 | Paid to burn | 2 + 2 | 82.52 s | 73.92 s | optimal | feasible, gap 0.046 |
| 4,380 | PV only | 3 + 0 | 6.06 s | 3.77 s | optimal | optimal |
| 4,380 | Grid charging | 3 + 0 | 8.36 s | 5.12 s | optimal | optimal |
| 4,380 | Paid to burn | 2 + 2 | 118.34 s | 107.95 s | optimal | feasible, gap 0.049 |
| 8,760 | PV only | 3 + 0 | 9.87 s | 8.33 s | optimal | optimal |
| 8,760 | Grid charging | 3 + 0 | 13.71 s | 12.33 s | optimal | optimal |
| 8,760 | Paid to burn | 2 + 1 | 64.57 s | 88.22 s | feasible, gap 0.012 | optimal |
| 35,040 | PV only | 3 + 0 | 47.46 s | 43.50 s | optimal | optimal |
| 35,040 | Grid charging | 2 + 0 | 56.91 s | 50.08 s | optimal | optimal |
| 35,040 | Paid to burn | 2 + 1 | 96.64 s | 127.16 s | feasible, gap 0.015 | optimal |

"Solves" counts the linear solves and the integer ones of both phases. The time limit was the default, 60 seconds per phase.

There are three cases:

- **PV only**: the battery charges from the PV alone, as in the monthly sample.
- **Grid charging**: the battery can also charge from the grid, up to the export limit.
- **Paid to burn**: with grid charging, and a price of EUR -200/MWh from 10:00 to 16:00 on one day in ten. This is a stress test and not a market.

## What the results say

- **A full year takes seconds, with a proof of both phases.** That is so with and without grid charging: about ten seconds for 8,760 hours, and about 50 for the 35,040 quarter hours of the year.
- **A linear solve is enough, unless it pays to lose energy.** [Methodology](methodology.md#how-each-phase-is-solved) says why it is a proof.
- **Where it pays to lose energy, an integer solve decides, and it can reach the time limit.** The plant has to be paid to import, at a price below EUR -122/MWh for this battery, for longer than the battery takes to fill. The result then has a schedule, a warning, and how far from the best the schedule can be. In the stress test, the operating value is within 1.2% of the best one for the 8,760 hours, and within 1.5% for the 35,040 quarter hours.

Version 0.1.0 used integer solves alone. On this computer it took 191 seconds for the year at best, and a repeat of the same run found no schedule in the second phase in 1,200 seconds.

## Memory

| Intervals | Case | Peak memory of the process |
| ---: | --- | ---: |
| 744 | PV only | 100 MiB |
| 744 | Paid to burn | 150 MiB |
| 2,190 | Paid to burn | 230 MiB |
| 4,380 | Paid to burn | 367 MiB |
| 8,760 | PV only | 194 MiB |
| 8,760 | Grid charging | 224 MiB |
| 8,760 | Paid to burn | 1,066 MiB |
| 35,040 | PV only | 496 MiB |
| 35,040 | Paid to burn | 1,456 MiB |

Each row is a process of its own, on Linux with one processor and Python 3.13.18. The versions of the libraries are those below. An integer solve takes far more than a linear one. How much depends on how far its search gets in the time limit, so another computer gives another figure.

## Environment

The table of results comes from this computer:

| Component | Value |
| --- | --- |
| CPU | 7th-generation Intel Core i5 class, 2 cores / 4 threads, 2.5 GHz |
| Memory | 8 GB |
| Operating system | Windows 10, 64-bit |
| Python | 3.13.3 |
| NumPy / SciPy | 2.5.5 / 1.18.1 |
| HiGHS backend | 1.12.0 |
| Model version | `dispatch-milp-1.1` |
| Requested relative MIP gap | `1e-8`, presolve enabled |

The computer had other work during these runs, so CPU time says more than the wall clock. An integer solve can use several threads, and its CPU time can then exceed the wall clock.

## Method

All horizons come from the deterministic synthetic year that `tools/make_synthetic_year.py` produces with seed 2026. The plant is that of `sample-data/monthly/scenario.json`. Shorter horizons are the first N hours of the year. The 35,040 intervals are the same year with each hour split in four, each with the PV power and the price of the hour. A time includes the construction of the problem and the checks of the result, and not the start of Python.

The committed large fixture is the 744-hour month in `sample-data/monthly/`. CI solves it, and also the full year with and without grid charging (`tests/test_linear_proof.py`).

## Reproduction

```bash
python tools/benchmark_dispatch.py
python tools/benchmark_dispatch.py --hours 8760 --quarter-hours
taskset -c 0 python tools/benchmark_dispatch.py --hours 8760 --case "Paid to burn"
```

The last command measures the memory of one case, on Linux.

Committed monthly fixture (hashes are also asserted by the test suite):

| Evidence | Value |
| --- | --- |
| Dispatch input SHA-256 | `a22b0bd8c8d534a076436f74756ebb6f64770211fab7498571563780308e286f` |
| Complete analysis SHA-256 | `3b1b8510f8fcc219aff605b29239a74a6b7d67865c166f1b3ddd4d307d3e0ea5` |

The full year as a scenario of its own: generate the year CSV, copy `sample-data/monthly/scenario.json` next to it, and change only `time_series_csv` to the generated file and `annualization_factor` to 1. `pv-bess validate` then reports dispatch input SHA-256 `125b59915a966cf92c47e9c277e5136bf4c6553743aca9053652140226593876` for 8,760 intervals.

```bash
python tools/make_synthetic_year.py --seed 2026 --output year.csv
pv-bess validate --scenario scenario.json
pv-bess run --scenario scenario.json --output results/annual
```
