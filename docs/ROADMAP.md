# Roadmap

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Active engineering record |
| Internal revision | rev.9 |
| External version | 0.1.0 |
| Last edited | 2026-12-26T10:23:41+00:00 |
| Location | GoreeCloud/work/docs/ROADMAP.md |
| Format | UTF-8 Markdown |


P0: source rights inventory, pinned imports, lockfile, regression tests; verify Plane minimal backend clean build and isolation. P1: versioned API and canonical work item; private spaces and authorization, stable identity and promotion, recurrence occurrence IDs. P2: inbox and planner, project cycles/modules/relationships, original web/native clients. P3: habits, focus, goals, collaboration, automation, analytics. P4: MIPS integrations (UI, Mesh, Identity, Open Sync, Wardveil, GoreeShield); CLI/MCP and accessibility. P5: recovery, negative tests, dependency security, performance, release qualification. Production handoff separately authorized only after Stable acceptance. No dates or release claims. Prioritize isolated synthetic tests and protected review over feature expansion.

## Current gates
P0: candidate source and selected regressions verified locally; hosted CI, migration/worker qualification, rights review and PR admission remain. P1: capture, edit, promotion, events, retention, agenda, Identity sign-in, personal spaces, request limits, backup and restore, and task import are tested in the fixture. A trial import of the real task records matched; the real import waits for deployment. The sign-in page is the first use of GoreeCloud UI. Task authority stays with the Markdown records in OpenCloud Task Projects until Work reaches Candidate and a verified takeover.
