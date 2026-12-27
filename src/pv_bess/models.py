"""Typed domain models and validation for PV-BESS analysis."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import pairwise
from math import isfinite
from typing import Any, Literal

SCHEMA_VERSION = "1.0"
MODEL_VERSION = "dispatch-milp-1.2"

# The two ways to give the years after the first their schedule.
FIRST_YEAR_SCALED = "first_year_scaled"
SOLVED_EACH_YEAR = "solved_each_year"
HOURS_PER_YEAR = 8_760
_MAX_POWER_KW = 1_000_000_000.0
_MAX_ENERGY_KWH = 1_000_000_000_000.0
_MAX_ABSOLUTE_PRICE_EUR_PER_MWH = 1_000_000.0
_MAX_MONETARY_INPUT_EUR = 1_000_000_000_000_000.0
_MAX_CYCLES_PER_YEAR = 100_000.0


def _require_finite(name: str, value: float) -> None:
    if not isfinite(value):
        raise ValueError(f"{name} must be finite")


def _require_nonnegative(name: str, value: float) -> None:
    _require_finite(name, value)
    if value < 0:
        raise ValueError(f"{name} must be greater than or equal to zero")


def _require_at_most(name: str, value: float, maximum: float) -> None:
    if value > maximum:
        raise ValueError(f"{name} must not exceed {maximum:g}")


@dataclass(frozen=True, slots=True)
class IntervalInput:
    """PV power and market price at the beginning of one interval."""

    timestamp: datetime
    pv_power_kw: float
    market_price_eur_per_mwh: float

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise ValueError("timestamp must include an explicit UTC offset")
        _require_nonnegative("pv_power_kw", self.pv_power_kw)
        _require_finite("market_price_eur_per_mwh", self.market_price_eur_per_mwh)
        _require_at_most("pv_power_kw", self.pv_power_kw, _MAX_POWER_KW)
        if abs(self.market_price_eur_per_mwh) > _MAX_ABSOLUTE_PRICE_EUR_PER_MWH:
            raise ValueError(
                "absolute market_price_eur_per_mwh must not exceed "
                f"{_MAX_ABSOLUTE_PRICE_EUR_PER_MWH:g}"
            )


@dataclass(frozen=True, slots=True)
class BatteryConfig:
    """AC-side power limits and DC-side stored-energy constraints."""

    energy_capacity_kwh: float
    max_charge_power_kw: float
    max_discharge_power_kw: float
    minimum_soc_fraction: float = 0.10
    maximum_soc_fraction: float = 0.90
    initial_soc_fraction: float = 0.50
    terminal_soc_fraction: float | None = None
    charge_efficiency: float = 0.95
    discharge_efficiency: float = 0.95
    degradation_cost_eur_per_mwh_dc_discharged: float = 0.0
    # Multi-year usable-capacity fade, expressed as fractions of the original
    # usable energy. Zero keeps the pre-fade financial model and hashes intact.
    calendar_fade_fraction_per_year: float = 0.0
    cycling_fade_fraction_per_efc: float = 0.0
    minimum_capacity_fraction: float = 0.0
    # What a warranty allows, in cycles of the nominal capacity. ``None`` sets no limit.
    max_equivalent_full_cycles_per_year: float | None = None
    # The share of the nominal capacity that a faded project year still has. It scales the
    # window of the stored energy. A cycle and the limit on cycles stay those of the nominal
    # capacity. It is not a key of a scenario file: the years of a project set it.
    capacity_fraction: float = 1.0

    def __post_init__(self) -> None:
        for name in ("energy_capacity_kwh", "max_charge_power_kw", "max_discharge_power_kw"):
            value = getattr(self, name)
            _require_finite(name, value)
            if value <= 0:
                raise ValueError(f"{name} must be greater than zero")
        _require_at_most("energy_capacity_kwh", self.energy_capacity_kwh, _MAX_ENERGY_KWH)
        _require_at_most("max_charge_power_kw", self.max_charge_power_kw, _MAX_POWER_KW)
        _require_at_most("max_discharge_power_kw", self.max_discharge_power_kw, _MAX_POWER_KW)

        fractions = {
            "minimum_soc_fraction": self.minimum_soc_fraction,
            "maximum_soc_fraction": self.maximum_soc_fraction,
            "initial_soc_fraction": self.initial_soc_fraction,
        }
        if self.terminal_soc_fraction is not None:
            fractions["terminal_soc_fraction"] = self.terminal_soc_fraction
        for name, value in fractions.items():
            _require_finite(name, value)
            if not 0 <= value <= 1:
                raise ValueError(f"{name} must be between zero and one")

        if self.minimum_soc_fraction >= self.maximum_soc_fraction:
            raise ValueError("minimum_soc_fraction must be less than maximum_soc_fraction")
        if not (
            self.minimum_soc_fraction <= self.initial_soc_fraction <= self.maximum_soc_fraction
        ):
            raise ValueError("initial_soc_fraction must be inside the operating window")
        if not (
            self.minimum_soc_fraction
            <= self.resolved_terminal_soc_fraction
            <= self.maximum_soc_fraction
        ):
            raise ValueError("terminal_soc_fraction must be inside the operating window")

        for name in ("charge_efficiency", "discharge_efficiency"):
            value = getattr(self, name)
            _require_finite(name, value)
            if not 0 < value <= 1:
                raise ValueError(f"{name} must be greater than zero and at most one")
        _require_nonnegative(
            "degradation_cost_eur_per_mwh_dc_discharged",
            self.degradation_cost_eur_per_mwh_dc_discharged,
        )
        _require_at_most(
            "degradation_cost_eur_per_mwh_dc_discharged",
            self.degradation_cost_eur_per_mwh_dc_discharged,
            _MAX_ABSOLUTE_PRICE_EUR_PER_MWH,
        )
        for name in (
            "calendar_fade_fraction_per_year",
            "cycling_fade_fraction_per_efc",
            "minimum_capacity_fraction",
        ):
            value = getattr(self, name)
            _require_finite(name, value)
            if not 0 <= value < 1:
                raise ValueError(f"{name} must be in [0, 1)")
        _require_finite("capacity_fraction", self.capacity_fraction)
        if not 0 < self.capacity_fraction <= 1:
            raise ValueError("capacity_fraction must be greater than zero and at most one")
        if self.max_equivalent_full_cycles_per_year is not None:
            name = "max_equivalent_full_cycles_per_year"
            _require_finite(name, self.max_equivalent_full_cycles_per_year)
            if self.max_equivalent_full_cycles_per_year <= 0:
                raise ValueError(f"{name} must be greater than zero")
            _require_at_most(name, self.max_equivalent_full_cycles_per_year, _MAX_CYCLES_PER_YEAR)

    def discharge_limit_kwh(self, horizon_hours: float) -> float | None:
        """DC energy that a horizon may take from the storage: its share of a year's cycles."""

        if self.max_equivalent_full_cycles_per_year is None:
            return None
        share_of_year = horizon_hours / HOURS_PER_YEAR
        return self.max_equivalent_full_cycles_per_year * share_of_year * self.energy_capacity_kwh

    @property
    def resolved_terminal_soc_fraction(self) -> float:
        """Return the explicit terminal target, defaulting to the initial SOC."""

        if self.terminal_soc_fraction is None:
            return self.initial_soc_fraction
        return self.terminal_soc_fraction

    @property
    def available_capacity_kwh(self) -> float:
        """The capacity of the year: the nominal one times ``capacity_fraction``."""

        return self.energy_capacity_kwh * self.capacity_fraction

    @property
    def minimum_soc_kwh(self) -> float:
        return self.available_capacity_kwh * self.minimum_soc_fraction

    @property
    def maximum_soc_kwh(self) -> float:
        return self.available_capacity_kwh * self.maximum_soc_fraction

    @property
    def initial_soc_kwh(self) -> float:
        return self.available_capacity_kwh * self.initial_soc_fraction

    @property
    def terminal_soc_kwh(self) -> float:
        return self.available_capacity_kwh * self.resolved_terminal_soc_fraction

    @property
    def usable_energy_kwh(self) -> float:
        return self.maximum_soc_kwh - self.minimum_soc_kwh


@dataclass(frozen=True, slots=True)
class GridConfig:
    """Point-of-connection limits. Power values are nonnegative magnitudes."""

    export_limit_kw: float
    import_limit_kw: float = 0.0
    allow_grid_charging: bool = False
    # What each MWh from the grid costs on top of the market price: network charges, taxes,
    # the margin of a supplier. ``None`` charges nothing, as zero does, but says that nobody
    # has declared it.
    import_fee_eur_per_mwh: float | None = None

    def __post_init__(self) -> None:
        _require_nonnegative("export_limit_kw", self.export_limit_kw)
        _require_nonnegative("import_limit_kw", self.import_limit_kw)
        _require_at_most("export_limit_kw", self.export_limit_kw, _MAX_POWER_KW)
        _require_at_most("import_limit_kw", self.import_limit_kw, _MAX_POWER_KW)
        if self.export_limit_kw == 0 and self.import_limit_kw == 0:
            raise ValueError("at least one grid limit must be greater than zero")
        if self.allow_grid_charging and self.import_limit_kw == 0:
            raise ValueError("import_limit_kw must be positive when grid charging is enabled")
        if self.import_fee_eur_per_mwh is not None:
            _require_nonnegative("import_fee_eur_per_mwh", self.import_fee_eur_per_mwh)
            _require_at_most(
                "import_fee_eur_per_mwh",
                self.import_fee_eur_per_mwh,
                _MAX_ABSOLUTE_PRICE_EUR_PER_MWH,
            )

    @property
    def resolved_import_fee_eur_per_mwh(self) -> float:
        return self.import_fee_eur_per_mwh or 0.0


@dataclass(frozen=True, slots=True)
class DatasetMetadata:
    """Provenance required for every public or imported time series."""

    name: str
    source: str
    license_id: str
    timezone_name: str
    currency: str = "EUR"
    synthetic: bool = True

    def __post_init__(self) -> None:
        for name in ("name", "source", "license_id", "timezone_name", "currency"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must not be blank")
        if len(self.currency) != 3 or not self.currency.isalpha():
            raise ValueError("currency must be a three-letter ISO 4217 code")


@dataclass(frozen=True, slots=True)
class Scenario:
    """A validated, uniformly spaced dispatch scenario."""

    name: str
    intervals: tuple[IntervalInput, ...]
    battery: BatteryConfig
    grid: GridConfig
    dataset: DatasetMetadata

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("scenario name must not be blank")
        if not isinstance(self.intervals, tuple):
            raise TypeError("intervals must be an immutable tuple")
        if self.dataset.currency.upper() != "EUR":
            raise ValueError("the current model supports EUR market and financial inputs only")
        if len(self.intervals) < 2:
            raise ValueError("at least two intervals are required to infer interval duration")

        try:
            utc_timestamps = [item.timestamp.astimezone(UTC) for item in self.intervals]
        except OverflowError as exc:
            raise ValueError("timestamps must be in the years 1 to 9999 in UTC") from exc
        expected_seconds = (utc_timestamps[1] - utc_timestamps[0]).total_seconds()
        if expected_seconds <= 0:
            raise ValueError("timestamps must be strictly increasing")
        if expected_seconds > 86_400:
            raise ValueError("interval duration must not exceed 24 hours")

        for previous, current in pairwise(utc_timestamps):
            actual_seconds = (current - previous).total_seconds()
            if actual_seconds <= 0:
                raise ValueError("timestamps must be unique and strictly increasing")
            if abs(actual_seconds - expected_seconds) > 1e-6:
                raise ValueError("timestamps must have a uniform interval with no gaps")

    @property
    def interval_hours(self) -> float:
        first = self.intervals[0].timestamp.astimezone(UTC)
        second = self.intervals[1].timestamp.astimezone(UTC)
        return (second - first).total_seconds() / 3_600


@dataclass(frozen=True, slots=True)
class FinancialAssumptions:
    """Unlevered, pre-tax project assumptions for the battery increment."""

    capex_eur: float
    annual_fixed_opex_eur: float
    project_life_years: int
    discount_rate_fraction: float
    annualization_factor: float = 1.0
    annual_benefit_degradation_fraction: float = 0.0
    annual_opex_escalation_fraction: float = 0.0
    # ``SOLVED_EACH_YEAR`` solves every project year at the capacity that fade has left it.
    yearly_schedule: str = FIRST_YEAR_SCALED

    def __post_init__(self) -> None:
        _require_nonnegative("capex_eur", self.capex_eur)
        _require_nonnegative("annual_fixed_opex_eur", self.annual_fixed_opex_eur)
        _require_at_most("capex_eur", self.capex_eur, _MAX_MONETARY_INPUT_EUR)
        _require_at_most(
            "annual_fixed_opex_eur", self.annual_fixed_opex_eur, _MAX_MONETARY_INPUT_EUR
        )
        if type(self.project_life_years) is not int:
            raise TypeError("project_life_years must be an integer")
        if not 1 <= self.project_life_years <= 100:
            raise ValueError("project_life_years must be between 1 and 100")
        _require_finite("annualization_factor", self.annualization_factor)
        if not 0 < self.annualization_factor <= 1_000_000:
            raise ValueError("annualization_factor must be in (0, 1000000]")
        for name in (
            "discount_rate_fraction",
            "annual_benefit_degradation_fraction",
            "annual_opex_escalation_fraction",
        ):
            _require_finite(name, getattr(self, name))
        if not -0.95 <= self.discount_rate_fraction <= 10:
            raise ValueError("discount_rate_fraction must be in [-0.95, 10]")
        if not 0 <= self.annual_benefit_degradation_fraction < 1:
            raise ValueError("annual_benefit_degradation_fraction must be in [0, 1)")
        if not -0.95 <= self.annual_opex_escalation_fraction <= 1:
            raise ValueError("annual_opex_escalation_fraction must be in [-0.95, 1]")
        if self.yearly_schedule not in (FIRST_YEAR_SCALED, SOLVED_EACH_YEAR):
            raise ValueError(
                f"yearly_schedule must be {FIRST_YEAR_SCALED!r} or {SOLVED_EACH_YEAR!r}"
            )


@dataclass(frozen=True, slots=True)
class IntervalDispatch:
    timestamp: datetime
    interval_hours: float
    pv_power_kw: float
    market_price_eur_per_mwh: float
    pv_export_kw: float
    pv_charge_kw: float
    grid_charge_kw: float
    battery_export_kw: float
    curtailed_pv_kw: float
    soc_start_kwh: float
    soc_end_kwh: float
    market_value_eur: float
    import_fee_eur: float
    degradation_cost_eur: float

    @property
    def grid_export_kw(self) -> float:
        return self.pv_export_kw + self.battery_export_kw

    @property
    def net_operating_value_eur(self) -> float:
        return self.market_value_eur - self.import_fee_eur - self.degradation_cost_eur


@dataclass(frozen=True, slots=True)
class DispatchSummary:
    pv_energy_mwh: float
    export_energy_mwh: float
    grid_charge_energy_mwh: float
    battery_discharge_energy_mwh: float
    curtailed_energy_mwh: float
    baseline_export_energy_mwh: float
    baseline_curtailed_energy_mwh: float
    market_value_eur: float
    import_fee_eur: float
    degradation_cost_eur: float
    operating_value_eur: float
    baseline_market_value_eur: float
    incremental_operating_value_eur: float
    equivalent_full_cycles: float
    curtailment_reduction_fraction: float | None
    ending_soc_kwh: float


SolverPhaseStatus = Literal["optimal", "feasible", "no_solution"]


@dataclass(frozen=True, slots=True)
class SolverPhaseMetadata:
    """What one solver phase proved about the schedule in the result.

    ``optimal``: the solver proved the schedule within the requested gap.
    ``feasible``: the solver stopped before that; the gap says how far from the
    optimum the schedule can be, and is ``None`` when the solver gave no bound.
    ``no_solution``: the phase gave no schedule that could be used. Only the
    refinement can end so, because the economic schedule stands in for it.
    ``status_code`` and ``message`` are the solver's own; when a refined schedule
    was not used, the reason comes before the message. ``objective_value`` is
    always that of the schedule in the result.
    """

    status_code: int
    status: SolverPhaseStatus
    message: str
    achieved_relative_mip_gap: float | None
    objective_value: float
    objective_unit: str


@dataclass(frozen=True, slots=True)
class DispatchResult:
    scenario_name: str
    input_sha256: str
    schema_version: str
    model_version: str
    solver_interface_name: str
    solver_interface_version: str
    solver_backend_name: str
    solver_backend_version: str | None
    requested_relative_mip_gap: float
    time_limit_seconds_per_phase: float
    economic_phase: SolverPhaseMetadata
    refinement_phase: SolverPhaseMetadata
    intervals: tuple[IntervalDispatch, ...]
    summary: DispatchSummary

    @property
    def warnings(self) -> tuple[str, ...]:
        """Say in plain language what the solver did not prove; empty when it proved it all."""

        warnings: list[str] = []
        economic, refinement = self.economic_phase, self.refinement_phase
        if economic.status != "optimal":
            gap = economic.achieved_relative_mip_gap
            how_much = (
                "the solver gave no bound on how much higher the operating value could be"
                if gap is None
                else f"the operating value could be up to {gap * 100:.3g}% higher"
            )
            warnings.append(
                "the economic phase stopped at its time limit before it proved this "
                f"schedule the best: {how_much}. A longer time limit may close the gap."
            )
        if refinement.status != "optimal":
            gap = refinement.achieved_relative_mip_gap
            ending = (
                "stopped at its time limit"
                if refinement.status_code == 1
                else f"gave no schedule that could be used ({refinement.message})"
            )
            how_much = (
                "another schedule of the same value may use the battery less"
                if gap is None
                else f"the same value may be possible with up to {gap * 100:.3g}% less"
            )
            warnings.append(
                f"the refinement phase {ending}: the operating value is that of the "
                f"economic phase, but battery throughput was not minimized, and {how_much}."
            )
        return tuple(warnings)


@dataclass(frozen=True, slots=True)
class ProjectYear:
    """A project year that was solved at its own capacity.

    The cycles are of the nominal capacity, and the value is the incremental operating
    value of the horizon times the annualization factor, before the benefit haircut and
    fixed OPEX. The two statuses are those of the solve of the year.
    """

    year: int
    capacity_fraction: float
    annualized_equivalent_full_cycles: float
    annualized_incremental_operating_value_eur: float
    dispatch_input_sha256: str
    economic_phase_status: SolverPhaseStatus
    refinement_phase_status: SolverPhaseStatus


@dataclass(frozen=True, slots=True)
class CapacityFadeSummary:
    """Per-year usable-capacity trajectory derived from the battery fade parameters.

    ``annualized_equivalent_full_cycles`` is that of the first year. ``years`` is empty
    unless ``yearly_schedule`` is ``SOLVED_EACH_YEAR``.
    """

    calendar_fade_fraction_per_year: float
    cycling_fade_fraction_per_efc: float
    minimum_capacity_fraction: float
    annualized_equivalent_full_cycles: float
    capacity_fraction_by_year: tuple[float, ...]
    yearly_schedule: str = FIRST_YEAR_SCALED
    years: tuple[ProjectYear, ...] = ()


@dataclass(frozen=True, slots=True)
class FinancialResult:
    dispatch_input_sha256: str
    analysis_input_sha256: str
    inputs: dict[str, dict[str, Any]]
    cash_flows_eur: tuple[float, ...]
    npv_eur: float
    irr_fraction: float | None
    simple_payback_years: float | None
    discounted_payback_years: float | None
    lcos_eur_per_mwh: float | None
    capacity_fade: CapacityFadeSummary | None
    # Inputs that validated but are probably mistyped. Always present, so an
    # empty tuple is a positive statement that the assumptions were checked.
    warnings: tuple[str, ...] = ()
