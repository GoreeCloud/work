# GoreeCloud Work — Unified work-item core

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Test-only development candidate |
| Internal revision | rev.1 |
| External version | 0.1.0 |
| Last edited | 2026-12-14T16:07:24+00:00 |
| Location | GoreeCloud/work/docs/WORK-ITEM-CORE.md |
| Format | UTF-8 Markdown |

The first-party Python service operates on the existing Plane-derived Issue record. It creates, reads and projects the same UUID; no second database, no public HTTP route. The fixture gate defaults off. Trusted server-resolved actor, explicit active human account, active workspace and project membership (member/admin), unarchived project and scope-bound state required. Guest and cross-scope access denied. Personal privacy relies on correctly provisioned private project membership; no standalone personal-space provisioning yet.

Capture uses a UUID token scoped to actor, workspace and project; an atomic transaction and row locks serialize retries. Reuse returns the existing item only if visible and the title, priority and date match. Changed or archived/soft-deleted item conflicts; hard-delete tombstone retention and durable request-log semantics remain open. Inbox returns bounded first page, explicit truncation flag and excludes completed/cancelled; cursor paging remains open. Capture uses an open default state, validates title/priority/date, records creator and retains upstream Issue.save sequencing. No cross-project move, public endpoint, identity login, events, sync or notifications admitted.

Local PostgreSQL 16 synthetic fixture: 18 core cases plus two existing privacy-gate tests passed. Cases include same-ID capture/read/inbox, simultaneous retries, conflict, malformed inputs, workspace/project scope, guest/inactive/disabled accounts, archived/deleted records, completed filtering and disabled fixture. Exact upstream hash manifest 797 files / eight patches verified. Existing hosted workflow automatically includes work_tests. Full security review and hosted checks outstanding at time of writing. Existing Identity-association draft is a separate workstream; do not duplicate or merge without review.

Next: authenticated Work-facing transport bound to qualified Identity association, transactional outbox, explicit personal-space provisioning, version-aware edits, durable idempotency record and cursor paging; separately qualify same-ID promotion and all six MIPS. No production cutover.
