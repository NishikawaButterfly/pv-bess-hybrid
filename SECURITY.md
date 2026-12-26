# Security policy

## Supported versions

This is an engineering alpha. Security fixes go to the latest commit on `main`, and earlier releases do not get them.

## Reporting a vulnerability

Do not publish the details of a suspected vulnerability or of an exposed secret. Report it privately through GitHub: open this repository's **Security** tab, choose **Report a vulnerability**, and include:

- the affected commit and file;
- the steps to reproduce it;
- the impact that you expect;
- a suggested fix, if you know one.

If that button is not there, open an issue that says only that you have a vulnerability to report. A private report will be opened for you.

Receipt should be acknowledged within seven days. No bounty or response-time guarantee is offered.

## The library and the command line

- They make no network calls.
- The time series that a scenario names has to be inside the directory of the scenario.
- A scenario is limited to 1 MB, and a time series to 25 MB and 100,000 rows.
- Keys, columns and timestamps are checked strictly, and NaN and infinite values are refused.
- Result files are not overwritten without `--force`. They are published as a pair, and the hashes in both show whether they belong together.

## The API and its page

`pv-bess serve` starts a small web server for your own computer or a trusted network. It listens on 127.0.0.1 unless told otherwise.

- It has no accounts, no encryption and no quota for each client.
- It bounds a request (26 MB for both files), the runs at the same time (one by default), the intervals of a run (100,000 by default) and the time of each phase of a solve (60 seconds).
- It stores nothing. Uploads and results are in memory or in temporary files until the answer is sent.
- It sends no CORS headers, so a page of another site cannot read its answers.
- Its log has a line for each request with the address, the path and the status, and nothing of the files.

[Chapter 10](docs/user-guide/10-running-api.md#limits-of-the-server) of the user guide describes the settings.

## The live explorer

[pv-bess-hybrid.fly.dev](https://pv-bess-hybrid.fly.dev/) is that server in public, on one small machine of a hosting provider. It is a demonstration, open to anyone, and not a service with support.

**Do not send it the data of a real project, client or employer, licensed market data, or anything secret.** Use the files of [sample-data](sample-data/) or invented ones. For real data, run the software on your own computer.

- The hosting provider ends the encrypted connection, so it can see what is sent.
- It takes one run at a time, of up to 8,784 intervals: a leap year of hours. A run that needs more memory than the machine has is lost, and the machine starts again.
- [`/health`](https://pv-bess-hybrid.fly.dev/health) says which version it runs. Version 0.1.0 has no limit on the number of runs, and none on the intervals below the 100,000 of the software.

The [threat model](docs/threat-model.md) says what is covered and what is left open.

## Contributions

Never commit client, employer, site, credential, licensed market, or non-redistributable vendor data.
