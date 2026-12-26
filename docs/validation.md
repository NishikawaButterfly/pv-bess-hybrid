# Validation evidence

## Strategy

The test suite verifies analytical outcomes, input failure paths, post-solve physical invariants, finance reconciliation, provenance matching, path confinement, output overwrite protection, and a complete public sample run.

## Independent fixtures

| Fixture | Expected result |
| --- | --- |
| Flat positive price | all available PV below the grid limit exports directly; battery remains idle |
| Asymmetric efficiency | 1,000 kW charged for one hour at 80% followed by discharge at 90% returns 720 kWh AC and restores terminal SOC |
| Grid arbitrage | with unit efficiencies, 1 MWh bought at EUR 10/MWh and sold at EUR 100/MWh produces EUR 90 |
| Terminal SOC | initial stored energy cannot be sold unless an energy source restores the terminal target |
| Negative prices | PV may curtail instead of accepting negative export value |
| Prices of zero | PV exports up to the grid limit; the rest is curtailed, and the battery is not used only to save it |
| 30-minute intervals | 1,000 kW changes energy by 500 kWh before efficiency adjustments |
| NPV | `[-100, 60, 60]` at 10% reconciles to the direct discounted-cash-flow equation |
| IRR | `[-100, 60, 60]` reconciles to the positive quadratic root; multiple-sign-change cash flows return no IRR |

Seeded random scenarios assert energy allocation, SOC bounds, terminal SOC, grid limits, and exclusivity without depending on a particular optimal binary pattern.

## Public sample anchor

The committed sample produces:

| Evidence | Expected value |
| --- | ---: |
| Dispatch input SHA-256 | `cc799fc8bd305c7638c331d3edeff725779797d2e0e69706f5d967438fc004c7` |
| Complete analysis SHA-256 | `e0894bcdc5efd26bf1e8dbe64f759f053b68bba6471491cd5be61ec593288749` |
| PV energy | 40.2 MWh |
| Baseline curtailment | 1.6 MWh |
| Optimized curtailment | 0 MWh |
| Incremental operating value | EUR 764.525 per modeled day |
| Equivalent full cycles | 0.45 |
| 15-year NPV | EUR -3,818,737.08 |
| LCOS | EUR 265.97/MWh |

The negative sample NPV is intentional evidence that the software reports the configured assumptions instead of forcing a favorable investment conclusion. The fixture is synthetic and its 365x annualization is only a calculation demonstration.

These figures were first published with SciPy 1.15.2 and HiGHS 1.8.0. SciPy 1.18.1 and HiGHS 1.12.0 give the same.

## The files themselves

`tests/golden/` has the files that the command line writes for the bundled samples: the run of the day and the summary of the month, the bundled sensitivity, and the comparison of the two runs. The suite writes them again and requires the same bytes, on Linux and on Windows. The moment of the run, the versions of the libraries, and what the solver says of its own phases are left out. A change that is meant to alter a file renews them with `python -m tests.golden_files`, so the difference can be read in the change itself.

## Monthly sample anchor

The synthetic 744-hour fixture in `sample-data/monthly/` is anchored the same way. CI regenerates the CSV from `tools/make_synthetic_year.py` (seed 2026, March slice) and requires byte equality, verifies both fixture hashes, and solves a one-week slice and the full month. The expected values are asserted in `tests/test_monthly_sample.py`. `tests/test_linear_proof.py` solves the full synthetic year, with and without grid charging, and requires a proof of both phases inside the default time limit. Measured runtimes per horizon are published in [benchmarks](benchmarks.md).

## Numerical tolerances

- flow values within `1e-6 kW` of zero are normalized to zero;
- interval energy-balance and SOC residuals must be within `1e-4 kWh`;
- tests use analytical tolerances appropriate to each expected value;
- achieved MIP gap is persisted with each result.

## Commands

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

CI additionally requires Ruff formatting/linting, strict mypy, branch coverage, package build, and runtime dependency audit.

## What is still missing

Nobody outside the project has reviewed the equations, the sign conventions, and the treatment of the LCOS. Every figure on this page comes from the project's own tests and calculations.

Each release since 0.2.0 has a list of its dependencies, checksums, and signatures, and comes from a commit whose CI passed on Python 3.12 and 3.13: see [releases](releases.md). A run of 8,760 intervals, with its hardware, times, gap, and versions, is in [benchmarks](benchmarks.md).
