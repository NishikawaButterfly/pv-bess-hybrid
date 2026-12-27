"""Transparent unlevered, pre-tax financial calculations for a battery increment."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from itertools import pairwise
from math import isfinite

from pv_bess.models import (
    HOURS_PER_YEAR,
    SOLVED_EACH_YEAR,
    CapacityFadeSummary,
    DispatchResult,
    FinancialAssumptions,
    FinancialResult,
    ProjectYear,
    Scenario,
)
from pv_bess.provenance import analysis_sha256, inputs_payload, scenario_sha256

# A rate above 100% per year is legal and occasionally intended, so it is
# warned about rather than refused. The value is the boundary itself: 1.0 is a
# defensible 100% and stays silent.
PERCENTAGE_LIKE_RATE_THRESHOLD = 1.0

# The opex-escalation threshold is set on its own economic footing, not by
# analogy with the discount rate. This field escalates a fixed operating-cost
# line, which tracks general cost inflation: low-to-mid single digits in normal
# conditions, and even a deliberately harsh inflationary stress case rarely
# sustains more than about 20% a year over a project life. 25% a year already
# compounds fixed OPEX to roughly 23x across a 15-year life (1.25**14 = 22.7),
# which no maintenance budget plans for, so 0.25 is the highest escalation the
# model still treats as plausible and leaves silent; anything above it is far
# more likely a percentage (the classic "1" for 1%) typed into a fraction
# field. The ceiling is deliberately tighter than the discount rate's 1.0: a
# 100% hurdle rate is an extreme-but-conceivable cost of capital, whereas a
# 100% operating-cost escalation is not, so the two are judged separately.
PERCENTAGE_LIKE_OPEX_ESCALATION_THRESHOLD = 0.25

ANNUALIZATION_TOLERANCE = 0.1


def assumption_warnings(assumptions: FinancialAssumptions) -> tuple[str, ...]:
    """Return plain-language warnings about inputs that are valid but probably mistyped.

    This is the single place where warnings about assumptions alone are produced;
    the one that needs the horizon too is in :func:`annualization_warnings`, and
    those about the solve come with the dispatch. It is deliberately not part
    of :func:`net_present_value`, which :func:`internal_rate_of_return` evaluates
    at rates well above the threshold while bisecting, and not part of
    :class:`~pv_bess.models.FinancialAssumptions` validation, which can only
    accept or reject. Generating them here means every surface reads the same
    tuple off :class:`~pv_bess.models.FinancialResult` instead of repeating the
    judgment, so the text cannot diverge, duplicate, or be forgotten. Each
    checked input contributes at most one entry, so a scenario that mistypes
    several of them warns about each once, in a fixed order.
    """

    warnings: list[str] = []

    rate = assumptions.discount_rate_fraction
    if rate > PERCENTAGE_LIKE_RATE_THRESHOLD:
        warnings.append(
            f"discount_rate_fraction is {rate:g}, which the model read as "
            f"{rate * 100:g}% per year; a value above "
            f"{PERCENTAGE_LIKE_RATE_THRESHOLD:.1f} is usually a percentage entered as "
            f"a fraction, and {rate:g}% would be {rate / 100:g}. NPV, discounted "
            f"payback, and LCOS use {rate * 100:g}%."
        )

    escalation = assumptions.annual_opex_escalation_fraction
    if escalation > PERCENTAGE_LIKE_OPEX_ESCALATION_THRESHOLD:
        warnings.append(
            f"annual_opex_escalation_fraction is {escalation:g}, which the model read "
            f"as {escalation * 100:g}% per year; a value above "
            f"{PERCENTAGE_LIKE_OPEX_ESCALATION_THRESHOLD:g} is usually a percentage "
            f"entered as a fraction, and {escalation:g}% would be {escalation / 100:g}. "
            f"Fixed OPEX compounds at {escalation * 100:g}% per year in NPV and LCOS."
        )

    return tuple(warnings)


def annualization_warnings(
    scenario: Scenario, assumptions: FinancialAssumptions
) -> tuple[str, ...]:
    """Warn when the annualization factor does not make about a year of the horizon.

    Twelve times the shortest month is 92% of a year, so a month times twelve stays silent.
    """

    hours = len(scenario.intervals) * scenario.interval_hours
    factor = assumptions.annualization_factor
    if abs(hours * factor / HOURS_PER_YEAR - 1) <= ANNUALIZATION_TOLERANCE:
        return ()
    return (
        f"annualization_factor is {factor:g}, so the {hours:,g} modelled hours stand for "
        f"{hours * factor:,.6g} hours of a year, which has {HOURS_PER_YEAR:,}; "
        f"{HOURS_PER_YEAR / hours:g} would make them stand for the whole year. "
        f"The annual cash flows, NPV, payback, and LCOS use {factor:g}.",
    )


def import_fee_warnings(scenario: Scenario, dispatch: DispatchResult) -> tuple[str, ...]:
    """Warn when energy is bought and nobody has said what it costs besides its price.

    The text has no figure of the run, so a sensitivity table states it once.
    """

    bought_mwh = dispatch.summary.grid_charge_energy_mwh
    if scenario.grid.import_fee_eur_per_mwh is not None or bought_mwh <= 1e-9:
        return ()
    return (
        "the battery takes energy from the grid at the market price alone. "
        "import_fee_eur_per_mwh adds what else a MWh costs, such as network charges, taxes, "
        "and the margin of a supplier; 0 says that it costs nothing else.",
    )


def cycling_warnings(scenario: Scenario, dispatch: DispatchResult) -> tuple[str, ...]:
    """Warn when the battery works more than a cycle a day and nobody has set a limit.

    A horizon shorter than a day counts as one. As with the fee, the text has no figure of
    the run.
    """

    days = max(1.0, len(scenario.intervals) * scenario.interval_hours / 24)
    if (
        scenario.battery.max_equivalent_full_cycles_per_year is not None
        or dispatch.summary.equivalent_full_cycles <= days * (1 + 1e-9)
    ):
        return ()
    return (
        "the battery works more than one equivalent full cycle a day on average, and nothing "
        "checks whether its warranty allows that. "
        "max_equivalent_full_cycles_per_year sets a limit for the schedule.",
    )


def net_present_value(cash_flows_eur: Sequence[float], discount_rate_fraction: float) -> float:
    """Return NPV with the first cash flow occurring at time zero.

    The upper bound is a conditioning guard, not a plausibility guard: it keeps
    ``(1 + rate) ** period`` inside the float range for the longest supported
    project life, and :func:`internal_rate_of_return` bisects up to it. Judging
    whether a rate is plausible belongs to :func:`assumption_warnings`.
    """

    if not isfinite(discount_rate_fraction) or not -0.95 <= discount_rate_fraction <= 10:
        raise ValueError("discount_rate_fraction must be finite and in [-0.95, 10]")
    if not cash_flows_eur:
        raise ValueError("at least one cash flow is required")
    if any(not isfinite(value) for value in cash_flows_eur):
        raise ValueError("cash flows must be finite")
    return sum(
        value / (1 + discount_rate_fraction) ** period
        for period, value in enumerate(cash_flows_eur)
    )


def _sign_changes(values: Sequence[float]) -> int:
    signs = [1 if value > 0 else -1 for value in values if value != 0]
    return sum(left != right for left, right in pairwise(signs))


def internal_rate_of_return(cash_flows_eur: Sequence[float]) -> float | None:
    """Return the unique conventional IRR, or ``None`` when it is absent or ambiguous."""

    if len(cash_flows_eur) < 2:
        raise ValueError("at least two cash flows are required")
    if any(not isfinite(value) for value in cash_flows_eur):
        raise ValueError("cash flows must be finite")
    if _sign_changes(cash_flows_eur) != 1:
        return None

    def value(rate: float) -> float:
        return net_present_value(cash_flows_eur, rate)

    lower = -0.95
    upper = 1.0
    lower_value = value(lower)
    upper_value = value(upper)
    while lower_value * upper_value > 0 and upper < 10:
        upper = min(upper * 2, 10)
        upper_value = value(upper)
    if lower_value * upper_value > 0:
        return None

    for _ in range(200):
        midpoint = (lower + upper) / 2
        midpoint_value = value(midpoint)
        if abs(midpoint_value) <= 1e-10:
            return midpoint
        if lower_value * midpoint_value <= 0:
            upper = midpoint
            upper_value = midpoint_value
        else:
            lower = midpoint
            lower_value = midpoint_value
    return (lower + upper) / 2


def _payback_years(cash_flows_eur: Sequence[float], discount_rate: float | None) -> float | None:
    cumulative = cash_flows_eur[0]
    if cumulative >= 0:
        return 0.0
    for year, cash_flow in enumerate(cash_flows_eur[1:], start=1):
        adjusted = cash_flow
        if discount_rate is not None:
            adjusted /= (1 + discount_rate) ** year
        previous = cumulative
        cumulative += adjusted
        if cumulative >= 0 and adjusted > 0:
            return (year - 1) + (-previous / adjusted)
    return None


def _annual_lcos_inputs(
    dispatch: DispatchResult,
    scenario: Scenario,
) -> tuple[float, float]:
    """Return representative-period battery cost and discharged energy for LCOS."""

    charging_cost_eur = 0.0
    for result, source in zip(dispatch.intervals, scenario.intervals, strict=True):
        baseline_export_kw = min(source.pv_power_kw, scenario.grid.export_limit_kw)
        if source.market_price_eur_per_mwh < 0:
            baseline_export_kw = 0.0
        foregone_pv_export_kw = max(0.0, baseline_export_kw - result.pv_export_kw)
        charging_cost_eur += (
            (result.grid_charge_kw + foregone_pv_export_kw)
            * result.interval_hours
            * source.market_price_eur_per_mwh
            / 1_000
        )
    representative_cost_eur = (
        charging_cost_eur + dispatch.summary.import_fee_eur + dispatch.summary.degradation_cost_eur
    )
    return representative_cost_eur, dispatch.summary.battery_discharge_energy_mwh


def fade_floor_message(
    year: int, fraction: float, minimum_capacity_fraction: float, *, without_cycling: bool = False
) -> str:
    """Say which year falls below the floor, or by which year at the latest.

    ``without_cycling`` is for a projection of calendar fade alone when the battery has
    cycling fade too, which only a solved schedule can tell.
    """

    cause = "calendar fade alone drives" if without_cycling else "the fade parameters drive"
    and_earlier = (
        "; cycling fade adds to it, so the battery falls below it in that year or earlier"
        if without_cycling
        else ""
    )
    return (
        f"{cause} the year-{year} capacity fraction to "
        f"{fraction:.6g}, below the validated minimum_capacity_fraction of "
        f"{minimum_capacity_fraction:g}{and_earlier}; reduce the fade parameters "
        "or shorten project_life_years"
    )


def financial_precondition_errors(
    scenario: Scenario, assumptions: FinancialAssumptions, *, each_year_solvable: bool = False
) -> tuple[str, ...]:
    """The financial layer's refusals that are decidable from the inputs alone.

    These are exactly the checks :func:`evaluate_financials` applies whose
    outcome does not depend on the solved dispatch, in the order it applies
    them, so a caller can refuse before paying for a solve with the same text
    the run would produce. The fade floor is checked on the calendar component
    alone: the full fade rate is the calendar rate plus a nonnegative cycling
    contribution, so a calendar-alone breach refuses every possible dispatch
    whatever ``cycling_fade_fraction_per_efc`` is, and the full trajectory
    breaches at or before the reported year. A breach that needs the cycling
    contribution depends on the solved dispatch's equivalent full cycles and
    stays with the run-time guard.

    ``each_year_solvable`` says that the caller solves every project year when the
    scenario asks for it. A caller that solves the first year alone leaves it false, and
    so refuses such a scenario before it solves.
    """

    errors: list[str] = []
    battery = scenario.battery
    if abs(battery.initial_soc_kwh - battery.terminal_soc_kwh) > 1e-9:
        errors.append(
            "financial evaluation requires terminal SOC to equal initial SOC; "
            "inventory valuation is not implemented"
        )
    if battery.calendar_fade_fraction_per_year > 0:
        for year in range(1, assumptions.project_life_years + 1):
            fraction = 1 - battery.calendar_fade_fraction_per_year * (year - 1)
            if fraction < battery.minimum_capacity_fraction:
                errors.append(
                    fade_floor_message(
                        year,
                        fraction,
                        battery.minimum_capacity_fraction,
                        without_cycling=battery.cycling_fade_fraction_per_efc > 0,
                    )
                )
                break
    if assumptions.yearly_schedule == SOLVED_EACH_YEAR:
        if (
            battery.calendar_fade_fraction_per_year == 0
            and battery.cycling_fade_fraction_per_efc == 0
        ):
            errors.append(
                f"yearly_schedule {SOLVED_EACH_YEAR!r} needs calendar_fade_fraction_per_year or "
                "cycling_fade_fraction_per_efc above zero; without fade every project year "
                "has the schedule of the first"
            )
        elif not each_year_solvable:
            errors.append(
                f"yearly_schedule {SOLVED_EACH_YEAR!r} needs the schedule of every project "
                "year; the run command solves them, and the sensitivity command and the web "
                "service do not"
            )
    return tuple(errors)


def year_scenario(scenario: Scenario, capacity_fraction: float) -> Scenario:
    """Return the scenario of a project year that has this share of the nominal capacity.

    The window of the stored energy shrinks with the capacity, and the power, the prices
    and the limit on cycles stay. The whole capacity gives the scenario itself.
    """

    return replace(scenario, battery=replace(scenario.battery, capacity_fraction=capacity_fraction))


def capacity_after_years(
    dispatches: Sequence[DispatchResult],
    scenario: Scenario,
    assumptions: FinancialAssumptions,
) -> float:
    """Return the capacity that the years of these schedules leave to the next year.

    It is the nominal capacity less the calendar fade of those years and the cycling fade
    of the cycles that their schedules take, counted of the nominal capacity. The fade is
    summed and subtracted once, so without cycling fade the result is the one of the
    scaled first year, bit for bit. No schedule gives the whole capacity.
    """

    battery = scenario.battery
    annualized_efc = sum(
        item.summary.equivalent_full_cycles * assumptions.annualization_factor
        for item in dispatches
    )
    return 1 - (
        battery.calendar_fade_fraction_per_year * len(dispatches)
        + battery.cycling_fade_fraction_per_efc * annualized_efc
    )


def _solved_years(
    yearly_dispatches: Sequence[DispatchResult],
    scenario: Scenario,
    assumptions: FinancialAssumptions,
) -> tuple[ProjectYear, ...]:
    """Check that each year was solved at its capacity, and return the years."""

    if len(yearly_dispatches) != assumptions.project_life_years:
        raise ValueError(
            f"yearly_schedule {SOLVED_EACH_YEAR!r} needs one schedule for each of the "
            f"{assumptions.project_life_years} project years; received {len(yearly_dispatches)}"
        )
    battery = scenario.battery
    years: list[ProjectYear] = []
    for year, dispatch in enumerate(yearly_dispatches, start=1):
        fraction = capacity_after_years(yearly_dispatches[: year - 1], scenario, assumptions)
        if fraction < battery.minimum_capacity_fraction:
            raise ValueError(fade_floor_message(year, fraction, battery.minimum_capacity_fraction))
        if dispatch.input_sha256 != scenario_sha256(year_scenario(scenario, fraction)):
            raise ValueError(
                f"the schedule of project year {year} was not solved at the capacity of that year"
            )
        years.append(
            ProjectYear(
                year=year,
                capacity_fraction=fraction,
                annualized_equivalent_full_cycles=(
                    dispatch.summary.equivalent_full_cycles * assumptions.annualization_factor
                ),
                annualized_incremental_operating_value_eur=(
                    dispatch.summary.incremental_operating_value_eur
                    * assumptions.annualization_factor
                ),
                dispatch_input_sha256=dispatch.input_sha256,
                economic_phase_status=dispatch.economic_phase.status,
                refinement_phase_status=dispatch.refinement_phase.status,
            )
        )
    return tuple(years)


def _capacity_fade_schedule(
    dispatch: DispatchResult,
    scenario: Scenario,
    assumptions: FinancialAssumptions,
    years: tuple[ProjectYear, ...] | None,
) -> CapacityFadeSummary | None:
    """Return the per-year capacity trajectory, or ``None`` when no fade is configured.

    Without ``years`` the representative dispatch is not solved again: every project
    year keeps the year-one schedule scaled by its capacity fraction. Cycling fade accrues
    at the year-one annualized equivalent full cycles for every year, a first-order
    simplification that slightly overstates fade late in the project life. With ``years``
    the trajectory is theirs.
    """

    battery = scenario.battery
    if battery.calendar_fade_fraction_per_year == 0 and battery.cycling_fade_fraction_per_efc == 0:
        return None
    annualized_efc = dispatch.summary.equivalent_full_cycles * assumptions.annualization_factor
    fade_per_year = (
        battery.calendar_fade_fraction_per_year
        + battery.cycling_fade_fraction_per_efc * annualized_efc
    )
    if years is not None:
        return CapacityFadeSummary(
            calendar_fade_fraction_per_year=battery.calendar_fade_fraction_per_year,
            cycling_fade_fraction_per_efc=battery.cycling_fade_fraction_per_efc,
            minimum_capacity_fraction=battery.minimum_capacity_fraction,
            annualized_equivalent_full_cycles=annualized_efc,
            capacity_fraction_by_year=tuple(item.capacity_fraction for item in years),
            yearly_schedule=SOLVED_EACH_YEAR,
            years=years,
        )
    fractions: list[float] = []
    for year in range(1, assumptions.project_life_years + 1):
        fraction = 1 - fade_per_year * (year - 1)
        if fraction < battery.minimum_capacity_fraction:
            raise ValueError(fade_floor_message(year, fraction, battery.minimum_capacity_fraction))
        fractions.append(fraction)
    return CapacityFadeSummary(
        calendar_fade_fraction_per_year=battery.calendar_fade_fraction_per_year,
        cycling_fade_fraction_per_efc=battery.cycling_fade_fraction_per_efc,
        minimum_capacity_fraction=battery.minimum_capacity_fraction,
        annualized_equivalent_full_cycles=annualized_efc,
        capacity_fraction_by_year=tuple(fractions),
    )


def evaluate_financials(
    dispatch: DispatchResult,
    scenario: Scenario,
    assumptions: FinancialAssumptions,
    yearly_dispatches: Sequence[DispatchResult] | None = None,
) -> FinancialResult:
    """Evaluate incremental battery cash flows using explicit annualization assumptions.

    ``yearly_dispatches`` is the schedule of each project year, as
    :func:`pv_bess.project_years.solve_project_years` returns them. A scenario that asks
    for ``solved_each_year`` needs them, and another scenario must not have them. Each
    year then has the value, the cost and the discharge of its own schedule.
    """

    if dispatch.input_sha256 != scenario_sha256(scenario):
        raise ValueError("dispatch result does not match the supplied scenario")
    for message in financial_precondition_errors(
        scenario, assumptions, each_year_solvable=yearly_dispatches is not None
    ):
        raise ValueError(message)
    if yearly_dispatches is not None:
        if assumptions.yearly_schedule != SOLVED_EACH_YEAR:
            raise ValueError(
                f"the schedules of the project years are for yearly_schedule {SOLVED_EACH_YEAR!r}"
            )
        return _evaluate(dispatch, scenario, assumptions, tuple(yearly_dispatches))
    return _evaluate(dispatch, scenario, assumptions, None)


def _evaluate(
    dispatch: DispatchResult,
    scenario: Scenario,
    assumptions: FinancialAssumptions,
    yearly_dispatches: tuple[DispatchResult, ...] | None,
) -> FinancialResult:
    life = range(1, assumptions.project_life_years + 1)
    factor = assumptions.annualization_factor

    # A fraction of exactly 1.0 is a bit-exact multiplicative identity, so the
    # no-fade path reproduces the pre-fade cash flows and LCOS byte for byte.
    years = None
    if yearly_dispatches is not None:
        years = _solved_years(yearly_dispatches, scenario, assumptions)
    capacity_fade = _capacity_fade_schedule(dispatch, scenario, assumptions, years)
    if capacity_fade is None:
        capacity_fractions: tuple[float, ...] = (1.0,) * assumptions.project_life_years
    else:
        capacity_fractions = capacity_fade.capacity_fraction_by_year

    # What each year earns, costs and discharges before the haircut, OPEX and discounting:
    # the first year scaled by the capacity of the year, or the schedule of the year itself.
    representative_cost_eur, representative_discharge_mwh = _annual_lcos_inputs(dispatch, scenario)
    values_eur = [
        dispatch.summary.incremental_operating_value_eur * factor * fraction
        for fraction in capacity_fractions
    ]
    variable_costs_eur = [
        representative_cost_eur * factor * fraction for fraction in capacity_fractions
    ]
    discharges_mwh = [
        representative_discharge_mwh * factor * fraction for fraction in capacity_fractions
    ]
    year_warnings: list[str] = []
    if yearly_dispatches is not None and years is not None:
        values_eur = [item.annualized_incremental_operating_value_eur for item in years]
        lcos_inputs = [_annual_lcos_inputs(item, scenario) for item in yearly_dispatches]
        variable_costs_eur = [cost * factor for cost, _ in lcos_inputs]
        discharges_mwh = [discharge * factor for _, discharge in lcos_inputs]
        year_warnings = [
            f"project year {year}: {warning}"
            for year, item in enumerate(yearly_dispatches[1:], start=2)
            for warning in item.warnings
        ]

    cash_flows: list[float] = [-assumptions.capex_eur]
    for year in life:
        performance = (1 - assumptions.annual_benefit_degradation_fraction) ** (year - 1)
        opex_factor = (1 + assumptions.annual_opex_escalation_fraction) ** (year - 1)
        cash_flows.append(
            values_eur[year - 1] * performance - assumptions.annual_fixed_opex_eur * opex_factor
        )

    npv_eur = net_present_value(cash_flows, assumptions.discount_rate_fraction)
    irr_fraction = internal_rate_of_return(cash_flows)
    simple_payback_years = _payback_years(cash_flows, None)
    discounted_payback_years = _payback_years(cash_flows, assumptions.discount_rate_fraction)

    # Both sides of the LCOS ratio follow the same per-year capacity trajectory
    # as the NPV cash flows: a faded year costs less and discharges less alike.
    discounted_cost_eur = assumptions.capex_eur
    discounted_discharge_mwh = 0.0
    for year in life:
        opex_factor = (1 + assumptions.annual_opex_escalation_fraction) ** (year - 1)
        discount_factor = (1 + assumptions.discount_rate_fraction) ** year
        annual_fixed_cost = assumptions.annual_fixed_opex_eur * opex_factor
        discounted_cost_eur += (variable_costs_eur[year - 1] + annual_fixed_cost) / discount_factor
        discounted_discharge_mwh += discharges_mwh[year - 1] / discount_factor
    lcos_eur_per_mwh = None
    if discounted_discharge_mwh > 1e-12:
        lcos_eur_per_mwh = discounted_cost_eur / discounted_discharge_mwh

    return FinancialResult(
        dispatch_input_sha256=dispatch.input_sha256,
        analysis_input_sha256=analysis_sha256(scenario, assumptions),
        inputs=inputs_payload(scenario, assumptions),
        cash_flows_eur=tuple(cash_flows),
        npv_eur=npv_eur,
        irr_fraction=irr_fraction,
        simple_payback_years=simple_payback_years,
        discounted_payback_years=discounted_payback_years,
        lcos_eur_per_mwh=lcos_eur_per_mwh,
        capacity_fade=capacity_fade,
        warnings=(
            *dispatch.warnings,
            *year_warnings,
            *assumption_warnings(assumptions),
            *annualization_warnings(scenario, assumptions),
            *import_fee_warnings(scenario, dispatch),
            *cycling_warnings(scenario, dispatch),
        ),
    )
