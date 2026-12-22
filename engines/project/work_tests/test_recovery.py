# SPDX-License-Identifier: AGPL-3.0-only
"""Back up a populated Work database, restore it into a new one, and use it. Synthetic data only.

The tools must be the server's major version. container_pg_tools.sh makes a WORK_PG_BIN directory
that runs the ones inside the database container.
"""
import json
import os
import stat
import threading
from datetime import date
from io import StringIO
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, connections, transaction
from django.test import Client
from plane.db.models import Issue, Project, ProjectMember, Session, State, User, Workspace, WorkspaceMember
from work_core import limits
from work_core.personal import ensure_personal_space, spaces
from work_core.service import agenda, capture, edit, inbox_page, promote, read, CaptureConflict
from work_identity import admission
from work_identity.association import associated_user_id
from work_identity.models import IdentityAssociation
from work_ledger import outbox, recovery, retention
from work_ledger.models import CaptureReceipt, OutboxDelivery, RateWindow, WorkEvent

pytestmark = pytest.mark.django_db(transaction=True)
BIN = os.environ.get("WORK_PG_BIN")
ISSUER = "https://identity.example.invalid/realms/personal"


@pytest.fixture
def new_database():
    """Switch Work to an empty database, and always switch back and remove it."""
    names, original = [], connection.settings_dict["NAME"]

    def admin(sql):
        with connection.cursor() as cursor:
            cursor.execute(sql)

    def switch(name):
        connections.close_all()
        connection.settings_dict["NAME"] = name

    def create():
        switch(original)
        name = f"work_restore_{uuid4().hex[:12]}"
        admin(f'CREATE DATABASE "{name}" TEMPLATE template0')
        names.append(name)
        switch(name)
    yield create
    switch(original)
    for name in names:
        admin(f'DROP DATABASE "{name}" WITH (FORCE)')


class Family:
    def __init__(self):
        self.ana, self.ben = (User.objects.create(username=name, email=f"{name}@example.invalid") for name in ("ana", "ben"))
        for number, user in enumerate((self.ana, self.ben)):
            admission.admit(user.pk, ISSUER, f"subject-{number}")
        workspace = Workspace.objects.create(name="Family", slug=f"family-{uuid4().hex}", owner=self.ana)
        self.home = Project.objects.create(name="Home", identifier="HOME", workspace=workspace, network=0)
        State.objects.create(project=self.home, name="Todo", color="#60646C", default=True, group="unstarted")
        for user in (self.ana, self.ben):
            WorkspaceMember.objects.create(workspace=workspace, member=user, role=20)
            ProjectMember.objects.create(project=self.home, member=user, role=20)
        space = ensure_personal_space(self.ana)
        self.inbox = (self.ana, space.workspace_id, space.inbox_id)
        self.shared = (self.ana, workspace.pk, self.home.pk)
        self.tokens = {name: uuid4() for name in ("private", "moved", "deleted")}
        self.private = capture(*self.inbox, self.tokens["private"], "Überraschung 🎁 'quoted'", due_date=date(2020, 1, 1))
        moved = capture(*self.inbox, self.tokens["moved"], "Book flights")
        self.moved = promote(*self.inbox, moved.id, target_project_id=self.home.pk, target_workspace_id=workspace.pk,
                             expected_version=moved.version, acknowledge_audience=True)
        gone = capture(*self.inbox, self.tokens["deleted"], "Gone")
        Issue.objects.filter(pk=gone.id).delete(soft=False)
        first = outbox.claim(limit=1)[0]
        outbox.acknowledge(first.event_id, first.lease_token)
        self.leased = outbox.claim(limit=1)[0]
        Client().force_login(self.ana)
        limits.hit("read", self.ana.pk)


@pytest.fixture
def home(settings):
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = settings.WORK_IDENTITY_FIXTURE_ENABLED = True
    return Family()


def test_restored_copy_is_complete_and_works(home, tmp_path, new_database):
    before = {model: list(model.objects.order_by("pk").values()) for model in (WorkEvent, CaptureReceipt)}
    manifest = recovery.create(tmp_path / "backup", bin_dir=BIN)
    assert manifest["tables"]["issues"]["rows"] == 2 and manifest["tables"]["work_ledger_workevent"]["rows"] == 4
    new_database()
    result = recovery.restore(tmp_path / "backup", bin_dir=BIN)
    assert result == {"sessions_ended": 1, "links_disabled": 2, "deliveries_requeued": 1}
    assert before == {model: list(model.objects.order_by("pk").values()) for model in before}
    # Items, private inbox, shared project and agenda.
    assert inbox_page(*home.inbox) == ((home.private,), None) and read(*home.shared, home.moved.id) == home.moved
    assert [space.personal for space in spaces(home.ana)] == [True, False]
    assert agenda(home.ana, timezone_name="UTC").overdue == (home.private,)
    with pytest.raises(PermissionDenied):
        inbox_page(home.ben, *home.inbox[1:])
    # Old capture requests still cannot make duplicates or bring back a deleted item.
    assert capture(*home.inbox, home.tokens["private"], "Überraschung 🎁 'quoted'", due_date=date(2020, 1, 1)) == home.private
    for name, title in (("moved", "Book flights"), ("deleted", "Gone")):
        with pytest.raises(CaptureConflict):
            capture(*home.inbox, home.tokens[name], title)
    assert Issue.objects.count() == 2
    # Numbering, versions, events and the append-only rule carry on.
    last = WorkEvent.objects.order_by("-id").first().id
    edited = edit(*home.inbox, home.private.id, expected_version=home.private.version, title="Edited")
    assert edited.version > home.private.version and WorkEvent.objects.order_by("-id").first().id == last + 1
    new = capture(*home.shared, uuid4(), "After restore")
    assert Issue.objects.get(pk=new.id).sequence_id == Issue.objects.get(pk=home.moved.id).sequence_id + 1
    with pytest.raises(IntegrityError), transaction.atomic():
        WorkEvent.objects.update(kind="item.edited")
    assert retention.forget_actor(home.ana.pk, apply=True) == 6


def test_restore_does_not_revive_ended_access(home, tmp_path, new_database):
    recovery.create(tmp_path / "backup", bin_dir=BIN)
    admission.revoke(home.ben.pk)
    new_database()
    recovery.restore(tmp_path / "backup", bin_dir=BIN)
    assert not Session.objects.exists() and not RateWindow.objects.exists()
    assert not OutboxDelivery.objects.filter(status="leased").exists()
    with pytest.raises(outbox.LeaseLost):
        outbox.acknowledge(home.leased.event_id, home.leased.lease_token)
    assert {associated_user_id(ISSUER, f"subject-{number}") for number in range(2)} == {None}
    admission.admit(home.ana.pk, ISSUER, "subject-0")
    assert associated_user_id(ISSUER, "subject-0") == home.ana.pk and associated_user_id(ISSUER, "subject-1") is None
    # Keeping links is possible, but then Ben's revoked link is live again. That is why it is not the default.
    new_database()
    assert recovery.restore(tmp_path / "backup", keep_links=True, bin_dir=BIN)["links_disabled"] == 0
    assert associated_user_id(ISSUER, "subject-1") == home.ben.pk and not Session.objects.exists()


def test_changes_during_the_backup_are_left_out_consistently(home, tmp_path, new_database, monkeypatch):
    run = recovery._tool

    def write_first(name, *args, **kwargs):
        def write():
            try:
                capture(*home.inbox, uuid4(), "Too late")
            finally:
                connections.close_all()
        if name == "pg_dump" and "--version" not in args:
            thread = threading.Thread(target=write)
            thread.start()
            thread.join(timeout=20)
        return run(name, *args, **kwargs)
    monkeypatch.setattr(recovery, "_tool", write_first)
    manifest = recovery.create(tmp_path / "backup", bin_dir=BIN)
    assert Issue.objects.count() == 3 and manifest["tables"]["issues"]["rows"] == 2
    new_database()
    recovery.restore(tmp_path / "backup", bin_dir=BIN)
    assert Issue.objects.count() == 2


def test_backup_folder_is_private_and_never_overwritten(home, tmp_path):
    recovery.create(tmp_path / "backup", bin_dir=BIN)
    modes = {path.name: stat.S_IMODE(path.stat().st_mode) for path in (tmp_path / "backup", *(tmp_path / "backup").iterdir())}
    assert modes == {"backup": 0o700, "work.dump": 0o600, "manifest.json": 0o600}
    text = (tmp_path / "backup/manifest.json").read_text()
    assert "flights" not in text and "example.invalid" not in text and str(home.ana.pk) not in text
    with pytest.raises(recovery.RecoveryError, match="already exists"):
        recovery.create(tmp_path / "backup", bin_dir=BIN)
    with pytest.raises(recovery.RecoveryError, match="Cannot run pg_dump"):
        recovery.create(tmp_path / "other", bin_dir=tmp_path)
    assert not (tmp_path / "other").exists()


def test_damaged_or_foreign_folders_are_refused_before_anything_is_loaded(home, tmp_path, new_database):
    folder = tmp_path / "backup"
    recovery.create(folder, bin_dir=BIN)
    archive, manifest = (folder / "work.dump").read_bytes(), (folder / "manifest.json").read_text()
    changed = bytearray(archive)
    changed[len(changed) // 2] ^= 1
    new_database()
    for name, content in (("work.dump", bytes(changed)), ("work.dump", archive[:-100]), ("manifest.json", b"{}"),
                          ("manifest.json", b"not json"), ("manifest.json", manifest.replace('"format": 1', '"format": 2').encode())):
        (folder / name).write_bytes(content)
        for action in (recovery.verify, recovery.restore):
            with pytest.raises(recovery.RecoveryError):
                action(folder, bin_dir=BIN)
        (folder / "work.dump").write_bytes(archive)
        (folder / "manifest.json").write_text(manifest)
    with connection.cursor() as cursor:
        assert recovery._tables(cursor) == []
    assert recovery.verify(folder, bin_dir=BIN)["format"] == 1


@pytest.mark.parametrize("change", ["row", "count", "structure"])
def test_a_restore_that_does_not_match_is_reported(home, tmp_path, new_database, change):
    folder = tmp_path / "backup"
    recovery.create(folder, bin_dir=BIN)
    manifest = json.loads((folder / "manifest.json").read_text())
    if change == "structure":
        manifest["schema_sha256"] = "0" * 64
    else:
        manifest["tables"]["issues"].update({"sha256": "0" * 64} if change == "row" else {"rows": 9})
    (folder / "manifest.json").write_text(json.dumps(manifest))
    new_database()
    with pytest.raises(recovery.RecoveryError, match="do not use it. Differs: " + ("structure" if change == "structure" else "issues")):
        recovery.restore(folder, bin_dir=BIN)


def fake_tools(folder, version):
    folder.mkdir()
    for name in ("pg_dump", "pg_restore"):
        (folder / name).write_text(f'#!/bin/sh\necho "{name} (PostgreSQL) {version}"\n')
        (folder / name).chmod(0o700)
    return folder


@pytest.mark.parametrize("version", ["15.9", "17.2", "18.4 (Ubuntu 18.4-1)", "nonsense"])
def test_other_tool_versions_are_refused_before_a_backup_exists(home, tmp_path, version):
    with pytest.raises(recovery.RecoveryError, match="must be version 16"):
        recovery.create(tmp_path / "backup", bin_dir=fake_tools(tmp_path / "tools", version))
    assert [path.name for path in tmp_path.iterdir()] == ["tools"]


def test_restore_needs_the_same_server_version_and_tools(home, tmp_path, new_database):
    folder = tmp_path / "backup"
    recovery.create(folder, bin_dir=BIN)
    text = (folder / "manifest.json").read_text()
    new_database()
    with pytest.raises(recovery.RecoveryError, match="must be version 16"):
        recovery.restore(folder, bin_dir=fake_tools(tmp_path / "tools", "18.4"))
    manifest = {**json.loads(text), "server_version": 150009}
    (folder / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(recovery.RecoveryError, match="needs PostgreSQL 15"):
        recovery.restore(folder, bin_dir=BIN)
    with connection.cursor() as cursor:
        assert recovery._tables(cursor) == []


def test_restore_never_touches_a_database_in_use(home, tmp_path):
    recovery.create(tmp_path / "backup", bin_dir=BIN)
    with pytest.raises(recovery.RecoveryError, match="not empty"):
        recovery.restore(tmp_path / "backup", bin_dir=BIN)
    assert Session.objects.count() == 1 and IdentityAssociation.objects.filter(enabled=True).count() == 2


def test_command(home, tmp_path, new_database, settings):
    def run(*args):
        out = StringIO()
        call_command("work_backup", *args, *(["--pg-bin", BIN] if BIN else []), stdout=out)
        return out.getvalue()
    folder = str(tmp_path / "backup")
    assert "created" in run("create", folder) and "intact" in run("verify", folder)
    with pytest.raises(CommandError, match="not empty"):
        run("restore", folder)
    new_database()
    assert "restored and matched" in run("restore", folder)
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = False
    with pytest.raises(CommandError, match="disabled"):
        run("verify", folder)
