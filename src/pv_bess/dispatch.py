"""Mixed-integer hourly dispatch optimizer with explicit energy accounting."""

from __future__ import annotations

import importlib
from dataclasses import dataclass, replace
from math import inf, isfinite
from time import monotonic
from typing import Any

import numpy as np
import scipy
from numpy.typing import NDArray
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from pv_bess.feasibility import unreachable_terminal_soc
from pv_bess.models import (
    MODEL_VERSION,
    SCHEMA_VERSION,
    DispatchResult,
    DispatchSummary,
    IntervalDispatch,
    Scenario,
    SolverPhaseMetadata,
    SolverPhaseStatus,
)
from pv_bess.provenance import scenario_sha256

_FLOW_ZERO_TOLERANCE_KW = 1e-6
_ENERGY_BALANCE_TOLERANCE_KWH = 1e-4
_ECONOMIC_VALIDATION_TOLERANCE_EUR = 1e-6
_CURTAILMENT_WEIGHT = 0.01
"""What a curtailed MWh weighs in the refinement, against 1 for a MWh charged.

Below 1, so that no energy is stored only to avoid curtailing it. Well above what
the solver takes for zero (1e-7 on a coefficient per kW), or it would ignore it.
"""
_HELD_VALUE_BAND_EUR = 1e-7
"""How much value the refinement may give up where the solver refuses the exact value.

On long horizons the exact value can be out of reach by less than the solver's own
tolerance, and it then calls the problem infeasible.
"""
_AS_GOOD_AS_THE_BEST = 1e-8
"""The relative gap under which the economic schedule needs no refinement."""
_SHORTEST_TIME_LIMIT_SECONDS = 1e-9
_TIME_LIMIT_STATUS = 1
"""SciPy's status for a solve that stopped at a limit."""


class DispatchOptimizationError(RuntimeError):
    """Raised when no validated dispatch can be produced."""


@dataclass(frozen=True, slots=True)
class _VariableIndex:
    interval_count: int

    @property
    def pv_export(self) -> int:
        return 0

    @property
    def pv_charge(self) -> int:
        return self.interval_count

    @property
    def grid_charge(self) -> int:
        return 2 * self.interval_count

    @property
    def battery_export(self) -> int:
        return 3 * self.interval_count

    @property
    def curtailment(self) -> int:
        return 4 * self.interval_count

    @property
    def soc(self) -> int:
        return 5 * self.interval_count

    @property
    def charge_mode(self) -> int:
        return 6 * self.interval_count + 1

    @property
    def import_mode(self) -> int:
        return 7 * self.interval_count + 1

    @property
    def variable_count(self) -> int:
        return 8 * self.interval_count + 1

    def at(self, offset: int, interval: int) -> int:
        return offset + interval


def _clean(value: float) -> float:
    if abs(value) <= _FLOW_ZERO_TOLERANCE_KW:
        return 0.0
    return float(value)


def _build_problem(
    scenario: Scenario,
) -> tuple[
    NDArray[np.float64],
    NDArray[np.int32],
    Bounds,
    LinearConstraint,
    _VariableIndex,
]:
    count = len(scenario.intervals)
    index = _VariableIndex(count)
    hours = scenario.interval_hours
    battery = scenario.battery
    grid = scenario.grid

    objective = np.zeros(index.variable_count, dtype=float)
    lower_bounds = np.zeros(index.variable_count, dtype=float)
    upper_bounds = np.full(index.variable_count, inf, dtype=float)
    integrality = np.zeros(index.variable_count, dtype=np.int32)

    for interval, item in enumerate(scenario.intervals):
        revenue_coefficient = item.market_price_eur_per_mwh * hours / 1_000
        objective[index.at(index.pv_export, interval)] = -revenue_coefficient
        objective[index.at(index.battery_export, interval)] = (
            -revenue_coefficient
            + battery.degradation_cost_eur_per_mwh_dc_discharged
            * hours
            / (battery.discharge_efficiency * 1_000)
        )
        objective[index.at(index.grid_charge, interval)] = (
            revenue_coefficient + grid.resolved_import_fee_eur_per_mwh * hours / 1_000
        )

        upper_bounds[index.at(index.pv_export, interval)] = item.pv_power_kw
        upper_bounds[index.at(index.pv_charge, interval)] = min(
            item.pv_power_kw, battery.max_charge_power_kw
        )
        upper_bounds[index.at(index.grid_charge, interval)] = (
            min(grid.import_limit_kw, battery.max_charge_power_kw)
            if grid.allow_grid_charging
            else 0.0
        )
        upper_bounds[index.at(index.battery_export, interval)] = min(
            grid.export_limit_kw, battery.max_discharge_power_kw
        )
        upper_bounds[index.at(index.curtailment, interval)] = item.pv_power_kw

    for state in range(count + 1):
        lower_bounds[index.at(index.soc, state)] = battery.minimum_soc_kwh
        upper_bounds[index.at(index.soc, state)] = battery.maximum_soc_kwh
    lower_bounds[index.soc] = battery.initial_soc_kwh
    upper_bounds[index.soc] = battery.initial_soc_kwh
    lower_bounds[index.at(index.soc, count)] = battery.terminal_soc_kwh
    upper_bounds[index.at(index.soc, count)] = battery.terminal_soc_kwh

    for offset in (index.charge_mode, index.import_mode):
        upper_bounds[offset : offset + count] = 1.0
        integrality[offset : offset + count] = 1

    rows_per_interval = 6
    discharge_limit_kwh = battery.discharge_limit_kwh(count * hours)
    row_count = rows_per_interval * count + (discharge_limit_kwh is not None)
    matrix = lil_matrix((row_count, index.variable_count), dtype=float)
    constraint_lower = np.full(row_count, -inf, dtype=float)
    constraint_upper = np.full(row_count, inf, dtype=float)

    for interval, item in enumerate(scenario.intervals):
        row = rows_per_interval * interval

        # PV allocation: every available kW is exported, charged, or curtailed.
        matrix[row, index.at(index.pv_export, interval)] = 1
        matrix[row, index.at(index.pv_charge, interval)] = 1
        matrix[row, index.at(index.curtailment, interval)] = 1
        constraint_lower[row] = item.pv_power_kw
        constraint_upper[row] = item.pv_power_kw

        # Point-of-connection export limit and exclusive import direction.
        matrix[row + 1, index.at(index.pv_export, interval)] = 1
        matrix[row + 1, index.at(index.battery_export, interval)] = 1
        matrix[row + 1, index.at(index.import_mode, interval)] = grid.export_limit_kw
        constraint_upper[row + 1] = grid.export_limit_kw

        # Import is only available in import mode.
        matrix[row + 2, index.at(index.grid_charge, interval)] = 1
        matrix[row + 2, index.at(index.import_mode, interval)] = -grid.import_limit_kw
        constraint_upper[row + 2] = 0

        # Charging and discharging cannot occur in the same interval.
        matrix[row + 3, index.at(index.pv_charge, interval)] = 1
        matrix[row + 3, index.at(index.grid_charge, interval)] = 1
        matrix[row + 3, index.at(index.charge_mode, interval)] = -battery.max_charge_power_kw
        constraint_upper[row + 3] = 0

        matrix[row + 4, index.at(index.battery_export, interval)] = 1
        matrix[row + 4, index.at(index.charge_mode, interval)] = battery.max_discharge_power_kw
        constraint_upper[row + 4] = battery.max_discharge_power_kw

        # AC charge/discharge variables update DC stored energy with separate efficiencies.
        matrix[row + 5, index.at(index.soc, interval + 1)] = 1
        matrix[row + 5, index.at(index.soc, interval)] = -1
        matrix[row + 5, index.at(index.pv_charge, interval)] = -battery.charge_efficiency * hours
        matrix[row + 5, index.at(index.grid_charge, interval)] = -battery.charge_efficiency * hours
        matrix[row + 5, index.at(index.battery_export, interval)] = (
            hours / battery.discharge_efficiency
        )
        constraint_lower[row + 5] = 0
        constraint_upper[row + 5] = 0

    if discharge_limit_kwh is not None:
        # DC energy that leaves the storage in the whole horizon.
        for interval in range(count):
            matrix[-1, index.at(index.battery_export, interval)] = (
                hours / battery.discharge_efficiency
            )
        constraint_upper[-1] = discharge_limit_kwh

    return (
        objective,
        integrality,
        Bounds(lower_bounds, upper_bounds),
        LinearConstraint(matrix.tocsr(), constraint_lower, constraint_upper),
        index,
    )


def _refinement_objective(
    scenario: Scenario, index: _VariableIndex
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return battery throughput in MWh, and what the refinement minimizes.

    That is throughput plus curtailment at ``_CURTAILMENT_WEIGHT``, for intervals
    of one hour. All intervals have the same length, so it changes nothing about
    the best schedule, and the coefficients that the solver sees do not shrink
    with it.
    """

    per_hour = np.zeros(index.variable_count, dtype=float)
    curtailment = np.zeros(index.variable_count, dtype=float)
    for interval in range(len(scenario.intervals)):
        per_hour[index.at(index.pv_charge, interval)] = 1 / 1_000
        per_hour[index.at(index.grid_charge, interval)] = 1 / 1_000
        per_hour[index.at(index.battery_export, interval)] = 1 / (
            scenario.battery.discharge_efficiency * 1_000
        )
        curtailment[index.at(index.curtailment, interval)] = _CURTAILMENT_WEIGHT / 1_000
    return scenario.interval_hours * per_hour, per_hour + curtailment


def _highs_backend_version() -> str | None:
    """Best-effort backend version; SciPy exposes it only through a private module."""

    try:
        core = importlib.import_module("scipy.optimize._highspy._core")
        version = vars(core)
        return (
            f"{version['HIGHS_VERSION_MAJOR']}."
            f"{version['HIGHS_VERSION_MINOR']}."
            f"{version['HIGHS_VERSION_PATCH']}"
        )
    except (ImportError, KeyError):
        return None


def _baseline_interval(scenario: Scenario, interval: int) -> tuple[float, float, float]:
    """Return rational PV-only export, curtailment, and market value."""

    item = scenario.intervals[interval]
    export_kw = min(item.pv_power_kw, scenario.grid.export_limit_kw)
    if item.market_price_eur_per_mwh < 0:
        export_kw = 0.0
    curtailed_kw = item.pv_power_kw - export_kw
    value_eur = export_kw * scenario.interval_hours * item.market_price_eur_per_mwh / 1_000
    return export_kw, curtailed_kw, value_eur


def _validate_solution(scenario: Scenario, intervals: tuple[IntervalDispatch, ...]) -> None:
    battery = scenario.battery
    grid = scenario.grid
    previous_soc_kwh = battery.initial_soc_kwh
    for item in intervals:
        numeric_values = (
            item.interval_hours,
            item.pv_power_kw,
            item.market_price_eur_per_mwh,
            item.pv_export_kw,
            item.pv_charge_kw,
            item.grid_charge_kw,
            item.battery_export_kw,
            item.curtailed_pv_kw,
            item.soc_start_kwh,
            item.soc_end_kwh,
            item.market_value_eur,
            item.import_fee_eur,
            item.degradation_cost_eur,
        )
        if any(not isfinite(value) for value in numeric_values):
            raise DispatchOptimizationError("optimized dispatch contains a non-finite value")
        flows = (
            item.pv_export_kw,
            item.pv_charge_kw,
            item.grid_charge_kw,
            item.battery_export_kw,
            item.curtailed_pv_kw,
        )
        if any(value < -_FLOW_ZERO_TOLERANCE_KW for value in flows):
            raise DispatchOptimizationError("optimized dispatch contains a negative flow")
        if abs(item.soc_start_kwh - previous_soc_kwh) > _ENERGY_BALANCE_TOLERANCE_KWH:
            raise DispatchOptimizationError("optimized SOC states are not continuous")
        pv_error_kwh = (
            abs(item.pv_power_kw - item.pv_export_kw - item.pv_charge_kw - item.curtailed_pv_kw)
            * item.interval_hours
        )
        if pv_error_kwh > _ENERGY_BALANCE_TOLERANCE_KWH:
            raise DispatchOptimizationError("optimized PV allocation does not conserve energy")
        if item.grid_export_kw > grid.export_limit_kw + _FLOW_ZERO_TOLERANCE_KW:
            raise DispatchOptimizationError("optimized dispatch exceeds the grid export limit")
        if item.grid_charge_kw > grid.import_limit_kw + _FLOW_ZERO_TOLERANCE_KW:
            raise DispatchOptimizationError("optimized dispatch exceeds the grid import limit")
        if (item.pv_charge_kw + item.grid_charge_kw) > (
            battery.max_charge_power_kw + _FLOW_ZERO_TOLERANCE_KW
        ):
            raise DispatchOptimizationError("optimized dispatch exceeds battery charge power")
        if item.battery_export_kw > (battery.max_discharge_power_kw + _FLOW_ZERO_TOLERANCE_KW):
            raise DispatchOptimizationError("optimized dispatch exceeds battery discharge power")
        if (
            item.pv_charge_kw + item.grid_charge_kw > _FLOW_ZERO_TOLERANCE_KW
            and item.battery_export_kw > _FLOW_ZERO_TOLERANCE_KW
        ):
            raise DispatchOptimizationError("battery charges and discharges simultaneously")
        if (
            item.grid_charge_kw > _FLOW_ZERO_TOLERANCE_KW
            and item.grid_export_kw > _FLOW_ZERO_TOLERANCE_KW
        ):
            raise DispatchOptimizationError("grid import and export occur simultaneously")
        expected_soc = (
            item.soc_start_kwh
            + (
                battery.charge_efficiency * (item.pv_charge_kw + item.grid_charge_kw)
                - item.battery_export_kw / battery.discharge_efficiency
            )
            * item.interval_hours
        )
        if abs(item.soc_end_kwh - expected_soc) > _ENERGY_BALANCE_TOLERANCE_KWH:
            raise DispatchOptimizationError("optimized SOC transition does not conserve energy")
        if not (
            battery.minimum_soc_kwh - _ENERGY_BALANCE_TOLERANCE_KWH
            <= item.soc_end_kwh
            <= battery.maximum_soc_kwh + _ENERGY_BALANCE_TOLERANCE_KWH
        ):
            raise DispatchOptimizationError("optimized SOC leaves the operating window")
        previous_soc_kwh = item.soc_end_kwh

    if abs(intervals[-1].soc_end_kwh - battery.terminal_soc_kwh) > (_ENERGY_BALANCE_TOLERANCE_KWH):
        raise DispatchOptimizationError("optimized dispatch misses the terminal SOC target")

    hours = scenario.interval_hours
    pv_input_kwh = sum(item.pv_power_kw * hours for item in intervals)
    grid_input_kwh = sum(item.grid_charge_kw * hours for item in intervals)
    export_kwh = sum(item.grid_export_kw * hours for item in intervals)
    curtailed_kwh = sum(item.curtailed_pv_kw * hours for item in intervals)
    conversion_losses_kwh = sum(
        (
            (1 - battery.charge_efficiency) * (item.pv_charge_kw + item.grid_charge_kw)
            + (1 / battery.discharge_efficiency - 1) * item.battery_export_kw
        )
        * hours
        for item in intervals
    )
    global_residual_kwh = (
        pv_input_kwh
        + grid_input_kwh
        + battery.initial_soc_kwh
        - export_kwh
        - curtailed_kwh
        - intervals[-1].soc_end_kwh
        - conversion_losses_kwh
    )
    scaled_tolerance_kwh = _ENERGY_BALANCE_TOLERANCE_KWH + 1e-9 * max(
        1.0, pv_input_kwh + grid_input_kwh + battery.initial_soc_kwh
    )
    if abs(global_residual_kwh) > scaled_tolerance_kwh:
        raise DispatchOptimizationError("optimized dispatch fails global energy conservation")

    discharge_limit_kwh = battery.discharge_limit_kwh(len(intervals) * hours)
    if discharge_limit_kwh is not None:
        discharged_kwh = sum(
            item.battery_export_kw * hours / battery.discharge_efficiency for item in intervals
        )
        if discharged_kwh > discharge_limit_kwh + scaled_tolerance_kwh:
            raise DispatchOptimizationError("optimized dispatch takes more cycles than the limit")


def _has_schedule(solution: Any) -> bool:
    """Whether the solver ended with a schedule: a proven one, or the best before its limit.

    SciPy reports 0 for a proof and 1 for a stop at a limit. Any other status is a
    failure, and a vector that comes with a failure is not used.
    """

    return solution.x is not None and solution.status in (0, 1)


def _finite_or_none(value: float | None) -> float | None:
    """Return a gap that can be published: HiGHS states an unknown one as infinity."""

    return None if value is None or not isfinite(value) else float(value)


def _relative_gap(value: float, bound: float | None) -> float | None:
    """Return the gap of a schedule against the solver's bound, as HiGHS defines it."""

    if bound is None or not isfinite(bound):
        return None
    if value == bound:
        return 0.0
    return abs(value - bound) / abs(value) if value else None


@dataclass(frozen=True, slots=True)
class _PhaseSolution:
    """The best schedule that a phase has, if any, and what it proved about it."""

    values: NDArray[np.float64] | None
    status: SolverPhaseStatus
    status_code: int
    message: str
    relative_gap: float | None

    def metadata(self, objective_value: float, objective_unit: str) -> SolverPhaseMetadata:
        return SolverPhaseMetadata(
            status_code=self.status_code,
            status=self.status,
            message=self.message,
            achieved_relative_mip_gap=self.relative_gap,
            objective_value=objective_value,
            objective_unit=objective_unit,
        )


def _one_way(relaxed: NDArray[np.float64], index: _VariableIndex) -> NDArray[np.float64] | None:
    """Turn the solution of the linear relaxation into a schedule, if it is one.

    The relaxation may import in an interval in which it exports PV. Charging from
    that PV instead is worth the same, because the price is, and more if there is a
    fee on imports. So the schedule does that. Charging and discharging at once has no
    such equivalent.
    """

    values = relaxed.copy()
    count = index.interval_count
    pv_export, pv_charge, grid_charge, battery_export = (
        values[offset : offset + count]
        for offset in (index.pv_export, index.pv_charge, index.grid_charge, index.battery_export)
    )
    swapped = np.maximum(np.minimum(grid_charge, pv_export), 0.0)
    pv_export -= swapped
    grid_charge -= swapped
    pv_charge += swapped
    charge = pv_charge + grid_charge
    if np.any(np.minimum(charge, battery_export) > _FLOW_ZERO_TOLERANCE_KW):
        return None
    values[index.charge_mode : index.charge_mode + count] = charge > _FLOW_ZERO_TOLERANCE_KW
    values[index.import_mode : index.import_mode + count] = grid_charge > _FLOW_ZERO_TOLERANCE_KW
    return values


def _solve_phase(
    objective: NDArray[np.float64],
    integrality: NDArray[np.int32],
    bounds: Bounds,
    constraints: LinearConstraint,
    index: _VariableIndex,
    *,
    value_rows: tuple[LinearConstraint, ...] = (),
    known: NDArray[np.float64] | None = None,
    relative_mip_gap: float,
    time_limit_seconds: float,
) -> _PhaseSolution:
    """Minimize the objective of one phase, with a linear solve if that is enough.

    The linear relaxation leaves out the rule that the battery and the grid go one way
    at a time. It takes seconds on a full year, and no schedule can be better than its
    solution. That solution nearly always goes one way everywhere, because the other
    way only loses energy, and then it is the best schedule and needs no further proof.
    Losing energy pays at very negative prices. The integer solve decides there, in the
    time that is left.

    ``value_rows`` are ways to hold the operating value, from the strictest on. The
    first one that the solver accepts is used. ``known`` is a schedule that meets all
    the constraints. It is returned if it is as good as the best one, and it stands in
    when the integer solve finds nothing better in time.
    """

    deadline = monotonic() + time_limit_seconds

    def time_left() -> float:
        return max(deadline - monotonic(), _SHORTEST_TIME_LIMIT_SECONDS)

    def solve(
        row: LinearConstraint | None,
        seconds: float,
        integers: NDArray[np.int32] | None = None,
        limits: Bounds = bounds,
    ) -> Any:
        return milp(
            c=objective,
            integrality=integers,
            bounds=limits,
            constraints=constraints if row is None else (constraints, row),
            options={
                "disp": False,
                "mip_rel_gap": relative_mip_gap,
                "presolve": True,
                "time_limit": seconds,
            },
        )

    def settled(values: NDArray[np.float64]) -> NDArray[np.float64] | None:
        """Return the schedule of an integer solve with each direction at exactly 0 or 1.

        The solver takes 0.9999999 for 1, which leaves room for a flow in the other
        direction. Then the flows are solved again for the directions that it chose.
        """

        schedule = _one_way(values, index)
        if schedule is not None:
            return schedule
        lowest, highest = bounds.lb.copy(), bounds.ub.copy()
        directions = integrality == 1
        lowest[directions] = highest[directions] = np.round(values[directions])
        flows = solve(row, max(time_left(), linear_seconds), limits=Bounds(lowest, highest))
        return _one_way(flows.x, index) if flows.status == 0 else None

    def result(
        values: NDArray[np.float64] | None,
        status: SolverPhaseStatus,
        solution: Any,
        relative_gap: float | None,
    ) -> _PhaseSolution:
        return _PhaseSolution(
            values, status, int(solution.status), str(solution.message), relative_gap
        )

    row: LinearConstraint | None = None
    relaxed = None
    seconds = 0.0
    for row in value_rows or (None,):
        seconds = time_left()
        relaxed = solve(row, seconds)
        if relaxed.status == 0:
            break
    bound: float | None = None
    if relaxed is not None and relaxed.status == 0:
        bound = float(relaxed.fun)
        if known is not None:
            gap = _relative_gap(float(objective @ known), bound)
            if gap is not None and gap <= min(relative_mip_gap, _AS_GOOD_AS_THE_BEST):
                return result(known, "optimal", relaxed, gap)
        schedule = _one_way(relaxed.x, index)
        if schedule is not None:
            return result(schedule, "optimal", relaxed, 0.0)

    # Leave the time of one more linear solve, in case the directions have to be settled.
    remaining = time_left()
    linear_seconds = seconds - remaining
    solution = solve(
        row, max(remaining - linear_seconds, _SHORTEST_TIME_LIMIT_SECONDS), integrality
    )
    found = settled(solution.x) if _has_schedule(solution) else None
    if solution.status == 0 and found is not None:
        gap = _finite_or_none(getattr(solution, "mip_gap", None))
        return result(found, "optimal", solution, gap)
    schedules = [each for each in (known, found) if each is not None]
    if not schedules:
        return result(None, "no_solution", solution, None)
    best = min(schedules, key=lambda values: float(objective @ values))
    if solution.status == 1:
        reached = _finite_or_none(getattr(solution, "mip_dual_bound", None))
        bound = max((each for each in (bound, reached) if each is not None), default=None)
    gap = _relative_gap(float(objective @ best), bound)
    status: SolverPhaseStatus = "feasible"
    if gap is not None and gap <= relative_mip_gap:
        status = "optimal"
    elif gap is None and found is None:
        status = "no_solution"
    return result(best, status, solution, gap)


def _checked_refinement(
    refinement: _PhaseSolution,
    economic_values: NDArray[np.float64],
    economic_value_eur: float,
    objective: NDArray[np.float64],
) -> tuple[NDArray[np.float64], _PhaseSolution]:
    """Use the refined schedule, unless it moves the operating value."""

    values = economic_values if refinement.values is None else refinement.values
    moved_eur = abs(float(objective @ values) - economic_value_eur)
    if moved_eur <= _ECONOMIC_VALIDATION_TOLERANCE_EUR:
        return values, refinement
    return economic_values, replace(
        refinement,
        values=economic_values,
        status="no_solution",
        message=(
            f"the refined schedule moved the economic value by EUR {moved_eur:.3g}, more "
            f"than the {_ECONOMIC_VALIDATION_TOLERANCE_EUR:g} allowed, and was not used; "
            f"the solver reported: {refinement.message}"
        ),
        relative_gap=None,
    )


def optimize_dispatch(
    scenario: Scenario,
    *,
    time_limit_seconds: float = 60.0,
    relative_mip_gap: float = 1e-8,
) -> DispatchResult:
    """Optimize one scenario and reject any result that violates domain invariants.

    A phase that stops at its time limit does not discard what is already known.
    The economic phase then returns its best schedule with the gap that is left.
    The refinement returns the better of its own schedule and the economic one,
    which meets every constraint of the refinement. The phases of the result, and
    its warnings, say what was not proved.
    """

    if not isfinite(time_limit_seconds) or time_limit_seconds <= 0:
        raise ValueError("time_limit_seconds must be finite and greater than zero")
    if not isfinite(relative_mip_gap) or not 0 <= relative_mip_gap < 1:
        raise ValueError("relative_mip_gap must be in [0, 1)")

    unreachable = unreachable_terminal_soc(scenario)
    if unreachable is not None:
        raise DispatchOptimizationError(unreachable)

    objective, integrality, bounds, constraints, index = _build_problem(scenario)
    economic = _solve_phase(
        objective,
        integrality,
        bounds,
        constraints,
        index,
        relative_mip_gap=relative_mip_gap,
        time_limit_seconds=time_limit_seconds,
    )
    if economic.values is None:
        explanation = (
            ""
            if economic.status_code == _TIME_LIMIT_STATUS
            else "; a schedule exists, so the solver failed on the numbers: check the inputs for "
            "a value that is far too large or too small"
        )
        raise DispatchOptimizationError(
            f"dispatch optimization failed with status {economic.status_code}: "
            f"{economic.message}{explanation}"
        )

    primary_value_eur = float(objective @ economic.values)
    throughput, refinement_objective = _refinement_objective(scenario, index)
    values, refinement = _checked_refinement(
        _solve_phase(
            refinement_objective,
            integrality,
            bounds,
            constraints,
            index,
            value_rows=tuple(
                LinearConstraint(objective.reshape(1, -1), lowest, highest)
                for lowest, highest in (
                    (primary_value_eur, primary_value_eur),
                    (-inf, primary_value_eur + _HELD_VALUE_BAND_EUR),
                )
            ),
            known=economic.values,
            relative_mip_gap=relative_mip_gap,
            time_limit_seconds=time_limit_seconds,
        ),
        economic.values,
        primary_value_eur,
        objective,
    )

    hours = scenario.interval_hours
    battery = scenario.battery
    dispatch_rows: list[IntervalDispatch] = []
    baseline_export_energy_mwh = 0.0
    baseline_curtailed_energy_mwh = 0.0
    baseline_market_value_eur = 0.0

    for interval, item in enumerate(scenario.intervals):
        pv_export_kw = _clean(values[index.at(index.pv_export, interval)])
        pv_charge_kw = _clean(values[index.at(index.pv_charge, interval)])
        grid_charge_kw = _clean(values[index.at(index.grid_charge, interval)])
        battery_export_kw = _clean(values[index.at(index.battery_export, interval)])
        curtailed_pv_kw = _clean(values[index.at(index.curtailment, interval)])
        soc_start_kwh = _clean(values[index.at(index.soc, interval)])
        soc_end_kwh = _clean(values[index.at(index.soc, interval + 1)])

        market_value_eur = (
            (pv_export_kw + battery_export_kw - grid_charge_kw)
            * hours
            * item.market_price_eur_per_mwh
            / 1_000
        )
        import_fee_eur = (
            grid_charge_kw * hours * scenario.grid.resolved_import_fee_eur_per_mwh / 1_000
        )
        degradation_cost_eur = (
            battery_export_kw
            * hours
            / battery.discharge_efficiency
            * battery.degradation_cost_eur_per_mwh_dc_discharged
            / 1_000
        )
        dispatch_rows.append(
            IntervalDispatch(
                timestamp=item.timestamp,
                interval_hours=hours,
                pv_power_kw=item.pv_power_kw,
                market_price_eur_per_mwh=item.market_price_eur_per_mwh,
                pv_export_kw=pv_export_kw,
                pv_charge_kw=pv_charge_kw,
                grid_charge_kw=grid_charge_kw,
                battery_export_kw=battery_export_kw,
                curtailed_pv_kw=curtailed_pv_kw,
                soc_start_kwh=soc_start_kwh,
                soc_end_kwh=soc_end_kwh,
                market_value_eur=market_value_eur,
                import_fee_eur=import_fee_eur,
                degradation_cost_eur=degradation_cost_eur,
            )
        )

        baseline_export, baseline_curtailment, baseline_value = _baseline_interval(
            scenario, interval
        )
        baseline_export_energy_mwh += baseline_export * hours / 1_000
        baseline_curtailed_energy_mwh += baseline_curtailment * hours / 1_000
        baseline_market_value_eur += baseline_value

    intervals = tuple(dispatch_rows)
    _validate_solution(scenario, intervals)

    pv_energy_mwh = sum(item.pv_power_kw * hours / 1_000 for item in intervals)
    export_energy_mwh = sum(item.grid_export_kw * hours / 1_000 for item in intervals)
    grid_charge_energy_mwh = sum(item.grid_charge_kw * hours / 1_000 for item in intervals)
    battery_discharge_energy_mwh = sum(item.battery_export_kw * hours / 1_000 for item in intervals)
    curtailed_energy_mwh = sum(item.curtailed_pv_kw * hours / 1_000 for item in intervals)
    market_value_eur = sum(item.market_value_eur for item in intervals)
    import_fee_eur = sum(item.import_fee_eur for item in intervals)
    degradation_cost_eur = sum(item.degradation_cost_eur for item in intervals)
    operating_value_eur = market_value_eur - import_fee_eur - degradation_cost_eur
    incremental_value_eur = operating_value_eur - baseline_market_value_eur
    discharged_dc_kwh = sum(
        item.battery_export_kw * hours / battery.discharge_efficiency for item in intervals
    )
    equivalent_full_cycles = discharged_dc_kwh / battery.energy_capacity_kwh
    curtailment_reduction_fraction = None
    if baseline_curtailed_energy_mwh > 1e-12:
        curtailment_reduction_fraction = (
            baseline_curtailed_energy_mwh - curtailed_energy_mwh
        ) / baseline_curtailed_energy_mwh

    summary = DispatchSummary(
        pv_energy_mwh=pv_energy_mwh,
        export_energy_mwh=export_energy_mwh,
        grid_charge_energy_mwh=grid_charge_energy_mwh,
        battery_discharge_energy_mwh=battery_discharge_energy_mwh,
        curtailed_energy_mwh=curtailed_energy_mwh,
        baseline_export_energy_mwh=baseline_export_energy_mwh,
        baseline_curtailed_energy_mwh=baseline_curtailed_energy_mwh,
        market_value_eur=market_value_eur,
        import_fee_eur=import_fee_eur,
        degradation_cost_eur=degradation_cost_eur,
        operating_value_eur=operating_value_eur,
        baseline_market_value_eur=baseline_market_value_eur,
        incremental_operating_value_eur=incremental_value_eur,
        equivalent_full_cycles=equivalent_full_cycles,
        curtailment_reduction_fraction=curtailment_reduction_fraction,
        ending_soc_kwh=intervals[-1].soc_end_kwh,
    )
    return DispatchResult(
        scenario_name=scenario.name,
        input_sha256=scenario_sha256(scenario),
        schema_version=SCHEMA_VERSION,
        model_version=MODEL_VERSION,
        solver_interface_name="scipy.optimize.milp",
        solver_interface_version=scipy.__version__,
        solver_backend_name="HiGHS",
        solver_backend_version=_highs_backend_version(),
        requested_relative_mip_gap=relative_mip_gap,
        time_limit_seconds_per_phase=time_limit_seconds,
        economic_phase=economic.metadata(
            primary_value_eur, "EUR minimized (negative operating value)"
        ),
        refinement_phase=refinement.metadata(
            float(throughput @ values), "MWh-equivalent throughput refinement"
        ),
        intervals=intervals,
        summary=summary,
    )
