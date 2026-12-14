# GoreeCloud Work — Unified work-item core

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Test-only development candidate |
| Internal revision | rev.3 |
| External version | 0.1.0 |
| Last edited | 2026-12-14T16:19:51+00:00 |
| Location | GoreeCloud/work/docs/WORK-ITEM-CORE.md |
| Format | UTF-8 Markdown |

The first-party Python service operates on the existing Plane-derived Issue record. It creates, reads and projects the same UUID; no second database, no public HTTP route. The fixture gate defaults off. Trusted server-resolved actor, explicit active human account, active workspace and project membership (member/admin), unarchived project and scope-bound state required. Guest and cross-scope access denied. Personal privacy relies on correctly provisioned private project membership; no standalone personal-space provisioning yet.

Capture uses a UUID token scoped to actor, workspace and project; an atomic transaction and row locks serialize retries. Reuse returns the existing item only if visible and the title, priority and date match. Changed or archived/soft-deleted item conflicts; hard-delete tombstone retention and durable request-log semantics remain open. Inbox returns bounded first page, explicit truncation flag and excludes completed/cancelled; cursor paging remains open. Capture uses an open default state, validates title/priority/date, records creator and retains upstream Issue.save sequencing. No cross-project move, public endpoint, identity login, events, sync or notifications admitted.

Local PostgreSQL 16 synthetic fixture: 18 core cases plus two existing privacy-gate tests passed. Cases include same-ID capture/read/inbox, simultaneous retries, conflict, malformed inputs, workspace/project scope, guest/inactive/disabled accounts, archived/deleted records, completed filtering and disabled fixture. Exact upstream hash manifest 797 files / eight patches verified. Existing hosted workflow automatically includes work_tests. Full security review and hosted checks outstanding at time of writing. Existing Identity-association draft is a separate workstream; do not duplicate or merge without review.

Next: authenticated Work-facing transport bound to qualified Identity association, transactional outbox, explicit personal-space provisioning, version-aware edits, durable idempotency record and cursor paging; separately qualify same-ID promotion and all six MIPS. No production cutover.

## Lifecycle extension — December 14, 2026

Internal `edit` requires an aware timestamp revision from the item view, rechecks scope, locks the item and validates the requested fields before saving. Successful edits retain the original UUID and creator, record the editor and advance the revision. A stale revision rejects the update; a no-op preserves the revision. State transitions require a state belonging to the current project; completion and reopening use the existing upstream Issue.save behavior. `inbox_page` uses a typed actor/workspace/project-scoped keyset cursor ordered by immutable creation time and UUID, with a 1–100 item bound. It is not a consistent snapshot; changes to membership or item state between requests are re-evaluated. No public cursor serialization or HTTP route is admitted.

The isolated PostgreSQL run passed 30 work-core cases and two existing privacy-gate cases. Twelve additional cases cover edit identity, stale revisions, completion/reopen, foreign-state denial, invalid fields, revocation, tied timestamps, pagination and concurrent edit conflict. Source provenance unchanged. Capture after an edit can currently conflict rather than return a historical request result; durable idempotency ledger and hard-delete retention policy remain outstanding. No changes to production, Identity, upstream files or schema.

Authoritative task tracking is now OpenCloud Task Projects/GoreeCloud Work/WORK-005-work-item-lifecycle.md under the December 14 founder directive. The former service is discontinued; no old backlog or data is imported. Work takes over only after verified Candidate acceptance and validated migration.

## Durable capture and HTTP fixture — December 14, 2026

`work_ledger.CaptureReceipt` persists a scoped deterministic item UUID, original request digest and creation time in the same database. The transaction creates both the task and receipt or neither; retry after edits returns the current authorized item only for the original request. Archived or deleted items reject replay; the receipt has no cascading item foreign key, so hard deletion cannot recreate the item. Existing rows without a receipt fail closed. The digest is not encryption or an anonymization guarantee; production retention, privacy erasure policy, quota and backup/restore remain unqualified. No task content is duplicated.

The fixture-only v1 HTTP contract exposes capture, lookup, edit and bounded first inbox page via DRF session authentication and server-side scope checks, strict input shape, conflict response and no-store caching. It is installed only with disposable PostgreSQL fixture settings; service gate remains off by default. Tests use synthetic force-authenticated principals, not real Identity login or session issuance. Public routes, signed cursor transport, production rate limits, CSRF end-to-end and Identity association integration remain unqualified.

Local run: 37 work-core/HTTP tests and two privacy-gate cases passed (39 total); initial malformed input error formatting fixed and rerun. Four missing static directory warnings. Hosted workflow separates ordinary upstream checks from the new fixture migration and tests. Previous exact head ada340d passed both hosted runs 49331859134 and 49331846228. No upstream changes, production service or authority cutover.
