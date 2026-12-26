"""Optional HTTP transport around the unchanged calculation kernel."""

from __future__ import annotations

import json
import mimetypes
import os
import tempfile
from importlib import metadata
from pathlib import Path
from typing import Any

import scipy
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from pv_bess.dispatch import DispatchOptimizationError, _highs_backend_version, optimize_dispatch
from pv_bess.finance import evaluate_financials, financial_precondition_errors
from pv_bess.io import (
    _MAX_SCENARIO_BYTES,
    _MAX_TIME_SERIES_BYTES,
    ScenarioFileError,
    parse_scenario,
    write_results,
)
from pv_bess.models import MODEL_VERSION, SCHEMA_VERSION, IntervalDispatch

_READ_CHUNK_BYTES = 65_536

# The files of a form are taken in before the endpoint runs, so the framework has to bound
# the request itself. The last term leaves room for the lines around the two files.
_MAX_REQUEST_BYTES = _MAX_SCENARIO_BYTES + _MAX_TIME_SERIES_BYTES + 10_000


def _resolve_web_directory() -> Path:
    """Installed packages lose the source tree, so allow an explicit override."""

    override = os.environ.get("PV_BESS_WEB_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "web"


_WEB_DIRECTORY = _resolve_web_directory()

# Windows can map .js and .css to other types through the registry, and the
# browser then refuses to apply them. Pin the types the bundled page uses.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")


def _package_version() -> str:
    """Best-effort distribution version; source checkouts may lack metadata."""

    try:
        return metadata.version("pv-bess-hybrid")
    except metadata.PackageNotFoundError:
        return "unknown"


def _read_bounded_upload(upload: UploadFile, name: str, maximum_bytes: int) -> bytes:
    """Read one upload completely while enforcing the kernel's byte limit."""

    chunks: list[bytes] = []
    received = 0
    while True:
        chunk = upload.file.read(_READ_CHUNK_BYTES)
        if not chunk:
            return b"".join(chunks)
        received += len(chunk)
        if received > maximum_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"{name} exceeds the {maximum_bytes}-byte limit",
            )
        chunks.append(chunk)


def _scenario_error_status_code(error: ScenarioFileError) -> int:
    """Map malformed files to 400 and well-formed files with bad values to 422.

    ``load_scenario`` wraps domain ``ValueError`` messages verbatim, so a wrapped
    plain ``ValueError`` carrying an identical message marks a value problem;
    every other failure is a defective file.
    """

    cause = error.__cause__
    if type(cause) is ValueError and str(cause) == str(error):
        return 422
    return 400


def _interval_payload(item: IntervalDispatch) -> dict[str, Any]:
    """One interval in dispatch.csv column order, without the per-row hashes."""

    return {
        "timestamp": item.timestamp.isoformat(),
        "interval_hours": item.interval_hours,
        "pv_power_kw": item.pv_power_kw,
        "market_price_eur_per_mwh": item.market_price_eur_per_mwh,
        "pv_export_kw": item.pv_export_kw,
        "pv_charge_kw": item.pv_charge_kw,
        "grid_charge_kw": item.grid_charge_kw,
        "battery_export_kw": item.battery_export_kw,
        "grid_export_kw": item.grid_export_kw,
        "curtailed_pv_kw": item.curtailed_pv_kw,
        "soc_start_kwh": item.soc_start_kwh,
        "soc_end_kwh": item.soc_end_kwh,
        "market_value_eur": item.market_value_eur,
        "degradation_cost_eur": item.degradation_cost_eur,
        "net_operating_value_eur": item.net_operating_value_eur,
    }


def _run_uploaded_scenario(scenario_bytes: bytes, time_series_bytes: bytes) -> dict[str, Any]:
    """Run the CLI's exact pipeline on the uploads and return its summary.

    The CLI splits its output between summary.json and dispatch.csv; the web page
    needs both, so the per-interval series is added under ``dispatch_intervals``.
    """

    scenario, financial_assumptions = parse_scenario(scenario_bytes, time_series_bytes)
    # The same 422 the financial layer would produce, before the solve.
    for message in financial_precondition_errors(scenario, financial_assumptions):
        raise ValueError(message)
    dispatch = optimize_dispatch(scenario)
    financial = evaluate_financials(dispatch, scenario, financial_assumptions)
    with tempfile.TemporaryDirectory() as results_directory:
        summary_path, _ = write_results(results_directory, dispatch, financial)
        payload: dict[str, Any] = json.loads(summary_path.read_text(encoding="utf-8"))
    payload["dispatch_intervals"] = [_interval_payload(item) for item in dispatch.intervals]
    return payload


def create_app() -> FastAPI:
    """Build the FastAPI application; every calculation stays in the kernel."""

    application = FastAPI(title="pv-bess-hybrid API", version=_package_version())

    @application.get("/health")
    def health() -> dict[str, str | None]:
        return {
            "status": "ok",
            "kernel_version": _package_version(),
            "schema_version": SCHEMA_VERSION,
            "model_version": MODEL_VERSION,
            "solver_interface_name": "scipy.optimize.milp",
            "solver_interface_version": scipy.__version__,
            "solver_backend_name": "HiGHS",
            "solver_backend_version": _highs_backend_version(),
        }

    @application.post("/api/v1/dispatch", max_body_size=_MAX_REQUEST_BYTES)
    def run_dispatch(scenario: UploadFile, time_series: UploadFile) -> dict[str, Any]:
        scenario_bytes = _read_bounded_upload(scenario, "scenario", _MAX_SCENARIO_BYTES)
        time_series_bytes = _read_bounded_upload(time_series, "time_series", _MAX_TIME_SERIES_BYTES)
        try:
            return _run_uploaded_scenario(scenario_bytes, time_series_bytes)
        except ScenarioFileError as exc:
            raise HTTPException(
                status_code=_scenario_error_status_code(exc), detail=str(exc)
            ) from exc
        except (DispatchOptimizationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.exception_handler(Exception)
    async def unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=500, content={"detail": "internal server error"})

    # Registered after the API routes, so /health, /api/v1, and /docs keep
    # priority. Installed wheels ship without web/, and the API stays complete
    # without it.
    if _WEB_DIRECTORY.is_dir():
        application.mount("/", StaticFiles(directory=_WEB_DIRECTORY, html=True), name="web")

    return application


app = create_app()
