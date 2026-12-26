# Threat model

## Scope

This model covers three things:

- the library and the command line, which read JSON and CSV files, run the optimization, and write JSON, CSV and Excel files;
- the optional web server of `pv-bess serve`, with its API and its page;
- the live explorer, which is that server in public, as a demonstration.

None of them has accounts, a database, or data that it keeps.

## Assets

- integrity of calculation inputs and outputs;
- confidentiality of user-supplied time series;
- availability of the computer that runs the software, and of the live explorer;
- provenance linking a result to the exact input and model;
- credibility of public engineering claims.

## Files and calculation

| Threat | Current mitigation | Residual risk |
| --- | --- | --- |
| oversized input exhausts memory | JSON/CSV byte and row limits | accepted MILP can still consume material memory/time |
| path traversal reads another file | companion path must be relative and remain under scenario directory | symlink behavior depends on host filesystem and resolved target |
| malformed or non-finite numbers corrupt math | typed parsing and finite/range validation | extreme finite magnitudes may still degrade conditioning |
| solver returns partial/invalid result | a partial result carries a warning and its gap; domain invariants independently recomputed | solver/library defects remain possible |
| stale result is paired with another scenario | canonical SHA-256 input hash checked before finance | hash does not prove input authorship |
| output silently destroys or mixes prior evidence | exact targets require `--force`; both files are staged and the prior pair is restored if publication fails | a process or host crash cannot provide a portable multi-file atomicity guarantee |
| a text of a scenario becomes a formula in a spreadsheet | the Excel export writes texts as texts; the fields of `dispatch.csv` are hashes, numbers and ISO timestamps | JSON results hold the texts as they were given |
| confidential data is published | public policy permits only fictional/redistributable inputs | repository review and contributor judgment remain necessary |
| unsupported legacy claims are mistaken as current | historical scripts removed from the current tree; migration warning retained | old source is not distributed with this repository |

## Web server

| Threat | Current mitigation | Residual risk |
| --- | --- | --- |
| an upload fills the memory or the disk | a request above 26 MB is refused while it arrives, and each file at its own limit | the number of uploads at the same time is not limited |
| runs take all of the processor or the memory | one run at a time by default, a limit of intervals, and 60 seconds for each phase; others get a 503, and the health check still answers | a client that sends one run after another keeps the others waiting; a long horizon that needs an integer solve can take more than 1 GiB and end the process |
| a defective file stops the server or shows something of it | files are read in memory and refused with a reason; an unexpected error answers 500 without detail | defects of the parser, the solver or a library remain possible |
| a page of another site uses the API through the browser of a visitor | no CORS headers, so it cannot read an answer; there is no cookie or account to use | it can start a run without seeing the answer, also on a server of the visitor's own computer |
| a text of a file runs as a script in the page | the page writes texts as text, and its content security policy admits only its own scripts | the reference of the API at `/docs` loads its scripts from a public CDN |
| a visitor sees the data of another | nothing is kept, and an answer goes to who asked for it | a crash during a run can leave a temporary file on the machine |
| the traffic is read on its way | the live explorer sends HTTP to HTTPS | `pv-bess serve` has no encryption of its own; the hosting provider ends the connection and can see what is sent |
| a library has a known vulnerability | CI checks the dependencies on each change | the container image is not scanned, and the live explorer keeps its libraries until it is deployed again |

## Conditions for a service

Earlier versions of this page listed what had to hold before an API or a page was exposed. Both are exposed now, for demonstration, and this is where each condition stands:

| Condition | State | Reason |
| --- | --- | --- |
| authenticate users | not met | the live explorer is open on purpose, and the server is meant for one's own computer; real data would need it |
| authorize on the server | not applicable | nothing is stored that somebody could be given access to |
| isolate jobs | not met | a run shares the process with the server; one run at a time bounds what a failure can harm |
| limit uploads and solve time | met | size, intervals, runs at the same time and time are bounded, though not for each client |
| keep secrets outside | not applicable | the server has none |
| close CORS | met | it sends no CORS headers |
| terminate TLS | met for the live explorer | the hosting provider does it, and `fly.toml` sends HTTP to HTTPS |
| scan artifacts | partly met | the Python dependencies are checked, and the container image is not |
| log request IDs without input data | partly met | the log has no input data, and no request IDs either |
| define retention and deletion | met | nothing is kept after the answer |
| test backup, restore and incident runbooks | not applicable | there is no data to restore; the live explorer can be deployed again from the repository |

Accounts, isolated jobs and request IDs come before any server that takes the data of real projects.
