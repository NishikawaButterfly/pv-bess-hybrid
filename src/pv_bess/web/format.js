// Numbers as the page writes them, in US English. The unit of a number stands beside it.

const formatters = new Map();

function format(value, options) {
  const key = JSON.stringify(options);
  if (!formatters.has(key)) {
    // A zero has no sign: the schedule holds zeros that rounding made negative.
    const all = { ...options, signDisplay: "negative" };
    formatters.set(key, new Intl.NumberFormat("en-US", all));
  }
  return formatters.get(key).format(value);
}

export function decimal(value, digits = 2) {
  return format(value, { maximumFractionDigits: digits });
}

// 1,250,000 as 1.25M, for the labels of an axis.
export function compact(value) {
  return format(value, { maximumFractionDigits: 2, notation: "compact" });
}

// An input as the file has it, however small it is.
export function exact(value) {
  return format(value, {
    maximumFractionDigits: 6,
    maximumSignificantDigits: 6,
    roundingPriority: "morePrecision",
  });
}

export function percent(fraction, digits = 2) {
  return `${decimal(fraction * 100, digits)}%`;
}

export function fileSize(bytes) {
  if (bytes < 1_000) {
    return `${bytes} B`;
  }
  return bytes < 1_000_000
    ? `${decimal(bytes / 1_000, 1)} KB`
    : `${decimal(bytes / 1_000_000, 1)} MB`;
}
