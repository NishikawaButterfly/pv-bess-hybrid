"""Bounded scenario ingestion and deterministic result export."""

from __future__ import annotations

import csv
import json
import os
import shutil
import stat
import tempfile
import warnings
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import asdict
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path
from typing import Any, NoReturn
from unicodedata import category

from pv_bess.models import (
    FIRST_YEAR_SCALED,
    SCHEMA_VERSION,
    BatteryConfig,
    DatasetMetadata,
    DispatchResult,
    FinancialAssumptions,
    FinancialResult,
    GridConfig,
    IntervalDispatch,
    IntervalInput,
    Scenario,
)
from pv_bess.provenance import numpy_build
from pv_bess.sensitivity import (
    SensitivityResult,
    SensitivityRun,
    SensitivitySpec,
    SensitivitySpecError,
    parse_sensitivity_spec,
)

_MAX_SCENARIO_BYTES = 1_000_000
_MAX_SENSITIVITY_SPEC_BYTES = 100_000
_MAX_TIME_SERIES_BYTES = 25_000_000
_MAX_INTERVALS = 100_000
_CSV_COLUMNS = ("timestamp", "pv_power_kw", "market_price_eur_per_mwh")
_RESULT_FILES = ("summary.json", "dispatch.csv")
_SENSITIVITY_FILES = ("sensitivity.json", "sensitivity.csv")
_SCHEDULES_DIRECTORY = "schedules"
_ROOT_KEYS = {
    "schema_version",
    "name",
    "time_series_csv",
    "dataset",
    "battery",
    "grid",
    "financial",
}
_DATASET_KEYS = {"name", "source", "license_id", "timezone_name", "currency", "synthetic"}
_BATTERY_KEYS = {
    "energy_capacity_kwh",
    "max_charge_power_kw",
    "max_discharge_power_kw",
    "minimum_soc_fraction",
    "maximum_soc_fraction",
    "initial_soc_fraction",
    "terminal_soc_fraction",
    "charge_efficiency",
    "discharge_efficiency",
    "degradation_cost_eur_per_mwh_dc_discharged",
    "calendar_fade_fraction_per_year",
    "cycling_fade_fraction_per_efc",
    "minimum_capacity_fraction",
    "max_equivalent_full_cycles_per_year",
}
_GRID_KEYS = {
    "export_limit_kw",
    "import_limit_kw",
    "allow_grid_charging",
    "import_fee_eur_per_mwh",
}
_FINANCIAL_KEYS = {
    "capex_eur",
    "annual_fixed_opex_eur",
    "project_life_years",
    "discount_rate_fraction",
    "annualization_factor",
    "annual_benefit_degradation_fraction",
    "annual_opex_escalation_fraction",
    "yearly_schedule",
}


class ScenarioFileError(ValueError):
    """Raised when a scenario file is unsafe, malformed, or unsupported."""


def _is_plain_text(text: str) -> bool:
    """Whether a text has no control characters and no half of a surrogate pair.

    JSON can escape both. A half cannot be written as UTF-8, so no report could hold it.
    """

    return not any(category(character) in ("Cc", "Cs") for character in text)


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if not _is_plain_text(key):
            raise ScenarioFileError(f"invalid JSON key: {key!r}")
        if key in result:
            raise ScenarioFileError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_unknown_keys(mapping: dict[str, Any], name: str, allowed: set[str]) -> None:
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise ScenarioFileError(f"unknown {name} key(s): {', '.join(unknown)}")


def _read_bounded_text(path: Path, maximum_bytes: int) -> str:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ScenarioFileError(f"cannot access {path}: {exc}") from exc
    if size > maximum_bytes:
        raise ScenarioFileError(f"{path.name} exceeds the {maximum_bytes}-byte limit")
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ScenarioFileError(f"cannot read {path} as UTF-8: {exc}") from exc


def _decoded(content: bytes, name: str) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeError as exc:
        raise ScenarioFileError(f"{name} is not UTF-8 text: {exc}") from exc


def _refuse_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not a number that JSON has")


def _json_float(text: str) -> float:
    value = float(text)
    if not isfinite(value):
        shown = text if len(text) <= 20 else f"{text[:20]}…"
        raise ValueError(f"the number {shown} is out of range")
    return value


def _json_int(text: str) -> int:
    _json_float(text)
    return int(text)


def _json_value(text: str) -> Any:
    """Parse JSON text. A ``ValueError`` says why it cannot be read.

    Python alone would read ``NaN`` and ``Infinity``, which JSON does not have, ``1e400`` as
    infinity, and whole numbers that no float can hold.
    """

    try:
        return json.loads(
            text,
            object_pairs_hook=_unique_json_object,
            parse_constant=_refuse_constant,
            parse_float=_json_float,
            parse_int=_json_int,
        )
    except RecursionError as exc:
        raise ValueError("its values are nested too deeply") from exc


def _mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ScenarioFileError(f"{name} must be a JSON object")
    return value


def _required_string(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ScenarioFileError(f"{key} must be a non-blank string")
    text = value.strip()
    if not _is_plain_text(text):
        raise ScenarioFileError(
            f"{key} must not contain control characters or halves of surrogate pairs"
        )
    return text


def _number(mapping: dict[str, Any], key: str, default: float | None = None) -> float:
    value = mapping.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ScenarioFileError(f"{key} must be a JSON number")
    return float(value)


def _integer(mapping: dict[str, Any], key: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ScenarioFileError(f"{key} must be a JSON integer")
    return value


def _boolean(mapping: dict[str, Any], key: str, default: bool) -> bool:
    value = mapping.get(key, default)
    if not isinstance(value, bool):
        raise ScenarioFileError(f"{key} must be true or false")
    return value


def _optional_number(mapping: dict[str, Any], key: str) -> float | None:
    if key not in mapping or mapping[key] is None:
        return None
    return _number(mapping, key)


def _resolve_companion(base_directory: Path, relative_name: str) -> Path:
    candidate = Path(relative_name)
    if candidate.is_absolute():
        raise ScenarioFileError("time_series_csv must be a relative path")
    resolved_base = base_directory.resolve()
    resolved = (resolved_base / candidate).resolve()
    if not resolved.is_relative_to(resolved_base):
        raise ScenarioFileError("time_series_csv must stay inside the scenario directory")
    return resolved


def _parse_intervals(text: str) -> tuple[IntervalInput, ...]:
    try:
        return _parse_csv(csv.DictReader(text.splitlines()))
    except csv.Error as exc:
        raise ScenarioFileError(f"invalid CSV: {exc}") from exc


def _parse_csv(reader: csv.DictReader[str]) -> tuple[IntervalInput, ...]:
    if reader.fieldnames is None or tuple(reader.fieldnames) != _CSV_COLUMNS:
        raise ScenarioFileError("CSV header must be exactly: " + ",".join(_CSV_COLUMNS))

    intervals: list[IntervalInput] = []
    for row in reader:
        if len(intervals) >= _MAX_INTERVALS:
            raise ScenarioFileError(f"CSV exceeds the {_MAX_INTERVALS}-row limit")
        try:
            if None in row:
                raise ValueError("row contains more fields than the declared header")
            raw_timestamp = row["timestamp"].strip()
            if raw_timestamp.endswith("Z"):
                raw_timestamp = raw_timestamp[:-1] + "+00:00"
            timestamp = datetime.fromisoformat(raw_timestamp)
            pv_power_kw = float(row["pv_power_kw"])
            price = float(row["market_price_eur_per_mwh"])
            intervals.append(
                IntervalInput(
                    timestamp=timestamp,
                    pv_power_kw=pv_power_kw,
                    market_price_eur_per_mwh=price,
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ScenarioFileError(f"invalid CSV row {reader.line_num}: {exc}") from exc
    return tuple(intervals)


def load_scenario(path: str | Path) -> tuple[Scenario, FinancialAssumptions]:
    """Load a versioned JSON scenario and its sibling CSV without side effects."""

    scenario_path = Path(path).resolve()
    return _parse_scenario(
        _read_bounded_text(scenario_path, _MAX_SCENARIO_BYTES),
        scenario_path.parent,
        lambda companion: _read_bounded_text(companion, _MAX_TIME_SERIES_BYTES),
    )


def parse_scenario(scenario: bytes, time_series: bytes) -> tuple[Scenario, FinancialAssumptions]:
    """Load a scenario from the contents of its two files.

    ``time_series_csv`` must name a file inside the directory of the scenario, as for
    ``load_scenario``, but no file is opened.
    """

    return _parse_scenario(
        _decoded(scenario, "the scenario"),
        Path.cwd(),
        lambda _: _decoded(time_series, "the time series"),
    )


def _parse_scenario(
    text: str, directory: Path, read_companion: Callable[[Path], str]
) -> tuple[Scenario, FinancialAssumptions]:
    try:
        payload = _json_value(text)
    except ScenarioFileError:
        raise
    except ValueError as exc:
        raise ScenarioFileError(f"invalid scenario JSON: {exc}") from exc
    root = _mapping(payload, "scenario")
    _reject_unknown_keys(root, "scenario", _ROOT_KEYS)
    if root.get("schema_version") != SCHEMA_VERSION:
        raise ScenarioFileError(
            f"schema_version must be {SCHEMA_VERSION!r}; received {root.get('schema_version')!r}"
        )

    dataset_data = _mapping(root.get("dataset"), "dataset")
    battery_data = _mapping(root.get("battery"), "battery")
    grid_data = _mapping(root.get("grid"), "grid")
    financial_data = _mapping(root.get("financial"), "financial")
    _reject_unknown_keys(dataset_data, "dataset", _DATASET_KEYS)
    _reject_unknown_keys(battery_data, "battery", _BATTERY_KEYS)
    _reject_unknown_keys(grid_data, "grid", _GRID_KEYS)
    _reject_unknown_keys(financial_data, "financial", _FINANCIAL_KEYS)
    csv_path = _resolve_companion(directory, _required_string(root, "time_series_csv"))

    try:
        dataset = DatasetMetadata(
            name=_required_string(dataset_data, "name"),
            source=_required_string(dataset_data, "source"),
            license_id=_required_string(dataset_data, "license_id"),
            timezone_name=_required_string(dataset_data, "timezone_name"),
            currency=_required_string(dataset_data, "currency").upper(),
            synthetic=_boolean(dataset_data, "synthetic", True),
        )
        battery = BatteryConfig(
            energy_capacity_kwh=_number(battery_data, "energy_capacity_kwh"),
            max_charge_power_kw=_number(battery_data, "max_charge_power_kw"),
            max_discharge_power_kw=_number(battery_data, "max_discharge_power_kw"),
            minimum_soc_fraction=_number(battery_data, "minimum_soc_fraction", 0.10),
            maximum_soc_fraction=_number(battery_data, "maximum_soc_fraction", 0.90),
            initial_soc_fraction=_number(battery_data, "initial_soc_fraction", 0.50),
            terminal_soc_fraction=_optional_number(battery_data, "terminal_soc_fraction"),
            charge_efficiency=_number(battery_data, "charge_efficiency", 0.95),
            discharge_efficiency=_number(battery_data, "discharge_efficiency", 0.95),
            degradation_cost_eur_per_mwh_dc_discharged=_number(
                battery_data,
                "degradation_cost_eur_per_mwh_dc_discharged",
                0.0,
            ),
            calendar_fade_fraction_per_year=_number(
                battery_data, "calendar_fade_fraction_per_year", 0.0
            ),
            cycling_fade_fraction_per_efc=_number(
                battery_data, "cycling_fade_fraction_per_efc", 0.0
            ),
            minimum_capacity_fraction=_number(battery_data, "minimum_capacity_fraction", 0.0),
            max_equivalent_full_cycles_per_year=_optional_number(
                battery_data, "max_equivalent_full_cycles_per_year"
            ),
        )
        grid = GridConfig(
            export_limit_kw=_number(grid_data, "export_limit_kw"),
            import_limit_kw=_number(grid_data, "import_limit_kw", 0.0),
            allow_grid_charging=_boolean(grid_data, "allow_grid_charging", False),
            import_fee_eur_per_mwh=_optional_number(grid_data, "import_fee_eur_per_mwh"),
        )
        financial = FinancialAssumptions(
            capex_eur=_number(financial_data, "capex_eur"),
            annual_fixed_opex_eur=_number(financial_data, "annual_fixed_opex_eur"),
            project_life_years=_integer(financial_data, "project_life_years"),
            discount_rate_fraction=_number(financial_data, "discount_rate_fraction"),
            annualization_factor=_number(financial_data, "annualization_factor", 1.0),
            annual_benefit_degradation_fraction=_number(
                financial_data, "annual_benefit_degradation_fraction", 0.0
            ),
            annual_opex_escalation_fraction=_number(
                financial_data, "annual_opex_escalation_fraction", 0.0
            ),
            yearly_schedule=(
                _required_string(financial_data, "yearly_schedule")
                if "yearly_schedule" in financial_data
                else FIRST_YEAR_SCALED
            ),
        )
        scenario = Scenario(
            name=_required_string(root, "name"),
            intervals=_parse_intervals(read_companion(csv_path)),
            battery=battery,
            grid=grid,
            dataset=dataset,
        )
    except ValueError as exc:
        if isinstance(exc, ScenarioFileError):
            raise
        raise ScenarioFileError(str(exc)) from exc
    return scenario, financial


def load_sensitivity_spec(path: str | Path) -> SensitivitySpec:
    """Load a bounded one-at-a-time sensitivity spec without side effects."""

    spec_path = Path(path).resolve()
    text = _read_bounded_text(spec_path, _MAX_SENSITIVITY_SPEC_BYTES)
    try:
        payload = _json_value(text)
    except ScenarioFileError:
        raise
    except ValueError as exc:
        raise SensitivitySpecError(f"invalid sensitivity spec JSON: {exc}") from exc
    return parse_sensitivity_spec(payload)


# The backup is not the longer one: where the staged name still fits into the longest path
# that Windows takes, the backup must fit too, or it could not be removed.
_STAGE_SUFFIX = ".stage.tmp"
_BACKUP_SUFFIX = ".bak.tmp"


class LeftBehindWarning(UserWarning):
    """An earlier result was replaced, and could not be removed."""


class PublicationError(RuntimeError):
    """The results were not written, and the earlier ones could not all be put back."""


def _stage_text(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=_STAGE_SUFFIX,
        text=True,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        with suppress(OSError):
            temporary_path.unlink(missing_ok=True)
        raise
    return temporary_path


def _reserve_backup_path(path: Path) -> Path:
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=_BACKUP_SUFFIX,
    )
    os.close(descriptor)
    backup_path = Path(temporary_name)
    backup_path.unlink()
    return backup_path


def _clear_read_only(function: Callable[..., object], path: str, error: BaseException) -> None:
    """Let :func:`shutil.rmtree` remove a read-only entry, which Windows otherwise refuses.

    An entry with more than one hard link is left alone and its error raised
    again: the attribute belongs to every name of the file, some possibly
    outside the tree, so clearing it would change a file this module does not
    own. The tree then stays where it was moved, as a file target's backup
    already does when it cannot be removed.
    """

    if os.lstat(path).st_nlink > 1:
        raise error
    os.chmod(path, stat.S_IWRITE)
    function(path)


def _remove_file(path: Path) -> None:
    """Remove a file or a link, and a read-only file on Windows as well.

    A link is never followed, and a directory in the place of a file stays.
    """

    try:
        path.unlink(missing_ok=True)
    except PermissionError as exc:
        if path.is_symlink() or path.is_junction() or path.is_dir():
            raise
        _clear_read_only(os.unlink, str(path), exc)


def _remove_tree(path: Path) -> None:
    """Remove a directory this module staged, published, or moved aside, or a file in its place.

    A link, a symlink or a Windows junction alike, is removed as a link and
    never followed, so nothing outside the output directory is touched.
    """

    if path.is_dir() and not path.is_symlink() and not path.is_junction():
        shutil.rmtree(path, onexc=_clear_read_only)
    else:
        _remove_file(path)


def _write_new_text(path: Path, content: str) -> None:
    """Create ``path`` and write ``content`` durably, as :func:`_stage_text` does."""

    with path.open("x", encoding="utf-8", newline="") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())


def _stage_directory(target: Path, files: Iterable[tuple[str, str]]) -> Path:
    """Write every file into a fresh hidden directory beside ``target``.

    The directory is private to this publication, so each file is created under
    its final name, keeping staged paths as short as possible; files are taken
    one at a time, so a caller can render each only when it is written.
    """

    target.parent.mkdir(parents=True, exist_ok=True)
    staged = Path(
        tempfile.mkdtemp(dir=target.parent, prefix=f".{target.name}.", suffix=_STAGE_SUFFIX)
    )
    try:
        for name, content in files:
            _write_new_text(staged / name, content)
    except Exception:
        with suppress(OSError):
            _remove_tree(staged)
        raise
    return staged


def _publish_text_pair(
    artifacts: tuple[tuple[Path, str], ...],
    directories: tuple[tuple[Path, Iterable[tuple[str, str]]], ...] = (),
) -> None:
    """Stage all artifacts, publish them together, and restore the prior set on failure.

    ``directories`` are published whole and after the files: each is written
    into a hidden staging directory and swapped into place, so a directory
    appears complete or not at all, and one it replaces is removed with it.
    Only those directories are ever removed recursively; every file target is
    handled exactly as it always was, so whatever occupies a file target's
    name is moved aside, never deleted recursively.
    """

    staged: dict[Path, Path] = {}
    backups: dict[Path, Path] = {}
    published: set[Path] = set()
    trees = {target for target, _ in directories}
    targets = (*(target for target, _ in artifacts), *(target for target, _ in directories))

    def discard(target: Path, path: Path) -> None:
        if target in trees:
            _remove_tree(path)
        else:
            _remove_file(path)

    try:
        for target, content in artifacts:
            staged[target] = _stage_text(target, content)
        for target, files in directories:
            staged[target] = _stage_directory(target, files)

        for target in targets:
            # A directory target may be a link; lexists sees a dangling one.
            if os.path.lexists(target) if target in trees else target.exists():
                backup = _reserve_backup_path(target)
                target.replace(backup)
                backups[target] = backup

        for target in targets:
            staged[target].replace(target)
            published.add(target)
    except Exception as publication_error:
        rollback_errors: list[OSError] = []
        for target in published.difference(backups):
            try:
                discard(target, target)
            except OSError as exc:
                rollback_errors.append(exc)
        for target, backup in reversed(tuple(backups.items())):
            try:
                # A file backup overwrites its published successor in one step;
                # a directory cannot be replaced onto, so its successor goes first.
                if target in published and target in trees:
                    _remove_tree(target)
                backup.replace(target)
            except OSError as exc:
                rollback_errors.append(exc)
        if rollback_errors:
            raise PublicationError(
                "result publication failed and rollback was incomplete; "
                "preserve hidden backup files for recovery"
            ) from publication_error
        raise
    else:
        for target, backup in backups.items():
            try:
                discard(target, backup)
            except OSError:
                warnings.warn(
                    f"the previous {target.name} could not be removed and is now {backup}",
                    LeftBehindWarning,
                    stacklevel=3,
                )
    finally:
        for target, temporary_path in staged.items():
            with suppress(OSError):
                discard(target, temporary_path)


# A millionth of a kW, a kWh, a MWh, or a euro.
_PUBLISHED_DECIMALS = 6


def published_figures(value: Any) -> Any:
    """Round the figures of a result; texts, whole numbers, and nulls stay as they are.

    A solve leaves digits such as the last ones of 4000.0000000000055, and zeros with a sign.
    They mean nothing, and another computer can have others.
    """

    if isinstance(value, float):
        return round(value, _PUBLISHED_DECIMALS) + 0.0
    if isinstance(value, dict):
        return {key: published_figures(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [published_figures(item) for item in value]
    return value


_INPUT_COLUMNS = ("interval_hours", "pv_power_kw", "market_price_eur_per_mwh")
_RESULT_COLUMNS = (
    "pv_export_kw",
    "pv_charge_kw",
    "grid_charge_kw",
    "battery_export_kw",
    "grid_export_kw",
    "curtailed_pv_kw",
    "soc_start_kwh",
    "soc_end_kwh",
    "market_value_eur",
    "import_fee_eur",
    "degradation_cost_eur",
    "net_operating_value_eur",
)
DISPATCH_CSV_COLUMNS = (
    "dispatch_input_sha256",
    "analysis_input_sha256",
    "timestamp",
    *_INPUT_COLUMNS,
    *_RESULT_COLUMNS,
)


def published_interval(item: IntervalDispatch) -> dict[str, Any]:
    """One interval in the column order of dispatch.csv, without the hashes.

    The inputs keep every digit that they came with.
    """

    return {
        "timestamp": item.timestamp.isoformat(),
        **{name: getattr(item, name) for name in _INPUT_COLUMNS},
        **{name: published_figures(getattr(item, name)) for name in _RESULT_COLUMNS},
    }


def _render_dispatch_csv(dispatch: DispatchResult, analysis_input_sha256: str) -> str:
    """The dispatch.csv of one run: every interval, carrying both input hashes.

    ``pv-bess run`` and the schedules a sensitivity run retains both come
    from here, so a retained schedule is the file a standalone run writes.
    """

    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", newline="") as buffer:
        writer = csv.DictWriter(buffer, fieldnames=DISPATCH_CSV_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for item in dispatch.intervals:
            writer.writerow(
                {
                    "dispatch_input_sha256": dispatch.input_sha256,
                    "analysis_input_sha256": analysis_input_sha256,
                    **published_interval(item),
                }
            )
        buffer.seek(0)
        return buffer.read()


def _refuse_occupied(output: Path, existing: Iterable[str], *, force: bool) -> None:
    """Refuse an output that is not a directory, or files of an earlier run in it."""

    nearest = next(path for path in (output, *output.parents) if path.exists())
    if not nearest.is_dir():
        raise FileExistsError(f"the output needs a directory, and {nearest} is a file")
    names = ", ".join(existing)
    if names and not force:
        raise FileExistsError(f"refusing to overwrite {names}; pass --force to replace them")


def check_results_output(output_directory: str | Path, *, force: bool = False) -> None:
    """Refuse an output that :func:`write_results` would refuse, before a run is solved."""

    output = Path(output_directory).resolve()
    existing = [name for name in _RESULT_FILES if (output / name).exists()]
    _refuse_occupied(output, existing, force=force)


def check_sensitivity_output(
    output_directory: str | Path, *, schedules: bool, force: bool = False
) -> None:
    """Refuse an output that :func:`write_sensitivity_results` would refuse."""

    output = Path(output_directory).resolve()
    existing = [name for name in _SENSITIVITY_FILES if (output / name).exists()]
    # lexists, not exists: a dangling link named schedules still occupies the name.
    if schedules and os.path.lexists(output / _SCHEDULES_DIRECTORY):
        existing.append(f"{_SCHEDULES_DIRECTORY}/")
    _refuse_occupied(output, existing, force=force)


def write_results(
    output_directory: str | Path,
    dispatch: DispatchResult,
    financial: FinancialResult,
    *,
    force: bool = False,
) -> tuple[Path, Path]:
    """Publish a failure-safe artifact pair, refusing silent overwrite."""

    if financial.dispatch_input_sha256 != dispatch.input_sha256:
        raise ValueError("financial result does not belong to the supplied dispatch result")
    check_results_output(output_directory, force=force)
    output = Path(output_directory).resolve()
    summary_path, dispatch_path = (output / name for name in _RESULT_FILES)
    output.mkdir(parents=True, exist_ok=True)
    financial_summary = asdict(financial)
    inputs = financial_summary.pop("inputs")
    financial_summary = published_figures(financial_summary)
    fade = financial.capacity_fade
    if fade is None:
        # Without fade the summary keeps the schema of earlier releases exactly.
        del financial_summary["capacity_fade"]
    else:
        # These three are inputs, so they keep every digit.
        financial_summary["capacity_fade"].update(
            calendar_fade_fraction_per_year=fade.calendar_fade_fraction_per_year,
            cycling_fade_fraction_per_efc=fade.cycling_fade_fraction_per_efc,
            minimum_capacity_fraction=fade.minimum_capacity_fraction,
        )
        if fade.yearly_schedule == FIRST_YEAR_SCALED:
            # The scaled first year keeps the keys of earlier releases exactly.
            del financial_summary["capacity_fade"]["yearly_schedule"]
            del financial_summary["capacity_fade"]["years"]
    payload = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "scenario_name": dispatch.scenario_name,
        "dispatch_input_sha256": dispatch.input_sha256,
        "analysis_input_sha256": financial.analysis_input_sha256,
        "schema_version": dispatch.schema_version,
        "model_version": dispatch.model_version,
        "inputs": inputs,
        "solver": {
            "interface_name": dispatch.solver_interface_name,
            "interface_version": dispatch.solver_interface_version,
            "backend_name": dispatch.solver_backend_name,
            "backend_version": dispatch.solver_backend_version,
            **numpy_build(),
            "requested_relative_mip_gap": dispatch.requested_relative_mip_gap,
            "time_limit_seconds_per_phase": dispatch.time_limit_seconds_per_phase,
            "phases": {
                "economic": asdict(dispatch.economic_phase),
                "refinement": asdict(dispatch.refinement_phase),
            },
        },
        "units": {
            "power": "kW AC",
            "stored_energy": "kWh DC",
            "interval_energy": "MWh",
            "market_price": "EUR/MWh",
            "currency": "EUR",
        },
        "dispatch_summary": published_figures(asdict(dispatch.summary)),
        "financial_summary": financial_summary,
        "limitations": [
            "Results are scenario calculations, not a forecast or engineering certification.",
            "Financial metrics are unlevered and pre-tax.",
            "The model excludes network losses outside the stated battery efficiencies.",
        ],
    }
    summary_content = json.dumps(payload, allow_nan=False, indent=2, sort_keys=True) + "\n"
    dispatch_content = _render_dispatch_csv(dispatch, financial.analysis_input_sha256)
    _publish_text_pair(
        (
            (summary_path, summary_content),
            (dispatch_path, dispatch_content),
        )
    )
    return summary_path, dispatch_path


def write_sensitivity_results(
    output_directory: str | Path,
    result: SensitivityResult,
    *,
    force: bool = False,
) -> tuple[Path, Path]:
    """Publish a failure-safe sensitivity table pair, refusing silent overwrite.

    When the result retained schedules, ``schedules/`` is published with the
    pair, all or nothing: one ``<analysis_input_sha256>.csv`` per distinct run,
    each named on every row that it belongs to. A table written without
    retained schedules neither checks nor touches an existing ``schedules/``.
    """

    check_sensitivity_output(output_directory, schedules=bool(result.schedules), force=force)
    output = Path(output_directory).resolve()
    json_path, csv_path = (output / name for name in _SENSITIVITY_FILES)
    schedules_path = output / _SCHEDULES_DIRECTORY

    # Relative to the output directory, with "/" on every platform, so the
    # table reads the same wherever it is opened.
    schedule_files = {
        schedule.analysis_input_sha256: (
            f"{_SCHEDULES_DIRECTORY}/{schedule.analysis_input_sha256}.csv"
        )
        for schedule in result.schedules
    }

    def table_row(run: SensitivityRun) -> dict[str, Any]:
        # The value of the parameter is an input, so it keeps every digit.
        row = {**published_figures(asdict(run)), "value": run.value}
        if schedule_files:
            row["schedule_file"] = schedule_files[run.analysis_input_sha256]
        return row

    output.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "scenario_name": result.scenario_name,
        "base_dispatch_input_sha256": result.base.dispatch_input_sha256,
        "base_analysis_input_sha256": result.base.analysis_input_sha256,
        "schema_version": result.schema_version,
        "model_version": result.model_version,
        "solver": {
            "interface_name": result.solver_interface_name,
            "interface_version": result.solver_interface_version,
            "backend_name": result.solver_backend_name,
            "backend_version": result.solver_backend_version,
            **numpy_build(),
            "requested_relative_mip_gap": result.requested_relative_mip_gap,
            "time_limit_seconds_per_phase": result.time_limit_seconds_per_phase,
        },
        "units": {
            "market_value": "EUR",
            "npv": "EUR",
            "irr": "fraction per year",
            "payback": "years",
            "lcos": "EUR/MWh",
        },
        "run_count": 1 + len(result.variants),
        "base": table_row(result.base),
        "variants": [table_row(item) for item in result.variants],
        # The table-level warnings are the base case's; a row whose own
        # assumptions cross a threshold carries that warning on the row.
        "warnings": list(result.warnings),
        "limitations": [
            "Each variant changes exactly one parameter; combined effects are not additive.",
            "Results are scenario calculations, not a forecast or investment advice.",
        ],
    }
    json_content = json.dumps(payload, allow_nan=False, indent=2, sort_keys=True) + "\n"

    fieldnames = [
        "label",
        "parameter",
        "mode",
        "value",
        "dispatch_input_sha256",
        "analysis_input_sha256",
        "market_value_eur",
        "npv_eur",
        "irr_fraction",
        "simple_payback_years",
        "discounted_payback_years",
        "lcos_eur_per_mwh",
        "capex_eur",
        "warnings",
    ]
    if schedule_files:
        fieldnames.append("schedule_file")
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", newline="") as buffer:
        writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for run in (result.base, *result.variants):
            row = table_row(run)
            # The CSV is flat; the JSON keeps the warnings as a list.
            row["warnings"] = "; ".join(run.warnings)
            writer.writerow(row)
        buffer.seek(0)
        csv_content = buffer.read()
    # Rendered one at a time as each file is written, never all at once.
    schedules = (
        (
            f"{schedule.analysis_input_sha256}.csv",
            _render_dispatch_csv(schedule.dispatch, schedule.analysis_input_sha256),
        )
        for schedule in result.schedules
    )
    _publish_text_pair(
        (
            (json_path, json_content),
            (csv_path, csv_content),
        ),
        ((schedules_path, schedules),) if result.schedules else (),
    )
    return json_path, csv_path
