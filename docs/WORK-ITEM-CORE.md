# GoreeCloud Work — Unified work-item core

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Test-only development candidate |
| Internal revision | rev.10 |
| External version | 0.1.0 |
| Last edited | 2027-01-02T08:01:45+00:00 |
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

## Promotion, events and agenda — December 22, 2026

Still test-only: every entry point stays behind the fixture gate, and production settings still refuse to start.

**Promotion.** `promote` moves one item to another project. Another workspace must be named explicitly; see [Personal spaces](PERSONAL-SPACES.md). The UUID, creator, title, dates and priority stay; the item gets the target's open state and next number, and its old number is never reused. Rules:

- The person must be a member or admin of both projects. Any failure looks the same as "not found" over HTTP.
- People who can use the new project stay on the item, others are taken off, and its history comes along. Comments, labels, sub-items, links and every other attached record still stop the move.
- The caller's revision must be current. Repeating an identical move after a lost response returns the moved item and records nothing new.
- If anyone could see the item after the move who cannot see it now, the call is refused until `acknowledge_audience` is true. The response does not say who.
- Closed items, and items with a parent, children, comments, labels, assignees, attachments, cycles, modules, links or any other attached record, are refused with the record types named. The check walks the model's relations, so a relation added upstream blocks by default. Carrying these records across is future work.
- Projects are locked in a fixed order, so opposite moves cannot deadlock.

**Events and outbox.** Capture, edit, promotion and every change to comments or links each write one `WorkEvent` and one `OutboxDelivery` in the item's own transaction. An event holds IDs, revisions and changed field names, never titles or other content. A database trigger rejects every update except clearing the actor. `work_ledger.outbox` provides claim, acknowledge, fail, revive and health: leased, at-least-once, in order per item, with backoff from 30 seconds and a stop after eight attempts. A dead event does not hold back that item's later events, so consumers must deduplicate on `event_id` and compare `version`. There is no network transport and no Relay or Mesh integration.

**Backup.** See [Backup and restore](BACKUP-AND-RESTORE.md).

**Retention.** `manage.py work_ledger_maintenance` counts by default and changes data only with `--apply`. It blanks the request digest of deleted items (the capture token stays refused), prunes delivered events after at least 30 days, and can detach an account from its events. Nothing schedules it. By founder decision on December 22, 2026, the defaults stand: 365 days for delivered events and 30 days for deleted-item digests.

**HTTP.** The inbox now returns `next_cursor`: signed, valid for 24 hours, and usable only by the same person in the same project. New routes: `POST …/items/{id}/promotion/` and `GET …/workspaces/{id}/agenda/`. Session writes without a CSRF token are refused, tested with a real session rather than forced authentication.

**Agenda.** Overdue, due-today and upcoming open items across every project the person belongs to, using the date in the timezone they name. Each list is capped and says when it was cut.

**Evidence.** On isolated PostgreSQL 16, 30 new cases passed against real migrations, and the 39 earlier core and privacy cases passed. Removing the lock order, the blocker check, the audience check or per-item delivery order each made a test fail. All 797 upstream paths are unchanged apart from the eight recorded patches.

**Text.** `GET …/items/{id}/text/` returns an item's full text, its format and its version; lists and items never include it. Change it with `text` in the normal edit, up to 1 MiB. It is Markdown, returned exactly as saved and stored escaped, so it cannot run in a browser. A client that renders it must still treat it as untrusted. Text with formatting from elsewhere is returned as `plain`, and saving over it answers `text_not_editable`, because that would destroy the formatting. Events say that the text changed, never what it says.

**Task import.** See [Import the task records](TASK-IMPORT.md).

**Still open.** All six MIPS. Identity sign-in is described in [Sign in with Identity](IDENTITY-SIGN-IN.md).
