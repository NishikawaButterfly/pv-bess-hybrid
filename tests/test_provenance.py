"""What the two input hashes of a run identify, and what they leave out."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import fields, replace
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np

from pv_bess.io import load_scenario
from pv_bess.provenance import analysis_sha256, numpy_build, scenario_sha256

SAMPLE = Path(__file__).resolve().parents[1] / "sample-data" / "scenario.json"

# For every input of a scenario and of its assumptions, a value that the sample does not have.
OTHER_VALUES: dict[str, dict[str, Any]] = {
    "dataset": {
        "name": "Another series",
        "source": "Another source",
        "license_id": "CC-BY-4.0",
        "timezone_name": "Europe/Paris",
        "synthetic": False,
    },
    "battery": {
        "energy_capacity_kwh": 21_000.0,
        "max_charge_power_kw": 4_000.0,
        "max_discharge_power_kw": 4_000.0,
        "minimum_soc_fraction": 0.1,
        "maximum_soc_fraction": 0.9,
        "initial_soc_fraction": 0.6,
        "terminal_soc_fraction": 0.6,
        "charge_efficiency": 0.9,
        "discharge_efficiency": 0.9,
        "degradation_cost_eur_per_mwh_dc_discharged": 11.0,
        "max_equivalent_full_cycles_per_year": 300.0,
        "calendar_fade_fraction_per_year": 0.01,
        "cycling_fade_fraction_per_efc": 0.0001,
        "minimum_capacity_fraction": 0.2,
        "capacity_fraction": 0.9,
    },
    "grid": {
        "export_limit_kw": 4_000.0,
        "import_limit_kw": 2_000.0,
        "allow_grid_charging": True,
        "import_fee_eur_per_mwh": 5.0,
    },
    "financial": {
        "capex_eur": 1.0,
        "annual_fixed_opex_eur": 1.0,
        "project_life_years": 10,
        "discount_rate_fraction": 0.05,
        "annualization_factor": 360.0,
        "annual_benefit_degradation_fraction": 0.0,
        "annual_opex_escalation_fraction": 0.0,
        "yearly_schedule": "solved_each_year",
    },
}
# The years of a project set it; a scenario file has the whole capacity.
NOT_IN_A_FILE = {"capacity_fraction"}
FADE = {
    "calendar_fade_fraction_per_year",
    "cycling_fade_fraction_per_efc",
    "minimum_capacity_fraction",
}


class InputHashTests(unittest.TestCase):
    def setUp(self) -> None:
        sample, self.assumptions = load_scenario(SAMPLE)
        # With a fade and an import limit, each of the other inputs can change on its own.
        self.scenario = replace(
            sample,
            battery=replace(sample.battery, calendar_fade_fraction_per_year=0.02),
            grid=replace(sample.grid, import_limit_kw=1_000.0),
        )
        self.dispatch_hash = scenario_sha256(self.scenario)
        self.analysis_hash = analysis_sha256(self.scenario, self.assumptions)

    def test_the_name_of_a_scenario_is_not_in_its_hashes(self) -> None:
        renamed = replace(self.scenario, name="Another name")

        self.assertEqual(scenario_sha256(renamed), self.dispatch_hash)
        self.assertEqual(analysis_sha256(renamed, self.assumptions), self.analysis_hash)

    def test_the_layout_of_the_files_is_not_in_the_hashes(self) -> None:
        payload = json.loads(SAMPLE.read_text(encoding="utf-8"))
        backwards = {
            key: dict(reversed(value.items())) if isinstance(value, dict) else value
            for key, value in reversed(payload.items())
        }
        header, *rows = SAMPLE.with_name("hourly.csv").read_text(encoding="utf-8").splitlines()
        cells = [row.split(",") for row in rows]
        lines = [
            header,
            *(f"{time},{float(pv):.3f},{float(price):.3f}" for time, pv, price in cells),
        ]
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            (directory / "scenario.json").write_text(json.dumps(backwards), encoding="utf-8")
            (directory / "hourly.csv").write_bytes("\r\n".join(lines).encode())
            scenario, assumptions = load_scenario(directory / "scenario.json")
        sample, sample_assumptions = load_scenario(SAMPLE)

        self.assertEqual(scenario_sha256(scenario), scenario_sha256(sample))
        self.assertEqual(
            analysis_sha256(scenario, assumptions), analysis_sha256(sample, sample_assumptions)
        )

    def test_every_other_input_is_in_the_hash_it_belongs_to(self) -> None:
        blocks: dict[str, Any] = {
            "dataset": self.scenario.dataset,
            "battery": self.scenario.battery,
            "grid": self.scenario.grid,
            "financial": self.assumptions,
        }
        self.assertEqual(blocks.keys(), OTHER_VALUES.keys())
        for block, before in blocks.items():
            others = OTHER_VALUES[block]
            # The only currency is EUR.
            names = {field.name for field in fields(before)} - {"currency"}
            self.assertEqual(names, others.keys())
            for name, value in others.items():
                with self.subTest(block=block, name=name):
                    self.assertNotEqual(getattr(before, name), value)
                    after = replace(before, **{name: value})
                    scenario, assumptions = self.scenario, self.assumptions
                    if block == "financial":
                        assumptions = after
                    else:
                        scenario = replace(scenario, **{block: after})
                    dispatch_input = block != "financial" and name not in FADE

                    self.assertNotEqual(analysis_sha256(scenario, assumptions), self.analysis_hash)
                    self.assertEqual(
                        scenario_sha256(scenario) != self.dispatch_hash, dispatch_input
                    )

    def test_every_input_is_read_from_the_scenario_file(self) -> None:
        given = json.loads(SAMPLE.read_text(encoding="utf-8"))
        for block, others in OTHER_VALUES.items():
            given[block].update(
                {name: value for name, value in others.items() if name not in NOT_IN_A_FILE}
            )
        with tempfile.TemporaryDirectory() as directory:
            series = SAMPLE.with_name(given["time_series_csv"])
            (Path(directory) / series.name).write_bytes(series.read_bytes())
            path = Path(directory) / "scenario.json"
            path.write_text(json.dumps(given), encoding="utf-8")
            scenario, assumptions = load_scenario(path)
        read = {
            "dataset": scenario.dataset,
            "battery": scenario.battery,
            "grid": scenario.grid,
            "financial": assumptions,
        }
        for block, others in OTHER_VALUES.items():
            for name, value in others.items():
                if name in NOT_IN_A_FILE:
                    continue
                with self.subTest(block=block, name=name):
                    self.assertEqual(getattr(read[block], name), value)

    def test_every_value_of_the_series_is_in_the_hashes(self) -> None:
        first, *rest = self.scenario.intervals
        hour = timedelta(hours=1)
        changes = {
            "power": (replace(first, pv_power_kw=1.0), *rest),
            "price": (replace(first, market_price_eur_per_mwh=1.0), *rest),
            "time": tuple(
                replace(item, timestamp=item.timestamp + hour) for item in self.scenario.intervals
            ),
        }
        for name, intervals in changes.items():
            with self.subTest(name=name):
                changed = replace(self.scenario, intervals=intervals)
                self.assertNotEqual(scenario_sha256(changed), self.dispatch_hash)
                self.assertNotEqual(analysis_sha256(changed, self.assumptions), self.analysis_hash)

    def test_the_build_of_numpy_is_the_one_that_it_reports(self) -> None:
        blas = np.show_config(mode="dicts")["Build Dependencies"]["blas"]
        self.assertEqual(
            numpy_build(),
            {
                "numpy_version": np.__version__,
                "numpy_blas_name": blas["name"],
                "numpy_blas_version": blas["version"],
            },
        )

    def test_a_numpy_that_does_not_say_its_blas_is_no_error(self) -> None:
        for config in ({}, {"Build Dependencies": {}}, {"Build Dependencies": {"blas": {}}}):
            with self.subTest(config=config), patch.object(np, "show_config", return_value=config):
                self.assertEqual(
                    numpy_build(),
                    {
                        "numpy_version": np.__version__,
                        "numpy_blas_name": None,
                        "numpy_blas_version": None,
                    },
                )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
