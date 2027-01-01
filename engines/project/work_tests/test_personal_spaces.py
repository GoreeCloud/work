# SPDX-License-Identifier: AGPL-3.0-only
"""Personal spaces, moves between workspaces, the combined agenda and request limits. Synthetic data only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone as utc_zone
from io import StringIO
from threading import Barrier
from uuid import uuid4

import pytest
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.test import Client, RequestFactory
from django.utils import timezone
from freezegun import freeze_time
from plane.bgtasks.deletion_task import soft_delete_related_objects
from plane.db.models import (Issue, IssueLabel, IssueSequence, Label, Project, ProjectMember, State, User, Workspace,
                             WorkspaceMember)
from rest_framework.test import APIClient
from work_core import limits
from work_core.personal import ensure_personal_space, spaces
from work_core.service import (agenda, capture, inbox_page, promote, read, AudienceConfirmationRequired,
                               CaptureConflict)
from work_ledger.models import PersonalSpace, RateWindow, WorkEvent

pytestmark = pytest.mark.django_db
NOW = datetime(2026, 12, 22, 18, 0, tzinfo=utc_zone.utc)


@pytest.fixture(autouse=True)
def gate(settings):
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = settings.WORK_IDENTITY_FIXTURE_ENABLED = True


def person(name):
    return User.objects.create(username=name, email=f"{name}@example.invalid")


def family(*members, network=0):
    workspace = Workspace.objects.create(name="Family", slug=f"family-{uuid4().hex}", owner=members[0])
    project = Project.objects.create(name="Home", identifier="HOME", workspace=workspace, network=network)
    State.objects.create(project=project, name="Todo", color="#60646C", default=True, group="unstarted")
    for member in members:
        WorkspaceMember.objects.create(workspace=workspace, member=member, role=20)
        ProjectMember.objects.create(project=project, member=member, role=20)
    return project


def inbox(user):
    space = ensure_personal_space(user)
    return user, space.workspace_id, space.inbox_id


# Personal space

def test_each_person_gets_one_working_private_inbox(gate):
    ana, ben = person("ana"), person("ben")
    space = ensure_personal_space(ana)
    assert ensure_personal_space(ana) == space and PersonalSpace.objects.count() == 1
    assert Workspace.objects.count() == Project.objects.count() == 1
    assert space.inbox.network == 0 and space.workspace.owner == ana == space.workspace.created_by
    assert str(ana.pk) not in space.workspace.slug and ana.pk.hex not in space.workspace.slug and "ana" not in space.workspace.slug
    groups = list(State.objects.filter(project=space.inbox).values_list("group", flat=True))
    assert groups == ["backlog", "unstarted", "started", "completed", "cancelled"]
    item = capture(*inbox(ana), uuid4(), "Private thought")
    assert inbox_page(*inbox(ana)) == ((item,), None) and inbox_page(*inbox(ben)) == ((), None)
    with pytest.raises(PermissionDenied):
        inbox_page(ben, space.workspace_id, space.inbox_id)


def test_membership_rows_cannot_open_someone_elses_space():
    ana, ben = person("ana"), person("ben")
    user, workspace, project = inbox(ana)
    item = capture(user, workspace, project, uuid4(), "Private", due_date=date(2026, 12, 22))
    WorkspaceMember.objects.create(workspace_id=workspace, member=ben, role=20)
    ProjectMember.objects.create(project_id=project, member=ben, role=20)
    for attempt in (lambda: inbox_page(ben, workspace, project), lambda: read(ben, workspace, project, item.id),
                    lambda: capture(ben, workspace, project, uuid4(), "Intruder"),
                    lambda: agenda(ben, workspace, timezone_name="UTC")):
        with pytest.raises(PermissionDenied):
            attempt()
    with freeze_time(NOW):
        assert agenda(ben, timezone_name="UTC").due_today == () and spaces(ben) == ()
        assert agenda(ana, timezone_name="UTC").due_today == (item,)


def test_deleted_space_is_not_silently_replaced():
    ana = person("ana")
    space = ensure_personal_space(ana)
    Workspace.objects.filter(pk=space.workspace_id).update(deleted_at=timezone.now())
    assert ensure_personal_space(ana) == space and Workspace.all_objects.count() == 1
    assert spaces(ana) == ()


# A way back after a deletion

def delete(thing, when=NOW):
    """What the engine does: the row itself at once, everything inside it from its background worker."""
    with freeze_time(when, tick=True):
        thing.delete()
        soft_delete_related_objects("db", thing._meta.model_name, thing.pk)


def command(action, user, *more, when=NOW + timedelta(minutes=11)):
    out = StringIO()
    with freeze_time(when):
        call_command("work_personal_space", action, "--user", str(user.pk), *more, stdout=out)
    return dict(line.split("=", 1) for line in out.getvalue().split())


def rows(workspace):
    """Everything in a workspace that a person could notice, without the times the engine keeps changing."""
    kept = {}
    for model in (Workspace, WorkspaceMember, Project, ProjectMember, State, Issue, IssueLabel, IssueSequence, Label):
        where = {"pk" if model is Workspace else "workspace_id": workspace}
        for row in model._base_manager.filter(**where).values():
            kept[model.__name__, row.pop("id")] = {name: value for name, value in row.items() if name != "updated_at"}
    return kept


def filled(user):
    """A space with two items, a label, and one item its owner deleted on purpose."""
    user, workspace, project = inbox(user)
    kept, child, unwanted = (capture(user, workspace, project, uuid4(), title) for title in ("Kept", "Child", "Unwanted"))
    Issue.objects.filter(pk=child.id).update(parent_id=kept.id)
    label = Label.objects.create(name="Home", project_id=project, workspace_id=workspace)
    IssueLabel.objects.create(issue_id=kept.id, label=label, project_id=project, workspace_id=workspace)
    delete(Issue.objects.get(pk=unwanted.id), NOW - timedelta(days=1))
    return user, workspace, project


def test_restoring_brings_back_exactly_what_was_deleted_with_the_space():
    ana, workspace, project = filled(person("ana"))
    ben, other, _ = filled(person("ben"))
    before, neighbour = rows(workspace), rows(other)
    delete(Workspace.objects.get(pk=workspace))
    assert spaces(ana) == () and ensure_personal_space(ana).workspace_id == workspace
    shown = command("status", ana)
    assert (shown["state"], shown["items"]) == ("deleted", "2")
    assert shown["gone_for_good_at"].startswith("2027-02-20T18:00")
    assert command("restore", ana) == {"mode": "dry-run", **shown} and spaces(ana) == ()
    assert command("restore", ana, "--apply") == {"mode": "apply", "items_restored": "2", "state": "ready"}
    assert rows(workspace) == before and rows(other) == neighbour
    assert sorted(item.title for item in inbox_page(ana, workspace, project)[0]) == ["Child", "Kept"]
    assert [space.personal for space in spaces(ana)] == [True]
    with pytest.raises(PermissionDenied):
        inbox_page(ben, workspace, project)
    # It can be deleted and restored again.
    delete(Workspace.objects.get(pk=workspace), NOW + timedelta(days=1))
    command("restore", ana, "--apply", when=NOW + timedelta(days=2))
    assert rows(workspace) == before


@pytest.mark.parametrize("workspace_too", [False, True])
def test_restoring_an_inbox_that_was_deleted_by_itself(workspace_too):
    ana, workspace, project = filled(person("ana"))
    before = rows(workspace)
    delete(Project.objects.get(pk=project), NOW - timedelta(hours=1))
    if workspace_too:
        delete(Workspace.objects.get(pk=workspace))
    shown = command("status", ana)
    assert (shown["state"], shown["items"]) == ("deleted" if workspace_too else "inbox_deleted", "2")
    assert shown["gone_for_good_at"].startswith("2027-02-20T17:00")
    assert command("restore", ana, "--apply")["items_restored"] == "2" and rows(workspace) == before


@pytest.mark.parametrize("only_inbox", [False, True])
def test_replacing_gives_an_empty_space_and_leaves_the_old_one_deleted(only_inbox):
    ana, workspace, project = filled(person("ana"))
    delete(Project.objects.get(pk=project) if only_inbox else Workspace.objects.get(pk=workspace))
    assert command("replace", ana)["mode"] == "dry-run" and spaces(ana) == ()
    assert command("replace", ana, "--apply") == {"mode": "apply", "items_left_deleted": "2", "state": "ready"}
    user, new, new_inbox = inbox(ana)
    assert (new == workspace) is only_inbox and new_inbox != project and PersonalSpace.objects.count() == 1
    assert inbox_page(user, new, new_inbox) == ((), None) and len(spaces(ana)) == 1
    assert capture(user, new, new_inbox, uuid4(), "Fresh start").title == "Fresh start"
    assert not Issue.objects.filter(project_id=project).exists()
    with pytest.raises(PermissionDenied):
        inbox_page(user, workspace, project)


def test_nothing_changes_when_restoring_or_replacing_is_not_possible(settings):
    ana, newcomer = person("ana"), person("newcomer")
    _, workspace, project = filled(ana)
    for action in ("restore", "replace"):
        for user in (newcomer, ana):
            with pytest.raises(CommandError, match="no personal space" if user is newcomer else "not deleted"):
                command(action, user, "--apply")
    assert command("status", newcomer) == {"state": "none"} and command("status", ana) == {"state": "ready"}
    # The owner's own membership was removed on purpose before: restoring would not help, so it is refused whole.
    ProjectMember.objects.filter(project_id=project).update(deleted_at=NOW - timedelta(days=2))
    delete(Workspace.objects.get(pk=workspace))
    before = rows(workspace)
    with pytest.raises(CommandError, match="nothing was changed"):
        command("restore", ana, "--apply")
    with pytest.raises(CommandError, match="ten minutes"):
        command("replace", ana, "--apply", when=NOW + timedelta(minutes=9))
    with pytest.raises(CommandError, match="No such account"):
        call_command("work_personal_space", "status", "--user", str(uuid4()))
    User.objects.filter(pk=ana.pk).update(is_active=False)
    with pytest.raises(CommandError, match="Active human account"):
        command("replace", ana, "--apply")
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = False
    with pytest.raises(CommandError, match="disabled"):
        command("status", ana)
    assert rows(workspace) == before


def test_once_the_engine_removed_a_space_for_good_the_next_sign_in_makes_a_new_one():
    ana, workspace, _ = filled(person("ana"))
    delete(Workspace.objects.get(pk=workspace))
    Workspace.all_objects.filter(pk=workspace).delete()  # What the engine's clean-up does after 60 days.
    assert command("status", ana) == {"state": "none"}
    assert ensure_personal_space(ana).workspace_id != workspace and len(spaces(ana)) == 1


@pytest.mark.parametrize("change", [{"is_active": False}, {"is_bot": True}])
def test_only_active_people_get_a_space(change, settings):
    user = person("ana")
    User.objects.filter(pk=user.pk).update(**change)
    with pytest.raises(PermissionDenied):
        ensure_personal_space(user)
    other = person("ben")
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = False
    for attempt in (ensure_personal_space, spaces):
        with pytest.raises(PermissionDenied):
            attempt(other)
    assert not Workspace.objects.exists()


def together(count, job):
    gate = Barrier(count)

    def run():
        try:
            gate.wait(timeout=5)
            return job()
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=count) as pool:
        return [future.result(timeout=20) for future in [pool.submit(run) for _ in range(count)]]


@pytest.mark.django_db(transaction=True)
def test_simultaneous_first_sign_ins_create_one_space():
    ana = person("ana")
    found = together(4, lambda: ensure_personal_space(ana).workspace_id)
    assert len(set(found)) == 1 and Workspace.objects.count() == Project.objects.count() == 1


def test_spaces_lists_only_usable_places_personal_first():
    ana, ben = person("ana"), person("ben")
    home, other = family(ana, ben), family(ben)
    space = ensure_personal_space(ana)
    listed = spaces(ana)
    assert [(entry.id, entry.name, entry.personal) for entry in listed] == [
        (space.workspace_id, "Personal", True), (home.workspace_id, "Family", False)]
    assert [(project.id, project.inbox) for entry in listed for project in entry.projects] == [
        (space.inbox_id, True), (home.pk, False)]
    assert other.workspace_id not in {entry.id for entry in listed}
    ProjectMember.objects.filter(project=home, member=ana).update(role=5)
    assert [entry.personal for entry in spaces(ana)] == [True]
    ProjectMember.objects.filter(project=home, member=ana).update(role=20)
    WorkspaceMember.objects.filter(workspace=home.workspace, member=ana).update(is_active=False)
    assert [entry.personal for entry in spaces(ana)] == [True]


# From a personal inbox to a shared project and back

def test_move_from_personal_inbox_to_family_project():
    ana, ben = person("ana"), person("ben")
    home, token = family(ana, ben), uuid4()
    item = capture(*inbox(ana), token, "Book flights", priority="high")
    move = {"target_project_id": home.pk, "target_workspace_id": home.workspace_id, "expected_version": item.version}
    with pytest.raises(PermissionDenied):
        promote(*inbox(ana), item.id, **{**move, "target_workspace_id": None})
    with pytest.raises(AudienceConfirmationRequired):
        promote(*inbox(ana), item.id, **move)
    moved = promote(*inbox(ana), item.id, **move, acknowledge_audience=True)
    assert (moved.id, moved.workspace_id, moved.project_id) == (item.id, home.workspace_id, home.pk)
    assert promote(*inbox(ana), item.id, **move, acknowledge_audience=True) == moved
    assert read(ben, home.workspace_id, home.pk, item.id) == moved and Issue.objects.count() == 1
    row = Issue.objects.get()
    assert row.workspace_id == home.workspace_id == row.state.workspace_id and row.created_by_id == ana.pk
    event = WorkEvent.objects.get(kind="item.promoted")
    personal = PersonalSpace.objects.get(user=ana)
    assert (event.source_workspace_id, event.source_project_id) == (personal.workspace_id, personal.inbox_id)
    assert (event.workspace_id, event.project_id) == (home.workspace_id, home.pk)
    with pytest.raises(ObjectDoesNotExist):
        read(*inbox(ana), item.id)
    with pytest.raises(CaptureConflict):
        capture(*inbox(ana), token, "Book flights", priority="high")
    # Taking it back narrows who can see it, so it needs no confirmation.
    back = promote(ana, home.workspace_id, home.pk, item.id, target_project_id=personal.inbox_id,
                   target_workspace_id=personal.workspace_id, expected_version=moved.version)
    assert back.id == item.id and back.workspace_id == personal.workspace_id
    with pytest.raises(ObjectDoesNotExist):
        read(ben, home.workspace_id, home.pk, item.id)


def test_nobody_can_move_items_into_or_out_of_another_persons_space():
    ana, ben = person("ana"), person("ben")
    home = family(ana, ben)
    _, workspace, project = inbox(ana)
    WorkspaceMember.objects.create(workspace_id=workspace, member=ben, role=20)
    ProjectMember.objects.create(project_id=project, member=ben, role=20)
    private, shared = capture(*inbox(ana), uuid4(), "Private"), capture(ben, home.workspace_id, home.pk, uuid4(), "Shared")
    # A stray membership row must not hide that sharing this item would reveal it to Ben.
    with pytest.raises(AudienceConfirmationRequired):
        promote(*inbox(ana), private.id, target_project_id=home.pk, target_workspace_id=home.workspace_id,
                expected_version=private.version)
    with pytest.raises(PermissionDenied):
        promote(ben, workspace, project, private.id, target_project_id=home.pk, target_workspace_id=home.workspace_id,
                expected_version=private.version, acknowledge_audience=True)
    with pytest.raises(PermissionDenied):
        promote(ben, home.workspace_id, home.pk, shared.id, target_project_id=project, target_workspace_id=workspace,
                expected_version=shared.version, acknowledge_audience=True)
    assert read(*inbox(ana), private.id) == private


def test_combined_agenda_covers_personal_and_shared_work():
    ana, ben = person("ana"), person("ben")
    home, hidden = family(ana, ben), family(ben)
    with freeze_time(NOW, tick=True):  # Items created at the same instant have no fixed order.
        today = date(2026, 12, 22)
        mine = capture(*inbox(ana), uuid4(), "Dentist", due_date=today)
        ours = capture(ben, home.workspace_id, home.pk, uuid4(), "Dinner", due_date=today)
        capture(ben, hidden.workspace_id, hidden.pk, uuid4(), "Gift for Ana", due_date=today)
        capture(*inbox(ben), uuid4(), "Ben only", due_date=today)
        assert agenda(ana, timezone_name="UTC").due_today == (mine, ours)
        assert agenda(ana, home.workspace_id, timezone_name="UTC").due_today == (ours,)
        WorkspaceMember.objects.filter(workspace=home.workspace, member=ana).update(is_active=False)
        assert agenda(ana, timezone_name="UTC").due_today == (mine,)


# Request limits

def request(address="203.0.113.7", forwarded=None):
    extra = {"HTTP_X_FORWARDED_FOR": forwarded} if forwarded else {}
    return RequestFactory().get("/", REMOTE_ADDR=address, **extra)


def test_forwarded_header_counts_only_from_a_trusted_proxy(settings):
    assert limits.client_address(request(forwarded="198.51.100.1")) == "203.0.113.7"
    settings.WORK_TRUSTED_PROXIES = ["10.0.0.0/8", "::1/128"]
    assert limits.client_address(request("10.0.0.2", "198.51.100.1")) == "198.51.100.1"
    # A visitor can add entries on the left, but the proxy appends the real one on the right.
    assert limits.client_address(request("10.0.0.2", "1.1.1.1, 198.51.100.1, 10.0.0.9")) == "198.51.100.1"
    assert limits.client_address(request("10.0.0.2", "1.1.1.1, garbage")) == "10.0.0.2"
    assert limits.client_address(request("::ffff:10.0.0.2", "198.51.100.1")) == "198.51.100.1"
    same = {limits.client_address(request(address)) for address in ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9")}
    assert same == {"2001:db8:1:2::/64"} and limits.client_address(request("bad")) == "unknown"


def test_limit_resets_and_subjects_and_scopes_are_separate(settings):
    settings.WORK_RATE_LIMITS = {"sign_in": (2, 600), "callback": (2, 600)}
    with freeze_time(NOW + timedelta(seconds=60)) as clock:
        limits.hit("sign_in", "a")
        limits.hit("sign_in", "a")
        with pytest.raises(limits.RateLimited) as limited:
            limits.hit("sign_in", "a")
        assert limited.value.retry_after == 540
        limits.hit("sign_in", "b")
        limits.hit("callback", "a")
        assert all(len(key) == 64 for key in RateWindow.objects.values_list("key", flat=True))
        assert RateWindow.objects.count() == 3
        clock.tick(timedelta(seconds=541))
        limits.hit("sign_in", "a")
        assert RateWindow.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_simultaneous_requests_cannot_exceed_the_limit(settings):
    settings.WORK_RATE_LIMITS = {"write": (5, 3600)}

    def attempt():
        try:
            limits.hit("write", "one")
            return True
        except limits.RateLimited:
            return False
    assert sum(together(12, attempt)) == 5


def test_api_limits_are_per_account_and_per_kind(settings):
    settings.WORK_RATE_LIMITS = {"read": (2, 3600), "write": (1, 3600)}
    ana, ben = person("ana"), person("ben")
    client = APIClient()
    client.force_authenticate(user=ana)
    _, workspace, project = inbox(ana)
    items = f"/fixture/v1/workspaces/{workspace}/projects/{project}/items/"
    assert client.get("/fixture/v1/spaces/").status_code == client.get(items).status_code == 200
    refused = client.get("/fixture/v1/agenda/?timezone=UTC")
    assert (refused.status_code, refused.json()) == (429, {"error": "rate_limited"})
    assert 0 < int(refused["Retry-After"]) <= 3600 and refused["Cache-Control"] == "no-store"
    assert client.post(items, {"capture_token": str(uuid4()), "title": "One"}, format="json").status_code == 200
    assert client.post(items, {"capture_token": str(uuid4()), "title": "Two"}, format="json").status_code == 429
    assert Issue.objects.count() == 1
    client.force_authenticate(user=ben)
    assert client.get("/fixture/v1/spaces/").status_code == 200


def test_sign_in_limit_ignores_a_spoofed_address(settings):
    settings.WORK_RATE_LIMITS = {"sign_in": (2, 3600), "callback": (1, 3600)}
    client = Client()
    codes = [client.post("/fixture/v1/session/sign-in/", secure=True, HTTP_X_FORWARDED_FOR=f"198.51.100.{index}").status_code
             for index in range(3)]
    assert codes == [503, 503, 429]
    assert client.get("/fixture/v1/session/callback/", secure=True).status_code == 503
    assert client.get("/fixture/v1/session/callback/", secure=True).status_code == 429
    assert client.post("/fixture/v1/session/sign-in/", secure=True, REMOTE_ADDR="192.0.2.1").status_code == 503


# HTTP contract

def test_http_spaces_agenda_and_move(gate):
    ana, ben = person("ana"), person("ben")
    home = family(ana, ben)
    user, workspace, project = inbox(ana)
    client = APIClient()
    assert client.get("/fixture/v1/spaces/").status_code in (401, 403)
    client.force_authenticate(user=ana)
    listed = client.get("/fixture/v1/spaces/").json()["spaces"]
    assert listed[0] == {"id": str(workspace), "name": "Personal", "personal": True,
                         "projects": [{"id": str(project), "name": "Inbox", "inbox": True}]}
    assert client.get("/fixture/v1/spaces/?user=1").status_code == 400
    items = f"/fixture/v1/workspaces/{workspace}/projects/{project}/items/"
    item = client.post(items, {"capture_token": str(uuid4()), "title": "Share me", "due_date": "2020-01-01"}, format="json").json()
    assert [row["id"] for row in client.get("/fixture/v1/agenda/?timezone=UTC").json()["overdue"]] == [item["id"]]
    assert client.get("/fixture/v1/agenda/").status_code == 400
    body = {"expected_version": item["version"], "target_project_id": str(home.pk), "acknowledge_audience": True}
    assert client.post(f"{items}{item['id']}/promotion/", body, format="json").status_code == 404
    body["target_workspace_id"] = str(home.workspace_id)
    moved = client.post(f"{items}{item['id']}/promotion/", body, format="json")
    assert moved.status_code == 200 and moved.json()["workspace_id"] == str(home.workspace_id)
