"""At a price of zero, exporting PV and curtailing it are worth the same. The grid comes first."""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path

from pv_bess.dispatch import optimize_dispatch
from pv_bess.io import load_scenario
from pv_bess.models import GridConfig
from tests.helpers import make_scenario

SAMPLE = Path(__file__).resolve().parents[1] / "sample-data" / "scenario.json"


class ZeroPriceTests(unittest.TestCase):
    def test_pv_that_the_grid_can_take_is_exported(self) -> None:
        for minutes in (1, 5, 15, 30, 60):
            with self.subTest(minutes=minutes):
                result = optimize_dispatch(
                    make_scenario([800, 800, 800], [0, 0, 0], interval_hours=minutes / 60)
                )

                self.assertEqual([row.curtailed_pv_kw for row in result.intervals], [0, 0, 0])
                self.assertEqual([row.pv_export_kw for row in result.intervals], [800, 800, 800])
                self.assertEqual([row.pv_charge_kw for row in result.intervals], [0, 0, 0])

    def test_no_energy_is_stored_only_to_avoid_curtailing_it(self) -> None:
        # The battery could take the 300 kW above the grid limit and export them an hour
        # later, and with no degradation cost that would be worth the same.
        battery = make_scenario([0, 0], [0, 0]).battery
        free = replace(battery, degradation_cost_eur_per_mwh_dc_discharged=0.0)
        result = optimize_dispatch(
            make_scenario([800, 0], [0, 0], battery=free, grid=GridConfig(500))
        )

        self.assertEqual([row.pv_export_kw for row in result.intervals], [500, 0])
        self.assertEqual([row.curtailed_pv_kw for row in result.intervals], [300, 0])
        self.assertEqual([row.pv_charge_kw for row in result.intervals], [0, 0])

    def test_energy_that_is_stored_anyway_comes_from_what_would_be_curtailed(self) -> None:
        # The battery needs 1,000 kWh for the hour at EUR 100. Only the second hour has
        # PV above the grid limit, so charging there curtails nothing.
        battery = make_scenario([0, 0], [0, 0]).battery
        empty = replace(battery, initial_soc_fraction=0.0, terminal_soc_fraction=0.0)
        result = optimize_dispatch(
            make_scenario([1_000, 2_000, 1_000, 0], [0, 0, 0, 100], battery=empty)
        )

        for row, charge_kw in zip(result.intervals, [0, 1_000, 0, 0], strict=True):
            self.assertAlmostEqual(row.pv_charge_kw, charge_kw)
        self.assertAlmostEqual(result.summary.curtailed_energy_mwh, 0)

    def test_the_plant_does_not_curtail_more_than_the_same_plant_without_a_battery(self) -> None:
        sample, _ = load_scenario(SAMPLE)
        scenario = replace(
            sample,
            intervals=tuple(
                replace(item, market_price_eur_per_mwh=0.0)
                if 10 <= item.timestamp.hour <= 15
                else item
                for item in sample.intervals
            ),
        )
        summary = optimize_dispatch(scenario).summary

        self.assertAlmostEqual(summary.baseline_curtailed_energy_mwh, 1.6)
        self.assertAlmostEqual(summary.curtailed_energy_mwh, 0.0)
        self.assertAlmostEqual(summary.curtailment_reduction_fraction or 0, 1.0)
        self.assertAlmostEqual(summary.operating_value_eur, 1_767.52)

    def test_the_refinement_reports_throughput_alone(self) -> None:
        result = optimize_dispatch(make_scenario([800_000, 0], [0, 0], grid=GridConfig(500)))

        self.assertGreater(result.summary.curtailed_energy_mwh, 700)
        self.assertEqual(result.refinement_phase.objective_value, 0)

    def test_throughput_is_what_goes_in_and_what_leaves_the_cells(self) -> None:
        # 1,000 kWh from the grid store 800 kWh, which give 720 kWh back.
        battery = replace(
            make_scenario([0, 0], [0, 0]).battery, charge_efficiency=0.8, discharge_efficiency=0.9
        )
        grid = GridConfig(1_000, import_limit_kw=1_000, allow_grid_charging=True)
        result = optimize_dispatch(make_scenario([0, 0], [10, 100], battery=battery, grid=grid))

        self.assertEqual([row.grid_charge_kw for row in result.intervals], [1_000, 0])
        self.assertAlmostEqual(result.intervals[1].battery_export_kw, 720)
        self.assertAlmostEqual(result.refinement_phase.objective_value, 1.8)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
