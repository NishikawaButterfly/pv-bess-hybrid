# 10. Running a dispatch: the API

The HTTP layer is an optional transport around the unchanged kernel. It performs no
calculation and holds no state; it stages the two uploaded files and runs exactly the path
the CLI runs.

## Starting it

```bash
python -m pip install -r requirements-api.txt
python -m pip install --no-deps -e .
pv-bess serve --host 127.0.0.1 --port 8000
```

Without the extra, the command tells you so rather than failing obscurely:

```text
error: the API dependencies are not installed; install the 'api' extra
(pip install 'pv-bess-hybrid[api]'): ...
```

The default host is `127.0.0.1`, which is the right default. This is a single-process
server with no authentication and no quota for each client — see
[the deployment note](#what-this-server-is-not) below.

## GET /health

```bash
curl -s http://127.0.0.1:8000/health
```

```json
{
  "status": "ok",
  "kernel_version": "0.2.0",
  "schema_version": "1.0",
  "model_version": "dispatch-milp-1.1",
  "solver_interface_name": "scipy.optimize.milp",
  "solver_interface_version": "1.18.1",
  "solver_backend_name": "HiGHS",
  "solver_backend_version": "1.12.0"
}
```

More useful than a liveness probe: it is the fastest way to read the exact solver stack a
result came from. If two environments disagree about a number, compare their `/health`
payloads first.

## POST /api/v1/dispatch

Two file parts, `scenario` and `time_series`, the same pair the CLI reads:

```bash
curl -F scenario=@sample-data/scenario.json \
     -F time_series=@sample-data/hourly.csv \
     http://127.0.0.1:8000/api/v1/dispatch
```

A 200 response carries the whole `summary.json` payload plus one addition:

| Key | Contents |
| --- | --- |
| `dispatch_input_sha256`, `analysis_input_sha256` | Provenance hashes |
| `scenario_name`, `schema_version`, `model_version`, `generated_at_utc` | Run identity |
| `solver` | Versions of the interface, the backend, NumPy and its BLAS; requested gap, per-phase status |
| `units` | The unit of every reported quantity |
| `inputs` | The inputs of the run, except the values of the series |
| `dispatch_summary` | The dispatch KPIs |
| `financial_summary` | Cash flows, the financial metrics, and `warnings` |
| `limitations` | The short limitations list |
| `dispatch_intervals` | **The per-interval series, which the CLI puts in `dispatch.csv`** |

`dispatch_intervals` is the API's one departure from the CLI's output shape, and it is the
reason the web page can draw charts from a single request. The fields match `dispatch.csv`
column for column, minus the two per-row hashes.

`financial_summary.warnings` carries the same warnings the CLI prints, because the API
returns the summary the CLI writes rather than building its own. A mistyped
`discount_rate_fraction` therefore reaches an API caller as a 200 response whose
`warnings` array is non-empty, not as an error, and so does a solver phase that ran out of
time with a schedule to return. Read it before you read `npv_eur`.

Verified against the sample: the API returns dispatch hash
`cc799fc8bd305c7638c331d3edeff725779797d2e0e69706f5d967438fc004c7` and NPV
EUR -3,818,737.07961859 — identical to the CLI, as it must be, since it is the same code.
The request completed in 0.15 seconds and returned 11,735 bytes for 24 intervals.

## Status codes

The split between 400 and 422 is meaningful and worth using.

| Code | Meaning | Example |
| ---: | --- | --- |
| 200 | Solved and evaluated | — |
| 400 | The file itself is defective | `CSV header must be exactly: ...` |
| 400 | " | `unknown battery key(s): round_trip_efficiency` |
| 422 | Well-formed file, impossible values | `charge_efficiency must be greater than zero and at most one` |
| 422 | " | `timestamps must have a uniform interval with no gaps` |
| 422 | " | `the current model supports EUR market and financial inputs only` |
| 422 | Rejected by the financial layer | `financial evaluation requires terminal SOC to equal initial SOC; ...` |
| 422 | Found after the solve | `the fade parameters drive the year-2 capacity fraction to 0.6715, below the validated minimum_capacity_fraction of 0.8; ...` |
| 413 | Upload beyond the size limits | `time_series exceeds the 25000000-byte limit` |
| 413 | Horizon beyond the limit of this server | `the time series has 24 intervals and this server accepts 23; ...` |
| 503 | The server is at its limit of runs | `too many runs are in progress; try again in a moment` |
| 500 | Unhandled error, detail suppressed | `{"detail": "internal server error"}` |

All the above except 500 were exercised directly; the messages are verbatim.

A request above 26 MB, which is more than both files can have together, is refused while it
arrives. That answer is the plain text `Content Too Large` and not JSON.

The practical reading: **400 means fix the file, 422 means fix the project.** A 400 is a
schema or syntax problem. A 422 means the software understood you perfectly and what you
described cannot be done — an impossible parameter, a contradictory scenario, or a battery
that cannot meet its terminal target.

Most errors are found before the solve. Two kinds are not: the solver finds no schedule in
its time limit, or the battery fades below its minimum capacity because of how much the
schedule cycles it. On a large scenario those are not cheap errors.

## No persistence

Nothing is stored. The uploads are read in memory, and one above 1 MB is kept in a temporary
file while it arrives. The results are written to a temporary directory, the payload is
returned, and all of it is deleted. The name in `time_series_csv` has to follow the same
rules as for the CLI, but no file of that name is read or written. There is no
run history, no job queue, no way to retrieve a previous result, and no artifact on disk.

If you need durable evidence, use the CLI, or save the JSON response yourself. The response
contains everything `summary.json` contains, plus the intervals, so it is a complete record
— it simply is not written down for you.

## Long solves

The request is synchronous: the connection stays open for the whole solve, with the
kernel's default 60-second-per-phase limit applying. There is no job submission and no
polling. A scenario near the practical solve limit will hold a connection for minutes and
may exceed any proxy timeout between you and the server.

The bundled web page gives up at 180 seconds:

```text
The dispatch request timed out after 180 seconds.
```

That is a client-side timeout, not a server one. The solve continues on the server until
its own limit expires.

## Limits of the server

A run takes a processor for as long as the solve lasts, and it can take much memory. Two
environment variables bound what a server takes on. It reads them when it starts.

| Variable | Default | What it bounds |
| --- | ---: | --- |
| `PV_BESS_MAX_CONCURRENT_RUNS` | 1 | Runs at the same time. One more gets a 503 with a `Retry-After` header, and is not queued |
| `PV_BESS_MAX_INTERVALS` | 100,000 | Intervals of one run. A longer one gets a 413 before the solve |

The page and `/health` still answer during a run. To choose the limits, compare the memory
of the machine with [what a run takes](../benchmarks.md#memory), times the number of runs.
The configuration of the live explorer, `fly.toml`, allows 8,784 intervals: a leap year of
hours.

## What this server is not

Run it on localhost or on a trusted network. It has no authentication, no authorisation,
no encryption, and no quota for each client: whoever sends one run after another keeps the
others waiting. Its log has a line for each request with the address, the path and the
status, and nothing of the files.

The [architecture](../architecture.md) document is explicit that the HTTP layer is a
transport for local and trusted use, not a hosted service. Treat the public demonstration
instance the same way: a place to see the output shape, not a place to send a real
project's data.
