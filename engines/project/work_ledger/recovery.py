# SPDX-License-Identifier: AGPL-3.0-only
"""Back up and restore the whole Work database with PostgreSQL's own tools.

A backup is a folder holding one pg_dump archive and a manifest. The manifest describes every
table at the exact moment of the dump, so a restore can be compared with it row for row.
Archives are not encrypted: they hold everyone's items. Encryption and storage belong to the
backup system that keeps the folder.
"""
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from django.apps import apps
from django.db import connection, transaction

FORMAT = 1
ARCHIVE, MANIFEST = "work.dump", "manifest.json"


class RecoveryError(Exception):
    """The backup or restore did not complete, or did not match."""


def _tool(name, *args, bin_dir=None, **kwargs):
    """Run a PostgreSQL tool against this database. The password goes through the environment, never arguments."""
    db = connection.settings_dict
    command = [str(Path(bin_dir) / name) if bin_dir else name, *args]
    env = {**os.environ, "PGHOST": str(db["HOST"]), "PGPORT": str(db["PORT"] or 5432), "PGUSER": db["USER"],
           "PGPASSWORD": db["PASSWORD"], "PGDATABASE": db["NAME"]}
    try:
        done = subprocess.run(command, env=env, stderr=subprocess.PIPE, **kwargs)
    except OSError as error:
        raise RecoveryError(f"Cannot run {name}: {error.strerror}") from None
    if done.returncode:
        # Tool errors can quote row contents, so report only the first line's leading words.
        reason = done.stderr.decode(errors="replace").strip().splitlines()[:1]
        raise RecoveryError(f"{name} failed: {reason[0][:200] if reason else 'no message'}")
    return done.stdout


def _require_matching_tools(server_version, *names, bin_dir=None):
    """Newer tools can write an archive that this server's own tools cannot load, and the backup still looks fine."""
    major = server_version // 10000
    for name in names:
        text = _tool(name, "--version", bin_dir=bin_dir, stdout=subprocess.PIPE).decode(errors="replace")
        found = re.search(r"\(PostgreSQL\) (\d+)", text)
        if not found or int(found[1]) != major:
            raise RecoveryError(f"{name} must be version {major}, like the server; found {found[1] if found else 'unknown'}")


def _digest_file(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _tables(cursor):
    cursor.execute("""SELECT relname FROM pg_class JOIN pg_namespace n ON n.oid = relnamespace
                      WHERE n.nspname = 'public' AND relkind IN ('r', 'p') ORDER BY relname""")
    return [row[0] for row in cursor.fetchall()]


def describe(cursor):
    """Row count and content digest of every table, plus a digest of columns, constraints, indexes and triggers."""
    # Fixed output settings, so equal rows always produce equal text.
    cursor.execute("SET LOCAL TimeZone = 'UTC'; SET LOCAL DateStyle = 'ISO'; SET LOCAL IntervalStyle = 'postgres';"
                   "SET LOCAL extra_float_digits = 1; SET LOCAL bytea_output = 'hex'")
    tables = {}
    for name in _tables(cursor):
        quoted = connection.ops.quote_name(name)
        cursor.execute(f"""SELECT count(*), encode(sha256(convert_to(coalesce(string_agg(h, '' ORDER BY h), ''), 'UTF8')), 'hex')
                           FROM (SELECT encode(sha256(convert_to(t::text, 'UTF8')), 'hex') AS h FROM {quoted} t) rows""")
        count, digest = cursor.fetchone()
        tables[name] = {"rows": count, "sha256": digest}
    cursor.execute("""
        SELECT string_agg(line, E'\\n' ORDER BY line COLLATE "C") FROM (
            SELECT format('column %s.%s %s %s %s', c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
                          pg_get_expr(d.adbin, d.adrelid)) AS line
              FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
             WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped
            UNION ALL SELECT format('constraint %s %s %s', conrelid::regclass, conname, pg_get_constraintdef(oid))
              FROM pg_constraint WHERE connamespace = 'public'::regnamespace
            UNION ALL SELECT 'index ' || indexdef FROM pg_indexes WHERE schemaname = 'public'
            UNION ALL SELECT 'trigger ' || pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
             WHERE NOT t.tgisinternal AND c.relnamespace = 'public'::regnamespace
            UNION ALL SELECT 'function ' || pg_get_functiondef(oid) FROM pg_proc
             WHERE pronamespace = 'public'::regnamespace AND prokind = 'f') parts""")
    return {"tables": tables, "schema_sha256": hashlib.sha256((cursor.fetchone()[0] or "").encode()).hexdigest()}


def create(folder, *, bin_dir=None):
    """Write a new backup folder. It appears under its final name only once complete."""
    folder = Path(folder)
    partial = folder.with_name(folder.name + ".partial")
    if folder.exists() or partial.exists():
        raise RecoveryError("The backup folder, or an unfinished one, already exists")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('server_version_num')::int")
        server = cursor.fetchone()[0]
    _require_matching_tools(server, "pg_dump", "pg_restore", bin_dir=bin_dir)
    old_mask = os.umask(0o077)
    try:
        partial.mkdir()
        # One read-only snapshot shared by the dump and the manifest, so later writes appear in neither.
        with transaction.atomic(durable=True), connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor.execute("SELECT pg_export_snapshot()")
            snapshot = cursor.fetchone()[0]
            with open(partial / ARCHIVE, "xb") as archive:
                _tool("pg_dump", "--format=custom", "--no-owner", "--no-privileges", f"--snapshot={snapshot}",
                      bin_dir=bin_dir, stdout=archive)
                os.fsync(archive.fileno())
            contents = describe(cursor)
        manifest = {"format": FORMAT, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "server_version": server, "archive_sha256": _digest_file(partial / ARCHIVE), **contents}
        with open(partial / MANIFEST, "x", encoding="utf-8") as file:
            json.dump(manifest, file, indent=1, sort_keys=True)
            file.flush()
            os.fsync(file.fileno())
        partial.rename(folder)
    finally:
        os.umask(old_mask)
    return manifest


def verify(folder, *, bin_dir=None):
    """Check that a backup folder is complete and undamaged, without touching any database contents."""
    folder = Path(folder)
    try:
        manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        intact = manifest["archive_sha256"] == _digest_file(folder / ARCHIVE)
        known = manifest["format"] == FORMAT and manifest["tables"] and manifest["schema_sha256"] and manifest["server_version"]
    except (OSError, ValueError, KeyError, TypeError):
        raise RecoveryError("The backup folder is incomplete or unreadable") from None
    if not known:
        raise RecoveryError("This backup format is not supported")
    if not intact:
        raise RecoveryError("The archive is damaged or was changed")
    with open(folder / ARCHIVE, "rb") as archive:
        _tool("pg_restore", "--list", bin_dir=bin_dir, stdin=archive, stdout=subprocess.DEVNULL)
    return manifest


def restore(folder, *, keep_links=False, bin_dir=None):
    """Load a backup into this empty database, prove it matches, then make it safe to use.

    Only restore folders you made: an archive can contain any SQL.
    """
    manifest = verify(folder, bin_dir=bin_dir)
    with connection.cursor() as cursor:
        if _tables(cursor):
            raise RecoveryError("The database is not empty; restore only into a new one")
        cursor.execute("SELECT current_setting('server_version_num')::int")
        server = cursor.fetchone()[0]
    if server // 10000 != manifest["server_version"] // 10000:
        raise RecoveryError(f"This backup needs PostgreSQL {manifest['server_version'] // 10000}; restore it there, then upgrade")
    _require_matching_tools(server, "pg_restore", bin_dir=bin_dir)
    connection.close()
    with open(Path(folder) / ARCHIVE, "rb") as archive:
        _tool("pg_restore", "--no-owner", "--no-privileges", "--exit-on-error", "--single-transaction",
              f"--dbname={connection.settings_dict['NAME']}", bin_dir=bin_dir, stdin=archive, stdout=subprocess.DEVNULL)
    with transaction.atomic(durable=True), connection.cursor() as cursor:
        found = describe(cursor)
        wrong = sorted(name for name in manifest["tables"].keys() | found["tables"].keys()
                       if manifest["tables"].get(name) != found["tables"].get(name))
        if wrong or found["schema_sha256"] != manifest["schema_sha256"]:
            raise RecoveryError("The restored database does not match its backup; do not use it. Differs: "
                                + (", ".join(wrong) or "structure"))
        return _make_safe(keep_links)


def _make_safe(keep_links):
    """Undo what an older copy would wrongly bring back: ended sessions, revoked links and stale leases."""
    from plane.db.models import Session

    from .models import OutboxDelivery, RateWindow
    result = {"sessions_ended": Session.objects.all().delete()[0], "links_disabled": 0}
    RateWindow.objects.all().delete()
    result["deliveries_requeued"] = OutboxDelivery.objects.filter(status=OutboxDelivery.Status.LEASED).update(
        status=OutboxDelivery.Status.PENDING, lease_token=None, lease_expires_at=None)
    if apps.is_installed("work_identity") and not keep_links:
        from work_identity.models import IdentityAssociation
        result["links_disabled"] = IdentityAssociation.objects.filter(enabled=True).update(enabled=False)
    return result
