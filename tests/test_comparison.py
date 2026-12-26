"""``pv-bess compare``: the inputs that differ between runs, and their results side by side."""

from __future__ import annotations

import csv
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
from pv_bess.io import load_scenario, write_results
from pv_bess.models import MODEL_VERSION

SAMPLE = Path(__file__).resolve().parents[1] / "sample-data" / "scenario.json"
FINANCIAL_FIGURES = {
    "npv_eur",
    "irr_fraction",
    "simple_payback_years",
    "discounted_payback_years",
    "lcos_eur_per_mwh",
}


class ComparisonTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.scenario, self.assumptions = load_scenario(SAMPLE)
        self.base = self.run_of("base")

    def run_of(self, name: str, scenario: Any = None, assumptions: Any = None) -> Path:
        scenario, assumptions = scenario or self.scenario, assumptions or self.assumptions
        dispatch = optimize_dispatch(scenario)
        financial = evaluate_financials(dispatch, scenario, assumptions)
        write_results(self.directory / name, dispatch, financial)
        return self.directory / name

    def larger(self) -> Path:
        battery = replace(self.scenario.battery, energy_capacity_kwh=30_000.0)
        assumptions = replace(self.assumptions, capex_eur=7_500_000.0)
        return self.run_of("larger", replace(self.scenario, battery=battery), assumptions)

    def changed(self, name: str, source: Path, **changes: Any) -> Path:
        """Copy a run with other values in its summary."""

        target = self.directory / name
        target.mkdir()
        summary = {**self.summary(source), **changes}
        (target / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
        (target / "dispatch.csv").write_bytes((source / "dispatch.csv").read_bytes())
        return target

    @staticmethod
    def summary(run: Path) -> dict[str, Any]:
        return dict(json.loads((run / "summary.json").read_text(encoding="utf-8")))

    def compare(self, *runs: Path, options: tuple[str, ...] = ()) -> dict[str, Any]:
        """Run the command, and return its JSON with the lines of its CSV and of its output."""

        output = self.directory / "comparison"
        printed, errors = StringIO(), StringIO()
        arguments = ["compare", "--input", *map(str, runs), "--output", str(output), *options]
        with redirect_stdout(printed), redirect_stderr(errors):
            self.assertEqual(main(arguments), 0, errors.getvalue())
        comparison = json.loads((output / "comparison.json").read_text(encoding="utf-8"))
        with (output / "comparison.csv").open(encoding="utf-8", newline="") as file:
            comparison["csv"] = list(csv.reader(file))
        comparison["printed"] = printed.getvalue().splitlines()
        return dict(comparison)

    def refusal(self, *runs: Path) -> str:
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as refused:
            self.compare(*runs)
        return str(refused.exception)

    def test_only_the_inputs_that_differ_are_listed(self) -> None:
        comparison = self.compare(self.base, self.larger())

        self.assertEqual(
            comparison["inputs_that_differ"],
            [
                {
                    "block": "battery",
                    "name": "energy_capacity_kwh",
                    "values": [20_000.0, 30_000.0],
                },
                {"block": "financial", "name": "capex_eur", "values": [5_000_000.0, 7_500_000.0]},
            ],
        )
        self.assertEqual(comparison["warnings"], [])

    def test_the_results_are_those_of_the_runs(self) -> None:
        runs = [self.base, self.larger()]
        comparison = self.compare(*runs)

        summaries = [self.summary(run) for run in runs]
        results = {row["name"]: row for row in comparison["results"]}
        self.assertEqual(
            results.keys(), summaries[0]["dispatch_summary"].keys() | FINANCIAL_FIGURES
        )
        for block in ("dispatch_summary", "financial_summary"):
            for name in summaries[0][block].keys() & results.keys():
                with self.subTest(name=name):
                    first, second = (summary[block][name] for summary in summaries)
                    self.assertEqual(results[name]["values"], [first, second])
                    change = None if None in (first, second) else round(second - first, 6)
                    self.assertEqual(results[name]["change_from_the_first"], [change])
        self.assertEqual(results["npv_eur"]["unit"], "EUR")
        self.assertIsNone(results["simple_payback_years"]["values"][0])

    def test_the_csv_has_the_same_table(self) -> None:
        comparison = self.compare(self.base, self.larger())

        header, *rows = comparison["csv"]
        self.assertEqual(
            header, ["section", "quantity", "unit", "base", "larger", "larger minus base"]
        )
        table = {(section, quantity): rest for section, quantity, *rest in rows}
        self.assertEqual(len(table), len(rows))
        for row in comparison["inputs_that_differ"]:
            cells = table.pop(("input", f"{row['block']}.{row['name']}"))
            self.assertEqual(cells, ["", *map(str, row["values"]), ""])
        for row in comparison["results"]:
            values = [*row["values"], *row["change_from_the_first"]]
            cells = ["" if value is None else str(value) for value in values]
            self.assertEqual(table.pop(("result", row["name"])), [row["unit"], *cells])
        self.assertEqual({section for section, _ in table}, {"run"})
        for index, run in enumerate(comparison["runs"]):
            for (_, quantity), cells in table.items():
                self.assertEqual(cells[1 + index], run[quantity])

    def test_three_runs_are_compared_with_the_first(self) -> None:
        cheaper = self.run_of(
            "cheaper", assumptions=replace(self.assumptions, capex_eur=4_000_000.0)
        )
        comparison = self.compare(self.base, self.larger(), cheaper)

        self.assertEqual(
            [run["label"] for run in comparison["runs"]], ["base", "larger", "cheaper"]
        )
        npv = next(row for row in comparison["results"] if row["name"] == "npv_eur")
        first, second, third = npv["values"]
        self.assertEqual(npv["change_from_the_first"], [second - first, third - first])
        self.assertAlmostEqual(third - first, 1_000_000, places=4)
        self.assertEqual(comparison["csv"][0][-2:], ["larger minus base", "cheaper minus base"])

    def test_runs_of_the_same_name_are_told_apart(self) -> None:
        other = self.run_of("other/base")

        labels = [run["label"] for run in self.compare(self.base, other, self.base)["runs"]]

        self.assertEqual(labels, ["base", "base (2)", "base (3)"])

    def test_another_series_with_the_same_prices_in_brief_is_noticed(self) -> None:
        first, second, *rest = self.scenario.intervals
        swapped = (
            replace(first, market_price_eur_per_mwh=second.market_price_eur_per_mwh),
            replace(second, market_price_eur_per_mwh=first.market_price_eur_per_mwh),
            *rest,
        )
        other = self.run_of("other", replace(self.scenario, intervals=swapped))

        (row,) = self.compare(self.base, other)["inputs_that_differ"]

        self.assertEqual((row["block"], row["name"]), ("time_series", "sha256"))
        self.assertEqual(len(set(row["values"])), 2)

    def test_a_run_from_the_page_has_the_same_inputs(self) -> None:
        # JavaScript writes 365.0 as 365.
        text = (self.base / "summary.json").read_text(encoding="utf-8")
        page = self.changed("page", self.base)
        (page / "summary.json").write_text(text.replace(".0,", ","), encoding="utf-8")

        comparison = self.compare(self.base, page)

        self.assertEqual(comparison["inputs_that_differ"], [])
        (warning,) = comparison["warnings"]
        self.assertIn("base and page have the same inputs", warning)

    def test_what_makes_a_comparison_doubtful_is_said(self) -> None:
        larger = self.larger()
        half = replace(self.scenario, intervals=self.scenario.intervals[:12])
        old = {key: value for key, value in self.summary(self.base).items() if key != "inputs"}
        cases = {
            "other horizon": (
                self.run_of("half", half, replace(self.assumptions, annualization_factor=730.0)),
                "different lengths of time (24 h and 12 h)",
            ),
            "other model": (
                self.changed("older", larger, model_version="dispatch-milp-1.0"),
                f"more than one version of the model ({MODEL_VERSION} and dispatch-milp-1.0)",
            ),
        }
        for name, (run, message) in cases.items():
            with self.subTest(name):
                comparison = self.compare(self.base, run, options=("--force",))
                (warning,) = comparison["warnings"]
                self.assertIn(message, warning)
                self.assertIn(f"warning: {warning}", comparison["printed"])

        no_inputs = self.changed("no-inputs", self.base)
        (no_inputs / "summary.json").write_text(json.dumps(old), encoding="utf-8")
        comparison = self.compare(larger, no_inputs, options=("--force",))
        self.assertEqual(comparison["inputs_that_differ"], [])
        (warning,) = comparison["warnings"]
        self.assertIn("no-inputs does not say its inputs", warning)

    def test_the_warnings_of_each_run_are_kept(self) -> None:
        dear = self.run_of(
            "dear", assumptions=replace(self.assumptions, discount_rate_fraction=8.0)
        )

        comparison = self.compare(self.base, dear)

        self.assertEqual([len(run["warnings"]) for run in comparison["runs"]], [0, 1])
        self.assertTrue(
            any(line.startswith("warning: dear: discount_rate") for line in comparison["printed"])
        )

    def test_a_text_that_looks_like_a_formula_is_no_formula_in_the_csv(self) -> None:
        name = '=HYPERLINK("https://example.com","open")'
        run = self.changed("=1+1", self.larger(), scenario_name=name)

        comparison = self.compare(self.base, run)

        self.assertEqual(comparison["runs"][1]["label"], "=1+1")
        self.assertEqual(comparison["runs"][1]["scenario_name"], name)
        self.assertEqual(comparison["csv"][0][4:], ["'=1+1", "'=1+1 minus base"])
        cells = [cell for row in comparison["csv"] for cell in row]
        self.assertIn(f"'{name}", cells)
        self.assertEqual([cell for cell in cells if cell.startswith(("=", "+", "@"))], [])

    def test_runs_that_cannot_be_compared_are_refused_with_a_reason(self) -> None:
        summary = self.summary(self.base)
        text = {**summary["financial_summary"], "npv_eur": "a lot"}
        missing = {k: v for k, v in summary["dispatch_summary"].items() if k != "pv_energy_mwh"}
        cases = {
            "a comparison needs 2 to 32 runs": (self.base,),
            "summary.json": (self.base, self.directory / "absent"),
            "text: summary.json is not a complete run summary.*npv_eur": (
                self.base,
                self.changed("text", self.base, financial_summary=text),
            ),
            "missing: summary.json is not a complete run summary.*pv_energy_mwh": (
                self.base,
                self.changed("missing", self.base, dispatch_summary=missing),
            ),
            "list: summary.json is not a complete run summary.*inputs must be an object": (
                self.base,
                self.changed("list", self.base, inputs=[1]),
            ),
            "nested: summary.json is not a complete run summary.*grid.export_limit_kw must": (
                self.base,
                self.changed("nested", self.base, inputs={"grid": {"export_limit_kw": [1]}}),
            ),
        }
        for message, runs in cases.items():
            with self.subTest(message):
                self.assertRegex(self.refusal(*runs), message)
        self.assertFalse((self.directory / "comparison").exists())

    def test_an_earlier_comparison_is_replaced_only_on_request(self) -> None:
        larger = self.larger()
        self.compare(self.base, larger)

        self.assertIn("refusing to overwrite", self.refusal(self.base, larger))

        self.compare(self.base, larger, options=("--force",))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
