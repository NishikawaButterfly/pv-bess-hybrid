"""Solve each project year at the capacity that the years before it have left."""

from __future__ import annotations

from pv_bess.dispatch import DispatchOptimizationError, optimize_dispatch
from pv_bess.finance import capacity_after_years, fade_floor_message, year_scenario
from pv_bess.models import DispatchResult, FinancialAssumptions, Scenario
from pv_bess.provenance import scenario_sha256


def solve_project_years(
    dispatch: DispatchResult,
    scenario: Scenario,
    assumptions: FinancialAssumptions,
    *,
    time_limit_seconds: float = 60.0,
    relative_mip_gap: float = 1e-8,
) -> tuple[DispatchResult, ...]:
    """Return one schedule for each project year; the first is ``dispatch``.

    A year starts with the capacity that calendar fade and the cycles of the years before
    it have left. It makes one solve for each year after the first. A year below
    ``minimum_capacity_fraction`` is refused before it is solved, and a year that gives no
    schedule stops the rest. A year that the solver did not prove optimal is returned with
    its phases, which :func:`pv_bess.finance.evaluate_financials` reports.
    """

    if dispatch.input_sha256 != scenario_sha256(scenario):
        raise ValueError("dispatch result does not match the supplied scenario")
    battery = scenario.battery
    years = [dispatch]
    for year in range(2, assumptions.project_life_years + 1):
        fraction = capacity_after_years(years, scenario, assumptions)
        if fraction < battery.minimum_capacity_fraction:
            raise ValueError(fade_floor_message(year, fraction, battery.minimum_capacity_fraction))
        try:
            years.append(
                optimize_dispatch(
                    year_scenario(scenario, fraction),
                    time_limit_seconds=time_limit_seconds,
                    relative_mip_gap=relative_mip_gap,
                )
            )
        except DispatchOptimizationError as exc:
            raise DispatchOptimizationError(f"project year {year}: {exc}") from exc
    return tuple(years)
