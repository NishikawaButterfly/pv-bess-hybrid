from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

from pv_bess.cli import main
from pv_bess.dispatch import optimize_dispatch
from pv_bess.finance import evaluate_financials
from pv_bess.io import load_scenario, write_results

_OPENPYXL_AVAILABLE = find_spec("openpyxl") is not None
_SKIP_REASON = "the optional Excel dependency is not installed"


class ExportXlsxCommandTests(unittest.TestCase):
    run_directory: Path
    summary: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        cls.run_directory = Path(holder.name)
        scenario, assumptions = load_scenario(
            Path(__file__).resolve().parents[1] / "sample-data" / "scenario.json"
        )
        dispatch = optimize_dispatch(scenario)
        financial = evaluate_financials(dispatch, scenario, assumptions)
        summary_path, _ = write_results(cls.run_directory, dispatch, financial)
        cls.summary = json.loads(summary_path.read_text(encoding="utf-8"))

    def _export(self, source: Path, target: Path, *extra: str) -> int:
        with redirect_stdout(StringIO()):
            return main(["export-xlsx", "--input", str(source), "--output", str(target), *extra])

    @staticmethod
    def _summary_items(sheet: Any) -> dict[str, tuple[Any, Any]]:
        return {
            row[0]: (row[1], row[2])
            for row in sheet.iter_rows(min_row=2, max_col=3, values_only=True)
            if row[0] is not None
        }

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_export_writes_expected_sheets_and_key_cells(self) -> None:
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.xlsx"
            self.assertEqual(self._export(self.run_directory, target), 0)
            workbook = load_workbook(target)
            self.assertEqual(workbook.sheetnames, ["Summary", "Inputs", "Cash flows", "Dispatch"])

            summary_sheet = workbook["Summary"]
            self.assertEqual(summary_sheet["A1"].value, "Item")
            self.assertEqual(summary_sheet.freeze_panes, "A2")
            items = self._summary_items(summary_sheet)
            self.assertEqual(items["Scenario name"][0], self.summary["scenario_name"])
            self.assertEqual(
                items["Dispatch input SHA-256"][0], self.summary["dispatch_input_sha256"]
            )
            self.assertEqual(
                items["Analysis input SHA-256"][0], self.summary["analysis_input_sha256"]
            )
            solver = self.summary["solver"]
            self.assertEqual(
                items["NumPy"][0],
                f"{solver['numpy_version']} with {solver['numpy_blas_name']} "
                f"{solver['numpy_blas_version']}",
            )
            npv_value, npv_unit = items["Net present value"]
            self.assertAlmostEqual(npv_value, -3_818_737.07961859)
            self.assertEqual(npv_unit, "EUR")
            lcos_value, lcos_unit = items["Levelized cost of storage"]
            self.assertAlmostEqual(lcos_value, 265.9735362230494)
            self.assertEqual(lcos_unit, "EUR/MWh")
            self.assertEqual(items["Economic phase status"][0], "optimal")
            # The sample scenario has no fade, so the section is absent.
            self.assertNotIn("Calendar fade per year", items)
            column_a = [row[0].value for row in summary_sheet.iter_rows(min_col=1, max_col=1)]
            for limitation in self.summary["limitations"]:
                self.assertIn(limitation, column_a)
            # The sample's discount rate is ordinary, so no Warnings section.
            self.assertNotIn("Warnings", column_a)

            cash_sheet = workbook["Cash flows"]
            cash_flows = self.summary["financial_summary"]["cash_flows_eur"]
            self.assertEqual(cash_sheet["A1"].value, "Year")
            self.assertEqual(cash_sheet["B1"].value, "Cash flow (EUR)")
            self.assertEqual(cash_sheet.freeze_panes, "A2")
            self.assertEqual(cash_sheet.max_row, len(cash_flows) + 1)
            self.assertEqual(cash_sheet["A2"].value, 0)
            self.assertAlmostEqual(cash_sheet["B2"].value, cash_flows[0])
            last = cash_sheet.cell(row=len(cash_flows) + 1, column=2).value
            self.assertAlmostEqual(last, cash_flows[-1])

            dispatch_sheet = workbook["Dispatch"]
            self.assertEqual(dispatch_sheet["A1"].value, "Timestamp")
            self.assertEqual(dispatch_sheet.freeze_panes, "A2")
            self.assertEqual(dispatch_sheet.max_row, 25)
            self.assertEqual(dispatch_sheet["A2"].value, "2026-06-15T00:00:00+00:00")
            self.assertEqual(dispatch_sheet["B2"].value, 1.0)
            self.assertEqual(dispatch_sheet["C2"].value, 0.0)
            self.assertEqual(dispatch_sheet["D2"].value, 45.0)

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_percentage_like_discount_rate_warning_reaches_the_workbook(self) -> None:
        from openpyxl import load_workbook

        sample = Path(__file__).resolve().parents[1] / "sample-data" / "scenario.json"
        payload = json.loads(sample.read_text(encoding="utf-8"))
        payload["financial"]["discount_rate_fraction"] = 8
        with tempfile.TemporaryDirectory() as directory:
            directory_path = Path(directory)
            scenario_path = directory_path / "scenario.json"
            scenario_path.write_text(json.dumps(payload), encoding="utf-8")
            (directory_path / "hourly.csv").write_text(
                sample.with_name("hourly.csv").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            scenario, assumptions = load_scenario(scenario_path)
            dispatch = optimize_dispatch(scenario)
            financial = evaluate_financials(dispatch, scenario, assumptions)
            run_directory = directory_path / "run"
            write_results(run_directory, dispatch, financial)
            target = directory_path / "report.xlsx"
            self.assertEqual(self._export(run_directory, target), 0)
            summary_sheet = load_workbook(target)["Summary"]
            column_a = [row[0].value for row in summary_sheet.iter_rows(min_col=1, max_col=1)]
        self.assertIn("Warnings", column_a)
        self.assertTrue(
            any(isinstance(value, str) and "800%" in value for value in column_a),
            "the workbook must carry the warning text, not just the heading",
        )

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_percentage_like_opex_escalation_warning_reaches_the_workbook(self) -> None:
        from openpyxl import load_workbook

        sample = Path(__file__).resolve().parents[1] / "sample-data" / "scenario.json"
        payload = json.loads(sample.read_text(encoding="utf-8"))
        payload["financial"]["annual_opex_escalation_fraction"] = 1
        with tempfile.TemporaryDirectory() as directory:
            directory_path = Path(directory)
            scenario_path = directory_path / "scenario.json"
            scenario_path.write_text(json.dumps(payload), encoding="utf-8")
            (directory_path / "hourly.csv").write_text(
                sample.with_name("hourly.csv").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            scenario, assumptions = load_scenario(scenario_path)
            dispatch = optimize_dispatch(scenario)
            financial = evaluate_financials(dispatch, scenario, assumptions)
            run_directory = directory_path / "run"
            write_results(run_directory, dispatch, financial)
            target = directory_path / "report.xlsx"
            self.assertEqual(self._export(run_directory, target), 0)
            summary_sheet = load_workbook(target)["Summary"]
            column_a = [row[0].value for row in summary_sheet.iter_rows(min_col=1, max_col=1)]
        self.assertIn("Warnings", column_a)
        self.assertTrue(
            any(isinstance(value, str) and "100%" in value for value in column_a),
            "the workbook must carry the warning text, not just the heading",
        )

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_workbook_metadata_stays_anonymous(self) -> None:
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.xlsx"
            self.assertEqual(self._export(self.run_directory, target), 0)
            properties = load_workbook(target).properties
            self.assertEqual(properties.creator, "pv-bess-hybrid")
            self.assertIn(properties.lastModifiedBy, (None, "pv-bess-hybrid"))
            for attribute in ("title", "subject", "description", "keywords", "category"):
                self.assertIn(getattr(properties, attribute), (None, ""))

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_the_workbook_has_the_inputs_of_the_run(self) -> None:
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.xlsx"
            self.assertEqual(self._export(self.run_directory, target), 0)
            rows = list(load_workbook(target)["Inputs"].iter_rows(values_only=True))

        shown = {row[0]: row[1] for row in rows if row[0] is not None}
        for block, values in self.summary["inputs"].items():
            self.assertIn(block, shown)
            for key, value in values.items():
                with self.subTest(block=block, key=key):
                    self.assertEqual(shown[key], "n/a" if value is None else value)

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_a_name_of_an_input_that_looks_like_a_formula_stays_a_text(self) -> None:
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory() as directory:
            run_copy = self._changed_run(directory, inputs={"=1+1": {"=2+2": "=3+3"}})
            target = Path(directory) / "report.xlsx"
            self.assertEqual(self._export(run_copy, target), 0)
            sheet = load_workbook(target)["Inputs"]
            cells = [cell for row in sheet for cell in row if str(cell.value).startswith("=")]

        self.assertEqual([cell.value for cell in cells], ["=1+1", "=2+2", "=3+3"])
        self.assertEqual({cell.data_type for cell in cells}, {"s"})

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_a_run_of_an_earlier_release_has_no_sheet_of_inputs(self) -> None:
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory() as directory:
            run_copy = self._changed_run(directory)
            summary = {key: value for key, value in self.summary.items() if key != "inputs"}
            (run_copy / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
            target = Path(directory) / "report.xlsx"
            self.assertEqual(self._export(run_copy, target), 0)
            self.assertEqual(
                load_workbook(target).sheetnames, ["Summary", "Cash flows", "Dispatch"]
            )

    def _changed_run(self, directory: str, **changes: Any) -> Path:
        """Copy the run with other values in its summary."""

        run_copy = Path(directory) / "run"
        shutil.copytree(self.run_directory, run_copy)
        summary = json.dumps({**self.summary, **changes})
        (run_copy / "summary.json").write_text(summary, encoding="utf-8")
        return run_copy

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_a_text_that_looks_like_a_formula_stays_a_text(self) -> None:
        from openpyxl import load_workbook

        texts = ('=HYPERLINK("https://example.com","open")', "=1+1", "+1", "-1", "@A1", "#REF!")
        for text in texts:
            with self.subTest(text=text), tempfile.TemporaryDirectory() as directory:
                financial = {**self.summary["financial_summary"], "warnings": [text]}
                run_copy = self._changed_run(
                    directory, scenario_name=text, limitations=[text], financial_summary=financial
                )
                dispatch = (run_copy / "dispatch.csv").read_text(encoding="utf-8")
                first_time = dispatch.splitlines()[1].split(",")[2]
                quoted = '"' + text.replace('"', '""') + '"'
                (run_copy / "dispatch.csv").write_text(
                    dispatch.replace(first_time, quoted, 1), encoding="utf-8"
                )
                target = Path(directory) / "report.xlsx"
                self.assertEqual(self._export(run_copy, target), 0)

                cells = [
                    cell
                    for sheet in load_workbook(target)
                    for row in sheet.iter_rows()
                    for cell in row
                    if cell.value == text or cell.data_type in ("f", "e")
                ]
                self.assertEqual([cell.data_type for cell in cells], ["s"] * 4)
                # With the prefix, the text also survives an edit of the cell in Excel.
                prefixes = [cell.quotePrefix for cell in cells]
                self.assertEqual(prefixes, [text[0] in "=+-@"] * 4)

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_a_run_that_cannot_be_read_is_refused_with_a_reason(self) -> None:
        dispatch = (self.run_directory / "dispatch.csv").read_text(encoding="utf-8")
        summary = (self.run_directory / "summary.json").read_text(encoding="utf-8")
        npv = str(self.summary["financial_summary"]["npv_eur"])
        cases = (
            ("summary.json", "[" * 100_000, "invalid summary JSON"),
            ("summary.json", '{"a": ' + "9" * 5_000 + "}", "invalid summary JSON"),
            ("summary.json", summary.replace(npv, "NaN"), "NaN is not a number that JSON has"),
            ("summary.json", summary.replace(npv, "9" * 400), "invalid summary JSON: the number"),
            ("dispatch.csv", dispatch + "9" * 200_000 + "\n", "invalid dispatch.csv: field larger"),
        )
        for name, content, message in cases:
            with self.subTest(message=message), tempfile.TemporaryDirectory() as directory:
                run_copy = self._changed_run(directory)
                (run_copy / name).write_text(content, encoding="utf-8")
                with self.assertRaisesRegex(SystemExit, message):
                    self._export(run_copy, Path(directory) / "report.xlsx")

        with tempfile.TemporaryDirectory() as directory:
            run_copy = self._changed_run(directory, scenario_name="a bell \a")
            with self.assertRaisesRegex(SystemExit, "a workbook cannot hold: 'a bell"):
                self._export(run_copy, Path(directory) / "report.xlsx")

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_export_refuses_overwrite_without_force(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.xlsx"
            self.assertEqual(self._export(self.run_directory, target), 0)
            with self.assertRaisesRegex(SystemExit, "refusing to overwrite"):
                self._export(self.run_directory, target)
            self.assertEqual(self._export(self.run_directory, target, "--force"), 0)

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_absent_metrics_render_as_not_available(self) -> None:
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory() as directory:
            run_copy = Path(directory) / "run"
            shutil.copytree(self.run_directory, run_copy)
            summary_path = run_copy / "summary.json"
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
            for key in ("irr_fraction", "lcos_eur_per_mwh"):
                payload["financial_summary"][key] = None
            payload["dispatch_summary"]["curtailment_reduction_fraction"] = None
            payload["solver"]["backend_version"] = None
            payload["solver"]["numpy_blas_version"] = None
            for phase in payload["solver"]["phases"].values():
                phase["achieved_relative_mip_gap"] = None
            summary_path.write_text(json.dumps(payload), encoding="utf-8")

            target = Path(directory) / "report.xlsx"
            self.assertEqual(self._export(run_copy, target), 0)
            items = self._summary_items(load_workbook(target)["Summary"])
            self.assertEqual(items["Internal rate of return"][0], "n/a")
            self.assertEqual(items["Levelized cost of storage"][0], "n/a")
            self.assertEqual(items["Curtailment reduction"][0], "n/a")
            self.assertEqual(items["Economic phase achieved MIP gap"][0], "n/a")
            self.assertTrue(str(items["Backend"][0]).endswith("unknown"))
            name = payload["solver"]["numpy_blas_name"]
            self.assertTrue(str(items["NumPy"][0]).endswith(f" with {name} of unknown version"))

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_a_run_of_0_2_0_has_no_build_of_numpy(self) -> None:
        from openpyxl import load_workbook

        solver = {key: value for key, value in self.summary["solver"].items() if "numpy" not in key}
        with tempfile.TemporaryDirectory() as directory:
            run_copy = self._changed_run(directory, solver=solver)
            target = Path(directory) / "report.xlsx"
            self.assertEqual(self._export(run_copy, target), 0)
            self.assertNotIn("NumPy", self._summary_items(load_workbook(target)["Summary"]))

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_capacity_fade_section_renders_when_present(self) -> None:
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory() as directory:
            run_copy = Path(directory) / "run"
            shutil.copytree(self.run_directory, run_copy)
            summary_path = run_copy / "summary.json"
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
            payload["financial_summary"]["capacity_fade"] = {
                "calendar_fade_fraction_per_year": 0.02,
                "cycling_fade_fraction_per_efc": 0.004,
                "minimum_capacity_fraction": 0.85,
                "annualized_equivalent_full_cycles": 5.0,
                "capacity_fraction_by_year": [1.0, 0.96, 0.92, 0.88],
            }
            summary_path.write_text(json.dumps(payload), encoding="utf-8")

            target = Path(directory) / "report.xlsx"
            self.assertEqual(self._export(run_copy, target), 0)
            items = self._summary_items(load_workbook(target)["Summary"])
            self.assertAlmostEqual(items["Calendar fade per year"][0], 0.02)
            self.assertAlmostEqual(items["Cycling fade per equivalent full cycle"][0], 0.004)
            self.assertAlmostEqual(items["Minimum capacity fraction"][0], 0.85)
            self.assertAlmostEqual(items["Annualized equivalent full cycles"][0], 5.0)
            self.assertAlmostEqual(items["First-year capacity"][0], 1.0)
            self.assertAlmostEqual(items["Final-year capacity (year 4)"][0], 0.88)

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_export_rejects_mismatched_provenance_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run_copy = Path(directory) / "run"
            shutil.copytree(self.run_directory, run_copy)
            dispatch_path = run_copy / "dispatch.csv"
            tampered = dispatch_path.read_text(encoding="utf-8").replace(
                self.summary["dispatch_input_sha256"], "0" * 64
            )
            dispatch_path.write_text(tampered, encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "does not match the summary.json"):
                self._export(run_copy, Path(directory) / "report.xlsx")

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_export_rejects_malformed_dispatch_files(self) -> None:
        header_line, first_row = (
            (self.run_directory / "dispatch.csv").read_text(encoding="utf-8").splitlines()[:2]
        )
        fields = first_row.split(",")
        fields[3] = "not-a-number"
        cases = (
            ("a,b\n1,2\n", "header must be exactly"),
            (header_line + "\n", "contains no interval rows"),
            (header_line + "\n" + ",".join(fields) + "\n", "invalid dispatch.csv row 2"),
        )
        for content, message in cases:
            with self.subTest(message=message), tempfile.TemporaryDirectory() as directory:
                run_copy = Path(directory) / "run"
                shutil.copytree(self.run_directory, run_copy)
                (run_copy / "dispatch.csv").write_text(content, encoding="utf-8")
                with self.assertRaisesRegex(SystemExit, message):
                    self._export(run_copy, Path(directory) / "report.xlsx")

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_export_rejects_an_incomplete_summary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run_copy = Path(directory) / "run"
            shutil.copytree(self.run_directory, run_copy)
            summary_path = run_copy / "summary.json"
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
            del payload["solver"]
            summary_path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "not a complete run summary"):
                self._export(run_copy, Path(directory) / "report.xlsx")

    @unittest.skipUnless(_OPENPYXL_AVAILABLE, _SKIP_REASON)
    def test_export_reports_a_missing_run_directory(self) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            self.assertRaisesRegex(SystemExit, "error: cannot access"),
        ):
            self._export(Path(directory) / "absent", Path(directory) / "report.xlsx")

    def test_export_without_the_xlsx_extra_reports_a_clear_error(self) -> None:
        with (
            patch.dict(sys.modules, {"pv_bess.xlsx": None, "openpyxl": None}),
            self.assertRaisesRegex(SystemExit, r"pip install 'pv-bess-hybrid\[xlsx\]'"),
        ):
            main(
                [
                    "export-xlsx",
                    "--input",
                    str(self.run_directory),
                    "--output",
                    str(self.run_directory / "report.xlsx"),
                ]
            )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
