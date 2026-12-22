# SPDX-License-Identifier: AGPL-3.0-only
"""Read and edit an item's text without losing, exposing or running any of it."""
from uuid import uuid4

import pytest
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from plane.db.models import Issue, Project, ProjectMember, State, User, Workspace, WorkspaceMember
from rest_framework.test import APIClient
from work_core.service import EditConflict, ItemText, TextNotEditable, capture, edit, read_text
from work_core.task_files import read_folder
from work_core.task_import import import_plan
from work_core.text import MAX_BYTES
from work_ledger.models import WorkEvent

NASTY = "  # Plan\r\n<script>alert(1)</script> &amp; </pre> \"q\" é 🎁\n\n"


@pytest.fixture
def scope(settings, db):
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = True
    owner = User.objects.create(email="owner@example.invalid", username="owner")
    workspace = Workspace.objects.create(name="Family", slug="item-text", owner=owner)
    WorkspaceMember.objects.create(workspace=workspace, member=owner, role=20)
    project = Project.objects.create(name="Inbox", identifier="INBOX", workspace=workspace, network=0)
    ProjectMember.objects.create(project=project, member=owner, role=20)
    State.objects.create(project=project, name="Todo", color="#60646C", default=True, group="unstarted")
    return owner, workspace.pk, project.pk


@pytest.fixture
def item(scope):
    return capture(*scope, uuid4(), "Plan dinner")


def test_text_is_kept_exactly_and_stored_inert(scope, item):
    assert read_text(*scope, item.id) == ItemText(item.id, "", "markdown", item.version)
    assert edit(*scope, item.id, expected_version=item.version, text="") == item
    saved = edit(*scope, item.id, expected_version=item.version, text=NASTY)
    assert read_text(*scope, item.id) == ItemText(item.id, NASTY, "markdown", saved.version)
    assert saved.version > item.version and saved.title == "Plan dinner"
    assert "<script" not in Issue.objects.get(pk=item.id).description_html
    event = WorkEvent.objects.get(kind="item.edited")
    assert event.changed_fields == ["text"] and "alert" not in str(WorkEvent.objects.values().get(pk=event.pk))
    # The same text again is not a change.
    assert edit(*scope, item.id, expected_version=saved.version, text=NASTY) == saved
    cleared = edit(*scope, item.id, expected_version=saved.version, text="")
    assert read_text(*scope, item.id).text == "" and cleared.version > saved.version
    assert edit(*scope, item.id, expected_version=cleared.version, text="") == cleared


def test_a_stale_edit_never_replaces_text(scope, item):
    edit(*scope, item.id, expected_version=item.version, text="First")
    with pytest.raises(EditConflict):
        edit(*scope, item.id, expected_version=item.version, text="Second")
    assert read_text(*scope, item.id).text == "First"


@pytest.mark.parametrize("text", [None, 1, b"x", "a\0b", "\ud800", "é" * (MAX_BYTES // 2) + "x"])
def test_bad_text_changes_nothing(scope, item, text):
    with pytest.raises(ValidationError):
        edit(*scope, item.id, expected_version=item.version, title="Renamed", text=text)
    row = Issue.objects.get(pk=item.id)
    assert (row.name, row.updated_at) == ("Plan dinner", item.version)


def test_the_largest_allowed_text_fits(scope, item):
    edit(*scope, item.id, expected_version=item.version, text="<" * MAX_BYTES)
    assert read_text(*scope, item.id).text == "<" * MAX_BYTES


def test_formatted_text_can_be_read_but_not_flattened(scope, item):
    body = "<p>Buy <b>milk</b> &amp; eggs</p>"
    Issue.objects.filter(pk=item.id).update(description_html=body)
    found = read_text(*scope, item.id)
    assert (found.text, found.format) == ("Buy milk & eggs", "plain")
    with pytest.raises(TextNotEditable):
        edit(*scope, item.id, expected_version=item.version, text="Gone")
    assert Issue.objects.get(pk=item.id).description_html == body
    assert edit(*scope, item.id, expected_version=item.version, title="Shop").title == "Shop"


def test_text_needs_the_same_access_as_the_item(scope, item, settings):
    owner, workspace, project = scope
    other = User.objects.create(email="other@example.invalid", username="other")
    WorkspaceMember.objects.create(workspace_id=workspace, member=other, role=20)
    with pytest.raises(PermissionDenied):
        read_text(other, workspace, project, item.id)
    second = Project.objects.create(name="Second", identifier="SECOND", workspace_id=workspace, network=0)
    ProjectMember.objects.create(project=second, member=owner, role=20)
    with pytest.raises(ObjectDoesNotExist):
        read_text(owner, workspace, second.pk, item.id)
    Issue.objects.get(pk=item.id).delete()
    with pytest.raises(ObjectDoesNotExist):
        read_text(*scope, item.id)
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = False
    with pytest.raises(PermissionDenied):
        read_text(*scope, item.id)


def test_http(scope, item):
    owner, workspace, project = scope
    client = APIClient()
    base = f"/fixture/v1/workspaces/{workspace}/projects/{project}/items/"
    url = f"{base}{item.id}/"
    assert client.get(url + "text/").status_code == 401
    client.force_authenticate(owner)
    saved = client.patch(url, {"expected_version": item.version.isoformat(), "text": NASTY}, format="json")
    assert saved.status_code == 200 and "text" not in saved.json()
    found = client.get(url + "text/")
    assert found.json() == {"id": str(item.id), "text": NASTY, "format": "markdown", "version": saved.json()["version"]}
    assert found["Content-Type"] == "application/json" and found["Cache-Control"] == "no-store"
    assert "alert" not in client.get(base).content.decode() + client.get(url).content.decode()
    version = saved.json()["version"]
    for text in (None, "a\0b", "x" * (MAX_BYTES + 1), ["x"]):
        assert client.patch(url, {"expected_version": version, "text": text}, format="json").status_code == 400
    assert client.get(url + "text/?x=1").status_code == 400
    assert client.get(f"{base}{uuid4()}/text/").status_code == 404
    Issue.objects.filter(pk=item.id).update(description_html="<p><b>x</b></p>")
    refused = client.patch(url, {"expected_version": version, "text": "y"}, format="json")
    assert refused.status_code == 409 and refused.json() == {"error": "text_not_editable"}


def test_an_imported_task_can_be_read_and_edited_and_is_then_left_alone(scope, tmp_path):
    owner, workspace, _ = scope
    folder = tmp_path / "tasks/Alpha"
    folder.mkdir(parents=True)
    (folder / "INDEX.md").write_text("Last issued ID: ALP-001\n")
    task = folder / "ALP-001-one.md"
    task.write_bytes(b"# ALP-001 \xe2\x80\x94 One\r\nStatus: ready\r\n<b>\r\n")
    import_plan(owner, workspace, read_folder(tmp_path / "tasks"))
    row = Issue.objects.get(external_id="ALP-001")
    found = read_text(owner, workspace, row.project_id, row.pk)
    assert found.text.encode() == task.read_bytes()
    edit(owner, workspace, row.project_id, row.pk, expected_version=found.version, text=found.text + "Done in Work\n")
    task.write_text("# ALP-001 — One\nStatus: blocked\n")
    assert import_plan(owner, workspace, read_folder(tmp_path / "tasks")).kept == ["ALP-001"]
    assert read_text(owner, workspace, row.project_id, row.pk).text.endswith("Done in Work\n")
