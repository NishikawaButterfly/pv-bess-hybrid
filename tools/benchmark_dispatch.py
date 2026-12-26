"""Time the optimizer on the synthetic year and print the results of docs/benchmarks.md.

    python tools/benchmark_dispatch.py
    python tools/benchmark_dispatch.py --hours 24 744 --time-limit 10
    python tools/benchmark_dispatch.py --hours 8760 --quarter-hours
    python tools/benchmark_dispatch.py --hours 8760 --case "Paid to burn"

Each horizon is the first N hours of the year that ``make_synthetic_year.py`` writes
for seed 2026, with the plant of ``sample-data/monthly/scenario.json``. It runs in
three cases:

- PV only: the battery charges from the PV alone, as in the monthly sample;
- grid charging: it can also charge from the grid, up to the export limit;
- paid to burn: with grid charging, and EUR -200 per MWh from 10:00 to 16:00 on the
  first day of every ten. The battery is full before those six hours end, and then
  losing energy pays. The linear solve is not enough there, and the integer one decides.

CPU time says more than wall-clock time on a computer that does other work too. The peak
memory is that of the whole process, so ask for one horizon and one case to measure it.
"""

from __future__ import annotations

import argparse
import platform
import sys
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from time import perf_counter, process_time
from typing import Any
from unittest.mock import patch

import numpy as np
import scipy
from make_synthetic_year import HOURS_PER_YEAR, synthetic_year

from pv_bess import dispatch
from pv_bess.io import load_scenario
from pv_bess.models import GridConfig, IntervalInput, Scenario, SolverPhaseMetadata

MONTH = Path(__file__).resolve().parents[1] / "sample-data" / "monthly" / "scenario.json"
HORIZONS = (24, 168, 744, 2_190, 4_380, HOURS_PER_YEAR)
BURNING_PRICE_EUR_PER_MWH = -200.0


def horizon(hours: int) -> Scenario:
    month, _ = load_scenario(MONTH)
    rows = synthetic_year(2026)[:hours]
    return replace(
        month, intervals=tuple(IntervalInput(t, float(pv), float(p)) for t, pv, p in rows)
    )


def in_quarter_hours(scenario: Scenario) -> Scenario:
    """Split each hour in four intervals with the PV power and the price of the hour."""

    return replace(
        scenario,
        intervals=tuple(
            replace(row, timestamp=row.timestamp + timedelta(minutes=minutes))
            for row in scenario.intervals
            for minutes in (0, 15, 30, 45)
        ),
    )


def with_grid_charging(scenario: Scenario) -> Scenario:
    limit = scenario.grid.export_limit_kw
    return replace(
        scenario, grid=GridConfig(limit, import_limit_kw=limit, allow_grid_charging=True)
    )


def paid_to_burn(scenario: Scenario) -> Scenario:
    rows = tuple(
        replace(row, market_price_eur_per_mwh=BURNING_PRICE_EUR_PER_MWH)
        if row.timestamp.timetuple().tm_yday % 10 == 1 and 10 <= row.timestamp.hour < 16
        else row
        for row in scenario.intervals
    )
    return replace(with_grid_charging(scenario), intervals=rows)


CASES = {
    "PV only": lambda scenario: scenario,
    "Grid charging": with_grid_charging,
    "Paid to burn": paid_to_burn,
}


def proof(phase: SolverPhaseMetadata) -> str:
    gap = phase.achieved_relative_mip_gap
    if phase.status == "optimal" or gap is None:
        return phase.status
    return f"{phase.status}, gap {gap:.2g}"


def measure(scenario: Scenario, time_limit_seconds: float) -> str:
    solves = {"linear": 0, "integer": 0}
    solver = dispatch.milp

    def counted(**kwargs: Any) -> Any:
        solves["linear" if kwargs["integrality"] is None else "integer"] += 1
        return solver(**kwargs)

    with patch.object(dispatch, "milp", side_effect=counted):
        wall, cpu = perf_counter(), process_time()
        try:
            result = dispatch.optimize_dispatch(scenario, time_limit_seconds=time_limit_seconds)
            phases = f"{proof(result.economic_phase)} | {proof(result.refinement_phase)}"
        except dispatch.DispatchOptimizationError:
            phases = "no schedule | not run"
        wall, cpu = perf_counter() - wall, process_time() - cpu
    return f"{solves['linear']} + {solves['integer']} | {wall:.2f} s | {cpu:.2f} s | {phases}"


def peak_memory_mib() -> float | None:
    """The peak memory of this process, or None on Windows, where Python cannot tell."""

    try:
        import resource
    except ImportError:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return float(peak) / (1_048_576 if sys.platform == "darwin" else 1_024)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hours", type=int, nargs="+", default=HORIZONS, metavar="N")
    parser.add_argument("--quarter-hours", action="store_true", help="split each hour in four")
    parser.add_argument("--case", choices=CASES, action="append", help="default: all three")
    parser.add_argument("--time-limit", type=float, default=60.0, help="seconds per phase")
    args = parser.parse_args(argv)

    print(
        f"Python {platform.python_version()}, NumPy {np.__version__}, SciPy {scipy.__version__}, "
        f"HiGHS {dispatch._highs_backend_version()}, {dispatch.MODEL_VERSION}, "
        f"time limit {args.time_limit:g} s per phase\n"
    )
    print(
        "| Intervals | Case | Solves | Wall clock | CPU time | Economic phase | Refinement phase |"
    )
    print("| ---: | --- | ---: | ---: | ---: | --- | --- |", flush=True)
    for hours in args.hours:
        scenario = in_quarter_hours(horizon(hours)) if args.quarter_hours else horizon(hours)
        for name in args.case or CASES:
            row = measure(CASES[name](scenario), args.time_limit)
            print(f"| {len(scenario.intervals):,} | {name} | {row} |", flush=True)
    peak = peak_memory_mib()
    if peak is not None:
        print(f"\nPeak memory of this process: {peak:.0f} MiB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
