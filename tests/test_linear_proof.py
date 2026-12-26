"""Both phases are proved with a linear solve, unless it pays to burn energy."""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import numpy as np
from scipy.optimize import LinearConstraint

import pv_bess.dispatch as dispatch_module
from pv_bess.dispatch import optimize_dispatch
from pv_bess.io import load_scenario
from pv_bess.models import DispatchResult, GridConfig, IntervalInput, Scenario
from tests.helpers import make_scenario
from tests.test_monthly_sample import _load_generator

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

        cases = {
            "PV only": (year, 436_007.370365),
            "with grid charging": (with_grid_charging(year), 483_732.080392),
        }
        for name, (scenario, value_eur) in cases.items():
            with self.subTest(name):
                result = optimize_dispatch(scenario)

                self.assert_proved(result)
                self.assertAlmostEqual(result.summary.operating_value_eur, value_eur, places=4)

    def test_a_plant_that_is_paid_to_burn_energy_is_left_to_the_integer_solve(self) -> None:
        # At EUR -100 the plant is paid for what it imports. Charging and discharging at
        # once would burn 19% of it, so the linear solve does both in each hour. The best
        # that a battery can do is to charge 1,000 kW in one hour and give 810 kW back.
        plain = make_scenario([0, 0], [-100, -100])
        scenario = replace(
            plain,
            battery=replace(
                plain.battery,
                charge_efficiency=0.9,
                discharge_efficiency=0.9,
                degradation_cost_eur_per_mwh_dc_discharged=0.0,
            ),
            grid=GridConfig(1_000, import_limit_kw=1_000, allow_grid_charging=True),
        )
        integer_solves = 0

        def solve(*args: object, **kwargs: Any) -> Any:
            nonlocal integer_solves
            integer_solves += is_integer(kwargs)
            return REAL_MILP(*args, **kwargs)

        with patch.object(dispatch_module, "milp", side_effect=solve):
            result = optimize_dispatch(scenario)

        self.assert_proved(result)
        self.assertGreaterEqual(integer_solves, 1)
        self.assertAlmostEqual(result.summary.operating_value_eur, 19.0)
        for row in result.intervals:
            self.assertEqual(min(row.grid_charge_kw, row.battery_export_kw), 0)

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
