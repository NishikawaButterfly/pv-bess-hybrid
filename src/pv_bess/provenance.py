"""Canonical input serialization and content hashing."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import UTC, timedelta
from importlib import metadata
from typing import Any

import numpy as np

from pv_bess.models import FIRST_YEAR_SCALED, FinancialAssumptions, Scenario


def package_version() -> str:
    """The version of the installed package, which a checkout that is not installed lacks."""

    try:
        return metadata.version("pv-bess-hybrid")
    except metadata.PackageNotFoundError:
        return "unknown"


def numpy_build() -> dict[str, str | None]:
    """The version of NumPy, and the BLAS that it was built with, as NumPy reports them.

    A new wheel of NumPy can bring another BLAS without a word in its release notes, and a
    different BLAS can move the last digits of a product.
    """

    config: Any = np.show_config(mode="dicts")
    blas = config.get("Build Dependencies", {}).get("blas", {})
    return {
        "numpy_version": np.__version__,
        "numpy_blas_name": blas.get("name"),
        "numpy_blas_version": blas.get("version"),
    }


def scenario_payload(scenario: Scenario) -> dict[str, Any]:
    """Return the complete dispatch calculation input as a JSON-compatible mapping.

    The multi-year fade parameters never change the dispatch problem, so they are
    hashed by :func:`analysis_sha256` instead: two scenarios that differ only in
    fade share one dispatch and therefore one dispatch-input hash. The name of the
    scenario is a label and changes nothing, so it is in neither hash.
    """

    plant = _plant_payload(scenario)
    fee = scenario.grid.resolved_import_fee_eur_per_mwh
    # Without a fee and a limit the problem is the one from before there was any, and so is
    # its hash.
    if fee != 0:
        plant["grid"]["import_fee_eur_per_mwh"] = fee
    limit = scenario.battery.max_equivalent_full_cycles_per_year
    if limit is not None:
        plant["battery"]["max_equivalent_full_cycles_per_year"] = limit
    # The whole capacity is the problem of a scenario file, and so is its hash.
    if scenario.battery.capacity_fraction != 1:
        plant["battery"]["capacity_fraction"] = scenario.battery.capacity_fraction
    return {
        **plant,
        "intervals": [
            {
                "timestamp": item.timestamp.astimezone(UTC).isoformat(),
                "pv_power_kw": item.pv_power_kw,
                "market_price_eur_per_mwh": item.market_price_eur_per_mwh,
            }
            for item in scenario.intervals
        ],
    }


def _plant_payload(scenario: Scenario) -> dict[str, dict[str, Any]]:
    return {
        "dataset": {
            "name": scenario.dataset.name,
            "source": scenario.dataset.source,
            "license_id": scenario.dataset.license_id,
            "timezone_name": scenario.dataset.timezone_name,
            "currency": scenario.dataset.currency.upper(),
            "synthetic": scenario.dataset.synthetic,
        },
        "battery": {
            "energy_capacity_kwh": scenario.battery.energy_capacity_kwh,
            "max_charge_power_kw": scenario.battery.max_charge_power_kw,
            "max_discharge_power_kw": scenario.battery.max_discharge_power_kw,
            "minimum_soc_fraction": scenario.battery.minimum_soc_fraction,
            "maximum_soc_fraction": scenario.battery.maximum_soc_fraction,
            "initial_soc_fraction": scenario.battery.initial_soc_fraction,
            "terminal_soc_fraction": scenario.battery.resolved_terminal_soc_fraction,
            "charge_efficiency": scenario.battery.charge_efficiency,
            "discharge_efficiency": scenario.battery.discharge_efficiency,
            "degradation_cost_eur_per_mwh_dc_discharged": (
                scenario.battery.degradation_cost_eur_per_mwh_dc_discharged
            ),
        },
        "grid": {
            "export_limit_kw": scenario.grid.export_limit_kw,
            "import_limit_kw": scenario.grid.import_limit_kw,
            "allow_grid_charging": scenario.grid.allow_grid_charging,
        },
    }


def scenario_sha256(scenario: Scenario) -> str:
    """Hash a scenario after deterministic canonical JSON serialization."""

    canonical = json.dumps(
        scenario_payload(scenario),
        allow_nan=False,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def financial_payload(assumptions: FinancialAssumptions) -> dict[str, Any]:
    """Return every financial calculation input as a JSON-compatible mapping.

    ``yearly_schedule`` is here when it asks for something other than the scaled first
    year, so the payload and the hash of a scenario that does not ask are those of before.
    """

    payload: dict[str, Any] = {
        "capex_eur": assumptions.capex_eur,
        "annual_fixed_opex_eur": assumptions.annual_fixed_opex_eur,
        "project_life_years": assumptions.project_life_years,
        "discount_rate_fraction": assumptions.discount_rate_fraction,
        "annualization_factor": assumptions.annualization_factor,
        "annual_benefit_degradation_fraction": (assumptions.annual_benefit_degradation_fraction),
        "annual_opex_escalation_fraction": assumptions.annual_opex_escalation_fraction,
    }
    if assumptions.yearly_schedule != FIRST_YEAR_SCALED:
        payload["yearly_schedule"] = assumptions.yearly_schedule
    return payload


def _fade_payload(scenario: Scenario) -> dict[str, Any]:
    return {
        "calendar_fade_fraction_per_year": scenario.battery.calendar_fade_fraction_per_year,
        "cycling_fade_fraction_per_efc": scenario.battery.cycling_fade_fraction_per_efc,
        "minimum_capacity_fraction": scenario.battery.minimum_capacity_fraction,
    }


def inputs_payload(
    scenario: Scenario, assumptions: FinancialAssumptions
) -> dict[str, dict[str, Any]]:
    """Return what a reader needs to know of the inputs of a run.

    The blocks have the names and the keys of a scenario file, with the defaults filled in.
    The values of the time series are in the schedule, so here are its extent and its prices
    in brief. Together they are enough to repeat the run.
    """

    payload = _plant_payload(scenario)
    payload["battery"].update(_fade_payload(scenario))
    payload["battery"]["max_equivalent_full_cycles_per_year"] = (
        scenario.battery.max_equivalent_full_cycles_per_year
    )
    payload["grid"]["import_fee_eur_per_mwh"] = scenario.grid.import_fee_eur_per_mwh
    prices = [item.market_price_eur_per_mwh for item in scenario.intervals]
    end = scenario.intervals[-1].timestamp + timedelta(hours=scenario.interval_hours)
    return {
        **payload,
        "financial": financial_payload(assumptions),
        "time_series": {
            "start": scenario.intervals[0].timestamp.isoformat(),
            "end": end.isoformat(),
            "interval_count": len(scenario.intervals),
            "interval_hours": scenario.interval_hours,
            "minimum_market_price_eur_per_mwh": min(prices),
            "mean_market_price_eur_per_mwh": math.fsum(prices) / len(prices),
            "maximum_market_price_eur_per_mwh": max(prices),
        },
    }


def analysis_sha256(scenario: Scenario, assumptions: FinancialAssumptions) -> str:
    """Hash the dispatch scenario and all downstream financial assumptions together."""

    payload: dict[str, Any] = {
        "scenario": scenario_payload(scenario),
        "financial": financial_payload(assumptions),
    }
    battery = scenario.battery
    # Zero fade is exactly the pre-fade financial model, so the block is added
    # only when fade is active and every earlier analysis hash stays valid.
    if battery.calendar_fade_fraction_per_year != 0 or battery.cycling_fade_fraction_per_efc != 0:
        payload["battery_fade"] = _fade_payload(scenario)
    canonical = json.dumps(
        payload,
        allow_nan=False,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()
