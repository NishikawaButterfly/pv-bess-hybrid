// What a result says in words and in figures: its header, its inputs, its warnings and its
// limits. A part that the answer of an earlier server lacks is left out.

import { byId, create, setQuantity } from "./dom.js";
import { decimal, duration, exact, figure, percent, plural } from "./format.js";
import { momentText } from "./series.js";

const PROOF = Object.freeze({
  optimal: "✓ Proved optimal",
  feasible: "! Stopped before the proof",
  no_solution: "× Gave no schedule",
});

const INPUTS = Object.freeze({
  battery: {
    title: "Battery",
    labels: {
      energy_capacity_kwh: "Energy capacity",
      max_charge_power_kw: "Charge power",
      max_discharge_power_kw: "Discharge power",
      charge_efficiency: "Charge efficiency",
      discharge_efficiency: "Discharge efficiency",
      minimum_soc_fraction: "Lowest state of charge",
      maximum_soc_fraction: "Highest state of charge",
      initial_soc_fraction: "State of charge at the start",
      terminal_soc_fraction: "State of charge at the end",
      max_equivalent_full_cycles_per_year: "Cycle limit",
      degradation_cost_eur_per_mwh_dc_discharged: "Degradation cost",
      calendar_fade_fraction_per_year: "Calendar fade",
      cycling_fade_fraction_per_efc: "Cycling fade",
      minimum_capacity_fraction: "Lowest capacity",
    },
  },
  grid: {
    title: "Grid",
    labels: {
      export_limit_kw: "Export limit",
      import_limit_kw: "Import limit",
      allow_grid_charging: "Charging from the grid",
      import_fee_eur_per_mwh: "Import fee",
    },
  },
  financial: {
    title: "Financial",
    labels: {
      capex_eur: "Capex",
      project_life_years: "Project life",
      discount_rate_fraction: "Discount rate",
      annual_fixed_opex_eur: "Fixed opex per year",
      annual_opex_escalation_fraction: "Opex escalation per year",
      annual_benefit_degradation_fraction: "Benefit degradation per year",
      annualization_factor: "Annualization factor",
    },
  },
  time_series: {
    title: "Market price",
    labels: {
      minimum_market_price_eur_per_mwh: "Lowest",
      mean_market_price_eur_per_mwh: "Mean",
      maximum_market_price_eur_per_mwh: "Highest",
    },
    only: true,
  },
  dataset: {
    title: "Data set",
    labels: { name: "Name", source: "Source", license_id: "License", currency: "Currency" },
    only: true,
  },
});

// The unit of an input, from the end of its name.
const UNITS = Object.freeze([
  ["_eur_per_mwh_dc_discharged", "EUR/MWh DC"],
  ["_eur_per_mwh", "EUR/MWh"],
  ["_fraction_per_year", "% per year"],
  ["_fraction_per_efc", "% per cycle"],
  ["_fraction", "%"],
  ["_efficiency", "%"],
  ["_cycles_per_year", "cycles per year"],
  ["_kwh", "kWh DC"],
  ["_kw", "kW AC"],
  ["_eur", "EUR"],
  ["_years", "years"],
]);

export function isRecord(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

const recordOf = (value) => (isRecord(value) ? value : {});

const textOf = (value) => (typeof value === "string" ? value : "");

function textsOf(value) {
  return Array.isArray(value) ? value.filter((item) => textOf(item).trim() !== "") : [];
}

export function scenarioName(payload) {
  return textOf(payload.scenario_name) || "The scenario";
}

export function warningsOf(payload) {
  return textsOf(recordOf(payload.financial_summary).warnings);
}

function fillList(list, texts) {
  list.replaceChildren(...texts.map((text) => create("li", text)));
}

// A fact about the run, or nothing where the answer does not hold it.
function setFact(id, text) {
  byId(id).textContent = text;
  byId(id).closest("div").hidden = text === "";
}

function zoneText(name, offsets) {
  const zones = offsets.map((offset) => `UTC${offset}`).join(" and ");
  if (name === "") {
    return zones;
  }
  return offsets.every((offset) => offset === "+00:00") && name === "UTC"
    ? name
    : `${name}, ${zones}`;
}

function lengthText(series) {
  const { count, hours } = series;
  return `${plural(count, "interval")} of ${duration(hours)}, ${duration(count * hours)}`;
}

function proofText(phase) {
  const { status, achieved_relative_mip_gap: gap } = recordOf(phase);
  if (!Object.hasOwn(PROOF, status)) {
    return "";
  }
  if (status !== "feasible" || !Number.isFinite(gap)) {
    return PROOF[status];
  }
  // A gap that rounds to zero would read as a proof.
  const shown = gap > 0 && gap < 0.0001 ? "below 0.01%" : percent(gap);
  return `${PROOF[status]}, gap ${shown}`;
}

// A hash is all there, and the screen shows its first characters.
function setHash(id, hash) {
  byId(id).replaceChildren(hash.slice(0, 12), create("span", hash.slice(12), "rest"));
  byId(id).closest(".hash").parentElement.hidden = hash === "";
}

function showHeader(payload, series) {
  const dataset = recordOf(recordOf(payload.inputs).dataset);
  const solver = recordOf(payload.solver);
  const phases = recordOf(solver.phases);
  byId("results-title").textContent = scenarioName(payload);
  setFact("fact-first", momentText(series, 0));
  setFact("fact-last", momentText(series, series.count - 1));
  setFact("fact-zone", zoneText(textOf(dataset.timezone_name), series.zones));
  setFact("fact-length", lengthText(series));
  setFact(
    "fact-data",
    { true: "Synthetic", false: "Declared not synthetic" }[dataset.synthetic] ?? "",
  );
  setFact("fact-economic", proofText(phases.economic));
  setFact("fact-refinement", proofText(phases.refinement));
  setHash("dispatch-hash", textOf(payload.dispatch_input_sha256));
  setHash("analysis-hash", textOf(payload.analysis_input_sha256));
  const [day, time = ""] = textOf(payload.generated_at_utc).split("T");
  setFact("fact-calculated", time === "" ? "" : `${day} ${time.slice(0, 5)} UTC`);
  setFact("fact-solver", textsOf([solver.backend_name, solver.backend_version]).join(" "));
  setFact("fact-model", textOf(payload.model_version));
}

function inputText(key, value) {
  if (value === null) {
    return ["Not declared", ""];
  }
  if (typeof value === "boolean") {
    return [value ? "Yes" : "No", ""];
  }
  if (typeof value !== "number") {
    return [String(value), ""];
  }
  const unit = UNITS.find(([ending]) => key.endsWith(ending))?.[1] ?? "";
  // A mean is not an input of the file, and has as many digits as it takes.
  const write = key.startsWith("mean_") ? decimal : exact;
  return [write(unit.startsWith("%") ? value * 100 : value), unit];
}

// The name of an input that this page does not know yet, from its key.
function labelOf(key) {
  const [ending = ""] = UNITS.find(([known]) => key.endsWith(known)) ?? [];
  const words = key.slice(0, key.length - ending.length).replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function showInputs(inputs) {
  const groups = Object.entries(INPUTS).flatMap(([name, { title, labels, only = false }]) => {
    const values = recordOf(inputs[name]);
    const known = Object.keys(labels).filter((key) => Object.hasOwn(values, key));
    const others = only ? [] : Object.keys(values).filter((key) => !Object.hasOwn(labels, key));
    if (known.length === 0) {
      return [];
    }
    const list = document.createElement("dl");
    for (const key of [...known, ...others]) {
      const [text, unit] = inputText(key, values[key]);
      const value = create("dd", unit.startsWith("%") ? text + unit : `${text} ${unit}`.trim());
      const row = create("div", "", text.length > 24 ? "long" : "");
      row.append(create("dt", labels[key] ?? labelOf(key)), value);
      list.append(row);
    }
    const group = document.createElement("section");
    group.append(create("h3", title), list);
    return [group];
  });
  byId("run-inputs-groups").replaceChildren(...groups);
  byId("run-inputs").hidden = groups.length === 0;
}

// A figure of the run. Where its value does not exist, `missing` says so in words.
function setFigure(id, value, write, missing = "") {
  const element = byId(id);
  const known = Number.isFinite(value);
  if (known) {
    write(element);
  } else {
    element.textContent = missing;
  }
  element.classList.toggle("figure-missing", !known);
  element.closest(".figure").hidden = value === undefined;
}

function irrNote(irr, flows) {
  if (Number.isFinite(irr)) {
    return "The discount rate at which the NPV is zero";
  }
  const signs = flows.filter((flow) => flow !== 0).map(Math.sign);
  const changes = signs.filter((sign, index) => index > 0 && sign !== signs[index - 1]).length;
  if (changes === 0) {
    return signs.includes(1)
      ? "The cash flow is never negative, so that no rate makes the NPV zero"
      : "The cash flow never turns positive";
  }
  return changes === 1
    ? "No rate from -95% to 1,000% makes the NPV zero"
    : `The cash flow changes sign ${changes} times, so that no single rate exists`;
}

function paybackNote(simple, discounted, years) {
  if (Number.isFinite(simple) && Number.isFinite(discounted)) {
    return "Until the cash flow has recovered the capex";
  }
  const flows =
    years === 1
      ? "year of cash flow does not recover the capex"
      : `${years} years of cash flow do not recover the capex`;
  if (Number.isFinite(simple)) {
    return `Discounted, the ${flows}`;
  }
  // A negative discount rate can bring the discounted one alone.
  return Number.isFinite(discounted) ? `Not discounted, the ${flows}` : `The ${flows}`;
}

function showFigures(payload) {
  const financial = recordOf(payload.financial_summary);
  const dispatch = recordOf(payload.dispatch_summary);
  const rate = recordOf(recordOf(payload.inputs).financial).discount_rate_fraction;
  const flows = Array.isArray(financial.cash_flows_eur) ? financial.cash_flows_eur : [];
  const years = flows.length - 1;

  const npv = financial.npv_eur;
  setFigure("metric-npv", npv, (element) => setQuantity(element, figure(npv, 0), "EUR"));
  byId("note-npv").textContent = Number.isFinite(rate)
    ? `Over ${plural(years, "year")} at a discount rate of ${percent(rate)}, unlevered and before tax`
    : "Unlevered and before tax";

  const irr = financial.irr_fraction;
  setFigure("metric-irr", irr, (element) => (element.textContent = percent(irr)), "Not defined");
  byId("note-irr").textContent = irrNote(irr, flows);

  const { simple_payback_years: simple, discounted_payback_years: discounted } = financial;
  for (const [id, value] of [
    ["metric-simple-payback", simple],
    ["metric-discounted-payback", discounted],
  ]) {
    const write = (element) => setQuantity(element, decimal(value, 1), "years");
    setFigure(id, value, write, "Not reached");
  }
  byId("note-payback").textContent = paybackNote(simple, discounted, years);

  const lcos = financial.lcos_eur_per_mwh;
  const perMwh = (element) => setQuantity(element, decimal(lcos), "EUR/MWh");
  setFigure("metric-lcos", lcos, perMwh, "Not defined");
  byId("note-lcos").textContent = Number.isFinite(lcos)
    ? "Discounted cost, charging included, per MWh discharged"
    : "The battery discharges nothing";

  const added = dispatch.incremental_operating_value_eur;
  setFigure("metric-added-value", added, (element) =>
    setQuantity(element, figure(added, 0), "EUR"),
  );

  const reduction = dispatch.curtailment_reduction_fraction;
  const less = (element) => (element.textContent = percent(reduction));
  setFigure("metric-curtailment", reduction, less, "No baseline curtailment");
  const { baseline_curtailed_energy_mwh: before, curtailed_energy_mwh: after } = dispatch;
  byId("note-curtailment").textContent =
    Number.isFinite(reduction) && Number.isFinite(before) && Number.isFinite(after)
      ? `${figure(before, 1)} MWh without the battery, ${figure(after, 1)} MWh with it`
      : "Without the battery the plant curtails nothing";

  const cycles = dispatch.equivalent_full_cycles;
  setFigure("metric-cycles", cycles, (element) => setQuantity(element, decimal(cycles), "cycles"));

  // The block exists only for a battery that fades over the years.
  const fractions = recordOf(financial.capacity_fade).capacity_fraction_by_year;
  const last = Array.isArray(fractions) ? fractions.at(-1) : undefined;
  setFigure("metric-eol-capacity", last, (element) => (element.textContent = percent(last)));
  byId("note-eol").textContent = `Of the energy capacity, in year ${years}`;
}

export function showResult(payload, series) {
  const warnings = warningsOf(payload);
  const limitations = textsOf(payload.limitations);
  showHeader(payload, series);
  showInputs(recordOf(payload.inputs));
  showFigures(payload);
  fillList(byId("warnings-list"), warnings);
  byId("warnings-panel").hidden = warnings.length === 0;
  fillList(
    byId("limitations-list"),
    limitations.length > 0
      ? limitations
      : ["Results are scenario calculations, not a forecast or engineering certification."],
  );
}
