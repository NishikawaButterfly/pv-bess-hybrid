"""The figures of a result are published to six decimals, and the inputs as they came."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import redirect_stdout
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any

from pv_bess.cli import main

SAMPLE = Path(__file__).resolve().parents[1] / "sample-data"
INPUT_COLUMNS = ("interval_hours", "pv_power_kw", "market_price_eur_per_mwh")
PV_KW = 1234.56789012345
FADE_PER_CYCLE = 0.0000123456


def numbers(value: Any, name: str = "") -> Iterator[tuple[str, float]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from numbers(item, f"{name}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from numbers(item, f"{name}[{index}]")
    elif isinstance(value, float):
        yield name, value


class PublishedFigureTests(unittest.TestCase):
    """A day in steps of 20 minutes with efficiencies that leave long fractions."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        scenario = json.loads((SAMPLE / "scenario.json").read_text(encoding="utf-8"))
        scenario["battery"].update(charge_efficiency=0.93, discharge_efficiency=0.97)
        scenario["battery"].update(cycling_fade_fraction_per_efc=FADE_PER_CYCLE)
        scenario["grid"].update(import_limit_kw=5_000, allow_grid_charging=True)
        scenario["grid"].update(import_fee_eur_per_mwh=3.3)
        self.scenario = self.root / "scenario.json"
        self.scenario.write_text(json.dumps(scenario), encoding="utf-8")
        self.write_series(
            [
                (PV_KW * (24 <= step < 54), 61.7 - 17.3 * (step % 5) if step < 54 else 143.21)
                for step in range(72)
            ]
        )

    def write_series(self, steps: list[tuple[float, float]]) -> None:
        lines = ["timestamp,pv_power_kw,market_price_eur_per_mwh"]
        for number, (pv, price) in enumerate(steps):
            hour, minute = divmod(number * 20, 60)
            lines.append(f"2026-06-15T{hour:02}:{minute:02}:00+00:00,{pv!r},{price!r}")
        (self.root / "hourly.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def command(self, *arguments: str) -> None:
        with redirect_stdout(StringIO()):
            main([*arguments, "--scenario", str(self.scenario)])

    def run_files(self) -> tuple[dict[str, Any], list[dict[str, str]]]:
        self.command("run", "--output", str(self.root / "run"))
        summary = json.loads((self.root / "run/summary.json").read_text(encoding="utf-8"))
        text = (self.root / "run/dispatch.csv").read_text(encoding="utf-8")
        return summary, list(csv.DictReader(text.splitlines()))

    def assert_published(self, name: str, text: str) -> None:
        exponent = Decimal(text).as_tuple().exponent
        assert isinstance(exponent, int)
        self.assertGreaterEqual(exponent, -6, f"{name} = {text}")
        self.assertNotRegex(text, r"^-0(\.0*)?$", name)

    def test_the_schedule_has_no_residue(self) -> None:
        summary, rows = self.run_files()
        self.assertGreater(summary["dispatch_summary"]["grid_charge_energy_mwh"], 1)
        for row in rows:
            for name, text in list(row.items())[6:]:
                self.assert_published(name, text)

    def test_a_zero_has_no_sign(self) -> None:
        # Nothing to export, and a negative price.
        self.write_series([(0.0, -20.0)] * 3)
        scenario = json.loads(self.scenario.read_text(encoding="utf-8"))
        scenario["grid"].update(import_limit_kw=0, allow_grid_charging=False)
        self.scenario.write_text(json.dumps(scenario), encoding="utf-8")
        _, rows = self.run_files()
        self.assertEqual([row["market_value_eur"] for row in rows], ["0.0"] * 3)

    def test_the_summary_has_no_residue(self) -> None:
        summary, _ = self.run_files()
        for block in ("dispatch_summary", "financial_summary"):
            for name, value in numbers(summary[block]):
                if name != ".capacity_fade.cycling_fade_fraction_per_efc":
                    self.assert_published(f"{block}{name}", repr(value))

    def test_the_inputs_keep_every_digit(self) -> None:
        summary, rows = self.run_files()
        self.assertEqual({row["interval_hours"] for row in rows}, {repr(20 / 60)})
        self.assertEqual({float(row["pv_power_kw"]) for row in rows}, {0.0, PV_KW})
        self.assertIn(repr(61.7 - 17.3), {row["market_price_eur_per_mwh"] for row in rows})
        fade = summary["financial_summary"]["capacity_fade"]
        self.assertEqual(fade["cycling_fade_fraction_per_efc"], FADE_PER_CYCLE)
        self.assertEqual(summary["solver"]["requested_relative_mip_gap"], 1e-8)

    def test_the_rows_still_add_up_to_the_totals(self) -> None:
        summary, rows = self.run_files()
        totals = summary["dispatch_summary"]
        for column, total in (
            ("market_value_eur", totals["market_value_eur"]),
            ("import_fee_eur", totals["import_fee_eur"]),
            ("degradation_cost_eur", totals["degradation_cost_eur"]),
            ("net_operating_value_eur", totals["operating_value_eur"]),
        ):
            with self.subTest(column):
                added = sum(float(row[column]) for row in rows)
                self.assertAlmostEqual(added, total, delta=1e-6 * len(rows))

    def test_a_sensitivity_has_no_residue_but_its_own_values(self) -> None:
        spec = self.root / "spec.json"
        value = 0.912345678901
        scan = {"schema_version": "1.0", "parameters": {"charge_efficiency": {"values": [value]}}}
        spec.write_text(json.dumps(scan), encoding="utf-8")
        output = self.root / "table"
        self.command("sensitivity", "--spec", str(spec), "--output", str(output))
        text = (output / "sensitivity.csv").read_text(encoding="utf-8")
        base, variant = csv.DictReader(text.splitlines())
        self.assertEqual(variant["value"], repr(value))
        figures = [name for name in base if name.endswith(("_eur", "_years", "_mwh", "_fraction"))]
        self.assertGreater(len(figures), 5)
        table = json.loads((output / "sensitivity.json").read_text(encoding="utf-8"))
        self.assertEqual(table["variants"][0]["value"], value)
        for row, same in ((base, table["base"]), (variant, table["variants"][0])):
            for name in figures:
                if row[name]:
                    self.assert_published(name, row[name])
                    self.assertEqual(float(row[name]), same[name])

    def test_a_comparison_has_no_residue_in_its_differences(self) -> None:
        self.run_files()
        scenario = json.loads(self.scenario.read_text(encoding="utf-8"))
        scenario["grid"].update(import_fee_eur_per_mwh=9.7)
        self.scenario.write_text(json.dumps(scenario), encoding="utf-8")
        self.command("run", "--output", str(self.root / "dearer"))
        output = self.root / "comparison"
        with redirect_stdout(StringIO()):
            runs = [str(self.root / name) for name in ("run", "dearer")]
            main(["compare", "--input", *runs, "--output", str(output)])
        comparison = json.loads((output / "comparison.json").read_text(encoding="utf-8"))
        for row in comparison["results"]:
            for value in (*row["values"], *row["change_from_the_first"]):
                if value is not None:
                    self.assert_published(row["name"], repr(value))


if __name__ == "__main__":
    unittest.main()
