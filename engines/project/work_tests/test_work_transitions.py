# SPDX-License-Identifier: AGPL-3.0-only
"""Promotion, events, outbox, retention, signed paging, CSRF and agenda. Synthetic data only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone as utc_zone
from io import StringIO
from threading import Barrier
from uuid import uuid4

import pytest
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connections, transaction
from django.utils import timezone
from freezegun import freeze_time
from plane.db.models import (DeployBoard, Issue, IssueComment, IssueSequence, Label, IssueLabel, Project, ProjectMember,
                             State, User, UserFavorite, Workspace, WorkspaceMember)
from rest_framework.test import APIClient
from work_core.service import (agenda, capture, edit, inbox_page, promote, read, AudienceConfirmationRequired,
                               CaptureConflict, EditConflict, PromotionBlocked)
from work_ledger import outbox, retention
from work_ledger.models import CaptureReceipt, OutboxDelivery, WorkEvent

pytestmark = pytest.mark.django_db


def person(name):
    return User.objects.create(email=f"{name}@example.invalid", username=name, is_active=True)


def make_project(workspace, name, *members, network=0):
    project = Project.objects.create(name=name, identifier=name.upper(), workspace=workspace, network=network)
    for member in members:
        ProjectMember.objects.create(project=project, member=member, role=20)
    State.objects.create(project=project, name="Todo", color="#60646C", default=True, group="unstarted")
    return project


@pytest.fixture
def space(settings):
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = True

    class Space:
        user = person("owner")
        workspace = Workspace.objects.create(name="Fixture", slug="work-transitions", owner=user)
    WorkspaceMember.objects.create(workspace=Space.workspace, member=Space.user, role=20)
    Space.inbox = make_project(Space.workspace, "Inbox", Space.user)
    Space.target = make_project(Space.workspace, "Target", Space.user)
    Space.scope = (Space.user, Space.workspace.pk, Space.inbox.pk)
    return Space


def move(space, item, **kwargs):
    options = {"target_project_id": space.target.pk, "expected_version": item.version, **kwargs}
    return promote(*space.scope, item.id, **options)


# Promotion

def test_promotion_keeps_identity_and_leaves_no_copy(space):
    token = uuid4()
    capture(space.user, space.workspace.pk, space.target.pk, uuid4(), "Existing")
    item = capture(*space.scope, token, "Plan trip", priority="high", due_date=date(2027, 1, 2))
    moved = move(space, item)
    assert (moved.id, moved.title, moved.priority, moved.due_date) == (item.id, "Plan trip", "high", date(2027, 1, 2))
    assert moved.project_id == space.target.pk and moved.version > item.version
    row = Issue.objects.get(pk=item.id)
    assert row.created_by_id == row.updated_by_id == space.user.pk
    assert row.sequence_id == 2 and row.state.project_id == space.target.pk
    assert Issue._base_manager.filter(name="Plan trip").count() == 1
    with pytest.raises(ObjectDoesNotExist):
        read(*space.scope, item.id)
    # The original capture token must not recreate the item in the inbox.
    with pytest.raises(CaptureConflict):
        capture(*space.scope, token, "Plan trip", priority="high", due_date=date(2027, 1, 2))
    # Its old number stays reserved.
    capture(*space.scope, uuid4(), "Next")
    assert Issue.objects.get(name="Next").sequence_id == 2
    assert set(IssueSequence.objects.filter(issue_id=item.id).values_list("project_id", "sequence")) == {
        (space.inbox.pk, 1), (space.target.pk, 2)}


def test_promotion_retry_returns_same_item_once(space):
    item = capture(*space.scope, uuid4(), "Once")
    moved = move(space, item)
    assert move(space, item) == moved
    assert WorkEvent.objects.filter(kind="item.promoted").count() == 1
    other = person("other")
    WorkspaceMember.objects.create(workspace=space.workspace, member=other, role=15)
    for project in (space.inbox, space.target):
        ProjectMember.objects.create(project=project, member=other, role=15)
    with pytest.raises(ObjectDoesNotExist):
        promote(other, space.workspace.pk, space.inbox.pk, item.id, target_project_id=space.target.pk,
                expected_version=item.version)


def test_promotion_requires_member_role_in_both_projects(space):
    item = capture(*space.scope, uuid4(), "Private")
    for project in (space.target, space.inbox):
        for change in ({"role": 5}, {"is_active": False}):
            membership = ProjectMember.objects.filter(project=project, member=space.user)
            membership.update(**change)
            with pytest.raises(PermissionDenied):
                move(space, item)
            membership.update(role=20, is_active=True)
    assert read(*space.scope, item.id) == item


def test_promotion_never_crosses_workspaces(space):
    other = Workspace.objects.create(name="Other", slug="other-space", owner=space.user)
    WorkspaceMember.objects.create(workspace=other, member=space.user, role=20)
    foreign = make_project(other, "Foreign", space.user)
    item = capture(*space.scope, uuid4(), "Stay")
    with pytest.raises(PermissionDenied):
        move(space, item, target_project_id=foreign.pk)
    assert read(*space.scope, item.id) == item


def test_promotion_rejects_stale_and_invalid_input(space):
    item = capture(*space.scope, uuid4(), "First")
    current = edit(*space.scope, item.id, expected_version=item.version, title="Second")
    with pytest.raises(EditConflict):
        move(space, item)
    foreign_state = State.objects.get(project=space.inbox)
    for kwargs in ({"target_project_id": space.inbox.pk}, {"target_state_id": foreign_state.pk},
                   {"target_state_id": "bad"}, {"acknowledge_audience": "yes"},
                   {"expected_version": datetime(2026, 12, 22)}):
        with pytest.raises(ValidationError):
            move(space, current, **kwargs)
    State.objects.filter(project=space.target).update(default=False)
    with pytest.raises(ValidationError):
        move(space, current)
    assert read(*space.scope, item.id) == current


@pytest.mark.parametrize("network", [0, 2])
def test_promotion_asks_before_widening_audience(space, network):
    viewer = person("viewer")
    WorkspaceMember.objects.create(workspace=space.workspace, member=viewer, role=15)
    Project.objects.filter(pk=space.target.pk).update(network=network)
    if network == 0:
        ProjectMember.objects.create(project=space.target, member=viewer, role=5)
    item = capture(*space.scope, uuid4(), "Surprise party")
    with pytest.raises(AudienceConfirmationRequired):
        move(space, item)
    assert read(*space.scope, item.id) == item
    assert move(space, item, acknowledge_audience=True).id == item.id


def test_promotion_blocks_attached_records(space):
    def label(row):
        label = Label.objects.create(project=space.inbox, workspace=space.workspace, name="Home")
        IssueLabel.objects.create(issue=row, label=label, project=space.inbox)

    def child(row):
        Issue.objects.create(project=space.inbox, name="Child", parent=row)

    def favorite(row):
        UserFavorite.objects.create(user=space.user, workspace=space.workspace, project=space.inbox,
                                    entity_type="issue", entity_identifier=row.pk)
    cases = {
        "issuelabel": label, "issue": child, "userfavorite": favorite,
        "issuecomment": lambda row: IssueComment.objects.create(issue=row, project=space.inbox, actor=space.user),
        "deployboard": lambda row: DeployBoard.objects.create(
            entity_name="issue", entity_identifier=row.pk, project=space.inbox, workspace=space.workspace),
    }
    for name, attach in cases.items():
        item = capture(*space.scope, uuid4(), name)
        attach(Issue.objects.get(pk=item.id))
        with pytest.raises(PromotionBlocked) as blocked:
            move(space, item)
        assert name in blocked.value.blockers
        assert read(*space.scope, item.id) == item
    assert not WorkEvent.objects.filter(kind="item.promoted").exists()


def test_promotion_blocks_closed_and_child_items(space):
    done = State.objects.create(project=space.inbox, name="Done", color="#60646C", group="completed")
    item = capture(*space.scope, uuid4(), "Finished")
    closed = edit(*space.scope, item.id, expected_version=item.version, state_id=done.pk)
    with pytest.raises(PromotionBlocked) as blocked:
        move(space, closed)
    assert blocked.value.blockers == ("closed",)
    parent, item = capture(*space.scope, uuid4(), "Parent"), capture(*space.scope, uuid4(), "Child")
    Issue.objects.filter(pk=item.id).update(parent_id=parent.id)
    with pytest.raises(PromotionBlocked) as blocked:
        move(space, item)
    assert blocked.value.blockers == ("parent",)


def together(*jobs):
    gate = Barrier(len(jobs))

    def run(job):
        try:
            gate.wait(timeout=5)
            return job()
        except (EditConflict, ObjectDoesNotExist) as error:
            return error
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return [future.result(timeout=20) for future in [pool.submit(run, job) for job in jobs]]


@pytest.mark.django_db(transaction=True)
def test_concurrent_promotion_to_two_targets_has_one_winner(space):
    third = make_project(space.workspace, "Third", space.user)
    item = capture(*space.scope, uuid4(), "Contested")
    results = together(lambda: move(space, item), lambda: move(space, item, target_project_id=third.pk))
    winners = [result for result in results if not isinstance(result, Exception)]
    assert len(winners) == 1 and Issue.objects.get(pk=item.id).project_id == winners[0].project_id
    assert WorkEvent.objects.filter(kind="item.promoted").count() == 1


@pytest.mark.django_db(transaction=True)
def test_opposite_promotions_by_two_people_do_not_deadlock(space):
    other = person("other")
    WorkspaceMember.objects.create(workspace=space.workspace, member=other, role=15)
    for project in (space.inbox, space.target):
        ProjectMember.objects.create(project=project, member=other, role=15)
    for _ in range(5):
        out = capture(*space.scope, uuid4(), "Out")
        back = capture(other, space.workspace.pk, space.target.pk, uuid4(), "Back")
        first, second = together(
            lambda: move(space, out),
            lambda: promote(other, space.workspace.pk, space.target.pk, back.id, target_project_id=space.inbox.pk,
                            expected_version=back.version))
        assert (first.id, second.id) == (out.id, back.id)
    for project in (space.inbox, space.target):
        numbers = list(Issue.objects.filter(project=project).values_list("sequence_id", flat=True))
        assert len(numbers) == len(set(numbers))


# Events and outbox

def test_events_record_facts_without_content(space):
    token = uuid4()
    item = capture(*space.scope, token, "Secret title")
    capture(*space.scope, token, "Secret title")
    changed = edit(*space.scope, item.id, expected_version=item.version, title="Hidden", priority="low")
    edit(*space.scope, item.id, expected_version=changed.version, title="Hidden")
    move(space, changed)
    events = list(WorkEvent.objects.order_by("id"))
    assert [event.kind for event in events] == ["item.captured", "item.edited", "item.promoted"]
    assert events[1].changed_fields == ["priority", "title"]
    assert (events[1].prior_version, events[1].version) == (item.version, changed.version)
    assert (events[2].source_project_id, events[2].project_id) == (space.inbox.pk, space.target.pk)
    assert {event.actor_id for event in events} == {space.user.pk}
    stored = str(list(WorkEvent.objects.values())) + str(list(OutboxDelivery.objects.values()))
    assert "Secret" not in stored and "Hidden" not in stored and "example.invalid" not in stored


def test_failed_event_rolls_back_the_change(space, monkeypatch):
    item = capture(*space.scope, uuid4(), "Keep")

    def broken(*args, **kwargs):
        raise RuntimeError("fixture")
    monkeypatch.setattr(outbox, "record", broken)
    for attempt in (lambda: capture(*space.scope, uuid4(), "Lost"), lambda: move(space, item),
                    lambda: edit(*space.scope, item.id, expected_version=item.version, title="Lost")):
        with pytest.raises(RuntimeError), transaction.atomic():
            attempt()
    assert list(Issue.objects.values_list("name", flat=True)) == ["Keep"]
    assert read(*space.scope, item.id) == item


def test_events_are_append_only_in_the_database(space):
    capture(*space.scope, uuid4(), "Fact")
    for change in ({"kind": "item.edited"}, {"actor_id": uuid4()}, {"actor_id": None, "item_id": uuid4()}):
        with pytest.raises(IntegrityError), transaction.atomic():
            WorkEvent.objects.update(**change)
    assert WorkEvent.objects.get().kind == "item.captured"
    assert WorkEvent.objects.get().actor_id == space.user.pk


def test_outbox_orders_each_item_and_requires_its_lease(space):
    first = capture(*space.scope, uuid4(), "First")
    edit(*space.scope, first.id, expected_version=first.version, title="Changed")
    second = capture(*space.scope, uuid4(), "Second")
    batch = outbox.claim()
    assert [(job.item_id, job.kind) for job in batch] == [(first.id, "item.captured"), (second.id, "item.captured")]
    assert outbox.claim() == ()
    with pytest.raises(outbox.LeaseLost):
        outbox.acknowledge(batch[0].event_id, uuid4())
    outbox.acknowledge(batch[0].event_id, batch[0].lease_token)
    with pytest.raises(outbox.LeaseLost):
        outbox.acknowledge(batch[0].event_id, batch[0].lease_token)
    assert [(job.item_id, job.kind) for job in outbox.claim()] == [(first.id, "item.edited")]


def test_outbox_backs_off_then_stops_and_can_be_revived(space):
    capture(*space.scope, uuid4(), "Unlucky")
    with freeze_time(timezone.now()) as clock:
        delays = []
        for attempt in range(1, outbox.MAX_ATTEMPTS + 1):
            job, = outbox.claim()
            assert job.attempt == attempt
            outbox.fail(job.event_id, job.lease_token, "unreachable")
            row = OutboxDelivery.objects.get()
            if row.status == "pending":
                delays.append((row.available_at - timezone.now()).total_seconds())
                assert outbox.claim() == ()
                clock.move_to(row.available_at)
        assert delays == [30, 60, 120, 240, 480, 960, 1920]
        assert (row.status, row.last_error) == ("dead", "unreachable")
        assert outbox.claim() == () and outbox.health()["dead"] == 1
        outbox.revive(job.event_id)
        assert outbox.claim()[0].attempt == 1
    with pytest.raises(ValidationError):
        outbox.fail(job.event_id, job.lease_token, "Error: item 'Unlucky' failed")


def test_outbox_reclaims_expired_lease_and_retires_crash_loop(space):
    capture(*space.scope, uuid4(), "Crash")
    with freeze_time(timezone.now()) as clock:
        old, = outbox.claim(lease_seconds=60)
        clock.tick(timedelta(seconds=61))
        new, = outbox.claim(lease_seconds=60)
        assert new.event_id == old.event_id and new.attempt == 2
        with pytest.raises(outbox.LeaseLost):
            outbox.acknowledge(old.event_id, old.lease_token)
        for _ in range(outbox.MAX_ATTEMPTS):
            clock.tick(timedelta(seconds=61))
            outbox.claim(lease_seconds=60)
        row = OutboxDelivery.objects.get()
        assert (row.status, row.last_error, row.attempts) == ("dead", "lease_expired", outbox.MAX_ATTEMPTS)


@pytest.mark.django_db(transaction=True)
def test_concurrent_consumers_never_share_a_delivery(space):
    for index in range(12):
        capture(*space.scope, uuid4(), str(index))
    batches = together(*[lambda: outbox.claim(limit=5)] * 3)
    events = [job.event_id for batch in batches for job in batch]
    assert events and len(events) == len(set(events))


# Retention

def test_receipt_digest_is_removed_after_deletion_but_replay_stays_refused(space):
    tokens = {name: uuid4() for name in ("kept", "soft", "hard")}
    items = {name: capture(*space.scope, token, name) for name, token in tokens.items()}
    Issue.objects.filter(pk=items["soft"].id).update(deleted_at=timezone.now() - timedelta(days=31))
    Issue.objects.filter(pk=items["hard"].id).delete(soft=False)
    assert retention.minimize_receipts() == 2
    assert not CaptureReceipt.objects.filter(request_digest="").exists()
    assert retention.minimize_receipts(apply=True) == 2 and retention.minimize_receipts(apply=True) == 0
    for name in ("soft", "hard"):
        assert CaptureReceipt.objects.get(pk=items[name].id).request_digest == ""
        with pytest.raises(CaptureConflict):
            capture(*space.scope, tokens[name], name)
    assert capture(*space.scope, tokens["kept"], "kept") == items["kept"]


def test_prune_keeps_undelivered_events(space):
    with freeze_time(timezone.now() - timedelta(days=90)):
        capture(*space.scope, uuid4(), "Delivered")
        capture(*space.scope, uuid4(), "Waiting")
        job, _ = outbox.claim()
        outbox.acknowledge(job.event_id, job.lease_token)
    with pytest.raises(ValidationError):
        retention.prune_events(older_than_days=29, apply=True)
    assert retention.prune_events(older_than_days=60) == 1 and WorkEvent.objects.count() == 2
    assert retention.prune_events(older_than_days=60, apply=True) == 1
    assert not WorkEvent.objects.filter(event_id=job.event_id).exists() and OutboxDelivery.objects.count() == 1


def test_forget_actor_detaches_only_that_account(space):
    capture(*space.scope, uuid4(), "Mine")
    assert retention.forget_actor(uuid4(), apply=True) == 0
    assert retention.forget_actor(space.user.pk) == 1 and WorkEvent.objects.get().actor_id == space.user.pk
    assert retention.forget_actor(space.user.pk, apply=True) == 1 and WorkEvent.objects.get().actor_id is None


def test_maintenance_command_defaults_to_dry_run(space, settings):
    item = capture(*space.scope, uuid4(), "Gone")
    Issue.objects.filter(pk=item.id).delete(soft=False)
    out = StringIO()
    call_command("work_ledger_maintenance", stdout=out)
    assert "mode=dry-run" in out.getvalue() and "receipts_minimized=1" in out.getvalue()
    assert CaptureReceipt.objects.get().request_digest
    call_command("work_ledger_maintenance", "--apply", "--forget-actor", str(space.user.pk), stdout=out)
    assert not CaptureReceipt.objects.get().request_digest and "events_detached=1" in out.getvalue()
    with pytest.raises(CommandError):
        call_command("work_ledger_maintenance", "--event-days", "1", stdout=out)
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = False
    with pytest.raises(CommandError):
        call_command("work_ledger_maintenance", stdout=out)


# HTTP contract

def base(space, project=None):
    return f"/fixture/v1/workspaces/{space.workspace.pk}/projects/{(project or space.inbox).pk}/items/"


@pytest.fixture
def client(space):
    client = APIClient()
    client.force_authenticate(user=space.user)
    return client


def test_http_cursor_walks_every_item_once(space, client):
    ids = {str(capture(*space.scope, uuid4(), str(index)).id) for index in range(5)}
    seen, query = [], "?limit=2"
    while True:
        page = client.get(base(space) + query).json()
        seen += [item["id"] for item in page["items"]]
        assert page["has_more"] is (page["next_cursor"] is not None)
        if not page["has_more"]:
            break
        assert str(space.user.pk) not in page["next_cursor"]
        query = f"?limit=2&cursor={page['next_cursor']}"
    assert len(seen) == 5 and set(seen) == ids


def test_http_cursor_is_bound_signed_and_expires(space, client):
    for project in (space.inbox, space.target):
        for index in range(2):
            capture(space.user, space.workspace.pk, project.pk, uuid4(), str(index))
    cursor = client.get(base(space) + "?limit=1").json()["next_cursor"]
    assert client.get(base(space) + f"?cursor={cursor}").status_code == 200
    assert client.get(base(space, space.target) + f"?cursor={cursor}").status_code == 400
    for bad in (cursor[:-1] + ("A" if cursor[-1] != "A" else "B"), "x", "", "x" * 600):
        assert client.get(base(space) + f"?cursor={bad}").status_code == 400
    assert client.get(base(space) + f"?cursor={cursor}&cursor={cursor}").status_code == 400
    other = person("other")
    WorkspaceMember.objects.create(workspace=space.workspace, member=other, role=15)
    ProjectMember.objects.create(project=space.inbox, member=other, role=15)
    client.force_authenticate(user=other)
    assert client.get(base(space) + f"?cursor={cursor}").status_code == 400
    client.force_authenticate(user=space.user)
    with freeze_time(timezone.now() + timedelta(days=1, minutes=1)):
        assert client.get(base(space) + f"?cursor={cursor}").status_code == 400


def test_http_promotion_contract(space, client):
    viewer = person("viewer")
    WorkspaceMember.objects.create(workspace=space.workspace, member=viewer, role=15)
    ProjectMember.objects.create(project=space.target, member=viewer, role=15)
    item = client.post(base(space), {"capture_token": str(uuid4()), "title": "Share"}, format="json").json()
    url = f"{base(space)}{item['id']}/promotion/"
    body = {"expected_version": item["version"], "target_project_id": str(space.target.pk)}
    asked = client.post(url, body, format="json")
    assert (asked.status_code, asked.json()) == (409, {"error": "audience_confirmation_required"})
    body["acknowledge_audience"] = True
    moved = client.post(url, body, format="json")
    assert moved.status_code == 200 and moved["Cache-Control"] == "no-store"
    assert moved.json()["id"] == item["id"] and moved.json()["project_id"] == str(space.target.pk)
    assert client.post(url, body, format="json").json() == moved.json()
    assert client.post(url, {**body, "actor_id": str(viewer.pk)}, format="json").status_code == 400
    assert client.post(url, {**body, "target_project_id": str(uuid4())}, format="json").status_code == 404
    parent = capture(*space.scope, uuid4(), "Parent")
    Issue.objects.create(project=space.inbox, name="Child", parent_id=parent.id)
    blocked = client.post(f"{base(space)}{parent.id}/promotion/",
                          {**body, "expected_version": parent.version.isoformat()}, format="json")
    assert (blocked.status_code, blocked.json()) == (409, {"error": "promotion_blocked", "blockers": ["issue"]})


def test_http_session_writes_need_csrf(space):
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(space.user)
    body = {"capture_token": str(uuid4()), "title": "Forged"}
    assert client.get(base(space)).status_code == 200
    assert client.post(base(space), body, format="json").status_code == 403
    client.cookies["csrftoken"] = "a" * 32
    assert client.post(base(space), body, format="json", HTTP_X_CSRFTOKEN="b" * 32).status_code == 403
    assert not Issue.objects.exists()
    created = client.post(base(space), body, format="json", HTTP_X_CSRFTOKEN="a" * 32)
    assert created.status_code == 200
    detail = f"{base(space)}{created.json()['id']}/"
    change = {"expected_version": created.json()["version"], "title": "Changed"}
    assert client.patch(detail, change, format="json").status_code == 403
    assert client.post(detail + "promotion/", {"expected_version": change["expected_version"],
                       "target_project_id": str(space.target.pk)}, format="json").status_code == 403
    User.objects.filter(pk=space.user.pk).update(is_active=False)
    assert client.get(base(space)).status_code == 401


# Agenda

NOW = datetime(2026, 12, 22, 3, 0, tzinfo=utc_zone.utc)  # Still December 21 in Chicago.


def dated(space, project, day, title):
    return capture(space.user, space.workspace.pk, project.pk, uuid4(), title, due_date=date(2026, 12, day))


def test_agenda_uses_local_date_across_member_projects(space):
    with freeze_time(NOW):
        late = dated(space, space.inbox, 20, "Late")
        chicago, utc = dated(space, space.target, 21, "Chicago today"), dated(space, space.inbox, 22, "UTC today")
        dated(space, space.inbox, 30, "Beyond")
        capture(*space.scope, uuid4(), "Undated")
        view = agenda(space.user, space.workspace.pk, timezone_name="America/Chicago")
        assert view.today == date(2026, 12, 21) and view.truncated == ()
        assert (view.overdue, view.due_today, view.upcoming) == ((late,), (chicago,), (utc,))
        view = agenda(space.user, space.workspace.pk, timezone_name="UTC", limit=1)
        assert view.today == date(2026, 12, 22) and view.overdue == (late,) and view.due_today == (utc,)
        assert view.truncated == ("overdue",)


def test_agenda_hides_closed_and_inaccessible_items(space):
    with freeze_time(NOW, tick=True):
        done = State.objects.create(project=space.inbox, name="Done", color="#60646C", group="completed")
        finished = dated(space, space.inbox, 21, "Finished")
        edit(*space.scope, finished.id, expected_version=finished.version, state_id=done.pk)
        dated(space, space.target, 21, "Revoked")

        def today():
            return agenda(space.user, space.workspace.pk, timezone_name="America/Chicago").due_today
        assert len(today()) == 1
        for change in ({"role": 5}, {"is_active": False}):
            ProjectMember.objects.filter(project=space.target).update(role=20, is_active=True)
            ProjectMember.objects.filter(project=space.target).update(**change)
            assert today() == ()
        ProjectMember.objects.filter(project=space.target).update(role=20, is_active=True)
        Project.objects.filter(pk=space.target.pk).update(archived_at=NOW)
        assert today() == ()
        WorkspaceMember.objects.filter(member=space.user).update(is_active=False)
        with pytest.raises(PermissionDenied):
            today()


def test_http_agenda_contract(space, client):
    url = f"/fixture/v1/workspaces/{space.workspace.pk}/agenda/"
    capture(*space.scope, uuid4(), "Overdue", due_date=date(2020, 1, 1))
    page = client.get(url + "?timezone=America/Chicago&days=14").json()
    assert set(page) == {"today", "overdue", "due_today", "upcoming", "truncated"}
    assert [item["title"] for item in page["overdue"]] == ["Overdue"]
    for query in ("", "?timezone=Mars/Base", "?timezone=../../etc/passwd", "?timezone=UTC&days=0",
                  "?timezone=UTC&days=91", "?timezone=UTC&limit=-1", "?timezone=UTC&user=1"):
        assert client.get(url + query).status_code == 400, query
    client.force_authenticate(user=None)
    assert client.get(url + "?timezone=UTC").status_code in (401, 403)


def test_everything_stays_off_without_the_fixture_gate(space, settings):
    item = capture(*space.scope, uuid4(), "One")
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = False
    with pytest.raises(PermissionDenied):
        move(space, item)
    with pytest.raises(PermissionDenied):
        agenda(space.user, space.workspace.pk, timezone_name="UTC")
    with pytest.raises(PermissionDenied):
        inbox_page(*space.scope)
