# Backup and restore

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Test-only development candidate |
| Internal revision | rev.1 |
| External version | 0.1.0 |
| Last edited | 2026-12-22T12:30:32+00:00 |
| Location | GoreeCloud/work/docs/BACKUP-AND-RESTORE.md |
| Format | UTF-8 Markdown |

Tested only with synthetic data. Work is not deployed, so no real backup exists.

## Commands

```sh
python manage.py work_backup create FOLDER
python manage.py work_backup verify FOLDER
python manage.py work_backup restore FOLDER
```

They need `pg_dump` and `pg_restore` of the server's own major version; use `--pg-bin DIR` if they are not on `PATH`. Newer tools are refused: they can write a backup that looks fine and cannot be loaded into this server. Restore into the same major version, then upgrade PostgreSQL separately.

- **create** writes a new folder with one archive of the whole database and a manifest. Work can stay in use: changes made while it runs are left out of both. It never overwrites a folder.
- **verify** checks that the folder is complete and undamaged. It does not prove a restore works.
- **restore** loads the folder into an empty database, compares every table and the structure with the manifest, and then makes the copy safe to use. It refuses a database that already has tables.

**Archives are not encrypted.** They hold everyone's items, email addresses and account links. The folder is readable only by the account that made it. Put it straight into an encrypted backup system, and delete the plain copy. Uploaded files are not in the database and are not included.

**Restore only folders you made.** An archive can contain any SQL. The manifest detects damage, not a deliberate forgery.

## Restoring for real

1. Stop Work.
2. Create a new, empty database and point Work at it. Keep the old one until you are sure.
3. Run `verify`, then `restore`. If it reports a difference, do not use that database.
4. Admit people again with `work_identity_admission admit`.
5. Repeat any erasure done since the backup: run `work_ledger_maintenance --apply`, with `--forget-actor` for each account that was forgotten.
6. Start Work.

## What a restore deliberately does not bring back

A backup is older than now, so it can hold access that has since been taken away.

- **Sessions are ended.** Everyone signs in again.
- **Identity links are turned off.** Someone revoked after the backup would otherwise be let back in. `--keep-links` skips this; use it only if nobody was revoked since.
- **Request counts are cleared, and unfinished event deliveries are queued again.** Consumers may see an event twice and must deduplicate on `event_id`.

Items created after the backup are lost. A device that repeats such a capture creates the item again, once.

## Evidence

On isolated PostgreSQL 16, 15 cases passed with the real migrations: a populated database was backed up, restored into a new one and used. They cover items, private inboxes, shared projects, moved and deleted items, capture replay, item numbering, the append-only rule, revoked access, writes during the backup, damaged folders, mismatches and wrong tool versions.

Not covered: large databases, scheduled backups, and a restore from the encrypted backup system.
