"""What a run publishes when the linear solve proves nothing and the integer one stops early."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from collections.abc import Callable
from contextlib import redirect_stdout
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import numpy as np
from scipy.optimize import LinearConstraint

import pv_bess.dispatch as dispatch_module
from pv_bess.cli import main
from pv_bess.dispatch import DispatchOptimizationError, optimize_dispatch
from pv_bess.io import load_scenario
from pv_bess.models import DispatchResult
from pv_bess.sensitivity import SensitivitySpec, SensitivityVariant, run_sensitivity
from tests.helpers import make_scenario

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "sample-data" / "scenario.json"
TIME_LIMIT_MESSAGE = "Time limit reached. (HiGHS Status 13: model_status is Time limit reached)"
REAL_MILP = dispatch_module.milp

Solve = Callable[..., Any]


def stopped(x: Any, bound: float | None) -> SimpleNamespace:
    """Return what SciPy gives for a solve that stopped at its limit with a schedule."""

    return SimpleNamespace(
        success=False, status=1, message=TIME_LIMIT_MESSAGE, x=x, mip_dual_bound=bound
    )


def almost_whole(solution: Any, count: int) -> Any:
    """Use up the solver's tolerance on whole numbers where the battery first charges."""

    solution.x = solution.x.copy()
    index = dispatch_module._VariableIndex(count)
    charge = solution.x[index.pv_charge :][:count] + solution.x[index.grid_charge :][:count]
    interval = int(np.argmax(charge > 1))
    solution.x[index.at(index.charge_mode, interval)] -= 1e-8
    solution.x[index.at(index.battery_export, interval)] += 1e-5
    return solution


def no_proof(**kwargs: Any) -> Any:
    """Return what SciPy gives when the solver fails on the linear relaxation."""

    return SimpleNamespace(success=False, status=4, message="no proof", x=None)


def directions_are_fixed(kwargs: dict[str, Any]) -> bool:
    """Whether a linear solve settles the directions that an integer one chose."""

    lowest, highest = kwargs["bounds"].lb, kwargs["bounds"].ub
    count = (len(lowest) - 1) // 8
    return np.array_equal(lowest[-2 * count :], highest[-2 * count :])


def integer_solves(
    economic: Solve = REAL_MILP,
    refinement: Solve = REAL_MILP,
    relaxed_refinement: Solve = no_proof,
    settlement: Solve = REAL_MILP,
) -> Any:
    """Leave the two phases to the integer solve, and give each of them its own function."""

    def solve(**kwargs: Any) -> Any:
        refines = isinstance(kwargs["constraints"], tuple)
        if kwargs["integrality"] is not None:
            return (refinement if refines else economic)(**kwargs)
        if directions_are_fixed(kwargs):
            return settlement(**kwargs)
        return (relaxed_refinement if refines else no_proof)(**kwargs)

    return patch.object(dispatch_module, "milp", side_effect=solve)


def out_of_time(*args: object, **kwargs: Any) -> Any:
    """Solve for real, with a time limit that no solve can meet."""

    return REAL_MILP(*args, **{**kwargs, "options": {**kwargs["options"], "time_limit": 1e-9}})


def battery_use(result: DispatchResult) -> float:
    """Return the energy into and out of the battery, in MWh on the AC side."""

    return sum(
        (item.pv_charge_kw + item.grid_charge_kw + item.battery_export_kw)
        * item.interval_hours
        / 1_000
        for item in result.intervals
    )


class RefinementTests(unittest.TestCase):
    """The economic schedule meets every constraint of the refinement, so it can stand in.

    The battery has no losses and no degradation cost. In these half hours its best use is
    to charge 0.25 MWh at EUR 50 and sell it at EUR 100, which takes 0.5 MWh in and out.
    Any further cycle at EUR 50 is free, so other schedules have the same value.
    """

    def setUp(self) -> None:
        plain = make_scenario([500, 500, 500, 500], [50, 100, 50, 50], interval_hours=0.5)
        self.scenario = replace(
            plain,
            battery=replace(plain.battery, degradation_cost_eur_per_mwh_dc_discharged=0.0),
        )
        self.throughput, _ = dispatch_module._refinement_objective(
            self.scenario, dispatch_module._build_problem(self.scenario)[4]
        )

    def economic(self, sign: int, **kwargs: Any) -> Any:
        """Solve the economic phase and return its schedule with the least (1) or most (-1) use."""

        solution = REAL_MILP(**kwargs)
        same_value = LinearConstraint(kwargs["c"].reshape(1, -1), solution.fun, solution.fun)
        solution.x = REAL_MILP(
            **{
                **kwargs,
                "c": sign * self.throughput,
                "constraints": (kwargs["constraints"], same_value),
            }
        ).x
        return solution

    def assert_economic_value(self, result: DispatchResult) -> None:
        self.assertEqual(result.economic_phase.status, "optimal")
        self.assertAlmostEqual(result.summary.operating_value_eur, 75.0, places=6)

    def test_two_proven_phases_return_the_least_throughput(self) -> None:
        with integer_solves(economic=partial(self.economic, -1)):
            result = optimize_dispatch(self.scenario)

        self.assert_economic_value(result)
        self.assertEqual(result.refinement_phase.status, "optimal")
        self.assertAlmostEqual(battery_use(result), 0.5)
        self.assertEqual(result.warnings, ())

    def test_a_refinement_out_of_time_returns_the_economic_schedule(self) -> None:
        with integer_solves(economic=partial(self.economic, -1), refinement=out_of_time):
            result = optimize_dispatch(self.scenario)

        self.assert_economic_value(result)
        self.assertEqual(result.refinement_phase.status, "no_solution")
        self.assertEqual(result.refinement_phase.status_code, 1)
        self.assertIn("Time limit reached", result.refinement_phase.message)
        self.assertIsNone(result.refinement_phase.achieved_relative_mip_gap)
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("the refinement phase stopped at its time limit", result.warnings[0])
        self.assertIn("battery throughput was not minimized", result.warnings[0])

    def test_the_throughput_that_it_reports_is_that_of_the_schedule_it_returns(self) -> None:
        with integer_solves(economic=partial(self.economic, -1), refinement=out_of_time):
            result = optimize_dispatch(self.scenario)

        self.assertGreater(battery_use(result), 0.75)
        self.assertAlmostEqual(result.refinement_phase.objective_value, battery_use(result))

    def test_a_schedule_found_in_time_is_used_if_it_needs_less_throughput(self) -> None:
        def better(**kwargs: Any) -> Any:
            return stopped(REAL_MILP(**kwargs).x, bound=0.75)

        with integer_solves(economic=partial(self.economic, -1), refinement=better):
            result = optimize_dispatch(self.scenario)

        self.assert_economic_value(result)
        self.assertEqual(result.refinement_phase.status, "feasible")
        self.assertAlmostEqual(battery_use(result), 0.5)
        self.assertAlmostEqual(result.refinement_phase.objective_value, 0.5)
        self.assertAlmostEqual(result.refinement_phase.achieved_relative_mip_gap or 0, 0.25)
        self.assertIn("with up to 25% less", result.warnings[0])

    def test_a_schedule_found_in_time_is_left_out_if_it_needs_more_throughput(self) -> None:
        def worse(**kwargs: Any) -> Any:
            return stopped(REAL_MILP(**{**kwargs, "c": -kwargs["c"]}).x, bound=0.75)

        with integer_solves(economic=partial(self.economic, 1), refinement=worse):
            result = optimize_dispatch(self.scenario)

        # The bound that the solver reached holds for the schedule that is returned.
        self.assertEqual(result.refinement_phase.status, "feasible")
        self.assertAlmostEqual(battery_use(result), 0.5)
        self.assertAlmostEqual(result.refinement_phase.objective_value, 0.5)
        self.assertAlmostEqual(result.refinement_phase.achieved_relative_mip_gap or 0, 0.25)

    def test_a_refinement_that_stops_without_a_bound_gives_no_gap(self) -> None:
        for bound in (None, float("-inf")):
            with self.subTest(bound=bound):

                def unbounded(_bound: float | None = bound, **kwargs: Any) -> Any:
                    return stopped(REAL_MILP(**kwargs).x, bound=_bound)

                with integer_solves(refinement=unbounded):
                    result = optimize_dispatch(self.scenario)

                self.assertEqual(result.refinement_phase.status, "feasible")
                self.assertIsNone(result.refinement_phase.achieved_relative_mip_gap)
                self.assertNotIn("%", result.warnings[0])

    def test_an_idle_battery_has_no_gap_left_when_the_bound_is_zero_too(self) -> None:
        def idle(**kwargs: Any) -> Any:
            return stopped(REAL_MILP(**kwargs).x, bound=0.0)

        flat = make_scenario([500, 500], [50, 50])
        with integer_solves(refinement=idle):
            result = optimize_dispatch(flat)

        # A bound that the schedule meets is a proof, whatever stopped the solver.
        self.assertEqual(result.refinement_phase.objective_value, 0.0)
        self.assertEqual(result.refinement_phase.achieved_relative_mip_gap, 0.0)
        self.assertEqual(result.refinement_phase.status, "optimal")
        self.assertEqual(result.warnings, ())

    def both_ways(self, **kwargs: Any) -> Any:
        """Solve for real, and return a solution that charges and discharges at once."""

        solution = REAL_MILP(**kwargs)
        solution.x = solution.x.copy()
        index = dispatch_module._VariableIndex(len(self.scenario.intervals))
        solution.x[index.at(index.pv_charge, 0)] += 1
        solution.x[index.at(index.battery_export, 0)] += 1
        return solution

    def test_the_better_of_the_two_bounds_counts(self) -> None:
        # The solver minimizes throughput per hour, so 1.0 stands for the 0.5 MWh of these
        # half hours. That is the bound of the linear solve.
        for bound, better in ((0.5, 0.5), (1.2, 0.6)):

            def nothing_in_time(_bound: float = bound, **kwargs: Any) -> Any:
                return stopped(None, bound=_bound)

            with (
                self.subTest(bound=bound),
                integer_solves(
                    economic=partial(self.economic, -1),
                    refinement=nothing_in_time,
                    relaxed_refinement=self.both_ways,
                ),
            ):
                result = optimize_dispatch(self.scenario)

                used = battery_use(result)
                self.assertAlmostEqual(
                    result.refinement_phase.achieved_relative_mip_gap or 0, (used - better) / used
                )

    def test_the_gap_of_a_finished_integer_solve_is_that_of_the_solver(self) -> None:
        def finished(**kwargs: Any) -> Any:
            solution = REAL_MILP(**kwargs)
            solution.mip_gap = 3e-9
            return solution

        with integer_solves(economic=finished, refinement=finished):
            result = optimize_dispatch(self.scenario)

        self.assertEqual(result.economic_phase.achieved_relative_mip_gap, 3e-9)
        self.assertEqual(result.refinement_phase.achieved_relative_mip_gap, 3e-9)
        self.assertEqual(result.warnings, ())

    def test_the_bound_of_the_linear_solve_tells_how_far_the_economic_schedule_can_be(self) -> None:
        with integer_solves(
            economic=partial(self.economic, -1),
            refinement=out_of_time,
            relaxed_refinement=self.both_ways,
        ):
            result = optimize_dispatch(self.scenario)

        self.assert_economic_value(result)
        used = battery_use(result)
        self.assertGreater(used, 0.75)
        self.assertEqual(result.refinement_phase.status, "feasible")
        self.assertAlmostEqual(
            result.refinement_phase.achieved_relative_mip_gap or 0, (used - 0.5) / used
        )
        self.assertIn("the refinement phase stopped at its time limit", result.warnings[0])

    def test_a_schedule_that_changes_the_value_is_left_out(self) -> None:
        def drifted(**kwargs: Any) -> Any:
            solution = REAL_MILP(**kwargs)
            solution.x = solution.x.copy()
            solution.x[0] += 1
            return solution

        with integer_solves(refinement=drifted):
            result = optimize_dispatch(self.scenario)

        self.assert_economic_value(result)
        self.assertEqual(result.refinement_phase.status, "no_solution")
        self.assertIn("moved the economic value by EUR 0.025", result.refinement_phase.message)
        self.assertIn("Optimization terminated successfully", result.refinement_phase.message)
        self.assertIn("gave no schedule that could be used", result.warnings[0])

    def test_a_schedule_whose_directions_cannot_be_settled_is_left_out(self) -> None:
        def refinement(**kwargs: Any) -> Any:
            return almost_whole(REAL_MILP(**kwargs), len(self.scenario.intervals))

        with integer_solves(
            economic=partial(self.economic, -1), refinement=refinement, settlement=no_proof
        ):
            result = optimize_dispatch(self.scenario)

        self.assert_economic_value(result)
        self.assertEqual(result.refinement_phase.status, "no_solution")
        self.assertGreater(battery_use(result), 0.75)

    def test_a_schedule_that_comes_with_a_solver_failure_is_left_out(self) -> None:
        def broken(**kwargs: Any) -> Any:
            solution = REAL_MILP(**kwargs)
            solution.success, solution.status, solution.message = False, 4, "HiGHS gave up"
            return solution

        with integer_solves(economic=partial(self.economic, -1), refinement=broken):
            result = optimize_dispatch(self.scenario)

        self.assert_economic_value(result)
        self.assertEqual(result.refinement_phase.status, "no_solution")
        self.assertGreater(battery_use(result), 0.75)
        self.assertIn("HiGHS gave up", result.warnings[0])


class EconomicPhaseTests(unittest.TestCase):
    def test_a_schedule_without_a_proof_is_published_with_its_gap(self) -> None:
        def unproven(**kwargs: Any) -> Any:
            solution = REAL_MILP(**kwargs)
            return stopped(solution.x, bound=solution.fun * 1.0125)

        with integer_solves(economic=unproven):
            result = optimize_dispatch(make_scenario([2_000, 0], [1, 100]))

        self.assertEqual(result.economic_phase.status, "feasible")
        self.assertAlmostEqual(result.economic_phase.achieved_relative_mip_gap or 0, 0.0125)
        self.assertEqual(result.refinement_phase.status, "optimal")
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("economic phase", result.warnings[0])
        self.assertIn("1.25%", result.warnings[0])

    def test_a_gap_that_the_solver_cannot_state_is_not_a_number_in_the_result(self) -> None:
        def unbounded(**kwargs: Any) -> Any:
            return stopped(REAL_MILP(**kwargs).x, bound=float("-inf"))

        with integer_solves(economic=unbounded):
            result = optimize_dispatch(make_scenario([2_000, 0], [1, 100]))

        self.assertIsNone(result.economic_phase.achieved_relative_mip_gap)
        self.assertIn("the solver gave no bound", result.warnings[0])

    def test_no_schedule_at_all_is_still_an_error(self) -> None:
        with (
            integer_solves(economic=out_of_time),
            self.assertRaisesRegex(DispatchOptimizationError, "status 1: Time limit reached"),
        ):
            optimize_dispatch(make_scenario([2_000, 0], [1, 100]))

    def test_a_schedule_that_comes_with_a_solver_failure_is_not_trusted(self) -> None:
        def broken(*args: object, **kwargs: Any) -> Any:
            solution = REAL_MILP(*args, **kwargs)
            solution.success, solution.status = False, 4
            return solution

        with (
            integer_solves(economic=broken),
            self.assertRaisesRegex(DispatchOptimizationError, "status 4"),
        ):
            optimize_dispatch(make_scenario([2_000, 0], [1, 100]))


class EveryOutputTests(unittest.TestCase):
    """The state of both phases reaches the reader, whichever way the result is read."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name) / "results"

    def test_two_proven_phases_give_no_warning(self) -> None:
        self.assertEqual(optimize_dispatch(make_scenario([2_000, 0], [1, 100])).warnings, ())

    def test_the_command_line_warns_and_the_summary_holds_the_state(self) -> None:
        printed = io.StringIO()
        with integer_solves(refinement=out_of_time), redirect_stdout(printed):
            status = main(["run", "--scenario", str(SAMPLE), "--output", str(self.output)])

        self.assertEqual(status, 0)
        warnings = [line for line in printed.getvalue().splitlines() if line.startswith("warning:")]
        self.assertEqual(len(warnings), 1)
        self.assertIn("throughput", warnings[0])
        summary = json.loads((self.output / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["solver"]["phases"]["economic"]["status"], "optimal")
        self.assertEqual(summary["solver"]["phases"]["refinement"]["status"], "no_solution")
        self.assertEqual(
            [f"warning: {item}" for item in summary["financial_summary"]["warnings"]], warnings
        )

    def test_a_row_of_a_sensitivity_carries_the_warning_of_its_own_solve(self) -> None:
        scenario, assumptions = load_scenario(SAMPLE)
        spec = SensitivitySpec(
            variants=(
                SensitivityVariant(parameter="market_price_level", mode="multiplier", value=1.1),
                SensitivityVariant(parameter="discount_rate_fraction", mode="absolute", value=0.1),
            )
        )
        calls = 0

        def second_solve_out_of_time(*args: object, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            return (out_of_time if calls == 2 else REAL_MILP)(*args, **kwargs)

        with integer_solves(refinement=second_solve_out_of_time):
            result = run_sensitivity(scenario, assumptions, spec)

        priced, discounted = result.variants
        self.assertEqual(result.base.warnings, ())
        self.assertEqual(len(priced.warnings), 1)
        self.assertIn("throughput", priced.warnings[0])
        self.assertEqual(discounted.warnings, ())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
