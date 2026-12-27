# Product roadmap

## Current release gate — auditable kernel

- [x] explicit units, time base, provenance, and schema version;
- [x] validated PV, price, battery, grid, and financial inputs;
- [x] sparse MILP with charge/discharge and import/export exclusivity;
- [x] terminal SOC, PV-only baseline, solver evidence, and immutable result artifacts;
- [x] analytical, failure-path, end-to-end, and seeded invariant tests;
- [ ] independent review of equations and financial conventions;
- [x] CI green on Python 3.12 and 3.13, where it fails below 90% coverage with branches;
- [x] benchmark a complete 8,760-interval scenario and publish the hardware, runtime, solver gap, and input hash (see `docs/benchmarks.md`);
- [x] releases with an SBOM, checksums and signed provenance, since v0.2.0 (see `docs/releases.md`).

## Scenario analysis

- [x] sensitivity tables for the price level, the size and power of the battery, efficiency, degradation cost, CAPEX, and discount rate;
- [x] an Excel workbook generated only from published results;
- [x] a new solve for each project year as the battery fades, when the scenario asks for it (see `docs/methodology.md`);
- [ ] a project year that uses the schedule of a year of nearly the same capacity, with the possible change in NPV stated;
- [ ] full-year fixtures with DST and missing-data policies;
- [ ] deterministic stress cases and seeded Monte Carlo assumptions;
- [ ] replacement schedules and explicitly versioned degradation models;
- [ ] PDF evidence generated only from result objects.

## Product shell

[ADR 0002](docs/decisions/0002-thin-http-layer.md) says why the first part of it shipped before the gate above was closed.

- [x] an API at `/api/v1/dispatch`, and a page that shows one run;
- [x] a health check, a container that does not run as root, and a public demonstration;
- [x] download of a result from the page, and `pv-bess compare` for several of them;
- [ ] comparison of runs in the page;
- [ ] a written contract for `/api/v1`, and RFC 9457 errors;
- [ ] asynchronous jobs, if measured workloads justify them;
- [ ] accounts, storage, and deployment runbooks, before a server takes the data of real projects.

## Deferred specialist modules

Electrical protection, transformer, cable, thermal, EMF, grid-code, equipment-selection, and certification features require separate validated methods and independent domain review. They will not be reintroduced merely by porting the historical formulas.
