# Changelog

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Active engineering record |
| Internal revision | rev.18 |
| External version | 0.1.0 |
| Last edited | 2027-01-02T13:39:46+00:00 |
| Location | GoreeCloud/work/CHANGELOG.md |
| Format | UTF-8 Markdown |


## Identity association development — unreleased
- Add explicitly admitted, disabled-by-default issuer/subject account association and synthetic PostgreSQL qualification. No email constraint, existing account workflow, production gate or dependencies changed. Hosted acceptance pending.

## Unreleased
- Add cycles, modules and saved views to every project, and a cycle and modules to every item. A cycle shows how many items are still open each day and who has what; when it is over, what is open moves to the next one or leaves it. See docs/SCREENS.md.
- The filter above a list also knows the step, the due date, what is not done, and "Me". A filter can be kept as a view, for everyone in the project or only for oneself.
- Add a container package and settings for a private trial: no published port, no way to the internet, a database without a network, and backup, rehearsal, restore and removal. See docs/PRIVATE-TRIAL.md. Production settings still refuse to start.
- Work can sign in to Identity with a key of its own instead of a shared secret.
- Add `work_identity_admission welcome` and `people`: whoever runs the server makes each account, without a password or an email address.
- Work's pages have proper addresses, such as `/your-work/`. Only the internal JSON contract keeps its test address. An app installed from an earlier test copy has to be installed again.
- Say in Work's own words when an address does not exist or something fails.
- Work is a project tool now, with the tagline "Every project, moving forward." Add Your work, Drafts, projects as a list and as a board, steps that each project can change, and items with people, labels, size, dates, sub-items, links, comments and history. See docs/SCREENS.md.
- Remove Today, Inbox, Upcoming, the sorting into You, Family and Work, and the command `work_space_area`. Migration `work_ledger.0008` drops the two tables that held only that sorting. No item or project is changed: open tasks from the old Inbox are under Drafts.
- New setup guide: a first project, its steps and its first items.
- Fix deleting an item for good, which failed as soon as the engine held history for it.
- Fix an open item that was missing from view in windows between 900 and 1,180 pixels wide.
- Add the setup guide, three tips, search, settings, problem reports and a waiting page, from the drawings approved on January 1, 2027. See docs/SCREENS.md.
- Fix the offline page staying on the screen after the connection came back.
- Each person can now sort shared spaces into Family or Work for themselves.
- Add migration `work_ledger.0007` for a person's own choices and for problem reports, and the command `work_reports`.
- When Identity ends someone's session, Work ends the sessions that came from it. Disabling an account alone sends no notice; see docs/IDENTITY-SIGN-IN.md.
- Add `work_personal_space`, which shows, restores or replaces a deleted personal space.
- Fix personal spaces that could not be deleted cleanly, because their address was too long for the engine.
- Update the test tools' pinned `glob` to 15.0.14 and `minimatch` to 11.0.26. The older versions had five published advisories. They are used only to run tests, never by Work itself.
- Add Work's first own screens: Today, Inbox, Upcoming, Projects, one project and one task, with adding, finishing, changing and moving tasks. Work can be installed as an app and has its own offline page. Fixture only; see docs/SCREENS.md.
- Add migration `work_ledger.0006`, which marks a shared workspace as Family or Work.
- Establish independent Work engineering baseline and active feature, architecture, and provenance records.
- Select narrowly scoped Tududi productivity calculations; retain upstream tests and notices.
- Select Plane v1.5.1 as candidate; full backend qualification pending.
No tagged release or deployment.

## Development checkpoint 2 — unreleased
- Stage Plane-derived Python backend candidate, original source hash manifest and eight patched paths.
- Disable upstream metrics and version lookups; block production settings; replace credential-shaped example.
- Update Django to 5.2.20 and Jest/dependency overrides; both audit scans report zero findings after remediation.
- 250 selected project-engine and 95 productivity tests passed locally; CI expanded. No release or deployment.

## Development checkpoint 6 — unreleased
- Move an item between projects with the same UUID, membership checks in both, and a confirmation when more people would see it.
- Record content-free events and queue them in a transactional outbox; no transport yet.
- Add ledger retention and account erasure, dry-run by default.
- Add signed inbox cursors, a workspace agenda, and CSRF tests using a real session.
- 30 new and 39 existing fixture cases passed locally. No release or deployment.

## Development checkpoint 7 — unreleased
- Sign in through GoreeCloud Identity with authorization code and PKCE; no passwords, tokens or email matching in Work.
- Link and revoke accounts with `work_identity_admission`; revoked access ends on the next request.
- Hide the one-time sign-in code from the imported request logger.
- Add Authlib 1.9.11 and joserfc 1.8.0.
- 71 synthetic cases and 4 against Keycloak 26.8.4 passed. No release or deployment.

## Development checkpoint 8 — unreleased
- Give each person a private workspace and Inbox at first sign-in, closed to everyone else whatever memberships say.
- Move items between workspaces with the same UUID, and record where they came from.
- Add a list of usable spaces and an agenda across all of them.
- Limit sign-in and API requests, counted exactly in PostgreSQL; ignore forwarded addresses from untrusted sources.
- 16 new cases passed. No release or deployment.

## Development checkpoint 9 — unreleased
- Back up, check and restore the whole Work database with `work_backup`, comparing every table after a restore.
- End sessions and turn off Identity links after a restore, so an old backup cannot let anyone back in.
- Refuse PostgreSQL tools that do not match the server, because their backups may not restore.
- 15 new cases passed. No release or deployment.

## Development checkpoint 10 — unreleased
- Import the Markdown task records with `work_import`: plan, trial, apply and compare. Tasks keep their numbers and exact text; finished numbers are not reused.
- Stop on anything unclear instead of guessing, undo the whole import on any failure, and never overwrite an item edited in Work.
- 27 new fixture cases passed locally, and a trial of the real records matched in a disposable database. No release or deployment.
- Update sqlparse to 0.6.1 for CVE-2026-112307. It is that project's last release, so a replacement needs watching.

## Development checkpoint 11 — unreleased
- Read an item's text at its own route, and edit it with the existing stale-version check. Imported tasks can now be read and updated in Work.
- Text is exact and stored escaped. Formatted text from elsewhere is readable, and saving over it is refused.
- 13 new fixture cases passed locally. No release or deployment.

## Development checkpoint 12 — unreleased
- Add Work's sign-in page with its approved icon, artwork and colors, on the published GoreeCloud UI 1.1.0 styles. No scripts, and nothing loaded from other sites.
- Add `/favicon.ico`, home-screen icons and a web manifest.
- Send a person's browser back to that page with a plain explanation when sign-in fails. Programs still get JSON.
- Test the whole sign-in in a real browser against the real Identity engine.
- 10 new page cases and 1 browser case passed locally. No release or deployment.
