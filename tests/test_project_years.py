"""Each project year solved at the capacity that the years before it left."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pv_bess.cli import main
from pv_bess.dispatch import DispatchOptimizationError, optimize_dispatch
from pv_bess.finance import (
    evaluate_financials,
    financial_precondition_errors,
    net_present_value,
)
from pv_bess.io import load_scenario
from pv_bess.models import (
    BatteryConfig,
    DispatchResult,
    FinancialAssumptions,
    FinancialResult,
    Scenario,
)
from pv_bess.provenance import analysis_sha256, financial_payload, scenario_sha256
from tests.helpers import make_scenario

_ROOT = Path(__file__).resolve().parents[1]
_SAMPLE = _ROOT / "sample-data" / "scenario.json"


def _scenario(**battery: float) -> Scenario:
    """The case of docs/methodology.md: two hours of spare PV, then EUR 100 and EUR 50.

    The window holds 2,000 kWh of the 2,500 kWh, and an hour moves 1,000 kWh.
    """

    values: dict[str, float] = {
        "energy_capacity_kwh": 2_500,
        "max_charge_power_kw": 1_000,
        "max_discharge_power_kw": 1_000,
        "minimum_soc_fraction": 0.1,
        "maximum_soc_fraction": 0.9,
        "initial_soc_fraction": 0.1,
        "charge_efficiency": 1,
        "discharge_efficiency": 1,
        "calendar_fade_fraction_per_year": 0.02,
        "cycling_fade_fraction_per_efc": 0.01,
        **battery,
    }
    return make_scenario(
        [2_000, 2_000, 0, 0],
        [20, 20, 100, 50],
        battery=BatteryConfig(**values),  # type: ignore[arg-type]
    )


def _assumptions(years: int = 2, **changes: object) -> FinancialAssumptions:
    values: dict[str, object] = {
        "capex_eur": 1_000,
        "annual_fixed_opex_eur": 0,
        "project_life_years": years,
        "discount_rate_fraction": 0.0,
        "annualization_factor": 10,
        "yearly_schedule": "solved_each_year",
        **changes,
    }
    return FinancialAssumptions(**values)  # type: ignore[arg-type]


def _solved(
    scenario: Scenario, assumptions: FinancialAssumptions
) -> tuple[tuple[DispatchResult, ...], FinancialResult]:
    from pv_bess.project_years import solve_project_years

    dispatch = optimize_dispatch(scenario)
    years = solve_project_years(dispatch, scenario, assumptions)
    return years, evaluate_financials(dispatch, scenario, assumptions, yearly_dispatches=years)


class WorkedCaseTests(unittest.TestCase):
    def test_two_years_match_the_hand_case_of_the_methodology(self) -> None:
        scenario = _scenario()
        years, result = _solved(scenario, _assumptions())
        fade = result.capacity_fade
        assert fade is not None
        self.assertEqual(fade.yearly_schedule, "solved_each_year")
        self.assertEqual(len(years), 2)
        # Year, capacity, cycles of the nominal capacity in a year, value of the year.
        expected = ((1, 1.0, 8.0, 1_500.0), (2, 0.9, 7.2, 1_400.0))
        for row, (year, capacity, cycles, value) in zip(fade.years, expected, strict=True):
            self.assertEqual(row.year, year)
            self.assertAlmostEqual(row.capacity_fraction, capacity)
            self.assertAlmostEqual(row.annualized_equivalent_full_cycles, cycles)
            self.assertAlmostEqual(row.annualized_incremental_operating_value_eur, value)
            self.assertEqual(row.economic_phase_status, "optimal")
            self.assertEqual(row.refinement_phase_status, "optimal")
            self.assertAlmostEqual(result.cash_flows_eur[year], value)
        self.assertAlmostEqual(fade.capacity_fraction_by_year[1], 0.9)
        self.assertAlmostEqual(years[0].summary.battery_discharge_energy_mwh * 10, 20.0)
        self.assertAlmostEqual(years[1].summary.battery_discharge_energy_mwh * 10, 18.0)
        self.assertAlmostEqual(result.npv_eur, 1_900.0)
        self.assertAlmostEqual(result.lcos_eur_per_mwh or 0, 1_000 / 38)

        scaled_assumptions = _assumptions(yearly_schedule="first_year_scaled")
        scaled = evaluate_financials(years[0], scenario, scaled_assumptions)
        self.assertAlmostEqual(scaled.cash_flows_eur[2], 1_350.0)
        self.assertAlmostEqual(scaled.npv_eur, 1_850.0)

    def test_the_fade_of_a_year_counts_the_cycles_of_its_own_schedule(self) -> None:
        scenario = _scenario()
        _, result = _solved(scenario, _assumptions(years=3))
        fade = result.capacity_fade
        assert fade is not None
        # 1 - 0.02 * 2 - 0.01 * (8 + 7.2); the cycles of the first year would give 0.8.
        self.assertAlmostEqual(fade.years[2].capacity_fraction, 0.808)
        self.assertAlmostEqual(result.cash_flows_eur[3], 1_308.0)

    def test_the_discounting_is_the_one_of_every_result(self) -> None:
        _, result = _solved(_scenario(), _assumptions(discount_rate_fraction=0.1))
        self.assertAlmostEqual(result.cash_flows_eur[2], 1_400.0)
        self.assertEqual(result.npv_eur, net_present_value(result.cash_flows_eur, 0.1))
        self.assertAlmostEqual(result.npv_eur, -1_000 + 1_500 / 1.1 + 1_400 / 1.21)

    def test_the_cost_the_haircut_and_the_opex_of_a_solved_year(self) -> None:
        # The limit allows 1,500 kWh in the four hours: EUR 100 + 25, less a reserve of
        # EUR 15. Year 2 has 0.92 of the capacity, and its window still holds 1,500 kWh.
        scenario = _scenario(
            max_equivalent_full_cycles_per_year=0.6 * 8760 / 4,
            degradation_cost_eur_per_mwh_dc_discharged=10,
        )
        changes = {"annual_fixed_opex_eur": 100, "annual_benefit_degradation_fraction": 0.1}
        years, result = _solved(scenario, _assumptions(**changes))
        fade = result.capacity_fade
        assert fade is not None
        self.assertAlmostEqual(fade.years[1].capacity_fraction, 0.92)
        for year, row in zip(years, fade.years, strict=True):
            self.assertAlmostEqual(row.annualized_incremental_operating_value_eur, 1_100.0)
            self.assertAlmostEqual(year.summary.battery_discharge_energy_mwh * 10, 15.0)
        # 1,100 - 100, then 1,100 * 0.9 - 100: the haircut and the OPEX of the scaled method.
        for cash_flow, expected in zip(result.cash_flows_eur, (-1_000, 1_000, 890), strict=True):
            self.assertAlmostEqual(cash_flow, expected)
        self.assertAlmostEqual(result.npv_eur, 890.0)
        # CAPEX, and for each year the OPEX and a reserve of 150, over 15 MWh a year.
        self.assertAlmostEqual(result.lcos_eur_per_mwh or 0, (1_000 + 2 * 250) / (2 * 15))

        scaled_assumptions = _assumptions(yearly_schedule="first_year_scaled", **changes)
        scaled = evaluate_financials(years[0], scenario, scaled_assumptions)
        # Year 2 scaled by 0.92: 1,012 * 0.9 - 100, a reserve of 138 and 13.8 MWh.
        self.assertAlmostEqual(scaled.cash_flows_eur[2], 810.8)
        self.assertAlmostEqual(scaled.lcos_eur_per_mwh or 0, (1_000 + 250 + 238) / (15 + 13.8))


class CycleLimitTests(unittest.TestCase):
    def test_a_limit_on_the_cycles_of_a_year_holds_in_every_year(self) -> None:
        # 1,500 kWh in the four hours: 0.6 cycles of the nominal 2,500 kWh.
        limit = 0.6 * 8760 / 4
        scenario = _scenario(max_equivalent_full_cycles_per_year=limit)
        years, result = _solved(scenario, _assumptions(years=3))
        fade = result.capacity_fade
        assert fade is not None
        for year, row in zip(years, fade.years, strict=True):
            # The faded window still holds more than 1,500 kWh, so the limit binds, not it.
            self.assertGreater(row.capacity_fraction * 2_000, 1_500)
            self.assertAlmostEqual(year.summary.battery_discharge_energy_mwh, 1.5)
            self.assertAlmostEqual(row.annualized_equivalent_full_cycles, 6.0)
            self.assertAlmostEqual(row.annualized_incremental_operating_value_eur, 1_250.0)
        self.assertAlmostEqual(fade.years[2].capacity_fraction, 0.84)


class UnprovenYearTests(unittest.TestCase):
    def test_a_year_that_is_not_proven_optimal_says_so_in_the_result(self) -> None:
        scenario, assumptions = _scenario(), _assumptions()
        years, _ = _solved(scenario, assumptions)
        stopped = replace(
            years[1],
            economic_phase=replace(
                years[1].economic_phase,
                status="feasible",
                status_code=1,
                achieved_relative_mip_gap=0.02,
            ),
        )
        result = evaluate_financials(
            years[0], scenario, assumptions, yearly_dispatches=(years[0], stopped)
        )
        fade = result.capacity_fade
        assert fade is not None
        self.assertEqual(fade.years[0].economic_phase_status, "optimal")
        self.assertEqual(fade.years[1].economic_phase_status, "feasible")
        self.assertEqual(
            [text for text in result.warnings if text.startswith("project year")],
            [f"project year 2: {stopped.warnings[0]}"],
        )

    def test_a_year_without_a_schedule_stops_the_run(self) -> None:
        from pv_bess.project_years import solve_project_years

        scenario, assumptions = _scenario(), _assumptions()
        dispatch = optimize_dispatch(scenario)
        with (
            patch(
                "pv_bess.project_years.optimize_dispatch",
                side_effect=DispatchOptimizationError("no schedule"),
            ),
            self.assertRaisesRegex(DispatchOptimizationError, "^project year 2: no schedule$"),
        ):
            solve_project_years(dispatch, scenario, assumptions)


class GuardTests(unittest.TestCase):
    def test_a_schedule_of_another_capacity_is_refused(self) -> None:
        scenario, assumptions = _scenario(), _assumptions()
        dispatch = optimize_dispatch(scenario)
        with self.assertRaisesRegex(ValueError, "project year 2 was not solved at the capacity"):
            evaluate_financials(
                dispatch, scenario, assumptions, yearly_dispatches=(dispatch, dispatch)
            )
        with self.assertRaisesRegex(ValueError, "one schedule for each of the 2 project years"):
            evaluate_financials(dispatch, scenario, assumptions, yearly_dispatches=(dispatch,))

    def test_what_solves_the_first_year_alone_refuses_before_it_solves(self) -> None:
        scenario, assumptions = _scenario(), _assumptions()
        expected = (
            "yearly_schedule 'solved_each_year' needs the schedule of every project year; "
            "the run command solves them, and the sensitivity command and the web service "
            "do not"
        )
        self.assertEqual(financial_precondition_errors(scenario, assumptions), (expected,))
        self.assertEqual(
            financial_precondition_errors(scenario, assumptions, each_year_solvable=True), ()
        )
        with self.assertRaisesRegex(ValueError, "^yearly_schedule 'solved_each_year' needs"):
            evaluate_financials(optimize_dispatch(scenario), scenario, assumptions)

    def test_the_sensitivity_command_refuses_before_it_solves(self) -> None:
        from pv_bess.sensitivity import parse_sensitivity_spec, run_sensitivity

        spec = parse_sensitivity_spec(
            {"schema_version": "1.0", "parameters": {"capex_eur": {"multipliers": [1.1]}}}
        )
        with (
            patch("pv_bess.sensitivity.optimize_dispatch") as solver,
            self.assertRaisesRegex(ValueError, "^yearly_schedule 'solved_each_year' needs"),
        ):
            run_sensitivity(_scenario(), _assumptions(), spec)
        self.assertEqual(solver.call_count, 0)

    def test_without_fade_there_is_nothing_to_solve_again(self) -> None:
        scenario = make_scenario([2_000, 0], [20, 100])
        errors = financial_precondition_errors(scenario, _assumptions(), each_year_solvable=True)
        self.assertEqual(
            errors,
            (
                "yearly_schedule 'solved_each_year' needs calendar_fade_fraction_per_year or "
                "cycling_fade_fraction_per_efc above zero; without fade every project year "
                "has the schedule of the first",
            ),
        )

    def test_the_floor_stops_the_years_before_one_is_solved_below_it(self) -> None:
        from pv_bess.project_years import solve_project_years

        scenario = _scenario(minimum_capacity_fraction=0.85)
        dispatch = optimize_dispatch(scenario)
        with self.assertRaisesRegex(
            ValueError, "^the fade parameters drive the year-3 capacity fraction to 0.808"
        ):
            solve_project_years(dispatch, scenario, _assumptions(years=3))

    def test_a_battery_that_ends_at_its_floor_is_accepted_as_by_default(self) -> None:
        # 1 - 0.02 * 10 is 0.8. Taking 0.02 from 1 ten times gives a little less.
        scenario = _scenario(cycling_fade_fraction_per_efc=0.0, minimum_capacity_fraction=0.8)
        _, result = _solved(scenario, _assumptions(years=11))
        default = _assumptions(years=11, yearly_schedule="first_year_scaled")
        scaled = evaluate_financials(optimize_dispatch(scenario), scenario, default)
        fade, scaled_fade = result.capacity_fade, scaled.capacity_fade
        assert fade is not None and scaled_fade is not None
        self.assertEqual(fade.capacity_fraction_by_year, scaled_fade.capacity_fraction_by_year)
        self.assertEqual(fade.capacity_fraction_by_year[-1], 0.8)

    def test_the_floor_holds_for_schedules_that_another_scenario_solved(self) -> None:
        scenario, assumptions = _scenario(), _assumptions(years=3)
        years, _ = _solved(scenario, assumptions)
        # The floor is not part of the dispatch problem, so the schedules still match.
        floored = replace(
            scenario, battery=replace(scenario.battery, minimum_capacity_fraction=0.85)
        )
        with self.assertRaisesRegex(ValueError, "^the fade parameters drive the year-3 capacity"):
            evaluate_financials(years[0], floored, assumptions, yearly_dispatches=years)

    def test_schedules_of_the_years_need_a_scenario_that_asks_for_them(self) -> None:
        from pv_bess.project_years import solve_project_years

        scenario, assumptions = _scenario(), _assumptions()
        years, _ = _solved(scenario, assumptions)
        scaled = _assumptions(yearly_schedule="first_year_scaled")
        with self.assertRaisesRegex(ValueError, "are for yearly_schedule 'solved_each_year'"):
            evaluate_financials(years[0], scenario, scaled, yearly_dispatches=years)
        with self.assertRaisesRegex(ValueError, "does not match the supplied scenario"):
            solve_project_years(years[1], scenario, assumptions)

    def test_a_scenario_file_cannot_set_the_capacity_of_a_year(self) -> None:
        with self.assertRaisesRegex(ValueError, "capacity_fraction must be greater than zero"):
            replace(_scenario().battery, capacity_fraction=0.0)
        with tempfile.TemporaryDirectory() as directory:
            payload = json.loads(_SAMPLE.read_text(encoding="utf-8"))
            payload["battery"]["capacity_fraction"] = 0.9
            path = Path(directory) / "scenario.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            (Path(directory) / "hourly.csv").write_bytes(
                _SAMPLE.with_name("hourly.csv").read_bytes()
            )
            with self.assertRaisesRegex(ValueError, "capacity_fraction"):
                load_scenario(path)

    def test_an_unknown_way_is_refused(self) -> None:
        with self.assertRaisesRegex(
            ValueError, "yearly_schedule must be 'first_year_scaled' or 'solved_each_year'"
        ):
            _assumptions(yearly_schedule="each_year")


class UnchangedDefaultTests(unittest.TestCase):
    def test_without_the_option_the_hashes_and_the_results_are_those_of_before(self) -> None:
        scenario, assumptions = load_scenario(_SAMPLE)
        self.assertEqual(assumptions.yearly_schedule, "first_year_scaled")
        self.assertNotIn("yearly_schedule", financial_payload(assumptions))
        pinned = json.loads((_ROOT / "tests/golden/day/summary.json").read_text(encoding="utf-8"))
        self.assertEqual(scenario_sha256(scenario), pinned["dispatch_input_sha256"])
        self.assertEqual(analysis_sha256(scenario, assumptions), pinned["analysis_input_sha256"])

        faded = _scenario()
        default = _assumptions(yearly_schedule="first_year_scaled")
        asked = _assumptions()
        self.assertNotEqual(analysis_sha256(faded, default), analysis_sha256(faded, asked))
        result = evaluate_financials(optimize_dispatch(faded), faded, default)
        fade = result.capacity_fade
        assert fade is not None
        self.assertEqual(fade.yearly_schedule, "first_year_scaled")
        self.assertEqual(fade.years, ())

    def test_a_battery_at_its_whole_capacity_is_the_same_problem(self) -> None:
        from pv_bess.finance import year_scenario

        scenario = _scenario()
        self.assertEqual(scenario_sha256(year_scenario(scenario, 1.0)), scenario_sha256(scenario))
        self.assertNotEqual(
            scenario_sha256(year_scenario(scenario, 0.9)), scenario_sha256(scenario)
        )


class CommandTests(unittest.TestCase):
    def _scenario_file(self, directory: Path, **financial: object) -> Path:
        payload = json.loads(_SAMPLE.read_text(encoding="utf-8"))
        payload["battery"].update(
            calendar_fade_fraction_per_year=0.02, cycling_fade_fraction_per_efc=0.00005
        )
        payload["financial"].update(project_life_years=3, **financial)
        path = directory / "scenario.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        (directory / "hourly.csv").write_bytes(_SAMPLE.with_name("hourly.csv").read_bytes())
        return path

    def test_the_command_says_how_many_solves_it_will_make_before_the_first(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scenario = self._scenario_file(Path(directory), yearly_schedule="solved_each_year")
            printed = StringIO()
            with (
                patch(
                    "pv_bess.cli.optimize_dispatch",
                    side_effect=DispatchOptimizationError("stopped here"),
                ) as solver,
                redirect_stdout(printed),
                self.assertRaises(SystemExit),
            ):
                main(
                    [
                        "run",
                        "--scenario",
                        str(scenario),
                        "--output",
                        str(Path(directory) / "results"),
                        "--time-limit",
                        "30",
                    ]
                )
            self.assertEqual(solver.call_count, 1)
            self.assertEqual(
                printed.getvalue(),
                "solves: 3, one for each project year; each has two phases of at most 30 s\n",
            )

    def test_the_summary_has_each_year_and_the_way_that_produced_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scenario = self._scenario_file(Path(directory), yearly_schedule="solved_each_year")
            output = Path(directory) / "results"
            with redirect_stdout(StringIO()):
                status = main(["run", "--scenario", str(scenario), "--output", str(output)])
            self.assertEqual(status, 0)
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["inputs"]["financial"]["yearly_schedule"], "solved_each_year")
            fade = summary["financial_summary"]["capacity_fade"]
            self.assertEqual(fade["yearly_schedule"], "solved_each_year")
            self.assertEqual([row["year"] for row in fade["years"]], [1, 2, 3])
            self.assertEqual(
                [row["capacity_fraction"] for row in fade["years"]],
                fade["capacity_fraction_by_year"],
            )
            self.assertEqual(
                sorted(fade["years"][0]),
                [
                    "annualized_equivalent_full_cycles",
                    "annualized_incremental_operating_value_eur",
                    "capacity_fraction",
                    "dispatch_input_sha256",
                    "economic_phase_status",
                    "refinement_phase_status",
                    "year",
                ],
            )
            self.assertEqual(
                fade["years"][0]["dispatch_input_sha256"], summary["dispatch_input_sha256"]
            )
            # A smaller battery earns less, and more than its share of the first year.
            first, second = (
                row["annualized_incremental_operating_value_eur"] for row in fade["years"][:2]
            )
            self.assertLess(second, first)
            self.assertGreater(second, first * fade["years"][1]["capacity_fraction"])

    def test_without_the_option_the_summary_has_the_keys_of_before(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scenario = self._scenario_file(Path(directory))
            output = Path(directory) / "results"
            printed = StringIO()
            with redirect_stdout(printed):
                main(["run", "--scenario", str(scenario), "--output", str(output)])
            self.assertNotIn("solves:", printed.getvalue())
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertNotIn("yearly_schedule", summary["inputs"]["financial"])
            self.assertEqual(
                sorted(summary["financial_summary"]["capacity_fade"]),
                [
                    "annualized_equivalent_full_cycles",
                    "calendar_fade_fraction_per_year",
                    "capacity_fraction_by_year",
                    "cycling_fade_fraction_per_efc",
                    "minimum_capacity_fraction",
                ],
            )


if __name__ == "__main__":
    unittest.main()
