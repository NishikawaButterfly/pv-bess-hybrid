"""Both phases are proved with a linear solve, unless it pays to burn energy."""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from random import Random
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import numpy as np
from scipy.optimize import LinearConstraint

import pv_bess.dispatch as dispatch_module
from pv_bess.dispatch import optimize_dispatch
from pv_bess.io import load_scenario
from pv_bess.models import DispatchResult, GridConfig, IntervalInput, Scenario
from pv_bess.provenance import scenario_sha256
from tests.helpers import make_scenario
from tests.test_monthly_sample import _load_generator
from tests.test_solver_limits import almost_whole, integer_solves

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "sample-data" / "scenario.json"
MONTH = ROOT / "sample-data" / "monthly" / "scenario.json"
REAL_MILP = dispatch_module.milp


def with_grid_charging(scenario: Scenario) -> Scenario:
    limit = scenario.grid.export_limit_kw
    return replace(
        scenario, grid=GridConfig(limit, import_limit_kw=limit, allow_grid_charging=True)
    )


def is_integer(kwargs: dict[str, Any]) -> bool:
    integrality = kwargs.get("integrality")
    return integrality is not None and bool(np.any(integrality))


def no_integer_solve(*args: object, **kwargs: Any) -> Any:
    """Solve linear problems, and stop every integer one at its time limit."""

    if is_integer(kwargs):
        return SimpleNamespace(success=False, status=1, message="Time limit reached.", x=None)
    return REAL_MILP(*args, **kwargs)


def paid_to_burn() -> Scenario:
    """Two hours at EUR -101 and -100, in which the plant is paid for what it imports.

    Charging and discharging at once would burn 19% of it, so the linear solve does both
    in each hour. The best that a battery can do is to charge 1,000 kW in the first hour
    and give 810 kW back in the second, which earns EUR 101 and costs EUR 81.
    """

    plain = make_scenario([0, 0], [-101, -100])
    return replace(
        plain,
        battery=replace(
            plain.battery,
            charge_efficiency=0.9,
            discharge_efficiency=0.9,
            degradation_cost_eur_per_mwh_dc_discharged=0.0,
        ),
        grid=GridConfig(1_000, import_limit_kw=1_000, allow_grid_charging=True),
    )


class LinearProofTests(unittest.TestCase):
    def assert_proved(self, result: DispatchResult) -> None:
        self.assertEqual(result.economic_phase.status, "optimal")
        self.assertEqual(result.refinement_phase.status, "optimal")
        self.assertEqual(result.warnings, ())

    def test_ordinary_plants_need_no_integer_solve(self) -> None:
        day, _ = load_scenario(SAMPLE)
        month, _ = load_scenario(MONTH)
        cases = {
            "day": (day, 2_664.625),
            "day with grid charging": (with_grid_charging(day), 3_015.771875),
            "month": (month, 42_098.790158),
            "month with grid charging": (with_grid_charging(month), 45_311.754229),
        }
        for name, (scenario, value_eur) in cases.items():
            with (
                self.subTest(name),
                patch.object(dispatch_module, "milp", side_effect=no_integer_solve),
            ):
                result = optimize_dispatch(scenario)

                self.assert_proved(result)
                self.assertAlmostEqual(result.summary.operating_value_eur, value_eur, places=5)

    def test_a_full_year_is_proved_within_the_default_time_limit(self) -> None:
        month, _ = load_scenario(MONTH)
        year = replace(
            month,
            intervals=tuple(
                IntervalInput(timestamp, float(pv_kw), float(price))
                for timestamp, pv_kw, price in _load_generator().synthetic_year(2026)
            ),
        )
        self.assertEqual(len(year.intervals), 8_760)
        benchmarks = (ROOT / "docs" / "benchmarks.md").read_text(encoding="utf-8")
        self.assertIn(scenario_sha256(year), benchmarks)

        cases = {
            "PV only": (year, 436_007.370365),
            "with grid charging": (with_grid_charging(year), 483_732.080392),
        }
        for name, (scenario, value_eur) in cases.items():
            with self.subTest(name):
                result = optimize_dispatch(scenario)

                self.assert_proved(result)
                self.assertAlmostEqual(result.summary.operating_value_eur, value_eur, places=4)

    def assert_burns_what_it_can(self, result: DispatchResult) -> None:
        self.assertAlmostEqual(result.summary.operating_value_eur, 20.0)
        for row in result.intervals:
            self.assertEqual(min(row.grid_charge_kw, row.battery_export_kw), 0)

    def test_a_plant_that_is_paid_to_burn_energy_is_left_to_the_integer_solve(self) -> None:
        integer_solves = 0

        def solve(*args: object, **kwargs: Any) -> Any:
            nonlocal integer_solves
            integer_solves += is_integer(kwargs)
            return REAL_MILP(*args, **kwargs)

        with patch.object(dispatch_module, "milp", side_effect=solve):
            result = optimize_dispatch(paid_to_burn())

        self.assert_proved(result)
        self.assertGreaterEqual(integer_solves, 1)
        self.assert_burns_what_it_can(result)

    def test_a_direction_that_is_almost_whole_leaves_no_flow_in_the_other_one(self) -> None:
        def solve(**kwargs: Any) -> Any:
            solution = REAL_MILP(**kwargs)
            return almost_whole(solution, 2) if is_integer(kwargs) else solution

        with patch.object(dispatch_module, "milp", side_effect=solve):
            result = optimize_dispatch(paid_to_burn())

        self.assert_proved(result)
        self.assert_burns_what_it_can(result)

    def test_settling_the_directions_gets_the_time_of_a_linear_solve_at_least(self) -> None:
        for time_limit_seconds, expected in ((45.0, 15.0), (25.0, 10.0)):
            limits: list[float] = []

            def solve(_limits: list[float] = limits, **kwargs: Any) -> Any:
                _limits.append(kwargs["options"]["time_limit"])
                kwargs["options"] = {**kwargs["options"], "time_limit": 60.0}
                solution = REAL_MILP(**kwargs)
                return almost_whole(solution, 2) if is_integer(kwargs) else solution

            clock = iter(range(0, 10_000, 10))
            with (
                self.subTest(time_limit_seconds),
                patch.object(
                    dispatch_module,
                    "monotonic",
                    side_effect=lambda _clock=clock: float(next(_clock)),
                ),
                patch.object(dispatch_module, "milp", side_effect=solve),
            ):
                optimize_dispatch(paid_to_burn(), time_limit_seconds=time_limit_seconds)

                # The linear solve, the integer one, and the one that settles its directions.
                self.assertEqual(limits[0], time_limit_seconds - 10)
                self.assertEqual(limits[2], expected)

    def test_random_plants_get_what_integer_solves_alone_give(self) -> None:
        random = Random(2026)
        needed_integers = at_the_limit = 0
        for number in range(80):
            count = random.choice([4, 8, 12])
            lowest, highest = random.choice([(10, 150), (-60, 90), (-500, 60), (0, 1)])
            plain = make_scenario(
                [float(random.choice([0, random.randint(0, 3_000)])) for _ in range(count)],
                [float(random.randint(lowest, highest)) for _ in range(count)],
                interval_hours=random.choice([1.0, 0.5, 0.25]),
            )
            limit_kw = random.choice([500.0, 1_000.0, 2_000.0])
            imports = random.choice([True, True, False])
            scenario = replace(
                plain,
                battery=replace(
                    plain.battery,
                    charge_efficiency=random.choice([0.8, 0.9, 1.0]),
                    discharge_efficiency=random.choice([0.8, 0.9, 1.0]),
                    degradation_cost_eur_per_mwh_dc_discharged=random.choice([0.0, 5.0, 20.0]),
                    max_equivalent_full_cycles_per_year=random.choice([None, None, 500.0, 2_000.0]),
                ),
                grid=GridConfig(
                    export_limit_kw=limit_kw,
                    import_limit_kw=limit_kw if imports else 0.0,
                    allow_grid_charging=imports,
                    import_fee_eur_per_mwh=random.choice([None, 5.0, 40.0]),
                ),
            )
            with self.subTest(number):
                with patch.object(dispatch_module, "milp", side_effect=REAL_MILP) as solver:
                    result = optimize_dispatch(scenario)
                needed_integers += any(is_integer(call.kwargs) for call in solver.mock_calls)
                with integer_solves():
                    expected = optimize_dispatch(scenario)

                self.assert_proved(result)
                # What the solver weighed is what the schedule is said to be worth.
                assert result.economic_phase.objective_value is not None
                self.assertAlmostEqual(
                    result.summary.operating_value_eur,
                    -result.economic_phase.objective_value,
                    places=5,
                )
                self.assertAlmostEqual(
                    result.summary.operating_value_eur,
                    expected.summary.operating_value_eur,
                    places=5,
                )
                self.assertAlmostEqual(
                    result.refinement_phase.objective_value,
                    expected.refinement_phase.objective_value,
                    places=4,
                )
                limit_kwh = scenario.battery.discharge_limit_kwh(count * scenario.interval_hours)
                if limit_kwh is not None:
                    cycles = limit_kwh / scenario.battery.energy_capacity_kwh
                    at_the_limit += result.summary.equivalent_full_cycles > cycles - 1e-6
        self.assertGreater(needed_integers, 5)
        self.assertLess(needed_integers, 40)
        self.assertGreater(at_the_limit, 10)

    def test_buying_and_selling_at_once_is_rewritten_as_charging_from_the_pv(self) -> None:
        # The hour at EUR 100 is worth a full charge at EUR 50, from the PV or the grid.
        scenario = make_scenario(
            [800, 0],
            [50, 100],
            grid=GridConfig(2_000, import_limit_kw=2_000, allow_grid_charging=True),
        )
        exact = optimize_dispatch(scenario)

        def buy_and_sell(**kwargs: Any) -> Any:
            solution = no_integer_solve(**kwargs)
            solution.x = solution.x.copy()
            index = dispatch_module._VariableIndex(len(scenario.intervals))
            moved = solution.x[index.at(index.pv_charge, 0)]
            solution.x[index.at(index.pv_charge, 0)] -= moved
            solution.x[index.at(index.grid_charge, 0)] += moved
            solution.x[index.at(index.pv_export, 0)] += moved
            return solution

        with patch.object(dispatch_module, "milp", side_effect=buy_and_sell):
            result = optimize_dispatch(scenario)

        self.assert_proved(result)
        self.assertEqual(result.summary.operating_value_eur, exact.summary.operating_value_eur)
        first = result.intervals[0]
        self.assertAlmostEqual(first.pv_charge_kw, 800)
        self.assertAlmostEqual(first.grid_charge_kw, 200)
        self.assertAlmostEqual(first.pv_export_kw, 0)

    def test_the_economic_schedule_is_kept_if_no_other_is_better(self) -> None:
        # Two hours at EUR 50 tie, and the refinement may return the other one.
        scenario = make_scenario([1_000, 1_000, 0], [50, 50, 100])

        def in_hour(hour: int, **kwargs: Any) -> Any:
            solution = no_integer_solve(**kwargs)
            index = dispatch_module._VariableIndex(len(scenario.intervals))
            weights = np.zeros_like(solution.x)
            weights[index.at(index.pv_charge, hour)] = -1.0
            held = LinearConstraint(kwargs["c"].reshape(1, -1), solution.fun, solution.fun)
            rows = kwargs["constraints"]
            rows = (*rows, held) if isinstance(rows, tuple) else (rows, held)
            solution.x = REAL_MILP(**{**kwargs, "c": weights, "constraints": rows}).x
            return solution

        def other_hour_when_refining(**kwargs: Any) -> Any:
            return in_hour(1 if isinstance(kwargs["constraints"], tuple) else 0, **kwargs)

        with patch.object(dispatch_module, "milp", side_effect=other_hour_when_refining):
            result = optimize_dispatch(scenario)

        self.assert_proved(result)
        self.assertEqual([row.pv_charge_kw for row in result.intervals], [1_000, 0, 0])

    def test_a_wide_gap_does_not_keep_an_economic_schedule_that_uses_the_battery_more(
        self,
    ) -> None:
        plain = make_scenario([500, 500, 500, 500], [50, 100, 50, 50])
        scenario = replace(
            plain,
            battery=replace(plain.battery, degradation_cost_eur_per_mwh_dc_discharged=0.0),
        )
        _, weights = dispatch_module._refinement_objective(
            scenario, dispatch_module._VariableIndex(len(scenario.intervals))
        )

        def busiest_first(**kwargs: Any) -> Any:
            solution = REAL_MILP(**kwargs)
            if not isinstance(kwargs["constraints"], tuple):
                held = LinearConstraint(kwargs["c"].reshape(1, -1), solution.fun, solution.fun)
                rows = (kwargs["constraints"], held)
                integrality = dispatch_module._build_problem(scenario)[1]
                solution.x = REAL_MILP(
                    **{**kwargs, "c": -weights, "constraints": rows, "integrality": integrality}
                ).x
            return solution

        with patch.object(dispatch_module, "milp", side_effect=busiest_first):
            result = optimize_dispatch(scenario, relative_mip_gap=0.9)

        self.assert_proved(result)
        self.assertAlmostEqual(result.refinement_phase.objective_value, 1.0)

    def test_the_two_solves_of_a_phase_share_its_time_limit(self) -> None:
        limits: list[float] = []

        def record(**kwargs: Any) -> Any:
            limits.append(kwargs["options"]["time_limit"])
            if is_integer(kwargs):
                return REAL_MILP(**kwargs)
            return SimpleNamespace(success=False, status=4, message="no proof", x=None)

        def run(time_limit_seconds: float) -> list[float]:
            limits.clear()
            clock = iter(range(0, 10_000, 10))
            with (
                patch.object(dispatch_module, "monotonic", side_effect=lambda: float(next(clock))),
                patch.object(dispatch_module, "milp", side_effect=record),
            ):
                optimize_dispatch(
                    make_scenario([800, 0], [0, 60]), time_limit_seconds=time_limit_seconds
                )
            return limits

        # Ten seconds pass before each solve, so each linear solve seems to take ten. The
        # integer solve leaves ten more. The refinement holds the value in two ways.
        self.assertEqual(run(45.0), [35.0, 15.0, 35.0, 25.0, 5.0])
        # The last solve of the refinement has no time left, which is not a negative limit.
        self.assertEqual(run(35.0)[:4], [25.0, 5.0, 25.0, 15.0])
        self.assertGreater(limits[4], 0.0)
        self.assertLess(limits[4], 0.001)

    def test_the_value_is_held_within_a_band_if_the_solver_refuses_the_exact_one(self) -> None:
        scenario = make_scenario([800, 800, 0], [0, 0, 60])

        def refuse_equality(*args: object, **kwargs: Any) -> Any:
            constraints = kwargs["constraints"]
            if isinstance(constraints, tuple):
                held: LinearConstraint = constraints[-1]
                if np.array_equal(held.lb, held.ub):
                    return SimpleNamespace(success=False, status=2, message="Infeasible.", x=None)
            return no_integer_solve(*args, **kwargs)

        exact = optimize_dispatch(scenario)
        with patch.object(dispatch_module, "milp", side_effect=refuse_equality):
            held = optimize_dispatch(scenario)

        self.assert_proved(held)
        self.assertAlmostEqual(
            held.summary.operating_value_eur, exact.summary.operating_value_eur, places=6
        )
        self.assertAlmostEqual(held.summary.curtailed_energy_mwh, 0.0, places=6)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
