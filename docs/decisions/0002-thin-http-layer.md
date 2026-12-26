# ADR 0002: Serve the kernel through a thin HTTP layer

- Status: accepted
- Date: 2026-12-26
- Supersedes: the deferral of FastAPI and Docker in [ADR 0001](0001-kernel-first.md)

## Context

ADR 0001 deferred FastAPI, React, PostgreSQL, Docker and asynchronous jobs until the kernel met its release gate. Version 0.1.0 then shipped an API, a page and a Dockerfile, while some boxes of that gate were still open, and no decision recorded why. This one does.

ADR 0001 gave its reason: an interface around unreliable calculations amplifies their risk. By 0.1.0 the kernel had its own tests, its invariants and its hashes, and an interface could reuse it without a second implementation. A reader who has to install Python first seldom tries a model.

## Decision

- The API is an optional extra. It parses the uploads with the checks of the command line, calls the same functions, and returns the summary that the command line writes. No calculation and no validation rule lives in it.
- The page is plain HTML, CSS and JavaScript, served by the same process. It uses the same endpoint as any other client, and it has no build step.
- A run is synchronous and bounded in size, number and time. Nothing is stored.
- The live explorer is that server in public, for demonstration. The [security policy](../../SECURITY.md) says which data must not be sent to it.
- React, PostgreSQL, accounts and asynchronous jobs stay deferred. The [threat model](../threat-model.md#conditions-for-a-service) says what has to hold before a server takes the data of real projects.

## Consequences

- An installation of the kernel alone stays free of web dependencies.
- A result of the API can be checked against one of the command line: the hashes and the figures are the same.
- One long run keeps a server busy, and a client has to wait for its answer. That is enough for a demonstration and for one's own computer.
- The open boxes of the release gate stay open. The API does not close them.
