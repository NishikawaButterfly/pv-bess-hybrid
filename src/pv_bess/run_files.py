"""Read the two files that a run has published, and check that they belong together.

The Excel export and the comparison of runs start from here. Nothing in this module needs an
optional dependency.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from pv_bess.io import (
    _MAX_INTERVALS,
    DISPATCH_CSV_COLUMNS,
    ScenarioFileError,
    _json_value,
    _read_bounded_text,
)

# The files of version 0.2.0 and earlier have no fee on imports, because there was none.
_FEE = "import_fee_eur"
_COLUMNS_WITHOUT_FEE = tuple(name for name in DISPATCH_CSV_COLUMNS if name != _FEE)

_MAX_SUMMARY_BYTES = 5_000_000
_MAX_DISPATCH_BYTES = 100_000_000

# The figures of a summary: their key, what they are called, and their unit.
DISPATCH_FIGURES: tuple[tuple[str, str, str], ...] = (
    ("pv_energy_mwh", "PV energy", "MWh"),
    ("export_energy_mwh", "Export energy", "MWh"),
    ("grid_charge_energy_mwh", "Grid charge energy", "MWh"),
    ("battery_discharge_energy_mwh", "Battery discharge energy", "MWh"),
    ("curtailed_energy_mwh", "Curtailed energy", "MWh"),
    ("baseline_export_energy_mwh", "Baseline export energy", "MWh"),
    ("baseline_curtailed_energy_mwh", "Baseline curtailed energy", "MWh"),
    ("market_value_eur", "Market value", "EUR"),
    (_FEE, "Import fee", "EUR"),
    ("degradation_cost_eur", "Degradation cost", "EUR"),
    ("operating_value_eur", "Operating value", "EUR"),
    ("baseline_market_value_eur", "Baseline market value", "EUR"),
    ("incremental_operating_value_eur", "Incremental operating value", "EUR"),
    ("equivalent_full_cycles", "Equivalent full cycles", "cycles"),
    ("curtailment_reduction_fraction", "Curtailment reduction", "fraction"),
    ("ending_soc_kwh", "Ending SOC", "kWh DC"),
)

FINANCIAL_FIGURES: tuple[tuple[str, str, str], ...] = (
    ("npv_eur", "Net present value", "EUR"),
    ("irr_fraction", "Internal rate of return", "fraction"),
    ("simple_payback_years", "Simple payback", "years"),
    ("discounted_payback_years", "Discounted payback", "years"),
    ("lcos_eur_per_mwh", "Levelized cost of storage", "EUR/MWh"),
)


class ResultsFileError(ValueError):
    """Raised when a run directory is unreadable, malformed, or inconsistent."""


def _read_results_text(path: Path, maximum_bytes: int) -> str:
    try:
        return _read_bounded_text(path, maximum_bytes)
    except ScenarioFileError as exc:
        raise ResultsFileError(str(exc)) from exc


def load_run_directory(directory: str | Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Load and cross-check the ``summary.json``/``dispatch.csv`` pair of one run."""

    run_directory = Path(directory).resolve()
    summary_text = _read_results_text(run_directory / "summary.json", _MAX_SUMMARY_BYTES)
    try:
        summary = _json_value(summary_text)
    except ValueError as exc:
        raise ResultsFileError(f"invalid summary JSON: {exc}") from exc
    if not isinstance(summary, dict):
        raise ResultsFileError("summary.json must contain a JSON object")
    try:
        dispatch_hash = summary["dispatch_input_sha256"]
        analysis_hash = summary["analysis_input_sha256"]
    except KeyError as exc:
        raise ResultsFileError(f"summary.json is missing required key {exc}") from exc

    dispatch_text = _read_results_text(run_directory / "dispatch.csv", _MAX_DISPATCH_BYTES)
    try:
        rows = _dispatch_rows(dispatch_text, dispatch_hash, analysis_hash)
    except csv.Error as exc:
        raise ResultsFileError(f"invalid dispatch.csv: {exc}") from exc
    if _FEE not in rows[0]:
        figures = summary.get("dispatch_summary")
        if isinstance(figures, dict):
            if _FEE in figures:
                raise ResultsFileError(
                    f"dispatch.csv has no {_FEE} column, and summary.json has that figure"
                )
            figures[_FEE] = 0.0
        for row in rows:
            row[_FEE] = "0.0"
    return summary, rows


def _dispatch_rows(text: str, dispatch_hash: Any, analysis_hash: Any) -> list[dict[str, str]]:
    reader = csv.DictReader(text.splitlines())
    if tuple(reader.fieldnames or ()) not in (DISPATCH_CSV_COLUMNS, _COLUMNS_WITHOUT_FEE):
        raise ResultsFileError(
            "dispatch.csv header must be exactly: " + ",".join(DISPATCH_CSV_COLUMNS)
        )

    rows: list[dict[str, str]] = []
    for line_number, row in enumerate(reader, start=2):
        if len(rows) >= _MAX_INTERVALS:
            raise ResultsFileError(f"dispatch.csv exceeds the {_MAX_INTERVALS}-row limit")
        if None in row or None in row.values():
            raise ResultsFileError(f"invalid dispatch.csv row {line_number}: field count mismatch")
        if row["dispatch_input_sha256"] != dispatch_hash:
            raise ResultsFileError(
                f"dispatch.csv row {line_number} does not match the summary.json provenance hashes"
            )
        if row["analysis_input_sha256"] != analysis_hash:
            raise ResultsFileError(
                f"dispatch.csv row {line_number} does not match the summary.json provenance hashes"
            )
        rows.append(row)
    if not rows:
        raise ResultsFileError("dispatch.csv contains no interval rows")
    return rows
