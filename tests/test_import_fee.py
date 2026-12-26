"""What is paid on top of the market price for energy from the grid."""

from __future__ import annotations

import csv
import importlib.util
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from typing import Any

from pv_bess.cli import main
from pv_bess.dispatch import optimize_dispatch
from pv_bess.finance import evaluate_financials
from pv_bess.models import DispatchResult, FinancialAssumptions, GridConfig, Scenario
from pv_bess.provenance import analysis_sha256, inputs_payload, scenario_sha256
from pv_bess.sensitivity import SensitivitySpecError, parse_sensitivity_spec, run_sensitivity
from tests.helpers import make_scenario

ROOT = Path(__file__).resolve().parents[1]
ASSUMPTIONS = FinancialAssumptions(
    capex_eur=1_000,
    annual_fixed_opex_eur=0,
    project_life_years=4,
    discount_rate_fraction=0,
    annualization_factor=4_380,
)


def buy_low_sell_high(
    fee: float | None, *, efficiency: tuple[float, float] = (1, 1), hours: float = 1
) -> Scenario:
    """An hour at EUR 10 and one at EUR 100, for a battery that can move 1 MWh between them."""

    grid = GridConfig(
        export_limit_kw=1_000,
        import_limit_kw=1_000,
        allow_grid_charging=True,
        import_fee_eur_per_mwh=fee,
    )
    scenario = make_scenario([0, 0], [10, 100], grid=grid, interval_hours=hours)
    charge, discharge = efficiency
    battery = replace(scenario.battery, charge_efficiency=charge, discharge_efficiency=discharge)
    return replace(scenario, battery=battery)


def fee_warnings(scenario: Scenario) -> list[str]:
    result = evaluate_financials(optimize_dispatch(scenario), scenario, ASSUMPTIONS)
    return [warning for warning in result.warnings if "import_fee_eur_per_mwh" in warning]


class ImportFeeTests(unittest.TestCase):
    def assert_adds_up(self, result: DispatchResult) -> None:
        for row in result.intervals:
            self.assertAlmostEqual(
                row.net_operating_value_eur,
                row.market_value_eur - row.import_fee_eur - row.degradation_cost_eur,
            )
        summary = result.summary
        self.assertAlmostEqual(
            summary.import_fee_eur, sum(row.import_fee_eur for row in result.intervals)
        )
        self.assertAlmostEqual(
            summary.operating_value_eur,
            sum(row.net_operating_value_eur for row in result.intervals),
        )

    def test_the_fee_is_paid_on_each_mwh_from_the_grid(self) -> None:
        for hours in (1, 0.5):
            with self.subTest(hours=hours):
                free = optimize_dispatch(buy_low_sell_high(None, hours=hours)).summary
                self.assertAlmostEqual(free.operating_value_eur, hours * (100 - 10 - 1))
                self.assertEqual(free.import_fee_eur, 0)

                result = optimize_dispatch(buy_low_sell_high(50, hours=hours))
                charged = result.summary
                self.assertAlmostEqual(charged.grid_charge_energy_mwh, hours)
                self.assertAlmostEqual(charged.market_value_eur, hours * (100 - 10))
                self.assertAlmostEqual(charged.import_fee_eur, hours * 50)
                self.assertAlmostEqual(charged.operating_value_eur, hours * (100 - 10 - 50 - 1))
                self.assertEqual(result.intervals[1].import_fee_eur, 0)
                self.assert_adds_up(result)

    def test_the_battery_stays_idle_once_the_fee_takes_the_spread(self) -> None:
        # One MWh from the grid costs 10 and the fee. It leaves 0.72 MWh to sell at 100, and a
        # reserve of 1 for each of the 0.9 MWh that leave the storage.
        break_even = 0.72 * 100 - 0.9 - 10
        for fee, energy in ((break_even - 0.01, 1), (break_even + 0.01, 0)):
            with self.subTest(fee=fee):
                result = optimize_dispatch(buy_low_sell_high(fee, efficiency=(0.9, 0.8)))
                self.assertAlmostEqual(result.summary.grid_charge_energy_mwh, energy, places=6)

    def test_a_fee_lowers_the_price_at_which_losing_energy_pays(self) -> None:
        # The battery starts and ends full. It can only give energy back and take more in again.
        full = replace(
            buy_low_sell_high(None).battery,
            initial_soc_fraction=1,
            terminal_soc_fraction=1,
            charge_efficiency=0.9,
            discharge_efficiency=0.8,
        )
        for fee in (0, 10):
            limit = -(1 * 0.9 + fee) / (1 - 0.9 * 0.8)
            for price, is_used in ((limit + 0.1, False), (limit - 0.1, True)):
                with self.subTest(fee=fee, price=price):
                    scenario = replace(buy_low_sell_high(fee), battery=full)
                    intervals = tuple(
                        replace(item, market_price_eur_per_mwh=price) for item in scenario.intervals
                    )
                    result = optimize_dispatch(replace(scenario, intervals=intervals))
                    self.assertEqual(result.summary.grid_charge_energy_mwh > 0.1, is_used)
                    self.assertEqual(result.summary.operating_value_eur > 1e-6, is_used)

    def test_energy_from_the_pv_pays_no_fee(self) -> None:
        grid = GridConfig(
            export_limit_kw=1_000,
            import_limit_kw=1_000,
            allow_grid_charging=True,
            import_fee_eur_per_mwh=20,
        )
        result = optimize_dispatch(make_scenario([600, 0], [10, 100], grid=grid))
        first = result.intervals[0]
        self.assertAlmostEqual(first.pv_charge_kw, 600)
        self.assertAlmostEqual(first.grid_charge_kw, 400)
        self.assertAlmostEqual(first.import_fee_eur, 0.4 * 20)
        self.assert_adds_up(result)

        # EUR 15 between the hours pays for the wear of EUR 1, and would not pay for a fee.
        scenario = make_scenario([1_000, 0], [50, 65], grid=grid)
        result = optimize_dispatch(scenario)
        self.assertAlmostEqual(result.intervals[0].pv_charge_kw, 1_000)
        self.assertAlmostEqual(result.summary.operating_value_eur, 65 - 1)
        periods = ASSUMPTIONS.project_life_years * ASSUMPTIONS.annualization_factor
        lcos = evaluate_financials(result, scenario, ASSUMPTIONS).lcos_eur_per_mwh
        self.assertAlmostEqual(lcos or 0, 50 + 1 + ASSUMPTIONS.capex_eur / periods)

    def test_the_levelized_cost_includes_the_fee(self) -> None:
        for fade in (0, 0.03):
            costs = []
            for fee in (0, 50):
                scenario = buy_low_sell_high(fee)
                battery = replace(scenario.battery, calendar_fade_fraction_per_year=fade)
                scenario = replace(scenario, battery=battery)
                result = evaluate_financials(optimize_dispatch(scenario), scenario, ASSUMPTIONS)
                costs.append(result.lcos_eur_per_mwh or 0)
            with self.subTest(fade=fade):
                self.assertAlmostEqual(costs[1] - costs[0], 50)

    def test_only_a_fee_changes_the_hashes(self) -> None:
        none, zero, some, more = (buy_low_sell_high(fee) for fee in (None, 0, 0.5, 0.6))
        for digest in (scenario_sha256, lambda scenario: analysis_sha256(scenario, ASSUMPTIONS)):
            self.assertEqual(digest(none), digest(zero))
            self.assertEqual(len({digest(none), digest(some), digest(more)}), 3)
        published = [
            inputs_payload(scenario, ASSUMPTIONS)["grid"]["import_fee_eur_per_mwh"]
            for scenario in (none, zero, some)
        ]
        self.assertEqual(published, [None, 0, 0.5])

    def test_energy_bought_without_a_fee_is_pointed_out(self) -> None:
        (warning,) = fee_warnings(buy_low_sell_high(None))
        self.assertIn("at the market price alone", warning)
        self.assertEqual(fee_warnings(buy_low_sell_high(0)), [])
        self.assertEqual(fee_warnings(buy_low_sell_high(5)), [])
        idle = replace(buy_low_sell_high(None), battery=make_scenario([0, 0], [0, 0]).battery)
        flat = tuple(replace(item, market_price_eur_per_mwh=50) for item in idle.intervals)
        self.assertEqual(fee_warnings(replace(idle, intervals=flat)), [])

    def test_a_fee_that_makes_no_sense_is_refused(self) -> None:
        for value in (-1, float("nan"), float("inf"), 1_000_001):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "import_fee_eur_per_mwh"),
            ):
                GridConfig(export_limit_kw=1, import_fee_eur_per_mwh=value)

    def test_a_sensitivity_says_how_much_fee_the_strategy_bears(self) -> None:
        periods = ASSUMPTIONS.project_life_years * ASSUMPTIONS.annualization_factor
        for scan, expected in (
            ({"values": [0, 40, 200]}, (69, 89, 49, 0)),
            ({"multipliers": [2]}, (69, 49)),
        ):
            spec = parse_sensitivity_spec(
                {"schema_version": "1.0", "parameters": {"import_fee_eur_per_mwh": scan}}
            )
            table = run_sensitivity(buy_low_sell_high(20), ASSUMPTIONS, spec)
            for run, value in zip((table.base, *table.variants), expected, strict=True):
                with self.subTest(run=run.label):
                    self.assertAlmostEqual(run.npv_eur, value * periods - ASSUMPTIONS.capex_eur)

    def test_a_sensitivity_points_out_the_missing_fee_once(self) -> None:
        spec = parse_sensitivity_spec(
            {
                "schema_version": "1.0",
                "parameters": {
                    "market_price_level": {"multipliers": [0.9, 1.1]},
                    "power_kw": {"values": [500]},
                },
            }
        )
        table = run_sensitivity(buy_low_sell_high(None), ASSUMPTIONS, spec)
        self.assertEqual(len(table.warnings), 1)
        for run in table.variants:
            self.assertEqual(run.warnings, table.warnings)

    def test_a_multiple_of_no_fee_is_refused(self) -> None:
        spec = parse_sensitivity_spec(
            {
                "schema_version": "1.0",
                "parameters": {"import_fee_eur_per_mwh": {"multipliers": [2]}},
            }
        )
        for fee in (None, 0):
            with (
                self.subTest(fee=fee),
                self.assertRaisesRegex(SensitivitySpecError, "import_fee_eur_per_mwh"),
            ):
                run_sensitivity(buy_low_sell_high(fee), ASSUMPTIONS, spec)


class PublishedFeeTests(unittest.TestCase):
    """The fee in the files of a run, and runs from before there was one."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def run_sample(self, name: str, **grid: Any) -> Path:
        scenario = json.loads((ROOT / "sample-data/scenario.json").read_text(encoding="utf-8"))
        scenario["grid"].update(import_limit_kw=5_000, allow_grid_charging=True, **grid)
        (self.root / "hourly.csv").write_bytes((ROOT / "sample-data/hourly.csv").read_bytes())
        path = self.root / f"{name}.json"
        path.write_text(json.dumps(scenario), encoding="utf-8")
        self.command("run", "--scenario", str(path), "--output", str(self.root / name))
        return self.root / name

    @staticmethod
    def command(*arguments: str) -> str:
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            main(list(arguments))
        return output.getvalue()

    def as_before(self, directory: Path) -> Path:
        """The files as version 0.2.0 wrote them: no fee among the figures or in the rows."""

        earlier = self.root / "earlier"
        earlier.mkdir()
        summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
        del summary["dispatch_summary"]["import_fee_eur"]
        del summary["inputs"]["grid"]["import_fee_eur_per_mwh"]
        (earlier / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
        text = (directory / "dispatch.csv").read_text(encoding="utf-8")
        rows = list(csv.reader(text.splitlines()))
        column = rows[0].index("import_fee_eur")
        with (earlier / "dispatch.csv").open("w", encoding="utf-8", newline="") as file:
            csv.writer(file, lineterminator="\n").writerows(
                row[:column] + row[column + 1 :] for row in rows
            )
        return earlier

    def test_the_schedule_and_the_summary_have_the_fee(self) -> None:
        directory = self.run_sample("fee", import_fee_eur_per_mwh=8)
        summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
        figures = summary["dispatch_summary"]
        self.assertGreater(figures["grid_charge_energy_mwh"], 1)
        self.assertAlmostEqual(figures["import_fee_eur"], 8 * figures["grid_charge_energy_mwh"])
        text = (directory / "dispatch.csv").read_text(encoding="utf-8")
        rows = list(csv.DictReader(text.splitlines()))
        for row in rows:
            self.assertAlmostEqual(
                float(row["import_fee_eur"]), float(row["grid_charge_kw"]) * 8 / 1_000
            )
            self.assertAlmostEqual(
                float(row["net_operating_value_eur"]),
                float(row["market_value_eur"])
                - float(row["import_fee_eur"])
                - float(row["degradation_cost_eur"]),
            )

    def test_a_run_from_before_the_fee_can_be_compared(self) -> None:
        earlier = self.as_before(self.run_sample("free"))
        later = self.run_sample("fee", import_fee_eur_per_mwh=8)
        self.command(
            "compare", "--input", str(earlier), str(later), "--output", str(self.root / "out")
        )
        text = (self.root / "out" / "comparison.json").read_text(encoding="utf-8")
        comparison = json.loads(text)
        self.assertEqual(
            [(row["name"], row["values"]) for row in comparison["inputs_that_differ"]],
            [("import_fee_eur_per_mwh", [None, 8.0])],
        )
        fee = next(row for row in comparison["results"] if row["name"] == "import_fee_eur")
        self.assertEqual(fee["values"][0], 0)
        self.assertGreater(fee["values"][1], 0)

    @unittest.skipIf(importlib.util.find_spec("openpyxl") is None, "openpyxl is not installed")
    def test_a_run_from_before_the_fee_can_be_exported(self) -> None:
        import openpyxl

        workbook = self.root / "run.xlsx"
        earlier = self.as_before(self.run_sample("free"))
        self.command("export-xlsx", "--input", str(earlier), "--output", str(workbook))
        rows = list(openpyxl.load_workbook(workbook)["Dispatch"].iter_rows(values_only=True))
        header = next(row for row in rows if "Import fee (EUR)" in row)
        column = header.index("Import fee (EUR)")
        self.assertEqual({row[column] for row in rows[rows.index(header) + 1 :]}, {0})

    def test_a_new_run_without_the_figure_is_damaged(self) -> None:
        directory = self.run_sample("fee", import_fee_eur_per_mwh=8)
        path = directory / "summary.json"
        summary = json.loads(path.read_text(encoding="utf-8"))
        del summary["dispatch_summary"]["import_fee_eur"]
        path.write_text(json.dumps(summary), encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "not a complete run summary.*import_fee_eur"):
            self.command(
                "compare", "--input", str(directory), str(directory), "--output", str(self.root)
            )

    def test_a_new_run_without_the_column_is_damaged(self) -> None:
        directory = self.run_sample("fee", import_fee_eur_per_mwh=8)
        earlier = self.as_before(directory)
        (directory / "dispatch.csv").write_bytes((earlier / "dispatch.csv").read_bytes())
        with self.assertRaisesRegex(SystemExit, "dispatch.csv has no import_fee_eur column"):
            self.command(
                "compare", "--input", str(directory), str(directory), "--output", str(self.root)
            )


if __name__ == "__main__":
    unittest.main()
