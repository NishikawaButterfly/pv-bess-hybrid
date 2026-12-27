# Known limitations

## Model boundary

- One aggregated PV source, battery, and point of connection are modeled.
- Power is treated as constant within each interval.
- Network, inverter, transformer, auxiliary, and availability losses are absent except for directional battery efficiencies.
- No ramp rate, reserve, minimum dwell time, temperature dependence, or capacity replacement is modeled. By default, calendar and cycling capacity fade exist in the financial layer only, and the dispatch schedule does not see them. With `solved_each_year` the schedule of a later year sees the capacity that is left, and no other effect of ageing.
- Of the conditions of a battery warranty, only the number of cycles a year can be set. Temperature, depth of discharge, rest times, and the state of charge at rest are not checked.
- Grid import is used only for battery charging; local load is not modeled.
- Buy and sell prices use the same input series. Energy from the grid can pay a fee on top of it, which is one number for the whole horizon: a tariff that depends on the hour, a charge for the capacity of the connection, and a fee on exports are absent. So are imbalance, taxes on the result, and market access constraints.

## Financial boundary

- Cash flows are unlevered, pre-tax, and nominal.
- The bundled examples (an annualized synthetic day and an annualized synthetic month) are calculation demonstrations, not investment cases.
- LCOE is not implemented; LCOS follows the documented scenario convention.
- By default, multi-year capacity fade scales the single representative dispatch. Dispatch is not re-solved per year: every project year reuses the same schedule multiplied by that year's capacity fraction, although a genuinely faded battery would reshape its schedule rather than shrink it uniformly, and cycling fade accrues at the year-one cycle count in every year. `"yearly_schedule": "solved_each_year"` solves each project year at its capacity instead ([methodology.md](methodology.md#solving-each-project-year)).
- Solving each project year is for `pv-bess run`. The sensitivity command and the web service refuse a scenario that asks for it. It makes one solve for each project year: a year does not use the schedule of a year with nearly the same capacity. Each year has the PV and the prices of the horizon. The workbook and the summary show the dispatch figures of year 1.
- IRR is intentionally omitted for absent or ambiguous conventional roots.
- Debt, covenants, tax, grants, depreciation, replacements, salvage, and probabilistic analysis are deferred.

## Engineering boundary

The supported package does not perform short-circuit, protection, cable, transformer, thermal, ventilation, EMF, arc-flash, harmonic, grid-code, equipment-selection, or certification calculations. Historical attempts were removed from the current tree; the migration note explains why.

## Operational boundary

- There are no accounts, no stored runs, no comparison of runs on the page, and no jobs in the background. The optional API and its page run one scenario for each request and keep nothing.
- The live explorer is a public demonstration on a small machine, and not a service. The [security policy](../SECURITY.md#the-live-explorer) says which data must not be sent to it.
- The CLI and the server are meant for local use by people who trust each other, with input files that need not be trusted and are subject to documented bounds.
- A 100,000-row input limit does not guarantee a proof inside the default time limit. A full 8,760-hour year takes seconds, but an integer solve decides where it pays to lose energy, and it can reach the limit. That takes grid charging and long spells of very negative prices. Measured times per horizon are in [benchmarks.md](benchmarks.md).
- Result files are staged and rolled back as a pair on ordinary publication errors, but fixed-path multi-file replacement is not crash-atomic. Consumers must compare the hashes embedded in both artifacts.

## Interpretation

Outputs are not a substitute for licensed engineering judgment, market advice, site studies, vendor guarantees, applicable codes, or project-specific due diligence. A positive NPV does not demonstrate technical feasibility; a feasible dispatch does not demonstrate equipment or grid compliance.
