# Work Identity account association

Internal document revision: rev.2
External document version: 0.1.0-development
Status: development draft; synthetic PostgreSQL qualification pending.

Work needs an explicit association between an admitted local account and a verified OIDC issuer/subject. The separate first-party work_identity app provides a disabled-by-default association, database uniqueness of issuer/subject and one-to-one local account binding, and a read-only ordinary-account lookup. It neither validates OIDC tokens nor creates a login, account, invitation, session, or workspace membership. A future maintained client must validate the full transaction before passing its issuer/subject; Work must authorize every resource independently.

The association does not store contact email, password, tokens or user profile claims. Existing local unique-email constraints and imported account workflows remain unchanged. Same-email Identity Spaces must be mapped to explicitly separate local accounts through a reviewed enrollment/contact-schema design; this component alone does not implement same-email provisioning. Privileged, bot, inactive and disabled accounts are refused by the ordinary-account lookup. Revoking an association changes subsequent lookup results; persistent session revocation is not implemented. PostgreSQL exact collation and database constraints are explicit; no other database platform is qualified.

Only a separate test settings module admits the new app, with an empty URL configuration and the existing hosted disposable loopback PostgreSQL fixture. The added CI check tests the migration/model agreement and runs synthetic database tests with actual migrations. Existing production settings remain blocked and upstream code and manifests unchanged. No new dependency or migration of a live database. Rollback before integration is withdrawing the draft; any later schema migration requires backup, explicit admission and reviewed rollback.

Remaining work: verified OIDC consumer route, approved account provisioning and same-email contact handling, explicit invitations, durable sessions, actual workspace/project authorization tests, native/browser accessibility, recovery, licensing and applicable MIPS. See Work issue #2 and Identity drafts #3/#4.

## Fixture initialization correction
Both hosted runs 49326001766 and 49325923929 at d5c86b1 passed foundation checks and existing migrations but stopped before the new migration and database tests. The external settings module imported the engine package, which initializes Celery and reads Django Redis settings before the module finishes. Place the new fixture-only settings module in the existing engine settings package, using the same initialization path as the already-qualified test settings. All hosted-only, loopback PostgreSQL, single database and account gates are unchanged; no imported file or production setting changed. Exact-revision hosted verification remains required.
