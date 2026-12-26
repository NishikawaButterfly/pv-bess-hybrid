"""How many cycles a year the schedule may take from the battery."""

from __future__ import annotations

import unittest
from dataclasses import replace

import pv_bess.dispatch as dispatch_module
from pv_bess.dispatch import DispatchOptimizationError, optimize_dispatch
from pv_bess.finance import evaluate_financials
from pv_bess.models import FinancialAssumptions, GridConfig, Scenario
from pv_bess.provenance import analysis_sha256, inputs_payload, scenario_sha256
from pv_bess.sensitivity import SensitivitySpecError, parse_sensitivity_spec, run_sensitivity
from tests.helpers import make_scenario

HOURS_PER_YEAR = 8_760
ASSUMPTIONS = FinancialAssumptions(
    capex_eur=1_000,
    annual_fixed_opex_eur=0,
    project_life_years=1,
    discount_rate_fraction=0,
    annualization_factor=2_190,
)


def two_peaks(
    cycles_per_year: float | None, *, efficiency: tuple[float, float] = (1, 1), hours: float = 1
) -> Scenario:
    """Two cheap and two dear intervals, for a battery that can use both spreads.

    It stores 2 MWh and moves 1 MW, so each spread takes half a cycle in an interval of an
    hour. The second one, from EUR 10 to EUR 120, is worth more than the first one.
    """

    scenario = make_scenario(
        [0, 0, 0, 0],
        [10, 100, 10, 120],
        grid=GridConfig(1_000, import_limit_kw=1_000, allow_grid_charging=True),
        interval_hours=hours,
    )
    charge, discharge = efficiency
    battery = replace(
        scenario.battery,
        charge_efficiency=charge,
        discharge_efficiency=discharge,
        max_equivalent_full_cycles_per_year=cycles_per_year,
    )
    return replace(scenario, battery=battery)


def cycles_a_year(cycles: float, hours: float = 4) -> float:
    """The yearly limit that leaves a horizon of so many hours the given cycles."""

    return cycles * HOURS_PER_YEAR / hours


class CycleLimitTests(unittest.TestCase):
    def test_a_battery_with_half_the_cycles_keeps_the_better_spread(self) -> None:
        free = optimize_dispatch(two_peaks(None)).summary
        self.assertAlmostEqual(free.equivalent_full_cycles, 1)
        self.assertAlmostEqual(free.operating_value_eur, (100 - 10 - 1) + (120 - 10 - 1))

        limited = optimize_dispatch(two_peaks(cycles_a_year(0.5)))
        self.assertAlmostEqual(limited.summary.equivalent_full_cycles, 0.5)
        self.assertAlmostEqual(limited.summary.operating_value_eur, 120 - 10 - 1)
        self.assertEqual(
            [round(row.battery_export_kw) for row in limited.intervals], [0, 0, 0, 1_000]
        )

        between = optimize_dispatch(two_peaks(cycles_a_year(0.75))).summary
        self.assertAlmostEqual(between.equivalent_full_cycles, 0.75)
        self.assertAlmostEqual(between.operating_value_eur, (120 - 10 - 1) + (100 - 10 - 1) / 2)

    def test_the_cycles_are_the_energy_that_leaves_the_storage(self) -> None:
        limited = optimize_dispatch(two_peaks(cycles_a_year(0.5), efficiency=(0.9, 0.8))).summary
        self.assertAlmostEqual(limited.equivalent_full_cycles, 0.5)
        self.assertAlmostEqual(limited.battery_discharge_energy_mwh, 0.5 * 2 * 0.8)

    def test_a_horizon_gets_its_share_of_the_year(self) -> None:
        # Intervals of half an hour: 2 hours in all, and half the energy in each.
        limited = optimize_dispatch(two_peaks(cycles_a_year(0.25, hours=2), hours=0.5)).summary
        self.assertAlmostEqual(limited.equivalent_full_cycles, 0.25)
        self.assertAlmostEqual(limited.operating_value_eur, (120 - 10 - 1) / 2)

    def test_a_limit_out_of_reach_changes_nothing(self) -> None:
        free = optimize_dispatch(two_peaks(None))
        limited = optimize_dispatch(two_peaks(cycles_a_year(1.5)))
        self.assertEqual(free.summary, limited.summary)
        self.assertEqual(free.intervals, limited.intervals)

    def test_a_schedule_beyond_the_limit_is_refused(self) -> None:
        scenario = two_peaks(cycles_a_year(0.5))
        too_many = optimize_dispatch(two_peaks(None)).intervals
        with self.assertRaisesRegex(DispatchOptimizationError, "more cycles than the limit"):
            dispatch_module._validate_solution(scenario, too_many)
        dispatch_module._validate_solution(two_peaks(cycles_a_year(1)), too_many)

    def test_only_a_limit_changes_the_hashes(self) -> None:
        none, some, more = (two_peaks(limit) for limit in (None, 0.5, 300))
        for digest in (scenario_sha256, lambda scenario: analysis_sha256(scenario, ASSUMPTIONS)):
            self.assertEqual(len({digest(none), digest(some), digest(more)}), 3)
        published = [
            inputs_payload(scenario, ASSUMPTIONS)["battery"]["max_equivalent_full_cycles_per_year"]
            for scenario in (none, some)
        ]
        self.assertEqual(published, [None, 0.5])

    def test_a_limit_that_makes_no_sense_is_refused(self) -> None:
        for value in (0, -1, float("nan"), float("inf"), 100_001):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "max_equivalent_full_cycles_per_year"),
            ):
                two_peaks(value)

    def warnings(self, scenario: Scenario) -> list[str]:
        result = evaluate_financials(optimize_dispatch(scenario), scenario, ASSUMPTIONS)
        return [text for text in result.warnings if "max_equivalent_full_cycles" in text]

    def test_more_than_a_cycle_a_day_without_a_limit_is_pointed_out(self) -> None:
        for capacity_kwh, intervals, hours, is_pointed_out in (
            (1_000, 4, 1, True),
            (1_000, 24, 1, True),
            (500, 48, 0.5, True),
            (1_000, 72, 1, False),
            (2_000, 4, 1, False),
            (2_000, 24, 1, False),
        ):
            with self.subTest(capacity_kwh=capacity_kwh, intervals=intervals, hours=hours):
                first = two_peaks(None)
                prices = [item.market_price_eur_per_mwh for item in first.intervals]
                scenario = replace(
                    make_scenario(
                        [0] * intervals,
                        prices + [60] * (intervals - 4),
                        grid=first.grid,
                        interval_hours=hours,
                    ),
                    battery=replace(first.battery, energy_capacity_kwh=capacity_kwh),
                )
                found = self.warnings(scenario)
                self.assertEqual(len(found), int(is_pointed_out))
                for warning in found:
                    self.assertIn("more than one equivalent full cycle a day", warning)
                battery = replace(scenario.battery, max_equivalent_full_cycles_per_year=9_000)
                self.assertEqual(self.warnings(replace(scenario, battery=battery)), [])

    def test_a_sensitivity_says_what_a_looser_limit_is_worth(self) -> None:
        name = "max_equivalent_full_cycles_per_year"
        half = two_peaks(cycles_a_year(0.5))
        for change, value in (
            ({name: {"values": [cycles_a_year(0.75)]}}, 109 + 89 / 2),
            ({name: {"multipliers": [2]}}, 109 + 89),
            ({"market_price_level": {"multipliers": [2]}}, 240 - 20 - 1),
        ):
            with self.subTest(change=change):
                spec = parse_sensitivity_spec({"schema_version": "1.0", "parameters": change})
                (run,) = run_sensitivity(half, ASSUMPTIONS, spec).variants
                self.assertAlmostEqual(
                    run.npv_eur, value * ASSUMPTIONS.annualization_factor - 1_000, places=4
                )

        spec = parse_sensitivity_spec(
            {"schema_version": "1.0", "parameters": {name: {"multipliers": [2]}}}
        )
        with self.assertRaisesRegex(SensitivitySpecError, f"{name} multipliers need a limit"):
            run_sensitivity(two_peaks(None), ASSUMPTIONS, spec)

    def test_a_missing_limit_is_pointed_out_once_in_a_sensitivity(self) -> None:
        spec = parse_sensitivity_spec(
            {
                "schema_version": "1.0",
                "parameters": {"market_price_level": {"multipliers": [0.9, 1.1]}},
            }
        )
        scenario = two_peaks(None)
        busy = replace(scenario, battery=replace(scenario.battery, energy_capacity_kwh=1_000))
        table = run_sensitivity(busy, ASSUMPTIONS, spec)
        self.assertIn("equivalent full cycle a day", " ".join(table.warnings))
        for run in table.variants:
            self.assertEqual(run.warnings, table.warnings)


if __name__ == "__main__":
    unittest.main()
