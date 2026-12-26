"""Compare published runs: the inputs that differ between them, and their results.

Everything comes from the files of the runs. The scenario files are not needed, and nothing
is solved again.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from typing import Any

from pv_bess.io import _publish_text_pair, published_figures
from pv_bess.run_files import (
    DISPATCH_FIGURES,
    FINANCIAL_FIGURES,
    ResultsFileError,
    load_run_directory,
)

MAX_RUNS = 32

_RUN_KEYS = (
    "scenario_name",
    "generated_at_utc",
    "model_version",
    "dispatch_input_sha256",
    "analysis_input_sha256",
)


@dataclass(frozen=True, slots=True)
class _Run:
    label: str
    identity: dict[str, str]
    hours: float
    series_sha256: str
    inputs: dict[tuple[str, str], Any] | None
    """The inputs by block and name; ``None`` for a run of version 0.1.0, which has none."""
    figures: dict[str, float | None]
    warnings: list[str]


def _labels(directories: Sequence[Path]) -> list[str]:
    """Name each run after its directory, with a number when two have the same name."""

    seen: Counter[str] = Counter()
    labels = []
    for directory in directories:
        name = directory.resolve().name
        seen[name] += 1
        labels.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    return labels


def _figure(values: dict[str, Any], name: str) -> float | None:
    value = values[name]
    if value is not None and (isinstance(value, bool) or not isinstance(value, int | float)):
        raise TypeError(f"{name} must be a number or null")
    return value


def _inputs(summary: dict[str, Any]) -> dict[tuple[str, str], Any] | None:
    if "inputs" not in summary:
        return None
    blocks = summary["inputs"]
    if not isinstance(blocks, dict) or not all(isinstance(b, dict) for b in blocks.values()):
        raise TypeError("inputs must be an object with an object for each block")
    inputs = {
        (block, name): value for block, values in blocks.items() for name, value in values.items()
    }
    for (block, name), value in inputs.items():
        if isinstance(value, dict | list):
            raise TypeError(f"the input {block}.{name} must be a single value")
    return inputs


def _read_run(label: str, directory: Path) -> _Run:
    summary, rows = load_run_directory(directory)
    series = "".join(
        f"{row['timestamp']},{row['pv_power_kw']},{row['market_price_eur_per_mwh']}\n"
        for row in rows
    )
    try:
        financial = summary["financial_summary"]
        return _Run(
            label=label,
            identity={key: str(summary[key]) for key in _RUN_KEYS},
            hours=len(rows) * float(rows[0]["interval_hours"]),
            series_sha256=hashlib.sha256(series.encode()).hexdigest(),
            inputs=_inputs(summary),
            figures={
                **{
                    name: _figure(summary["dispatch_summary"], name)
                    for name, _, _ in DISPATCH_FIGURES
                },
                **{name: _figure(financial, name) for name, _, _ in FINANCIAL_FIGURES},
            },
            warnings=[str(warning) for warning in financial.get("warnings", [])],
        )
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ResultsFileError(
            f"{label}: summary.json is not a complete run summary: {exc!r}"
        ) from exc


def _inputs_that_differ(runs: Sequence[_Run]) -> list[dict[str, Any]]:
    known = [run.inputs for run in runs if run.inputs is not None]

    def values(name: tuple[str, str]) -> list[Any]:
        return [None if run.inputs is None else run.inputs.get(name) for run in runs]

    names = dict.fromkeys(name for inputs in known for name in inputs)
    rows: list[dict[str, Any]] = [
        {"block": block, "name": name, "values": values((block, name))}
        for block, name in names
        if any(inputs.get((block, name)) != known[0].get((block, name)) for inputs in known)
    ]
    digests = [run.series_sha256 for run in runs]
    if len(set(digests)) > 1:
        rows.append({"block": "time_series", "name": "sha256", "values": digests})
    return rows


def _warnings(runs: Sequence[_Run]) -> list[str]:
    """Say what makes the figures of these runs hard to compare."""

    warnings = []
    models = dict.fromkeys(run.identity["model_version"] for run in runs)
    if len(models) > 1:
        warnings.append(
            f"the runs come from more than one version of the model ({' and '.join(models)}), "
            "so a difference can come from the model and not from the inputs"
        )
    hours = dict.fromkeys(f"{run.hours:g} h" for run in runs)
    if len(hours) > 1:
        warnings.append(
            f"the runs cover different lengths of time ({' and '.join(hours)}): their energies, "
            "cycles and operating values are those of that time and not of a year"
        )
    warnings.extend(
        f"{run.label} does not say its inputs, because version 0.1.0 did not publish them, so "
        "what differs in them is not listed"
        for run in runs
        if run.inputs is None
    )
    same: dict[str, list[str]] = {}
    for run in runs:
        same.setdefault(run.identity["analysis_input_sha256"], []).append(run.label)
    warnings.extend(
        f"{' and '.join(labels)} have the same inputs, so a difference between them comes from "
        "the settings of the solver or from the versions of the software"
        for labels in same.values()
        if len(labels) > 1
    )
    return warnings


def compare_runs(directories: Sequence[str | Path]) -> dict[str, Any]:
    """Return the comparison of two or more run directories, as ``comparison.json`` has it."""

    paths = [Path(directory) for directory in directories]
    if not 2 <= len(paths) <= MAX_RUNS:
        raise ValueError(f"a comparison needs 2 to {MAX_RUNS} runs; received {len(paths)}")
    runs = [_read_run(label, path) for label, path in zip(_labels(paths), paths, strict=True)]

    results = []
    for name, title, unit in (*DISPATCH_FIGURES, *FINANCIAL_FIGURES):
        values = [run.figures[name] for run in runs]
        first = values[0]
        results.append(
            {
                "name": name,
                "title": title,
                "unit": unit,
                "values": values,
                "change_from_the_first": [
                    None if value is None or first is None else published_figures(value - first)
                    for value in values[1:]
                ],
            }
        )
    return {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "runs": [{"label": run.label, **run.identity, "warnings": run.warnings} for run in runs],
        "inputs_that_differ": _inputs_that_differ(runs),
        "results": results,
        "warnings": _warnings(runs),
    }


def _csv_cell(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    # A spreadsheet takes a text that begins like this for a formula, and these texts can
    # come from the scenario of somebody else. comparison.json has them as they are.
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{value}"
    return value


def _render_csv(comparison: dict[str, Any]) -> str:
    runs = comparison["runs"]
    labels = [run["label"] for run in runs]
    no_change = [None] * (len(runs) - 1)
    rows = [
        [
            "section",
            "quantity",
            "unit",
            *labels,
            *(f"{label} minus {labels[0]}" for label in labels[1:]),
        ],
        *(["run", key, None, *(run[key] for run in runs), *no_change] for key in _RUN_KEYS),
        *(
            ["input", f"{row['block']}.{row['name']}", None, *row["values"], *no_change]
            for row in comparison["inputs_that_differ"]
        ),
        *(
            ["result", row["name"], row["unit"], *row["values"], *row["change_from_the_first"]]
            for row in comparison["results"]
        ),
    ]
    buffer = StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(
        [_csv_cell(value) for value in row] for row in rows
    )
    return buffer.getvalue()


def write_comparison(
    output_directory: str | Path, comparison: dict[str, Any], *, force: bool = False
) -> tuple[Path, Path]:
    """Publish ``comparison.json`` and ``comparison.csv`` together, refusing silent overwrite."""

    output = Path(output_directory).resolve()
    json_path, csv_path = output / "comparison.json", output / "comparison.csv"
    existing = [path.name for path in (json_path, csv_path) if path.exists()]
    if existing and not force:
        raise FileExistsError(
            f"refusing to overwrite {', '.join(existing)}; pass --force to replace them"
        )
    output.mkdir(parents=True, exist_ok=True)
    text = json.dumps(comparison, allow_nan=False, indent=2, sort_keys=True) + "\n"
    _publish_text_pair(((json_path, text), (csv_path, _render_csv(comparison))))
    return json_path, csv_path
