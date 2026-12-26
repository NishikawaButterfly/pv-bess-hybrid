"""Optional Excel export of a completed run's published artifact pair.

The workbook re-reads ``summary.json`` and ``dispatch.csv`` exactly as
``pv-bess run`` published them: a Summary sheet with KPIs, solver metadata,
provenance hashes, and the limitations list; a Cash flows sheet with the
year-by-year series; and a Dispatch sheet with the per-interval columns.
Formatting stays sober -- bold headers, number formats, frozen header rows,
and column widths. Charts and semantic colors are deliberately absent.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Sequence
from contextlib import suppress
from io import BytesIO
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import IllegalCharacterError

from pv_bess.run_files import (
    DISPATCH_FIGURES,
    FINANCIAL_FIGURES,
    ResultsFileError,
    load_run_directory,
)

_CREATOR = "pv-bess-hybrid"

_EUR_FORMAT = "#,##0.00"
_ENERGY_FORMAT = "0.000"
_POWER_FORMAT = "#,##0.0"
_FRACTION_FORMAT = "0.0000"
_SCALAR_FORMAT = "0.00"
_GAP_FORMAT = "0.00E+00"

_BOLD_FONT = Font(bold=True)

_DISPATCH_COLUMNS: tuple[tuple[str, str, str | None], ...] = (
    ("timestamp", "Timestamp", None),
    ("interval_hours", "Interval (h)", _SCALAR_FORMAT),
    ("pv_power_kw", "PV power (kW)", _POWER_FORMAT),
    ("market_price_eur_per_mwh", "Market price (EUR/MWh)", _EUR_FORMAT),
    ("pv_export_kw", "PV export (kW)", _POWER_FORMAT),
    ("pv_charge_kw", "PV charge (kW)", _POWER_FORMAT),
    ("grid_charge_kw", "Grid charge (kW)", _POWER_FORMAT),
    ("battery_export_kw", "Battery export (kW)", _POWER_FORMAT),
    ("grid_export_kw", "Grid export (kW)", _POWER_FORMAT),
    ("curtailed_pv_kw", "Curtailed PV (kW)", _POWER_FORMAT),
    ("soc_start_kwh", "SOC start (kWh DC)", _POWER_FORMAT),
    ("soc_end_kwh", "SOC end (kWh DC)", _POWER_FORMAT),
    ("market_value_eur", "Market value (EUR)", _EUR_FORMAT),
    ("import_fee_eur", "Import fee (EUR)", _EUR_FORMAT),
    ("degradation_cost_eur", "Degradation cost (EUR)", _EUR_FORMAT),
    ("net_operating_value_eur", "Net operating value (EUR)", _EUR_FORMAT),
)

_FORMAT_OF_UNIT = {
    "MWh": _ENERGY_FORMAT,
    "EUR": _EUR_FORMAT,
    "EUR/MWh": _EUR_FORMAT,
    "kWh DC": _POWER_FORMAT,
    "cycles": _SCALAR_FORMAT,
    "years": _SCALAR_FORMAT,
    "fraction": _FRACTION_FORMAT,
}


def _write_text(cell: Any, text: str) -> None:
    """Write a text as it is: openpyxl takes ``=1+1`` for a formula and ``#REF!`` for an error."""

    try:
        cell.value = text
    except IllegalCharacterError as exc:
        raise ResultsFileError(f"the run has a text that a workbook cannot hold: {text!r}") from exc
    cell.data_type = "s"
    if text.startswith(("=", "+", "-", "@")):
        cell.quotePrefix = True


class _SheetWriter:
    """Append rows through an explicit cursor so spacer rows stay deterministic."""

    def __init__(self, sheet: Any) -> None:
        self._sheet = sheet
        self._row = 0

    def next_row(self) -> int:
        self._row += 1
        return self._row

    def header(self, *labels: str) -> None:
        row = self.next_row()
        for column, label in enumerate(labels, start=1):
            self._sheet.cell(row=row, column=column, value=label).font = _BOLD_FONT
        self._sheet.freeze_panes = "A2"

    def section(self, title: str) -> None:
        self.next_row()
        cell = self._sheet.cell(row=self.next_row(), column=1)
        _write_text(cell, title)
        cell.font = _BOLD_FONT

    def note(self, text: str) -> None:
        _write_text(self._sheet.cell(row=self.next_row(), column=1), text)

    def item(
        self,
        label: str,
        value: Any,
        unit: str = "",
        number_format: str | None = None,
    ) -> None:
        row = self.next_row()
        _write_text(self._sheet.cell(row=row, column=1), label)
        if value is None:
            self._sheet.cell(row=row, column=2, value="n/a")
        elif isinstance(value, str):
            _write_text(self._sheet.cell(row=row, column=2), value)
        else:
            cell = self._sheet.cell(row=row, column=2, value=value)
            if number_format is not None:
                cell.number_format = number_format
        if unit:
            self._sheet.cell(row=row, column=3, value=unit)


def _set_column_widths(sheet: Any, widths: Sequence[int]) -> None:
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def _populate_summary_sheet(sheet: Any, summary: dict[str, Any]) -> None:
    sheet.title = "Summary"
    _set_column_widths(sheet, (34, 70, 12))
    writer = _SheetWriter(sheet)
    writer.header("Item", "Value", "Unit")

    writer.section("Run")
    writer.item("Scenario name", summary["scenario_name"])
    writer.item("Generated at (UTC)", summary["generated_at_utc"])
    writer.item("Schema version", summary["schema_version"])
    writer.item("Model version", summary["model_version"])

    writer.section("Provenance")
    writer.item("Dispatch input SHA-256", summary["dispatch_input_sha256"])
    writer.item("Analysis input SHA-256", summary["analysis_input_sha256"])

    solver = summary["solver"]
    writer.section("Solver")
    writer.item("Interface", f"{solver['interface_name']} {solver['interface_version']}")
    writer.item("Backend", f"{solver['backend_name']} {solver['backend_version'] or 'unknown'}")
    if "numpy_version" in solver:  # Runs of 0.2.0 do not say it.
        blas = (
            f"{solver['numpy_blas_name'] or 'a BLAS'} "
            f"{solver['numpy_blas_version'] or 'of unknown version'}"
        )
        writer.item("NumPy", f"{solver['numpy_version']} with {blas}")
    writer.item(
        "Requested relative MIP gap",
        solver["requested_relative_mip_gap"],
        number_format=_GAP_FORMAT,
    )
    writer.item(
        "Time limit per phase",
        solver["time_limit_seconds_per_phase"],
        "s",
        _SCALAR_FORMAT,
    )
    for key, label in (("economic", "Economic phase"), ("refinement", "Refinement phase")):
        phase = solver["phases"][key]
        writer.item(f"{label} status", phase["status"])
        writer.item(
            f"{label} objective", phase["objective_value"], phase["objective_unit"], _EUR_FORMAT
        )
        writer.item(
            f"{label} achieved MIP gap",
            phase["achieved_relative_mip_gap"],
            number_format=_GAP_FORMAT,
        )

    dispatch_summary = summary["dispatch_summary"]
    writer.section("Dispatch KPIs")
    for key, label, unit in DISPATCH_FIGURES:
        writer.item(label, dispatch_summary[key], unit, _FORMAT_OF_UNIT[unit])

    financial_summary = summary["financial_summary"]
    writer.section("Financial KPIs")
    for key, label, unit in FINANCIAL_FIGURES:
        writer.item(label, financial_summary[key], unit, _FORMAT_OF_UNIT[unit])

    # Present only when the run modeled multi-year capacity fade; older
    # summaries and zero-fade runs have no capacity_fade block.
    capacity_fade = financial_summary.get("capacity_fade")
    if isinstance(capacity_fade, dict):
        fractions = capacity_fade["capacity_fraction_by_year"]
        if not isinstance(fractions, list) or not fractions:
            raise ValueError("capacity_fraction_by_year must be a non-empty array")
        writer.section("Capacity fade")
        writer.item(
            "Calendar fade per year",
            capacity_fade["calendar_fade_fraction_per_year"],
            "fraction",
            _FRACTION_FORMAT,
        )
        writer.item(
            "Cycling fade per equivalent full cycle",
            capacity_fade["cycling_fade_fraction_per_efc"],
            "fraction",
            _FRACTION_FORMAT,
        )
        writer.item(
            "Minimum capacity fraction",
            capacity_fade["minimum_capacity_fraction"],
            "fraction",
            _FRACTION_FORMAT,
        )
        writer.item(
            "Annualized equivalent full cycles",
            capacity_fade["annualized_equivalent_full_cycles"],
            "cycles/year",
            _SCALAR_FORMAT,
        )
        writer.item("First-year capacity", fractions[0], "fraction", _FRACTION_FORMAT)
        writer.item(
            f"Final-year capacity (year {len(fractions)})",
            fractions[-1],
            "fraction",
            _FRACTION_FORMAT,
        )

    # Absent from summaries published before the warning channel existed, and
    # empty for a run whose assumptions raised nothing.
    warnings = financial_summary.get("warnings")
    if isinstance(warnings, list) and warnings:
        writer.section("Warnings")
        for warning in warnings:
            writer.note(str(warning))

    writer.section("Limitations")
    for limitation in summary["limitations"]:
        writer.note(str(limitation))


def _populate_inputs_sheet(sheet: Any, inputs: dict[str, dict[str, Any]]) -> None:
    """List the inputs under the names that they have in a scenario file."""

    _set_column_widths(sheet, (48, 44))
    writer = _SheetWriter(sheet)
    writer.header("Input", "Value")
    for block, values in inputs.items():
        writer.section(block)
        for key, value in values.items():
            writer.item(key, value)


def _populate_cash_flow_sheet(sheet: Any, summary: dict[str, Any]) -> None:
    _set_column_widths(sheet, (8, 18))
    writer = _SheetWriter(sheet)
    writer.header("Year", "Cash flow (EUR)")
    for year, value in enumerate(summary["financial_summary"]["cash_flows_eur"]):
        row = writer.next_row()
        sheet.cell(row=row, column=1, value=year)
        sheet.cell(row=row, column=2, value=value).number_format = _EUR_FORMAT


def _float(row: dict[str, str], key: str, line_number: int) -> float:
    try:
        return float(row[key])
    except ValueError as exc:
        raise ResultsFileError(f"invalid dispatch.csv row {line_number}: {exc}") from exc


def _populate_dispatch_sheet(sheet: Any, dispatch_rows: Sequence[dict[str, str]]) -> None:
    _set_column_widths(
        sheet,
        (26, *(max(len(header) + 2, 12) for _, header, _ in _DISPATCH_COLUMNS[1:])),
    )
    writer = _SheetWriter(sheet)
    writer.header(*(header for _, header, _ in _DISPATCH_COLUMNS))
    for line_number, row in enumerate(dispatch_rows, start=2):
        excel_row = writer.next_row()
        _write_text(sheet.cell(row=excel_row, column=1), row["timestamp"])
        for column, (field, _, number_format) in enumerate(_DISPATCH_COLUMNS[1:], start=2):
            cell = sheet.cell(row=excel_row, column=column, value=_float(row, field, line_number))
            cell.number_format = number_format


def build_workbook(summary: dict[str, Any], dispatch_rows: Sequence[dict[str, str]]) -> Any:
    """Return an ``openpyxl`` workbook rendering one completed run."""

    workbook = Workbook()
    try:
        _populate_summary_sheet(workbook.active, summary)
        # Version 0.1.0 published no inputs.
        if "inputs" in summary:
            _populate_inputs_sheet(workbook.create_sheet("Inputs"), summary["inputs"])
        _populate_cash_flow_sheet(workbook.create_sheet("Cash flows"), summary)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ResultsFileError(f"summary.json is not a complete run summary: {exc!r}") from exc
    _populate_dispatch_sheet(workbook.create_sheet("Dispatch"), dispatch_rows)
    # Keep the file metadata anonymous: the project name is the only identity.
    workbook.properties.creator = _CREATOR
    workbook.properties.lastModifiedBy = _CREATOR
    return workbook


def _publish_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".stage.tmp",
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        temporary_path.replace(path)
    finally:
        with suppress(OSError):
            temporary_path.unlink(missing_ok=True)


def export_workbook(
    input_directory: str | Path,
    output_path: str | Path,
    *,
    force: bool = False,
) -> Path:
    """Build and atomically publish the workbook, refusing silent overwrite."""

    summary, dispatch_rows = load_run_directory(input_directory)
    workbook = build_workbook(summary, dispatch_rows)
    output = Path(output_path).resolve()
    if output.exists() and not force:
        raise FileExistsError(f"refusing to overwrite {output.name}; pass --force to replace it")
    buffer = BytesIO()
    workbook.save(buffer)
    _publish_bytes(output, buffer.getvalue())
    return output
