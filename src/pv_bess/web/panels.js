// The two panels with charts. Each has one chosen interval or year, which the pointer, the
// keyboard and the buttons move, and shows its values beside the charts.

import { drawCashFlow, drawDispatch } from "./charts.js";
import { byId, fillTable, setQuantity } from "./dom.js";
import { decimal, figure, percent } from "./format.js";
import {
  cutView,
  extentOf,
  stepAt,
  stepText,
  viewCount,
  viewKinds,
  viewNumber,
  viewText,
} from "./series.js";

const CHARTS = Object.freeze({
  price: byId("chart-price"),
  power: byId("chart-power"),
  charge: byId("chart-charge"),
});

// The width that a chart leaves for the numbers of its axis.
const AXIS_ROOM = 84;
// A page of paper is narrower than the screen, and its texts must stay readable.
const PRINT_WIDTH = 660;

const kinds = [...document.querySelectorAll("input[name='view']")];
const previousButton = byId("view-previous");
const nextButton = byId("view-next");
const intervalInput = byId("interval-input");
const yearInput = byId("year-input");

let dispatch = null;
let cash = null;

// Put the thumb of a range input under the middle of the step that it chooses.
function alignInput(input, plot, count) {
  const thumb = 14;
  const slot = (plot.right - plot.left) / count;
  input.style.marginLeft = `${plot.left + slot / 2 - thumb / 2}px`;
  input.style.width = `${plot.right - plot.left - slot + thumb}px`;
}

// The place of the pointer in a chart, from 0 at the left of its plot to 1 at the right.
function pointedAt(event, svg, plot) {
  const box = svg.getBoundingClientRect();
  const x = ((event.clientX - box.left) * svg.viewBox.baseVal.width) / box.width;
  return Math.min(Math.max((x - plot.left) / (plot.right - plot.left), 0), 1);
}

// The pointer chooses while it moves over a chart. After a click the arrow keys go on from there.
function followPointer(svg, input, choose) {
  svg.addEventListener("pointerdown", choose);
  svg.addEventListener("pointermove", choose);
  svg.addEventListener("click", () => input.focus({ preventScroll: true }));
}

// Dispatch

function rangeOf(columns) {
  const { pvPower, pvExport, batteryExport, curtailed, pvCharge, gridCharge } = columns;
  const above = pvExport.map((value, step) => value + batteryExport[step] + curtailed[step]);
  const below = pvCharge.map((value, step) => -value - gridCharge[step]);
  return {
    price: extentOf(columns.priceLow ?? columns.price, columns.priceHigh ?? columns.price),
    power: extentOf(above, below, pvPower),
    delivered: extentOf(above),
    charge: extentOf(columns.socLow ?? columns.socStart, columns.socHigh ?? columns.socEnd),
  };
}

// The tables follow the width of the screen, and keep their rows on paper.
function drawView(width = CHARTS.price.clientWidth, tables = true) {
  const { series, kind, number, limits, range } = dispatch;
  const view = cutView(series, kind, number, Math.max(width - AXIS_ROOM, 100));
  // The scale is that of the whole series, so that two weeks can be compared. An average hides
  // the highest values, and has a scale of its own.
  const plot = drawDispatch(CHARTS, series, view, {
    width,
    limits,
    range: view.average === null ? range : { ...rangeOf(view), price: range.price },
  });
  Object.assign(dispatch, { view, plot, width });

  const count = viewCount(series, kind);
  byId("view-range").textContent = viewText(series, view);
  previousButton.disabled = number === 0;
  nextButton.disabled = number === count - 1;
  const averaged = view.average !== null;
  byId("averages-note").hidden = !averaged;
  byId("averages-note").textContent =
    `Each step is an average over ${view.average}. The light bands reach from the lowest to ` +
    "the highest value in it. A shorter view shows every interval.";
  for (const part of byId("dispatch-plots").querySelectorAll("[data-view]")) {
    part.hidden = (part.dataset.view === "averages") !== averaged;
  }
  describeCharts();
  if (tables) {
    Object.keys(CHARTS).forEach(showTable);
  }

  intervalInput.max = String(view.count - 1);
  alignInput(intervalInput, plot, view.count);
  showStep(stepAt(view, dispatch.index));
}

function describeCharts() {
  const { series, view } = dispatch;
  const steps = view.average === null ? "every interval" : `averages over ${view.average}`;
  const when = `${viewText(series, view)}, ${steps}`;
  const { price, power, delivered, charge } = rangeOf(view);
  const words = {
    price: `Market price, ${when}: from ${decimal(price.low)} to ${decimal(price.high)} EUR/MWh.`,
    power:
      `Power, ${when}: up to ${figure(delivered.high, 0)} kW above zero, to the grid or ` +
      `curtailed, and up to ${figure(-power.low, 0)} kW below zero, into the battery.`,
    charge:
      `State of charge, ${when}: from ${figure(charge.low, 0)} to ` +
      `${figure(charge.high, 0)} kWh.`,
  };
  for (const [name, svg] of Object.entries(CHARTS)) {
    svg.setAttribute("aria-label", words[name]);
  }
}

function showStep(step) {
  const { series, view, plot, limits } = dispatch;
  const show = (name, value, unit, digits = 2) =>
    setQuantity(byId(`value-${name}`), figure(value, digits), unit);
  const showCharge = (name, value) => {
    const share = limits.capacity === null ? "" : `, ${percent(value / limits.capacity, 0)}`;
    setQuantity(byId(`value-${name}`), figure(value, 0), `kWh${share}`);
  };
  const exported = view.pvExport[step] + view.batteryExport[step];
  const charged = view.pvCharge[step] + view.gridCharge[step];

  plot.point(step);
  show("price", view.price[step], "EUR/MWh");
  show("pv-power", view.pvPower[step], "kW", 0);
  show("export", exported, "kW", 0);
  show("pv-export", view.pvExport[step], "kW", 0);
  show("battery-export", view.batteryExport[step], "kW", 0);
  show("charge", charged, "kW", 0);
  show("pv-charge", view.pvCharge[step], "kW", 0);
  show("grid-charge", view.gridCharge[step], "kW", 0);
  show("curtailed", view.curtailed[step], "kW", 0);
  if (view.average === null) {
    showCharge("soc-start", view.socStart[step]);
    showCharge("soc-end", view.socEnd[step]);
  } else {
    show("price-low", view.priceLow[step], "EUR/MWh");
    show("price-high", view.priceHigh[step], "EUR/MWh");
    showCharge("soc", view.soc[step]);
    showCharge("soc-low", view.socLow[step]);
    showCharge("soc-high", view.socHigh[step]);
  }

  const time = stepText(series, view, step);
  const charge = view.average === null ? view.socEnd[step] : view.soc[step];
  byId("interval-time").textContent = time;
  intervalInput.value = String(step);
  intervalInput.setAttribute(
    "aria-valuetext",
    `${time}: price ${decimal(view.price[step])} EUR/MWh, ${decimal(exported, 0)} kW to the ` +
      `grid, ${decimal(charged, 0)} kW into the battery, ${decimal(charge, 0)} kWh stored`,
  );
}

function chooseStep(step) {
  dispatch.index = dispatch.view.edges[step];
  showStep(step);
}

function chooseView(kind, number, index) {
  Object.assign(dispatch, { kind, number, index });
  drawView();
}

// Go to the view before or after, and to the same place in it.
function moveView(change) {
  const { series, kind, number, index, view } = dispatch;
  const { start, end } = cutView(series, kind, number + change, 1);
  chooseView(kind, number + change, Math.min(start + index - view.start, end - 1));
  // At the first and the last view one of the two buttons has nothing left to do, and the
  // keyboard goes on from the other.
  if (previousButton.disabled !== nextButton.disabled) {
    (previousButton.disabled ? nextButton : previousButton).focus();
  }
}

const TABLES = Object.freeze({
  price: (view) =>
    view.average === null
      ? { "Price (EUR/MWh)": view.price }
      : {
          "Average price (EUR/MWh)": view.price,
          "Lowest (EUR/MWh)": view.priceLow,
          "Highest (EUR/MWh)": view.priceHigh,
        },
  power: (view) => ({
    "PV production (kW)": view.pvPower,
    "PV to the grid (kW)": view.pvExport,
    "Battery to the grid (kW)": view.batteryExport,
    "PV into the battery (kW)": view.pvCharge,
    "Grid into the battery (kW)": view.gridCharge,
    "Curtailed PV (kW)": view.curtailed,
  }),
  charge: (view) =>
    view.average === null
      ? { "At the start (kWh)": view.socStart, "At the end (kWh)": view.socEnd }
      : {
          "Average (kWh)": view.soc,
          "Lowest (kWh)": view.socLow,
          "Highest (kWh)": view.socHigh,
        },
});

// The table of a chart holds what the chart shows. It is filled when it is open.
function showTable(name) {
  const container = byId(`table-${name}`);
  if (container.hidden) {
    return;
  }
  const { series, view } = dispatch;
  const columns = Object.entries(TABLES[name](view));
  fillTable(
    container,
    ["Interval", ...columns.map(([label]) => label)],
    Array.from({ length: view.count }, (_, step) => [
      stepText(series, view, step),
      ...columns.map(([, values]) => decimal(values[step])),
    ]),
  );
}

export function showDispatch(series, limits) {
  dispatch = {
    series,
    limits,
    range: rangeOf(series),
    kind: "all",
    number: 0,
    index: Math.floor(series.count / 2),
  };
  const fitting = viewKinds(series);
  for (const choice of kinds) {
    choice.checked = choice.value === "all";
    choice.closest("label").hidden = !fitting.includes(choice.value);
  }
  byId("view-controls").hidden = fitting.length === 1;
  drawView();
}

// Cash flow

function drawYears(width = byId("chart-cash").clientWidth) {
  const plot = drawCashFlow(byId("chart-cash"), cash, { width });
  Object.assign(cash, { plot, width });
  alignInput(yearInput, plot, cash.flows.length);
  showYear(cash.year);
}

function showYear(year) {
  const { flows, running, discounted, plot } = cash;
  const show = (id, value) => setQuantity(byId(id), decimal(value, 0), "EUR");
  cash.year = year;
  plot.point(year);
  show("value-cash-flow", flows[year]);
  show("value-running-total", running[year]);
  if (discounted !== null) {
    show("value-discounted-total", discounted[year]);
  }
  byId("year-text").textContent = year === 0 ? "Year 0, the investment" : `Year ${year}`;
  yearInput.value = String(year);
  yearInput.setAttribute(
    "aria-valuetext",
    `Year ${year}: cash flow ${decimal(flows[year], 0)} EUR, running total ` +
      `${decimal(running[year], 0)} EUR`,
  );
}

function showYearsTable() {
  const { flows, running, discounted } = cash;
  const columns = [flows, running, ...(discounted === null ? [] : [discounted])];
  const labels = ["Cash flow (EUR)", "Running total (EUR)", "Discounted total (EUR)"];
  if (!byId("table-cash").hidden) {
    fillTable(
      byId("table-cash"),
      ["Year", ...labels.slice(0, columns.length)],
      flows.map((_, year) => [String(year), ...columns.map((values) => decimal(values[year], 0))]),
    );
  }
}

function totalsOf(flows) {
  let total = 0;
  return flows.map((flow) => (total += flow));
}

// `rate` is the discount rate, or null where the answer does not say it.
export function showCashFlow(flows, rate, simple, discounted) {
  const known = Array.isArray(flows) && flows.length > 0 && flows.every(Number.isFinite);
  byId("cash-panel").hidden = !known;
  cash = null;
  if (!known) {
    return;
  }
  const paybacks = [
    { name: "Simple payback", years: simple },
    { name: "Discounted payback", years: discounted },
  ];
  cash = {
    flows,
    running: totalsOf(flows),
    discounted:
      rate === null ? null : totalsOf(flows.map((flow, year) => flow / (1 + rate) ** year)),
    paybacks: paybacks.filter(({ years }) => Number.isFinite(years)),
    year: flows.length - 1,
  };
  byId("discounted-item").hidden = rate === null;
  yearInput.max = String(flows.length - 1);
  byId("chart-cash").setAttribute(
    "aria-label",
    `Cash flow of years 0 to ${flows.length - 1}. The running total ends at ` +
      `${decimal(cash.running.at(-1), 0)} EUR.`,
  );
  drawYears();
  showYearsTable();
}

// Events

for (const svg of Object.values(CHARTS)) {
  followPointer(svg, intervalInput, (event) => {
    const { view, plot } = dispatch;
    const at = view.start + pointedAt(event, svg, plot) * (view.end - view.start);
    chooseStep(stepAt(view, Math.floor(at)));
  });
}
followPointer(byId("chart-cash"), yearInput, (event) => {
  const { flows, plot } = cash;
  const at = Math.floor(pointedAt(event, byId("chart-cash"), plot) * flows.length);
  showYear(Math.min(at, flows.length - 1));
});
intervalInput.addEventListener("input", () => chooseStep(Number(intervalInput.value)));
yearInput.addEventListener("input", () => showYear(Number(yearInput.value)));

for (const choice of kinds) {
  choice.addEventListener("change", () => {
    const { series, index } = dispatch;
    chooseView(choice.value, viewNumber(series, choice.value, index), index);
  });
}
previousButton.addEventListener("click", () => moveView(-1));
nextButton.addEventListener("click", () => moveView(1));

for (const button of document.querySelectorAll("[data-table]")) {
  const { table } = button.dataset;
  button.addEventListener("click", () => {
    const container = byId(`table-${table}`);
    container.hidden = !container.hidden;
    button.setAttribute("aria-expanded", String(!container.hidden));
    if (table === "cash") {
      showYearsTable();
    } else {
      showTable(table);
    }
  });
}

// Draw again when the room for a chart changes: with the window, and on paper.
const sizes = new ResizeObserver(() => {
  if (dispatch !== null && ![0, dispatch.width].includes(CHARTS.price.clientWidth)) {
    drawView();
  }
  if (cash !== null && ![0, cash.width].includes(byId("chart-cash").clientWidth)) {
    drawYears();
  }
});
sizes.observe(byId("results"));

function drawAll(width) {
  if (dispatch !== null) {
    drawView(width, false);
  }
  if (cash !== null) {
    drawYears(width);
  }
}
window.addEventListener("beforeprint", () => drawAll(PRINT_WIDTH));
window.addEventListener("afterprint", () => drawAll());
