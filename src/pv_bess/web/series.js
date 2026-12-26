// The intervals of a result as columns of numbers, the parts of them that a view shows, and the
// dates of the file. Nothing here touches the page.

const SECOND = 1_000;
const MINUTE = 60 * SECOND;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const WEEK = 7 * DAY;

const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
const WEEKDAYS = "Sun Mon Tue Wed Thu Fri Sat".split(" ");

const COLUMNS = Object.freeze({
  price: "market_price_eur_per_mwh",
  pvPower: "pv_power_kw",
  pvExport: "pv_export_kw",
  pvCharge: "pv_charge_kw",
  gridCharge: "grid_charge_kw",
  batteryExport: "battery_export_kw",
  curtailed: "curtailed_pv_kw",
  socStart: "soc_start_kwh",
  socEnd: "soc_end_kwh",
});

const STAMP =
  /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d(?::\d\d(?:\.\d+)?)?)$/;

// What the clock showed where the file is from, kept as if it had been UTC. The page then writes
// the dates and times of the file, whatever the time zone of the browser is.
function readStamp(text) {
  const match = STAMP.exec(text);
  if (match === null) {
    return null;
  }
  const [year, month, day, hour, minute, second] = match.slice(1, 7).map(Number);
  const date = new Date(0);
  // Date.UTC() would take the years 1 to 99 for 1901 to 1999.
  date.setUTCFullYear(year, month - 1, day);
  date.setUTCHours(hour, minute, second, Number(`0.${match[7] ?? 0}`) * SECOND);
  return { clock: date.getTime(), offset: match[8] === "Z" ? "+00:00" : match[8] };
}

const dayOf = (clock) => Math.floor(clock / DAY);

function monthOf(clock) {
  const date = new Date(clock);
  return date.getUTCFullYear() * 12 + date.getUTCMonth();
}

// The first interval of each day or month.
function startsOf(clock, unitOf) {
  const starts = [0];
  let current = unitOf(clock[0]);
  for (let index = 1; index < clock.length; index += 1) {
    const unit = unitOf(clock[index]);
    if (unit !== current) {
      starts.push(index);
      current = unit;
    }
  }
  return starts;
}

export function readSeries(payload) {
  const intervals = payload.dispatch_intervals;
  if (!Array.isArray(intervals) || intervals.length === 0) {
    throw new Error(
      "The dispatch response did not include the dispatch_intervals series this page charts.",
    );
  }
  const count = intervals.length;
  const series = {
    count,
    hours: 0,
    stamps: [],
    offsets: [],
    clock: new Float64Array(count),
  };
  for (const name of Object.keys(COLUMNS)) {
    series[name] = new Float64Array(count);
  }
  intervals.forEach((interval, index) => {
    if (interval === null || typeof interval !== "object") {
      throw new Error(`Interval ${index + 1} in the dispatch response is not an object.`);
    }
    const numberOf = (key) => {
      if (!Number.isFinite(interval[key])) {
        throw new Error(`Interval ${index + 1} is missing a numeric ${key}.`);
      }
      return interval[key];
    };
    const stamp = readStamp(interval.timestamp);
    if (stamp === null) {
      throw new Error(`Interval ${index + 1} is missing a timestamp with a UTC offset.`);
    }
    series.stamps.push(interval.timestamp);
    series.offsets.push(stamp.offset);
    series.clock[index] = stamp.clock;
    for (const [name, key] of Object.entries(COLUMNS)) {
      series[name][index] = numberOf(key);
    }
    if (index === 0) {
      series.hours = numberOf("interval_hours");
    }
  });
  series.duration = Math.round(series.hours * HOUR);
  series.zones = [...new Set(series.offsets)];
  series.dayStarts = startsOf(series.clock, dayOf);
  series.monthStarts = startsOf(series.clock, monthOf);
  return series;
}

export function extentOf(...columns) {
  let low = Number.POSITIVE_INFINITY;
  let high = Number.NEGATIVE_INFINITY;
  for (const column of columns) {
    for (const value of column) {
      low = Math.min(low, value);
      high = Math.max(high, value);
    }
  }
  return { low, high };
}

// Views: a day, a week, a month, or all of the series.

function startsOfKind(series, kind) {
  return kind === "month" ? series.monthStarts : series.dayStarts;
}

// The kinds that a series is long enough for.
export function viewKinds(series) {
  const days = series.dayStarts.length;
  const kinds = [];
  if (days > 1 && series.hours <= 6) {
    kinds.push("day");
  }
  if (days > 7) {
    kinds.push("week");
  }
  if (days > 31 && series.monthStarts.length > 1) {
    kinds.push("month");
  }
  return [...kinds, "all"];
}

export function viewCount(series, kind) {
  if (kind === "all") {
    return 1;
  }
  const units = startsOfKind(series, kind).length;
  return kind === "week" ? Math.ceil(units / 7) : units;
}

// The number of the view that holds an interval.
export function viewNumber(series, kind, index) {
  if (kind === "all") {
    return 0;
  }
  const unit = lastAtMost(startsOfKind(series, kind), index);
  return kind === "week" ? Math.floor(unit / 7) : unit;
}

// The first interval of a view, and the one after its last.
function viewBounds(series, kind, number) {
  if (kind === "all") {
    return [0, series.count];
  }
  const starts = startsOfKind(series, kind);
  const units = kind === "week" ? 7 : 1;
  // The last week ends where the series does, so that it is not shorter than the others.
  const first = Math.min(number * units, Math.max(0, starts.length - units));
  return [starts[first], starts[first + units] ?? series.count];
}

function lastAtMost(ascending, value) {
  let low = 0;
  let high = ascending.length - 1;
  while (low < high) {
    const middle = Math.ceil((low + high) / 2);
    if (ascending[middle] <= value) {
      low = middle;
    } else {
      high = middle - 1;
    }
  }
  return low;
}

// What one step of a chart may stand for when there is no room for every interval.
const AVERAGES = Object.freeze([
  [MINUTE, "1 minute"],
  [2 * MINUTE, "2 minutes"],
  [5 * MINUTE, "5 minutes"],
  [10 * MINUTE, "10 minutes"],
  [15 * MINUTE, "15 minutes"],
  [30 * MINUTE, "30 minutes"],
  [HOUR, "1 hour"],
  [2 * HOUR, "2 hours"],
  [3 * HOUR, "3 hours"],
  [6 * HOUR, "6 hours"],
  [DAY, "1 day"],
  [WEEK, "1 week"],
  [4 * WEEK, "4 weeks"],
  [52 * WEEK, "52 weeks"],
]);

// A Monday at midnight. Counted from it, days begin at midnight and weeks on a Monday.
const MONDAY = 4 * DAY;

// Cut a view into steps: one for each interval, or for a round time where they are too many.
function stepsOf(series, start, end, room) {
  const count = end - start;
  if (count <= room) {
    return { edges: Array.from({ length: count + 1 }, (_, step) => start + step), average: null };
  }
  const { clock, duration } = series;
  const fitting = AVERAGES.find(
    ([length]) => Number.isInteger(length / duration) && (count * duration) / length <= room,
  );
  const several = Math.ceil(count / room);
  const unitOf = fitting
    ? (index) => Math.floor((clock[index] - MONDAY) / fitting[0])
    : (index) => Math.floor((index - start) / several);
  const edges = [start];
  for (let index = start + 1; index < end; index += 1) {
    if (unitOf(index) !== unitOf(index - 1)) {
      edges.push(index);
    }
  }
  return { edges: [...edges, end], average: fitting ? fitting[1] : `${several} intervals` };
}

function perStep(edges, summary) {
  const values = new Float64Array(edges.length - 1);
  for (let step = 0; step < values.length; step += 1) {
    values[step] = summary(edges[step], edges[step + 1]);
  }
  return values;
}

function mean(values, first, end) {
  let sum = 0;
  for (let index = first; index < end; index += 1) {
    sum += values[index];
  }
  return sum / (end - first);
}

// What the charts show of a view, with one value of every column for each of its steps. `room`
// is the number of steps that a chart has the width for.
export function cutView(series, kind, number, room) {
  const [start, end] = viewBounds(series, kind, number);
  const { edges, average } = stepsOf(series, start, end, room);
  const view = { kind, number, start, end, edges, average, count: edges.length - 1 };
  if (average === null) {
    for (const name of Object.keys(COLUMNS)) {
      view[name] = series[name].subarray(start, end);
    }
    return view;
  }
  for (const name of Object.keys(COLUMNS)) {
    view[name] = perStep(edges, (first, after) => mean(series[name], first, after));
  }
  const lowest = (...columns) =>
    perStep(edges, (a, b) => extentOf(...columns.map((column) => column.subarray(a, b))).low);
  const highest = (...columns) =>
    perStep(edges, (a, b) => extentOf(...columns.map((column) => column.subarray(a, b))).high);
  view.priceLow = lowest(series.price);
  view.priceHigh = highest(series.price);
  view.socLow = lowest(series.socStart, series.socEnd);
  view.socHigh = highest(series.socStart, series.socEnd);
  // The state of charge moves in a straight line within an interval.
  view.soc = view.socStart.map((value, step) => (value + view.socEnd[step]) / 2);
  return view;
}

export function stepAt(view, index) {
  return Math.min(lastAtMost(view.edges, index), view.count - 1);
}

// Dates and times, as in the file.

const two = (value) => String(value).padStart(2, "0");

export function dateText(clock) {
  const date = new Date(clock);
  const year = String(date.getUTCFullYear()).padStart(4, "0");
  return `${year}-${two(date.getUTCMonth() + 1)}-${two(date.getUTCDate())}`;
}

export function timeText(clock, withSeconds = false) {
  const date = new Date(clock);
  const time = `${two(date.getUTCHours())}:${two(date.getUTCMinutes())}`;
  return withSeconds ? `${time}:${two(date.getUTCSeconds())}` : time;
}

const weekdayOf = (clock) => WEEKDAYS[new Date(clock).getUTCDay()];

const needsSeconds = (series) => [series.duration, series.clock[0]].some((time) => time % MINUTE);

export function momentText(series, index) {
  const clock = series.clock[index];
  return `${dateText(clock)} ${timeText(clock, needsSeconds(series))}`;
}

// When a step is: a day and hours of it, or whole days where a step is as long as that.
export function stepText(series, view, step) {
  const [first, after] = [view.edges[step], view.edges[step + 1]];
  const begin = series.clock[first];
  const length = (after - first) * series.duration;
  const day = `${weekdayOf(begin)} ${dateText(begin)}`;
  // The day on which the clock goes forward has 23 hours.
  if (length >= 23 * HOUR && begin % DAY === 0) {
    const last = series.clock[after - 1];
    return dayOf(last) === dayOf(begin) ? day : `${dateText(begin)} to ${dateText(last)}`;
  }
  // By the clock at the start of the step, so that the end does not jump where the hour changes.
  const end = begin + length;
  const seconds = needsSeconds(series);
  const until = dayOf(end - 1) === dayOf(begin) ? "" : `${dateText(end)} `;
  const zone = series.zones.length > 1 ? ` (${series.offsets[first]})` : "";
  return `${day}, ${timeText(begin, seconds)} to ${until}${timeText(end, seconds)}${zone}`;
}

export function viewText(series, view) {
  const [first, last] = [series.clock[view.start], series.clock[view.end - 1]];
  if (dayOf(first) === dayOf(last)) {
    return `${weekdayOf(first)} ${dateText(first)}`;
  }
  return `${dateText(first)} to ${dateText(last)}`;
}

// The time axis: a label where a round time begins, and the day, month or year below it where
// that one changes.

const CLOCK_ROOM = 52;

const CLOCK_TICKS = [
  ...[1, 2, 5, 10, 15, 30].map((count) => count * SECOND),
  ...[1, 2, 5, 10, 15, 30].map((count) => count * MINUTE),
  ...[1, 2, 3, 6, 12].map((count) => count * HOUR),
].map((length) => ({
  length,
  room: length < MINUTE ? CLOCK_ROOM + 16 : CLOCK_ROOM,
  label: (clock) => timeText(clock, length < MINUTE),
  group: (clock) => {
    const date = new Date(clock);
    return `${weekdayOf(clock)}, ${MONTHS[date.getUTCMonth()]} ${date.getUTCDate()}`;
  },
}));

const DAY_TICKS = [
  { days: 1, room: 56, named: true },
  { days: 1, room: 28 },
  { days: 2, room: 28 },
  { days: 7, room: 56 },
  { days: 14, room: 56 },
].map(({ days, room, named }) => ({
  length: days * DAY,
  room,
  label: (clock) => `${named ? `${weekdayOf(clock)} ` : ""}${new Date(clock).getUTCDate()}`,
  group: (clock) => {
    const date = new Date(clock);
    return `${MONTHS[date.getUTCMonth()]} ${date.getUTCFullYear()}`;
  },
}));

const MONTH_TICKS = [1, 2, 3, 6].map((count) => ({
  months: count,
  length: count * 30 * DAY,
  room: 36,
  label: (clock) => MONTHS[new Date(clock).getUTCMonth()],
  group: (clock) => String(new Date(clock).getUTCFullYear()),
}));

const YEAR_TICKS = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1_000].map((count) => ({
  months: count * 12,
  length: count * 365 * DAY,
  room: 44,
  label: (clock) => String(new Date(clock).getUTCFullYear()),
  group: () => "",
}));

const TICKS = [...CLOCK_TICKS, ...DAY_TICKS, ...MONTH_TICKS, ...YEAR_TICKS];

// Ticks of a view for a chart of a width in pixels: `at` counts intervals from the start of the
// series, and need not be whole.
export function timeTicks(series, view, width) {
  const { clock, duration } = series;
  const span = (view.end - view.start) * duration;
  const chosen = TICKS.find(({ length, room }) => (span / length) * room <= width) ?? TICKS.at(-1);
  const unitOf = chosen.months
    ? (time) => Math.floor(monthOf(time) / chosen.months)
    : (time) => Math.floor((time - MONDAY) / chosen.length);
  const beginOf = (unit) => {
    if (!chosen.months) {
      return unit * chosen.length + MONDAY;
    }
    const month = unit * chosen.months;
    return new Date(0).setUTCFullYear(Math.floor(month / 12), ((month % 12) + 12) % 12, 1);
  };

  const ticks = [];
  let current = unitOf(clock[view.start]);
  if (beginOf(current) === clock[view.start]) {
    ticks.push({ at: view.start, clock: clock[view.start] });
  }
  for (let index = view.start + 1; index <= view.end; index += 1) {
    const earlier = clock[index - 1];
    const time = index < series.count ? clock[index] : earlier + duration;
    const unit = unitOf(time);
    // Where the clock goes back an hour, the ticks do not.
    if (unit > current) {
      const begin = beginOf(unit);
      if (begin < earlier + duration) {
        ticks.push({ at: index - 1 + (begin - earlier) / duration, clock: begin });
      } else if (begin === time || chosen.length >= DAY) {
        ticks.push({ at: index, clock: begin });
      }
      // And a time that the clock skips has none.
      current = unit;
    }
  }

  let group = null;
  return ticks.map((tick) => {
    const own = tick.at < view.end ? chosen.group(tick.clock) : group;
    const labelled = {
      at: tick.at,
      label: chosen.label(tick.clock),
      group: own === group ? "" : own,
    };
    group = own;
    return labelled;
  });
}
