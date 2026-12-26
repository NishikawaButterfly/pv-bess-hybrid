"""Whether any schedule can end at the terminal SOC, and if not, why.

Every other constraint is met by a battery that stands still, so this is the only way in
which a scenario can have no schedule. Charging as much as each interval allows, or giving as
much, is the schedule that goes farthest, and what it reaches decides the question. No solve
is needed.
"""

from __future__ import annotations

from pv_bess.models import Scenario

# A target this close to the farthest one is left to the solver.
_RELATIVE_TOLERANCE = 1e-9
_TOLERANCE_KWH = 1e-6


def unreachable_terminal_soc(scenario: Scenario) -> str | None:
    """Say why no schedule can end at the terminal SOC, or return ``None`` if one can."""

    battery = scenario.battery
    needed_kwh = battery.terminal_soc_kwh - battery.initial_soc_kwh
    limits = (
        _most_that_can_be_added(scenario) if needed_kwh > 0 else _most_that_can_be_given(scenario)
    )
    for reason, limit_kwh in limits:
        if abs(needed_kwh) > limit_kwh * (1 + _RELATIVE_TOLERANCE) + _TOLERANCE_KWH:
            direction = "more" if needed_kwh > 0 else "less"
            return (
                f"no schedule ends at terminal_soc_fraction = "
                f"{battery.resolved_terminal_soc_fraction:g}: it needs {abs(needed_kwh):,.6g} kWh "
                f"{direction} in the battery than at the start, and {reason} "
                f"{limit_kwh:,.6g} kWh at most"
            )
    return None


def _most_that_can_be_added(scenario: Scenario) -> list[tuple[str, float]]:
    """The DC energy that the horizon can add, first without the limit of the charger."""

    battery, grid = scenario.battery, scenario.grid
    import_kw = grid.import_limit_kw if grid.allow_grid_charging else 0.0
    offered_kw = [item.pv_power_kw + import_kw for item in scenario.intervals]
    to_kwh = battery.charge_efficiency * scenario.interval_hours
    source = "the PV and the import" if import_kw else "the PV"
    power_kw = battery.max_charge_power_kw
    return [
        (f"{source} of the horizon can add", sum(offered_kw) * to_kwh),
        (
            f"max_charge_power_kw = {power_kw:g} lets the battery add",
            sum(min(offer, power_kw) for offer in offered_kw) * to_kwh,
        ),
    ]


def _most_that_can_be_given(scenario: Scenario) -> list[tuple[str, float]]:
    """The DC energy that the battery can give in the horizon, for each limit on it."""

    battery = scenario.battery
    horizon_hours = len(scenario.intervals) * scenario.interval_hours
    limits = [
        (
            f"{name} = {power_kw:g} lets it give",
            power_kw * horizon_hours / battery.discharge_efficiency,
        )
        for name, power_kw in (
            ("export_limit_kw", scenario.grid.export_limit_kw),
            ("max_discharge_power_kw", battery.max_discharge_power_kw),
        )
    ]
    cycles_kwh = battery.discharge_limit_kwh(horizon_hours)
    if cycles_kwh is not None:
        cycles = battery.max_equivalent_full_cycles_per_year
        limits.append(
            (f"max_equivalent_full_cycles_per_year = {cycles:g} lets it give", cycles_kwh)
        )
    return sorted(limits, key=lambda limit: limit[1])
