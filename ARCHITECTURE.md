# Architecture

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Active engineering record |
| Internal revision | rev.3 |
| External version | 0.1.0 |
| Last edited | 2026-12-13T14:29:14+00:00 |
| Location | GoreeCloud/work/ARCHITECTURE.md |
| Format | UTF-8 Markdown |


Active engineering design. One canonical work-item identity in the primary project engine, with scoped workspace, project, state and membership; private personal space is a separate authorization boundary. Personal list, board, calendar and project views are projections of the same item. Promotion never creates a duplicate; cross-space moves require explicit authorization and audit. Recurrence templates generate stable occurrence identities with uniqueness and idempotency; habit check-ins are separate scoped records. Never share personal metadata into team views by default.

Original native/web/CLI clients -> versioned Work API -> server-side authorization and orchestration -> project adapter + pure productivity calculation adapter. PostgreSQL target for primary records; transactional outbox for events and jobs. No direct writes by a secondary engine. Internal engine interfaces not public. Retry with bounded backoff; failed jobs remain observable. Immutable audit log, version preconditions, explicit timezone and local-date semantics. Export and restore must preserve IDs, relations and isolation.

Recommendation: first qualify upstream project engine build and authorization with synthetic fixtures; then implement the adapter and a single item create/read/promote flow. Do not invent MIPS endpoints; no live identity, sync, or notification dependency in the test harness.

## Candidate progress
The pinned Plane backend is staged with a 797-path upstream hash inventory and eight recorded patched files. Production settings fail closed. The productivity adapter validates inputs before using the imported pure functions; it owns no task database.
