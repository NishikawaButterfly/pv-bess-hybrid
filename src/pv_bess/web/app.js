// The page: the two files, the run, and what is shown before it, during it and after it.

import { byId } from "./dom.js";
import { dispatchCsv, download, summaryJson } from "./downloads.js";
import { decimal, fileSize } from "./format.js";
import { showCashFlow, showDispatch } from "./panels.js";
import { isRecord, scenarioName, showResult, warningsOf } from "./result.js";
import { readSeries } from "./series.js";

const DISPATCH_ENDPOINT = "/api/v1/dispatch";
const REQUEST_TIMEOUT_MS = 180_000;
const TITLE = document.title;

const PICKERS = Object.freeze([
  {
    name: "scenario",
    input: byId("scenario-input"),
    ending: ".json",
    help: byId("scenario-help").textContent,
    limit: 1_000_000,
    tooLarge: "Scenario file looks too large",
    many: "scenarios",
  },
  {
    name: "time-series",
    input: byId("time-series-input"),
    ending: ".csv",
    help: byId("time-series-help").textContent,
    limit: 25_000_000,
    tooLarge: "Time-series file looks too large",
    many: "time series",
  },
]);

const SYMBOLS = Object.freeze({
  idle: "–",
  loading: "…",
  success: "✓",
  warning: "!",
  error: "×",
});

// `payload` is the answer that the page shows, and `files` are those that it comes from.
const state = { busy: false, failed: false, payload: null, files: [], shown: [null, null] };

function setStatus(kind, title, detail) {
  byId("status-panel").dataset.kind = kind;
  byId("status-symbol").textContent = SYMBOLS[kind];
  byId("status-title").textContent = title;
  byId("status-detail").textContent = detail;
}

// The two files

const selectedFiles = () => PICKERS.map(({ input }) => input.files[0] ?? null);

function showPickers() {
  const files = selectedFiles();
  state.shown = files;
  PICKERS.forEach(({ name, input, help, limit }, number) => {
    const file = files[number];
    const large = file !== null && file.size > limit;
    let words = "";
    if (large) {
      words = "Too large";
    } else if (file !== null) {
      const fresh = state.payload === null ? "Ready" : "Not run yet";
      words = file === state.files[number] ? "In this result" : fresh;
    }
    byId(`${name}-help`).textContent = file === null ? help : fileSize(file.size);
    byId(`${name}-file`).textContent = file === null ? "Choose or drop a file" : file.name;
    byId(`${name}-state`).textContent = words;
    input.closest(".picker").dataset.state = file === null ? "empty" : large ? "large" : "ready";
    input.disabled = state.busy;
  });
  byId("run-button").disabled = state.busy || files.includes(null);
  byId("sample-button").disabled = state.busy;
}

function describeSelection() {
  const files = selectedFiles();
  if (files.includes(null)) {
    setStatus(
      "idle",
      "Waiting for input files",
      "Choose a scenario JSON and its time-series CSV to enable the run.",
    );
    return;
  }
  const number = files.findIndex((file, index) => file.size > PICKERS[index].limit);
  if (number >= 0) {
    const { tooLarge, many, limit } = PICKERS[number];
    setStatus(
      "warning",
      tooLarge,
      `${files[number].name} is ${decimal(files[number].size)} bytes; ` +
        `the API rejects ${many} above ${decimal(limit)} bytes.`,
    );
    return;
  }
  setStatus("idle", "Ready to run", `${files[0].name} and ${files[1].name} are chosen.`);
}

function selectionChanged() {
  showPickers();
  describeSelection();
  byId("other-files-notice").hidden = state.payload === null;
  if (state.failed) {
    state.failed = false;
    showNoResult("No result yet", "Run the dispatch with the files that are chosen.");
  }
}

// A browser reports no change when the same file is chosen again, though it then holds the file
// as it is now. It can also bring files back with the page.
function checkSelection() {
  if (selectedFiles().some((file, number) => file !== state.shown[number])) {
    selectionChanged();
  }
}

function setFile(input, file) {
  const transfer = new DataTransfer();
  transfer.items.add(file);
  input.files = transfer.files;
}

// A file that is dropped on a picker goes there. Others go where their name says, so that both
// can be dropped at once.
function takeDrop(event) {
  const over = event.target.closest?.(".picker");
  const files = [...event.dataTransfer.files];
  const single = files.length === 1 && over;
  const taken = [];
  for (const { input, ending } of PICKERS) {
    const file = single
      ? over.contains(input) && files[0]
      : files.find(({ name }) => name.toLowerCase().endsWith(ending));
    if (file) {
      setFile(input, file);
      taken.push(file);
    }
  }
  if (taken.length > 0) {
    selectionChanged();
  }
  const left = files.filter((file) => !taken.includes(file)).map(({ name }) => name);
  if (left.length > 0) {
    setStatus("error", "Not taken", `${left.join(", ")}. A run has one JSON and one CSV file.`);
  }
}

// The run

function setBusy(busy) {
  state.busy = busy;
  byId("run-button").setAttribute("aria-busy", String(busy));
  showPickers();
}

function summarizeDetail(detail) {
  if (typeof detail === "string") {
    return detail.slice(0, 400);
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (!isRecord(item)) {
          return typeof item === "string" ? item : "";
        }
        const location = Array.isArray(item.loc) ? item.loc.join(".") : "";
        const message = typeof item.msg === "string" ? item.msg : "";
        return location ? `${location}: ${message}` : message;
      })
      .filter(Boolean);
    return messages.join("; ").slice(0, 400);
  }
  return "The API returned an error response.";
}

function failureTitle(status) {
  if (status === 400) {
    return "The uploaded files were rejected as defective";
  }
  if (status === 413) {
    return "An upload exceeds the size limit";
  }
  if (status === 422) {
    return "The files are readable but a value is invalid";
  }
  if (status === 503) {
    return "The server is busy";
  }
  if (status >= 500) {
    return "The dispatch API failed";
  }
  return `The dispatch API answered with status ${status}`;
}

async function isReadable(file) {
  try {
    await file.slice(0, 1).arrayBuffer();
    return true;
  } catch {
    return false;
  }
}

async function postDispatch(files) {
  const [scenario, timeSeries] = files;
  const body = new FormData();
  body.append("scenario", scenario, scenario.name);
  body.append("time_series", timeSeries, timeSeries.name);

  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(DISPATCH_ENDPOINT, {
      method: "POST",
      body,
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    const contentType = response.headers.get("content-type") || "";
    // An answer that is not JSON is the page of a server on the way, and says nothing of the run.
    const payload = contentType.includes("application/json") ? await response.json() : null;
    if (!response.ok) {
      const detail = isRecord(payload) ? summarizeDetail(payload.detail) : "";
      throw new Error(`${failureTitle(response.status)}. ${detail}`.trim());
    }
    if (!isRecord(payload)) {
      throw new Error("The dispatch response was not a JSON object.");
    }
    return payload;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new Error("The dispatch request timed out after 180 seconds.");
    }
    for (const file of files) {
      if (!(await isReadable(file))) {
        throw new Error(`${file.name} changed after you chose it. Choose it again.`);
      }
    }
    throw error;
  } finally {
    window.clearTimeout(timeoutId);
  }
}

// What stands in the place of a result. The steps are for a reader who has not run anything.
function showNoResult(title, detail, waiting = false) {
  state.payload = null;
  state.files = [];
  document.title = TITLE;
  byId("results").hidden = true;
  byId("run-inputs").hidden = true;
  byId("empty-title").textContent = title;
  byId("empty-detail").textContent = detail;
  byId("steps").hidden = waiting;
  byId("progress").hidden = !waiting;
  byId("elapsed").hidden = !waiting;
  byId("empty-state").hidden = false;
}

const numberOrNull = (value) => (Number.isFinite(value) ? value : null);

// What the charts need to know of the plant, as far as the answer says it.
function limitsOf(inputs) {
  const battery = isRecord(inputs?.battery) ? inputs.battery : {};
  const capacity = numberOrNull(battery.energy_capacity_kwh);
  const shareOf = (fraction) =>
    capacity === null || !Number.isFinite(fraction) ? null : fraction * capacity;
  return {
    capacity,
    lowest: shareOf(battery.minimum_soc_fraction),
    highest: shareOf(battery.maximum_soc_fraction),
    exported: numberOrNull(inputs?.grid?.export_limit_kw),
  };
}

function renderResult(payload, files) {
  const series = readSeries(payload);
  const financial = isRecord(payload.financial_summary) ? payload.financial_summary : {};
  const hashes = [payload.dispatch_input_sha256, payload.analysis_input_sha256];
  Object.assign(state, { payload, files });
  showResult(payload, series);
  // Each row of dispatch.csv carries the two hashes.
  const complete = hashes.every((hash) => typeof hash === "string");
  byId("download-dispatch").hidden = !complete;
  byId("downloads-note").hidden = !complete;
  byId("other-files-text").textContent =
    "The selected files have changed since this run. " +
    `The result is that of ${files[0].name} and ${files[1].name}.`;
  byId("other-files-notice").hidden = true;
  byId("empty-state").hidden = true;
  byId("results").hidden = false;
  // The charts take the width that they find, and there is none before they are visible.
  showDispatch(series, limitsOf(payload.inputs));
  showCashFlow(
    financial.cash_flows_eur,
    numberOrNull(payload.inputs?.financial?.discount_rate_fraction),
    financial.simple_payback_years,
    financial.discounted_payback_years,
  );
  document.title = `${scenarioName(payload)} – ${TITLE}`;
  byId("results-title").focus();
}

async function runDispatch() {
  const files = selectedFiles();
  if (state.busy || files.includes(null)) {
    return;
  }
  const start = performance.now();
  const seconds = () => (performance.now() - start) / 1_000;
  const showSeconds = () => {
    byId("elapsed").textContent = `${decimal(seconds(), 0)} s`;
  };
  state.failed = false;
  // The figures of an earlier run would pass for those of this one if it is slow or fails.
  showNoResult("Waiting for the result", "The figures and the charts appear here.", true);
  const pressed = document.activeElement;
  setBusy(true);
  setStatus(
    "loading",
    "Running the dispatch optimization",
    "The server is solving the scenario. A long series can take a while.",
  );
  showSeconds();
  const clock = window.setInterval(showSeconds, 1_000);
  try {
    const payload = await postDispatch(files);
    const time = decimal(Math.max(seconds(), 0.1), 1);
    const answered = `${scenarioName(payload)}, answered in ${time} s.`;
    renderResult(payload, files);
    if (warningsOf(payload).length > 0) {
      setStatus(
        "warning",
        "Dispatch complete, with warnings",
        `${answered} Read the warnings before you use the figures.`,
      );
    } else {
      setStatus("success", "Dispatch complete", answered);
    }
  } catch (error) {
    setStatus(
      "error",
      "Dispatch failed",
      error instanceof Error ? error.message : "The dispatch request failed.",
    );
    showNoResult("No result", "The last run failed. The message below the inputs says why.");
    state.failed = true;
  } finally {
    window.clearInterval(clock);
    setBusy(false);
    // A button that is disabled loses the focus.
    if (document.activeElement === document.body) {
      pressed.focus({ preventScroll: true });
    }
  }
}

// The two files of the sample day go into the pickers like any others.
async function runSample() {
  setBusy(true);
  try {
    const files = [];
    for (const name of ["scenario.json", "hourly.csv"]) {
      const response = await fetch(`./sample/${name}`);
      if (!response.ok) {
        throw new Error(`The server answered with status ${response.status} for ${name}.`);
      }
      files.push(new File([await response.blob()], name));
    }
    PICKERS.forEach(({ input }, number) => setFile(input, files[number]));
  } catch (error) {
    setStatus("error", "The sample files could not be read", error.message);
    return;
  } finally {
    setBusy(false);
  }
  await runDispatch();
}

// The clipboard belongs to secure pages, and a server in a local network may not be one. The
// older way needs a field with the text selected, and says whether it worked.
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const focused = document.activeElement;
    const area = document.createElement("textarea");
    area.value = text;
    document.body.append(area);
    area.select();
    const copied = document.execCommand("copy");
    area.remove();
    focused?.focus();
    return copied;
  }
}

async function copyHash(button) {
  const copied = await copyText(byId(button.dataset.copy).textContent);
  button.textContent = copied ? "Copied" : "Not copied";
  byId("copy-status").textContent = copied
    ? "The hash is on the clipboard."
    : "The browser did not allow the copy.";
  window.setTimeout(() => {
    button.textContent = "Copy";
    byId("copy-status").textContent = "";
  }, 2_000);
}

async function showVersion() {
  try {
    const response = await fetch("/health");
    const { kernel_version: version } = await response.json();
    if (typeof version === "string" && version !== "unknown") {
      byId("app-version").textContent = version;
      byId("app-version").hidden = false;
    }
  } catch {
    // The page works without it.
  }
}

byId("dispatch-form").addEventListener("submit", (event) => {
  event.preventDefault();
  runDispatch();
});
byId("sample-button").addEventListener("click", runSample);
for (const { input } of PICKERS) {
  input.addEventListener("change", selectionChanged);
  input.addEventListener("cancel", checkSelection);
}
window.addEventListener("pageshow", checkSelection);

function markPicker(over) {
  for (const { input } of PICKERS) {
    const picker = input.closest(".picker");
    picker.toggleAttribute("data-over", picker === over);
  }
}
document.addEventListener("dragover", (event) => {
  // Without this the browser would open a dropped file in the place of the page.
  event.preventDefault();
  markPicker(state.busy ? null : event.target.closest?.(".picker"));
});
document.addEventListener("dragleave", () => markPicker(null));
document.addEventListener("drop", (event) => {
  event.preventDefault();
  markPicker(null);
  if (!state.busy) {
    takeDrop(event);
  }
});

byId("download-summary").addEventListener("click", () => {
  download("summary.json", "application/json", summaryJson(state.payload));
});
byId("download-dispatch").addEventListener("click", () => {
  download("dispatch.csv", "text/csv", dispatchCsv(state.payload));
});
byId("print-button").addEventListener("click", () => window.print());
for (const button of document.querySelectorAll("[data-copy]")) {
  button.addEventListener("click", () => copyHash(button));
}

showPickers();
showVersion();
