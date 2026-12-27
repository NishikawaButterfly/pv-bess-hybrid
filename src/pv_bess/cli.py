"""Command-line interface for reproducible PV-BESS scenario runs."""

from __future__ import annotations

import argparse
import json
import os
import warnings
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from pv_bess.comparison import compare_runs, write_comparison
from pv_bess.dispatch import DispatchOptimizationError, optimize_dispatch
from pv_bess.finance import (
    annualization_warnings,
    assumption_warnings,
    evaluate_financials,
    financial_precondition_errors,
)
from pv_bess.io import (
    LeftBehindWarning,
    PublicationError,
    ScenarioFileError,
    check_results_output,
    check_sensitivity_output,
    load_scenario,
    load_sensitivity_spec,
    write_results,
    write_sensitivity_results,
)
from pv_bess.models import SOLVED_EACH_YEAR
from pv_bess.project_years import solve_project_years
from pv_bess.provenance import analysis_sha256, package_version, scenario_sha256
from pv_bess.sensitivity import run_sensitivity


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pv-bess",
        description="Validate and optimize auditable PV-BESS scenarios.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {package_version()}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="validate a scenario without solving it")
    validate.add_argument("--scenario", type=Path, required=True)

    run = subparsers.add_parser("run", help="solve a scenario and export immutable evidence")
    run.add_argument("--scenario", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--time-limit", type=float, default=60.0)
    run.add_argument("--mip-gap", type=float, default=1e-8)
    run.add_argument("--force", action="store_true")

    sensitivity = subparsers.add_parser(
        "sensitivity",
        help="rerun one scenario across bounded one-at-a-time parameter variants",
    )
    sensitivity.add_argument("--scenario", type=Path, required=True)
    sensitivity.add_argument("--spec", type=Path, required=True)
    sensitivity.add_argument("--output", type=Path, required=True)
    sensitivity.add_argument("--time-limit", type=float, default=60.0)
    sensitivity.add_argument("--mip-gap", type=float, default=1e-8)
    sensitivity.add_argument("--force", action="store_true")
    sensitivity.add_argument(
        "--retain-schedules",
        action="store_true",
        help="also write each distinct run's dispatch schedule under OUTPUT/schedules/",
    )

    serve = subparsers.add_parser("serve", help="serve the optional dispatch API over HTTP")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    export_xlsx = subparsers.add_parser(
        "export-xlsx", help="export a completed run directory to an Excel workbook"
    )
    export_xlsx.add_argument("--input", type=Path, required=True)
    export_xlsx.add_argument("--output", type=Path, required=True)
    export_xlsx.add_argument("--force", action="store_true")

    compare = subparsers.add_parser(
        "compare", help="list the inputs that differ between runs, and their results side by side"
    )
    compare.add_argument("--input", type=Path, nargs="+", required=True, metavar="RUN_DIRECTORY")
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--force", action="store_true")
    return parser


def _fail(message: str) -> NoReturn:
    raise SystemExit(f"error: {message}")


# What a clean validate still cannot promise about the run. The first three
# are properties of the solver, not of any scenario; the fourth applies only
# when cycling fade ties the capacity floor to the solved dispatch.
_NOT_PROVABLE_WITHOUT_SOLVING = (
    "solver resource limits: the optimizer may stop at its per-phase time limit "
    "without producing a dispatch, or with one that it has not proved optimal",
    "solver numerical failure: the optimizer may fail numerically or miss its tolerances",
    "returned-solution validation: every dispatch is re-checked against the "
    "model's invariants after the solve and refused if it violates them",
)
_CYCLING_FADE_NOT_PROVABLE = (
    "capacity-fade floor: with cycling_fade_fraction_per_efc above zero, the "
    "year-by-year capacity floor depends on the solved dispatch's cycling and "
    "only the solve proves it holds"
)


def _print_warnings(warnings: Sequence[str]) -> None:
    """Print kernel warnings first, so they are not scrolled away by the paths."""

    for warning in warnings:
        print(f"warning: {warning}")


def _serve(host: str, port: int) -> int:
    """Import the web stack lazily so a kernel-only install stays web-free."""

    if not 0 <= port <= 65_535:
        _fail("port must be between 0 and 65535")
    try:
        import uvicorn

        from pv_bess.api import create_app

        application = create_app()
    except (ImportError, RuntimeError) as exc:
        _fail(
            "the API dependencies are not installed; install the 'api' extra "
            f"(pip install 'pv-bess-hybrid[api]'): {exc}"
        )
    except ValueError as exc:
        _fail(str(exc))
    uvicorn.run(application, host=host, port=port)
    return 0


def _export_xlsx(input_directory: Path, output_path: Path, *, force: bool) -> int:
    """Import the workbook writer lazily so a kernel-only install stays Excel-free."""

    try:
        from pv_bess.xlsx import export_workbook
    except ImportError as exc:
        _fail(
            "the Excel dependencies are not installed; install the 'xlsx' extra "
            f"(pip install 'pv-bess-hybrid[xlsx]'): {exc}"
        )
    try:
        workbook_path = export_workbook(input_directory, output_path, force=force)
    except (FileExistsError, ValueError) as exc:
        _fail(str(exc))
    print(f"workbook: {workbook_path}")
    return 0


def _compare(directories: Sequence[Path], output: Path, *, force: bool) -> int:
    try:
        comparison = compare_runs(directories)
        json_path, csv_path = write_comparison(output, comparison, force=force)
    except (FileExistsError, ValueError) as exc:
        _fail(str(exc))
    _print_warnings(comparison["warnings"])
    for run in comparison["runs"]:
        _print_warnings([f"{run['label']}: {warning}" for warning in run["warnings"]])
    print(f"comparison_json: {json_path}")
    print(f"comparison_csv: {csv_path}")
    return 0


_LONGEST_WINDOWS_PATH = 259


def _why_not_written(error: OSError, *, on_windows: bool = os.name == "nt") -> str:
    """The reason that the system gives, and the file, but not the hidden name it had to have.

    Windows answers a path that is too long with "No such file or directory", so the length
    is said as well.
    """

    paths = [str(path) for path in (error.filename, error.filename2) if path]
    if not paths:
        return error.strerror or str(error)
    path = next((path for path in paths if not Path(path).name.startswith(".")), paths[0])
    reason = f"{error.strerror}: {path}"
    if on_windows and len(path) > _LONGEST_WINDOWS_PATH:
        reason += (
            f"; the path has {len(path)} characters, and Windows takes "
            f"{_LONGEST_WINDOWS_PATH} by default"
        )
    return reason


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "serve":
        return _serve(args.host, args.port)
    with warnings.catch_warnings():
        warnings.simplefilter("always", LeftBehindWarning)
        warnings.showwarning = lambda message, *_, **__: _print_warnings([str(message)])
        try:
            return _run_command(args)
        except OSError as exc:
            _fail(f"the results were not written: {_why_not_written(exc)}")
        except PublicationError as exc:
            _fail(str(exc))


def _run_command(args: argparse.Namespace) -> int:
    if args.command == "export-xlsx":
        return _export_xlsx(args.input, args.output, force=args.force)
    if args.command == "compare":
        return _compare(args.input, args.output, force=args.force)
    try:
        scenario, financial_assumptions = load_scenario(args.scenario)
        # The financial layer's input-only refusals are decidable here, so no
        # command pays for a solve to discover one; validate and run speak the
        # same text because it is the same guard.
        precondition_errors = financial_precondition_errors(
            scenario, financial_assumptions, each_year_solvable=True
        )
        if args.command == "validate":
            if precondition_errors:
                _fail(precondition_errors[0])
            not_provable = list(_NOT_PROVABLE_WITHOUT_SOLVING)
            if scenario.battery.cycling_fade_fraction_per_efc > 0:
                not_provable.append(_CYCLING_FADE_NOT_PROVABLE)
            print(
                json.dumps(
                    {
                        "status": "valid",
                        "scenario": scenario.name,
                        "interval_count": len(scenario.intervals),
                        "interval_hours": scenario.interval_hours,
                        "dispatch_input_sha256": scenario_sha256(scenario),
                        "analysis_input_sha256": analysis_sha256(scenario, financial_assumptions),
                        # Inside the JSON document, not as a separate line:
                        # validate speaks one parseable object and nothing else.
                        "warnings": [
                            *assumption_warnings(financial_assumptions),
                            *annualization_warnings(scenario, financial_assumptions),
                        ],
                        "not_provable_without_solving": not_provable,
                    },
                    indent=2,
                    sort_keys=True,
                )
            )
            return 0

        if args.command == "sensitivity":
            spec = load_sensitivity_spec(args.spec)
            check_sensitivity_output(args.output, schedules=args.retain_schedules, force=args.force)
            result = run_sensitivity(
                scenario,
                financial_assumptions,
                spec,
                time_limit_seconds=args.time_limit,
                relative_mip_gap=args.mip_gap,
                retain_schedules=args.retain_schedules,
            )
            json_path, csv_path = write_sensitivity_results(args.output, result, force=args.force)
            _print_warnings(result.warnings)
            # A warning the base case already carries describes the whole
            # table; only a warning a scanned value introduced is per-row.
            for run in result.variants:
                for warning in run.warnings:
                    if warning not in result.warnings:
                        print(f"warning: {run.label}: {warning}")
            print(f"sensitivity_json: {json_path}")
            print(f"sensitivity_csv: {csv_path}")
            if result.schedules:
                print(f"sensitivity_schedules: {json_path.parent / 'schedules'}")
            print(f"base_dispatch_input_sha256: {result.base.dispatch_input_sha256}")
            print(f"base_analysis_input_sha256: {result.base.analysis_input_sha256}")
            return 0

        if precondition_errors:
            _fail(precondition_errors[0])
        check_results_output(args.output, force=args.force)
        each_year = financial_assumptions.yearly_schedule == SOLVED_EACH_YEAR
        if each_year:
            # Before the first solve, so that the time is known before it is spent.
            print(
                f"solves: {financial_assumptions.project_life_years}, one for each project "
                f"year; each has two phases of at most {args.time_limit:g} s",
                flush=True,
            )
        dispatch = optimize_dispatch(
            scenario,
            time_limit_seconds=args.time_limit,
            relative_mip_gap=args.mip_gap,
        )
        yearly_dispatches = None
        if each_year:
            yearly_dispatches = solve_project_years(
                dispatch,
                scenario,
                financial_assumptions,
                time_limit_seconds=args.time_limit,
                relative_mip_gap=args.mip_gap,
            )
        financial = evaluate_financials(
            dispatch, scenario, financial_assumptions, yearly_dispatches=yearly_dispatches
        )
        summary_path, dispatch_path = write_results(
            args.output, dispatch, financial, force=args.force
        )
        _print_warnings(financial.warnings)
        print(f"summary: {summary_path}")
        print(f"dispatch: {dispatch_path}")
        print(f"dispatch_input_sha256: {dispatch.input_sha256}")
        print(f"analysis_input_sha256: {financial.analysis_input_sha256}")
        return 0
    except (DispatchOptimizationError, FileExistsError, ScenarioFileError, ValueError) as exc:
        _fail(str(exc))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
