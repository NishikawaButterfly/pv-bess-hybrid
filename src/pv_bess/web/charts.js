// The charts, drawn as SVG at the size that they have on the page, so that a text is as large on
// a phone as on a wide screen. A chart is drawn from numbers alone and holds no text of a file.

import { compact, decimal, figure } from "./format.js";
import { timeTicks } from "./series.js";

const SVG = "http://www.w3.org/2000/svg";

// The room at the right of every plot, for half of the last label of the axis.
const MARGIN = 20;
const LETTER = 6.5;

function element(name, attributes = {}, text = "") {
  const created = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) {
    created.setAttribute(key, String(value));
  }
  created.textContent = text;
  return created;
}

const rounded = (value) => Math.round(value * 100) / 100;

// The middle of a pixel, where a line of one pixel is sharp.
const sharp = (value) => Math.round(value - 0.5) + 0.5;

function niceStep(rough) {
  const power = 10 ** Math.floor(Math.log10(rough));
  return power * ([1, 2, 2.5, 5].find((nice) => rough / power <= nice) ?? 10);
}

// A vertical axis from round number to round number, which always holds zero. With a `ceiling`
// it ends there, and the last label is the round number below.
function axisOf(low, high, target, ceiling = null) {
  const bottom = Math.min(0, low);
  const top = ceiling ?? Math.max(0, high);
  const step = niceStep((top - bottom || 1) / target);
  const first = Math.floor(bottom / step + 1e-9);
  const last = ceiling === null ? Math.ceil(top / step - 1e-9) : Math.floor(top / step + 1e-9);
  const ticks = [];
  for (let count = first; count <= Math.max(last, first + 1); count += 1) {
    ticks.push(count * step);
  }
  const write = Math.max(...ticks.map(Math.abs)) >= 1_000_000 ? compact : decimal;
  return {
    low: ticks[0],
    high: ceiling ?? ticks.at(-1),
    ticks: ticks.map((value) => ({ value, label: write(value) })),
  };
}

function gutterOf(...axes) {
  const letters = axes.flatMap((axis) => axis.ticks.map(({ label }) => label.length));
  return Math.max(...letters) * LETTER + 14;
}

// The frame of a plot: its axis, its grid, and where a value or a position lies in it.
function framed(svg, { width, height, gutter, top, bottom, axis }) {
  const plot = {
    svg,
    left: gutter,
    right: width - MARGIN,
    top,
    bottom: height - bottom,
    y: (value) =>
      rounded(
        height - bottom - ((value - axis.low) / (axis.high - axis.low)) * (height - bottom - top),
      ),
  };
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.replaceChildren();
  for (const { value, label } of axis.ticks) {
    const y = sharp(plot.y(value));
    svg.append(
      element("line", { class: "chart-grid", x1: plot.left, x2: plot.right, y1: y, y2: y }),
      element(
        "text",
        { class: "chart-label", x: gutter - 8, y: y + 4, "text-anchor": "end" },
        label,
      ),
    );
  }
  return plot;
}

function drawZero(plot) {
  const y = sharp(plot.y(0));
  plot.svg.append(
    element("line", { class: "chart-zero", x1: plot.left, x2: plot.right, y1: y, y2: y }),
  );
}

// A limit is a line across the plot with its name on it.
function drawLimit(plot, value, name, below = false) {
  const y = sharp(plot.y(value));
  plot.svg.append(
    element("line", { class: "chart-limit", x1: plot.left, x2: plot.right, y1: y, y2: y }),
    element(
      "text",
      { class: "chart-note", x: plot.right, y: below ? y + 14 : y - 5, "text-anchor": "end" },
      name,
    ),
  );
}

function drawTimeAxis(plot, ticks, x, labelled) {
  const { svg, top, bottom } = plot;
  let free = Number.NEGATIVE_INFINITY;
  for (const { at, label, group } of ticks) {
    const tick = sharp(x(at));
    svg.append(element("line", { class: "chart-grid", x1: tick, x2: tick, y1: top, y2: bottom }));
    if (!labelled) {
      continue;
    }
    svg.append(
      element("line", { class: "chart-tick", x1: tick, x2: tick, y1: bottom, y2: bottom + 5 }),
      element(
        "text",
        { class: "chart-label", x: tick, y: bottom + 18, "text-anchor": "middle" },
        label,
      ),
    );
    const long = group.length * LETTER;
    const begin = Math.min(tick, plot.right + MARGIN - long);
    if (group === "" || begin < free) {
      continue;
    }
    free = begin + long + LETTER;
    svg.append(element("text", { class: "chart-label", x: begin, y: bottom + 34 }, group));
  }
}

// The area between two values of each step. Steps without any height are left out.
function areaPath(from, to, edge, y) {
  let path = "";
  let step = 0;
  while (step < from.length) {
    const first = step;
    let there = "";
    while (step < from.length && from[step] !== to[step]) {
      there += `V${y(to[step])}H${edge(step + 1)}`;
      step += 1;
    }
    if (there === "") {
      step += 1;
      continue;
    }
    let back = "";
    for (let last = step - 1; last >= first; last -= 1) {
      back += `V${y(from[last])}H${edge(last)}`;
    }
    path += `M${edge(first)} ${y(from[first])}${there}${back}Z`;
  }
  return path;
}

function stepPath(values, edge, y) {
  let path = `M${edge(0)} ${y(values[0])}`;
  values.forEach((value, step) => {
    path += `V${y(value)}H${edge(step + 1)}`;
  });
  return path;
}

// The upper edge of what is above zero, which leaves the line of zero alone.
function outlinePath(values, edge, y) {
  let path = "";
  values.forEach((value, step) => {
    if (value > 0) {
      path += values[step - 1] > 0 ? `V${y(value)}` : `M${edge(step)} ${y(0)}V${y(value)}`;
      path += `H${edge(step + 1)}${values[step + 1] > 0 ? "" : `V${y(0)}`}`;
    }
  });
  return path;
}

// The mark of the chosen step, the same in each chart.
function drawCursor(plot, edge, dots = []) {
  const { svg, top, bottom } = plot;
  const band = element("rect", { class: "cursor-band", y: top, height: bottom - top });
  const line = element("line", { class: "cursor-line", y1: top, y2: bottom });
  const circles = dots.map(({ mark }) => element("circle", { class: `cursor-dot ${mark}`, r: 4 }));
  svg.append(band, line, ...circles);
  return (step) => {
    const [from, to] = [edge(step), edge(step + 1)];
    band.setAttribute("x", from);
    band.setAttribute("width", rounded(to - from));
    const middle = rounded((from + to) / 2);
    line.setAttribute("x1", middle);
    line.setAttribute("x2", middle);
    dots.forEach(({ values, atEnd }, number) => {
      circles[number].setAttribute("cx", atEnd ? to : middle);
      circles[number].setAttribute("cy", plot.y(values[step]));
    });
  };
}

const PRICE = Object.freeze({ height: 112, top: 8, bottom: 8 });
const POWER = Object.freeze({ height: 228, top: 20, bottom: 8 });
const CHARGE = Object.freeze({ height: 192, top: 20, bottom: 44 });

// Two marks are hatched, one way each, and need no color to be told apart.
const HATCHES = Object.freeze({
  "mark-curtailed": "url(#hatch-curtailed)",
  "mark-grid": "url(#hatch-grid)",
});

const summed = (first, second) => first.map((value, step) => value + second[step]);

// Price, power and state of charge, one above the other over the same time. `limits` holds what
// is known of the plant: the limit of its exports, and the capacity and window of its battery.
export function drawDispatch(charts, series, view, { width, range, limits }) {
  const exported = summed(view.pvExport, view.batteryExport);
  const above = summed(exported, view.curtailed);
  const charged = summed(view.pvCharge, view.gridCharge).map((value) => -value);
  const axes = {
    price: axisOf(range.price.low, range.price.high, 3),
    power: axisOf(range.power.low, range.power.high, 5),
    charge: axisOf(0, range.charge.high, 4, limits.capacity),
  };
  const gutter = gutterOf(axes.price, axes.power, axes.charge);
  const [left, right] = [gutter, width - MARGIN];
  const x = (at) => rounded(left + ((at - view.start) / (view.end - view.start)) * (right - left));
  const edge = (step) => x(view.edges[step]);
  const ticks = timeTicks(series, view, right - left);

  const price = framed(charts.price, { ...PRICE, width, gutter, axis: axes.price });
  drawTimeAxis(price, ticks, x, false);
  if (view.average !== null) {
    price.svg.append(
      element("path", {
        class: "chart-spread mark-price",
        d: areaPath(view.priceLow, view.priceHigh, edge, price.y),
      }),
    );
  }
  drawZero(price);
  price.svg.append(
    element("path", { class: "chart-line mark-price", d: stepPath(view.price, edge, price.y) }),
  );

  const power = framed(charts.power, { ...POWER, width, gutter, axis: axes.power });
  drawTimeAxis(power, ticks, x, false);
  const none = new Float64Array(view.count);
  const pvCharged = view.pvCharge.map((value) => -value);
  for (const [mark, from, to] of [
    ["mark-pv", none, view.pvExport],
    ["mark-battery", view.pvExport, exported],
    ["mark-curtailed", exported, above],
    ["mark-pv", none, pvCharged],
    ["mark-grid", pvCharged, charged],
  ]) {
    power.svg.append(
      element("path", {
        class: `chart-area ${mark}`,
        d: areaPath(from, to, edge, power.y),
        fill: HATCHES[mark] ?? "",
      }),
    );
  }
  power.svg.append(
    element("path", { class: "chart-line mark-pv", d: outlinePath(view.pvPower, edge, power.y) }),
  );
  drawZero(power);
  if (view.average === null && limits.exported !== null && limits.exported <= axes.power.high) {
    drawLimit(power, limits.exported, `Export limit ${figure(limits.exported, 2)} kW`);
  }

  const charge = framed(charts.charge, { ...CHARGE, width, gutter, axis: axes.charge });
  drawTimeAxis(charge, ticks, x, true);
  if (view.average === null) {
    let line = `M${edge(0)} ${charge.y(view.socStart[0])}`;
    view.socEnd.forEach((value, step) => {
      line += `L${edge(step + 1)} ${charge.y(value)}`;
    });
    charge.svg.append(
      element("path", {
        class: "chart-spread mark-battery",
        d: `${line}V${charge.y(0)}H${edge(0)}Z`,
      }),
      element("path", { class: "chart-line mark-battery", d: line }),
    );
  } else {
    charge.svg.append(
      element("path", {
        class: "chart-spread mark-battery",
        d: areaPath(view.socLow, view.socHigh, edge, charge.y),
      }),
      element("path", {
        class: "chart-line mark-battery",
        d: stepPath(view.soc, edge, charge.y),
      }),
    );
  }
  drawZero(charge);
  if (limits.highest !== null) {
    drawLimit(charge, limits.highest, `Maximum ${figure(limits.highest, 0)} kWh`);
  }
  if (limits.lowest !== null) {
    // Below the line, where the curve never is, unless there is no room for it.
    const below = charge.bottom - charge.y(limits.lowest) >= 18;
    drawLimit(charge, limits.lowest, `Minimum ${figure(limits.lowest, 0)} kWh`, below);
  }

  const cursors = [
    drawCursor(price, edge, [{ mark: "mark-price", values: view.price }]),
    drawCursor(power, edge),
    drawCursor(charge, edge, [
      view.average === null
        ? { mark: "mark-battery", values: view.socEnd, atEnd: true }
        : { mark: "mark-battery", values: view.soc },
    ]),
  ];
  return {
    left,
    right,
    middle: (step) => (edge(step) + edge(step + 1)) / 2,
    point: (step) => cursors.forEach((cursor) => cursor(step)),
  };
}

const CASH = Object.freeze({ height: 240, top: 8, bottom: 44 });

// The cash flow of each year as a bar from zero, and the running totals as lines.
export function drawCashFlow(svg, cash, { width }) {
  const { flows, running, discounted, paybacks } = cash;
  const all = [...flows, ...running, ...(discounted ?? [])];
  const axis = axisOf(Math.min(...all), Math.max(...all), 5);
  const gutter = gutterOf(axis);
  // Each payback has a line of its own above the plot for its name.
  const names = 16 * paybacks.length;
  const plot = framed(svg, {
    width,
    height: CASH.height + names,
    top: CASH.top + names,
    bottom: CASH.bottom,
    gutter,
    axis,
  });
  const slot = (plot.right - plot.left) / flows.length;
  const edge = (year) => rounded(plot.left + year * slot);
  const middle = (year) => rounded(plot.left + (year + 0.5) * slot);

  const every = [1, 2, 5, 10, 20, 50].find((years) => years * slot >= 28) ?? 100;
  for (let year = 0; year < flows.length; year += every) {
    svg.append(
      element(
        "text",
        { class: "chart-label", x: middle(year), y: plot.bottom + 18, "text-anchor": "middle" },
        String(year),
      ),
    );
  }
  svg.append(
    element(
      "text",
      { class: "chart-label", x: plot.left, y: plot.bottom + 34 },
      "Project year",
    ),
  );

  const bar = Math.min(24, Math.max(1, slot * 0.64));
  flows.forEach((flow, year) => {
    const [from, to] = [plot.y(Math.max(0, flow)), plot.y(Math.min(0, flow))];
    svg.append(
      element("rect", {
        class: flow < 0 ? "chart-bar mark-out" : "chart-bar mark-in",
        x: rounded(middle(year) - bar / 2),
        y: from,
        width: rounded(bar),
        height: rounded(to - from),
      }),
    );
  });
  drawZero(plot);
  const lineOf = (values) =>
    values.map((value, year) => `${year ? "L" : "M"}${middle(year)} ${plot.y(value)}`).join("");
  if (discounted !== null) {
    svg.append(element("path", { class: "chart-line mark-discounted", d: lineOf(discounted) }));
  }
  svg.append(element("path", { class: "chart-line mark-running", d: lineOf(running) }));

  // A payback lies where a running total crosses zero, on the straight line between two years.
  // The names stand at the right of their lines, or all at the left, the last one on top then,
  // so that no line crosses a name.
  const marks = paybacks
    .toSorted((one, other) => one.years - other.years)
    .map(({ name, years }) => ({
      at: middle(years),
      words: `${name} ${decimal(years, 1)} years`,
    }));
  const fits = marks.every(({ at, words }) => at + 6 + words.length * LETTER <= width);
  (fits ? marks : marks.toReversed()).forEach(({ at, words }, row) => {
    const y = 12 + row * 16;
    const right = fits || at < 6 + words.length * LETTER;
    svg.append(
      element("line", { class: "chart-limit", x1: at, x2: at, y1: y - 10, y2: plot.y(0) }),
      element("circle", { class: "chart-crossing", cx: at, cy: plot.y(0), r: 4 }),
      element(
        "text",
        {
          class: "chart-note",
          x: right ? at + 6 : at - 6,
          y,
          "text-anchor": right ? "start" : "end",
        },
        words,
      ),
    );
  });

  const cursor = drawCursor(plot, edge, [
    { mark: "mark-running", values: running },
    ...(discounted === null ? [] : [{ mark: "mark-discounted", values: discounted }]),
  ]);
  return { left: plot.left, right: plot.right, middle, point: cursor };
}
