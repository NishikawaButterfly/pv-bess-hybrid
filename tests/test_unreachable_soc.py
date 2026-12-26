"""A terminal SOC that no schedule can reach is refused with its cause."""

from __future__ import annotations

import unittest
from dataclasses import replace
from random import Random
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from scipy.optimize import milp

from pv_bess import dispatch as dispatch_module
from pv_bess.dispatch import DispatchOptimizationError, optimize_dispatch
from pv_bess.models import GridConfig, Scenario
from tests.helpers import make_scenario


def with_soc(start: float, end: float, pv: list[float], **battery: Any) -> Scenario:
    """Hours with a price of zero for a battery of 2,000 kWh DC and 1,000 kW."""

    scenario = make_scenario(pv, [0] * len(pv))
    return replace(
        scenario,
        battery=replace(
            scenario.battery, initial_soc_fraction=start, terminal_soc_fraction=end, **battery
        ),
    )


class UnreachableSocTests(unittest.TestCase):
    def refusal(self, scenario: Scenario) -> str:
        with (
            patch.object(dispatch_module, "milp", side_effect=AssertionError("solved")),
            self.assertRaises(DispatchOptimizationError) as raised,
        ):
            optimize_dispatch(scenario)
        return str(raised.exception)

    def test_the_cause_is_named_without_a_solve(self) -> None:
        importing = GridConfig(1_000, import_limit_kw=200, allow_grid_charging=True)
        not_importing = replace(importing, allow_grid_charging=False)
        exporting_little = GridConfig(150)
        for name, scenario, expected in (
            (
                "too little PV",
                with_soc(0.2, 0.9, [300, 200], charge_efficiency=0.8),
                "needs 1,400 kWh more in the battery than at the start, and the PV of the "
                "horizon can add 400 kWh at most",
            ),
            (
                "too little PV and import",
                replace(with_soc(0.2, 0.9, [300, 200]), grid=importing),
                "and the PV and the import of the horizon can add 900 kWh at most",
            ),
            (
                "an import that may not charge the battery",
                replace(with_soc(0.2, 0.9, [300, 200]), grid=not_importing),
                "and the PV of the horizon can add 500 kWh at most",
            ),
            (
                "too little charge power",
                with_soc(0.2, 0.9, [2_000, 2_000], max_charge_power_kw=500),
                "and max_charge_power_kw = 500 lets the battery add 1,000 kWh at most",
            ),
            (
                "too little discharge power",
                with_soc(0.9, 0.1, [0, 0], max_discharge_power_kw=400, discharge_efficiency=0.8),
                "needs 1,600 kWh less in the battery than at the start, and "
                "max_discharge_power_kw = 400 lets it give 1,000 kWh at most",
            ),
            (
                "too little export, and more discharge power that is not enough either",
                replace(
                    with_soc(0.9, 0.1, [0, 0], max_discharge_power_kw=400), grid=exporting_little
                ),
                "and export_limit_kw = 150 lets it give 300 kWh at most",
            ),
            (
                "too few cycles",
                with_soc(0.9, 0.1, [0, 0], max_equivalent_full_cycles_per_year=876),
                "and max_equivalent_full_cycles_per_year = 876 lets it give 400 kWh at most",
            ),
        ):
            with self.subTest(name):
                message = self.refusal(scenario)
                self.assertTrue(message.startswith("no schedule ends at terminal_soc_fraction = "))
                self.assertIn(expected, message)
                self.assertNotIn("HiGHS", message)

    def test_the_refusals_are_those_of_the_solver(self) -> None:
        random = Random(42)
        refused = 0
        for number in range(300):
            count = random.choice([2, 3, 4])
            imports = random.choice([True, False])
            scenario = make_scenario(
                [float(random.choice([0, 100, 700, 2_500])) for _ in range(count)],
                [float(random.randint(-50, 100)) for _ in range(count)],
                interval_hours=random.choice([1.0, 0.5]),
            )
            scenario = replace(
                scenario,
                battery=replace(
                    scenario.battery,
                    initial_soc_fraction=random.choice([0, 0.3, 0.6, 1]),
                    terminal_soc_fraction=random.choice([0, 0.2, 0.5, 1]),
                    max_charge_power_kw=random.choice([150.0, 700.0, 2_000.0]),
                    max_discharge_power_kw=random.choice([150.0, 700.0, 2_000.0]),
                    charge_efficiency=random.choice([0.8, 1.0]),
                    discharge_efficiency=random.choice([0.8, 1.0]),
                    max_equivalent_full_cycles_per_year=random.choice([None, None, 700.0]),
                ),
                grid=GridConfig(
                    random.choice([100.0, 900.0]),
                    import_limit_kw=random.choice([100.0, 900.0]) if imports else 0.0,
                    allow_grid_charging=imports,
                ),
            )
            objective, integrality, bounds, constraints, _ = dispatch_module._build_problem(
                scenario
            )
            solution = milp(
                objective, integrality=integrality, bounds=bounds, constraints=constraints
            )
            with self.subTest(number):
                try:
                    optimize_dispatch(scenario)
                except DispatchOptimizationError as exc:
                    refused += 1
                    self.assertTrue(str(exc).startswith("no schedule ends at"), str(exc))
                    self.assertEqual(solution.status, 2)
                else:
                    self.assertEqual(solution.status, 0)
        self.assertGreater(refused, 50)
        self.assertLess(refused, 250)

    def test_a_battery_that_can_stand_still_blames_the_solver(self) -> None:
        advice = (
            "; a schedule exists, so the solver failed on the numbers: check the inputs for a "
            "value that is far too large or too small"
        )
        for status, message, ending in (
            (1, "Time limit reached.", ""),
            (2, "The problem is infeasible.", advice),
            (4, "Solve error", advice),
        ):
            failed = SimpleNamespace(status=status, x=None, message=message)
            with (
                self.subTest(status),
                patch.object(dispatch_module, "milp", return_value=failed),
                self.assertRaises(DispatchOptimizationError) as raised,
            ):
                optimize_dispatch(make_scenario([0, 0], [10, 20]))
            self.assertEqual(
                str(raised.exception),
                f"dispatch optimization failed with status {status}: {message}{ending}",
            )


if __name__ == "__main__":
    unittest.main()
