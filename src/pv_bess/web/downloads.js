// The two files that the command line writes for a run, made from the answer of the API.

// The shortest digits that give the number back are the same in Python and in JavaScript.
// Python always writes a decimal point, and an exponent below 0.0001 and from 1e16 on.
function pythonNumber(value) {
  const [digits, exponent] = value.toExponential().split("e");
  if (value !== 0 && (Number(exponent) < -4 || Number(exponent) > 15)) {
    return `${digits}e${exponent[0]}${exponent.slice(1).padStart(2, "0")}`;
  }
  const text = Object.is(value, -0) ? "-0" : String(value);
  return text.includes(".") ? text : `${text}.0`;
}

// Byte for byte the dispatch.csv of the command line. The intervals have its columns in its
// order, after the two hashes that each row carries.
export function dispatchCsv(payload) {
  const columns = Object.keys(payload.dispatch_intervals[0]);
  const hashes = ["dispatch_input_sha256", "analysis_input_sha256"];
  const provenance = hashes.map((name) => payload[name]);
  const rows = payload.dispatch_intervals.map((interval) =>
    columns.map((name) => {
      const value = interval[name];
      return typeof value === "number" ? pythonNumber(value) : value;
    }),
  );
  return [[...hashes, ...columns], ...rows.map((row) => [...provenance, ...row])]
    .map((row) => `${row.join(",")}\n`)
    .join("");
}

export function summaryJson(payload) {
  const summary = { ...payload };
  delete summary.dispatch_intervals;
  return `${JSON.stringify(summary, null, 2)}\n`;
}

export function download(name, type, text) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type }));
  link.download = name;
  link.click();
  // The browser may still be reading the text when click() returns.
  window.setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}
