# SPDX-License-Identifier: AGPL-3.0-only
"""Internal, test-only work item service. No HTTP routes or independent task store."""
from dataclasses import dataclass
import hashlib
import json
from datetime import date, datetime, timedelta
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo, available_timezones

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError, ObjectDoesNotExist
from django.db import connection, transaction
from django.db.models import F, Max, Q
from django.utils import timezone
from plane.db.models import (DeployBoard, FileAsset, Issue, IssueActivity, IssueAssignee, IssueSequence, Project, ProjectMember, State, User,
                             UserFavorite, WorkspaceMember)
from plane.db.models.state import StateGroup
from plane.utils.uuid import convert_uuid_to_integer

from .text import checked, from_body, readable, to_body

_NAMESPACE = UUID("72db9542-4b6b-49ee-a941-9dd3612434ca")
_ROLES = (15, 20)
_PRIORITIES = frozenset(("none", "low", "medium", "high", "urgent"))


@dataclass(frozen=True)
class WorkItem:
    id: UUID
    workspace_id: UUID
    project_id: UUID
    title: str
    priority: str
    due_date: date | None
    state: str
    version: datetime


@dataclass(frozen=True)
class ItemText:
    id: UUID
    text: str
    format: str
    version: datetime


class CaptureConflict(Exception):
    """Capture token is already used for different or unavailable content."""


def _uuid(value):
    if not isinstance(value, UUID):
        raise ValidationError("Expected a UUID")
    return value


def _person(actor):
    if not getattr(settings, "WORK_ITEM_CORE_FIXTURE_ENABLED", False):
        raise PermissionDenied("Work core fixture is disabled")
    if not isinstance(actor, User) or not actor.is_authenticated or not actor.pk:
        raise PermissionDenied("Authentication required")
    # Recheck authoritative user and explicit memberships, never trust a client role.
    if not User.objects.select_for_update().filter(pk=actor.pk, is_active=True, is_bot=False).exists():
        raise PermissionDenied("Active human account required")


def _account(actor, workspace_id):
    from work_ledger.models import PersonalSpace
    _uuid(workspace_id)
    _person(actor)
    # Membership rows cannot open someone else's personal space.
    if PersonalSpace.objects.filter(workspace_id=workspace_id).exclude(user_id=actor.pk).exists():
        raise PermissionDenied("Workspace access required")
    if not WorkspaceMember.objects.select_for_update().filter(
        workspace_id=workspace_id, member_id=actor.pk, is_active=True,
        role__in=_ROLES, deleted_at__isnull=True
    ).exists():
        raise PermissionDenied("Workspace access required")


def _scope(actor, workspace_id, project_id):
    _uuid(project_id)
    _account(actor, workspace_id)
    project = Project.objects.select_for_update().filter(
        pk=project_id, workspace_id=workspace_id, archived_at__isnull=True, deleted_at__isnull=True
    ).first()
    if project is None or not ProjectMember.objects.select_for_update().filter(
        project_id=project_id, workspace_id=workspace_id, member_id=actor.pk,
        is_active=True, role__in=_ROLES, deleted_at__isnull=True
    ).exists():
        raise PermissionDenied("Project access required")
    return project


def _visible(project):
    return Issue.issue_objects.filter(
        project_id=project.pk, workspace_id=project.workspace_id,
        state__project_id=project.pk, state__workspace_id=project.workspace_id,
        state__deleted_at__isnull=True
    )


def _view(issue):
    return WorkItem(issue.pk, issue.workspace_id, issue.project_id, issue.name,
                    issue.priority, issue.target_date, issue.state.group, issue.updated_at)


@transaction.atomic
def capture(actor, workspace_id, project_id, capture_token, title, *, priority="none", due_date=None, text="",
            start_date=None, state_id=None, assignees=(), labels=(), size="", parent_id=None):
    from . import details
    project = _scope(actor, workspace_id, project_id)
    _uuid(capture_token)
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 255:
        raise ValidationError("Title must contain 1–255 characters")
    title = title.strip()
    if not isinstance(priority, str) or priority not in _PRIORITIES:
        raise ValidationError("Invalid priority")
    if due_date is not None and type(due_date) is not date:
        raise ValidationError("Expected a date")
    details.check_dates(start_date, due_date)
    checked(text)
    # Stable per-actor, per-project capture identity. Never duplicate an existing row.
    item_id = uuid5(_NAMESPACE, f"{actor.pk}:{workspace_id}:{project_id}:{capture_token}")
    # Store only a request digest and the scoped item UUID; never a duplicate task.
    from work_ledger.models import CaptureReceipt, WorkEvent
    from work_ledger.outbox import record
    more = {name: value for name, value in {
        "start": start_date and start_date.isoformat(), "state": state_id and str(state_id), "size": size,
        "assignees": sorted(map(str, assignees)), "labels": sorted(map(str, labels)), "parent": parent_id and str(parent_id)}.items() if value}
    payload = json.dumps([str(item_id), title, priority, due_date.isoformat() if due_date else None, *([text] if text else []), *([more] if more else [])],
                         ensure_ascii=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    receipt = CaptureReceipt.objects.filter(pk=item_id).first()
    if receipt is not None:
        visible = _visible(project).select_related("state").filter(pk=item_id, created_by_id=actor.pk).first()
        if visible is None or receipt.request_digest != digest:
            raise CaptureConflict("Capture token cannot be reused")
        return _view(visible)
    if Issue._base_manager.filter(pk=item_id).exists():
        # Legacy or independently written rows have no verified original request.
        raise CaptureConflict("Capture token cannot be reused")
    if state_id is None:
        state = State.objects.filter(project=project, workspace_id=workspace_id,
                                     default=True, is_triage=False, group__in=(StateGroup.BACKLOG, StateGroup.UNSTARTED)).first()
        if state is None:
            raise ValidationError("Project needs a default open state")
    else:
        state = _state_of(project, state_id)
    issue = Issue(id=item_id, project=project, workspace_id=workspace_id,
                  state=state, name=title, priority=priority, target_date=due_date, start_date=start_date,
                  parent=details.parent_of(project, parent_id), estimate_point=details.size_point(project, actor, size))
    if text:
        issue.description_html = to_body(text)
    issue.save(created_by_id=actor.pk)
    details.set_people(issue, actor, assignees)
    details.set_labels(issue, actor, labels)
    details.remember(issue, actor, [(None, None, None)], verb="created")
    CaptureReceipt.objects.create(item_id=item_id, request_digest=digest)
    record(WorkEvent.Kind.CAPTURED, actor_id=actor.pk, item=issue)
    return _view(issue)


@transaction.atomic
def read(actor, workspace_id, project_id, item_id):
    project = _scope(actor, workspace_id, project_id)
    item = _visible(project).select_related("state").filter(pk=_uuid(item_id)).first()
    if item is None:
        raise ObjectDoesNotExist("Work item unavailable")
    return _view(item)


@transaction.atomic
def read_text(actor, workspace_id, project_id, item_id):
    """The item's full text. Separate from the item, so lists never carry it."""
    project = _scope(actor, workspace_id, project_id)
    item = _visible(project).filter(pk=_uuid(item_id)).first()
    if item is None:
        raise ObjectDoesNotExist("Work item unavailable")
    return ItemText(item.pk, *readable(item.description_html), item.updated_at)


@transaction.atomic
def inbox(actor, workspace_id, project_id, *, limit=50):
    project = _scope(actor, workspace_id, project_id)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValidationError("Limit must be 1–100")
    rows = list(_visible(project).exclude(state__group__in=(StateGroup.COMPLETED, StateGroup.CANCELLED))
                .select_related("state").order_by("-created_at", "id")[:limit+1])
    return tuple(_view(item) for item in rows[:limit]), len(rows) > limit


class TextNotEditable(Exception):
    """The body has formatting that saving plain text would destroy."""


class EditConflict(Exception):
    """The client read a revision that is no longer current."""


_UNSET = object()
_PUBLIC_FIELDS = {"name": "title", "priority": "priority", "target_date": "due_date", "state": "state",
                  "description_html": "text", "start_date": "start_date", "estimate_point": "size"}


def _aware(value):
    if not isinstance(value, datetime) or timezone.is_naive(value):
        raise ValidationError("Expected a timezone-aware datetime")
    return value


def _state_of(project, state_id):
    state = State.objects.select_for_update().filter(pk=_uuid(state_id), project=project,
                workspace_id=project.workspace_id, is_triage=False,
                group__in=(StateGroup.BACKLOG, StateGroup.UNSTARTED, StateGroup.STARTED,
                           StateGroup.COMPLETED, StateGroup.CANCELLED)).first()
    if state is None:
        raise ValidationError("State must belong to this project")
    return state


@transaction.atomic
def edit(actor, workspace_id, project_id, item_id, *, expected_version,
         title=_UNSET, priority=_UNSET, due_date=_UNSET, state_id=_UNSET, text=_UNSET,
         start_date=_UNSET, assignees=_UNSET, labels=_UNSET, size=_UNSET):
    from . import details
    project = _scope(actor, workspace_id, project_id)
    _aware(expected_version)
    item = _visible(project).select_related("state").select_for_update(of=("self",)).filter(pk=_uuid(item_id)).first()
    if item is None:
        raise ObjectDoesNotExist("Work item unavailable")
    if item.updated_at != expected_version:
        raise EditConflict("Work item has changed; reload before editing")
    changes = {}
    if title is not _UNSET:
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 255:
            raise ValidationError("Title must contain 1–255 characters")
        changes["name"] = title.strip()
    if priority is not _UNSET:
        if not isinstance(priority, str) or priority not in _PRIORITIES:
            raise ValidationError("Invalid priority")
        changes["priority"] = priority
    if due_date is not _UNSET:
        if due_date is not None and type(due_date) is not date:
            raise ValidationError("Expected a date")
        changes["target_date"] = due_date
    if state_id is not _UNSET:
        changes["state"] = _state_of(project, state_id)
    if start_date is not _UNSET:
        changes["start_date"] = start_date
    if start_date is not _UNSET or due_date is not _UNSET:
        details.check_dates(changes.get("start_date", item.start_date), changes.get("target_date", item.target_date))
    if size is not _UNSET:
        changes["estimate_point"] = details.size_point(project, actor, size)
    if text is not _UNSET:
        checked(text)
        current = from_body(item.description_html)
        if current is None:
            raise TextNotEditable("Work item has formatted text")
        if current != text:
            changes["description_html"] = to_body(text)
    changed, history = [], []
    for field, value in changes.items():
        if getattr(item, field) != value:
            history.append((field, getattr(item, field), value))
            setattr(item, field, value)
            changed.append(_PUBLIC_FIELDS[field])
    for name, chosen, setter in (("assignees", assignees, details.set_people), ("labels", labels, details.set_labels)):
        if chosen is not _UNSET:
            moved = setter(item, actor, chosen)
            history += moved
            changed += [name] if moved else []
    if changed:
        from work_ledger.models import WorkEvent
        from work_ledger.outbox import record
        item.updated_by_id = actor.pk
        item.save(disable_auto_set_user=True)
        if item.updated_at <= expected_version:
            raise EditConflict("Unable to advance revision safely")
        record(WorkEvent.Kind.EDITED, actor_id=actor.pk, item=item, prior_version=expected_version,
               changed_fields=changed)
        details.remember(item, actor, history)
    return _view(item)


@dataclass(frozen=True)
class InboxCursor:
    actor_id: UUID
    workspace_id: UUID
    project_id: UUID
    created_at: datetime
    item_id: UUID


@transaction.atomic
def inbox_page(actor, workspace_id, project_id, *, limit=50, after=None):
    """Keyset paging over immutable creation time plus UUID. Not a snapshot."""
    project = _scope(actor, workspace_id, project_id)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValidationError("Limit must be 1–100")
    query = _visible(project).exclude(state__group__in=(StateGroup.COMPLETED, StateGroup.CANCELLED))
    if after is not None:
        if not isinstance(after, InboxCursor) or (after.actor_id, after.workspace_id, after.project_id) != (actor.pk, workspace_id, project_id):
            raise ValidationError("Cursor scope mismatch")
        _aware(after.created_at)
        _uuid(after.item_id)
        query = query.filter(Q(created_at__lt=after.created_at) | Q(created_at=after.created_at, id__gt=after.item_id))
    rows = list(query.select_related("state").order_by("-created_at", "id")[:limit+1])
    page = rows[:limit]
    cursor = InboxCursor(actor.pk, workspace_id, project_id, page[-1].created_at, page[-1].pk) if len(rows)>limit else None
    return tuple(_view(row) for row in page), cursor


class PromotionBlocked(Exception):
    """The item carries records that cannot move projects without losing or exposing data."""

    def __init__(self, blockers):
        super().__init__("Work item cannot be promoted")
        self.blockers = tuple(sorted(blockers))


class AudienceConfirmationRequired(Exception):
    """The move would let people see the item who cannot see it now."""


def _promotion_blockers(item):
    """Name every attached record type. Unknown future relations block by default."""
    found = set()
    if item.state.group in (StateGroup.COMPLETED, StateGroup.CANCELLED):
        found.add("closed")
    for field in ("parent", "estimate_point", "type"):
        if getattr(item, f"{field}_id") is not None:
            found.add(field)
    for relation in Issue._meta.get_fields(include_hidden=True):
        if not (relation.auto_created and (relation.one_to_many or relation.one_to_one)):
            continue
        model = relation.related_model
        # The old sequence row stays behind on purpose: it reserves the old number. People and history move along.
        if model in (IssueSequence, IssueAssignee, IssueActivity):
            continue
        rows = model._base_manager.filter(**{relation.field.name: item})
        if any(field.name == "deleted_at" for field in model._meta.concrete_fields):
            rows = rows.filter(deleted_at__isnull=True)
        if rows.exists():
            found.add(model._meta.model_name)
    # These point at items by bare UUID, so no foreign key reveals them.
    for model, key in ((DeployBoard, item.pk), (UserFavorite, item.pk), (FileAsset, str(item.pk))):
        if model._base_manager.filter(entity_identifier=key, deleted_at__isnull=True).exists():
            found.add(model._meta.model_name)
    return found


def _audience(project):
    """Active accounts able to reach a project. A public project is open to its whole workspace."""
    from work_ledger.models import PersonalSpace
    owner = PersonalSpace.objects.filter(workspace_id=project.workspace_id).values_list("user_id", flat=True).first()
    if owner is not None:
        return {owner}
    if project.network == 0:
        members = ProjectMember.objects.filter(project_id=project.pk)
    else:
        members = WorkspaceMember.objects.filter(workspace_id=project.workspace_id)
    return set(members.filter(is_active=True, member__is_active=True).values_list("member_id", flat=True))


@transaction.atomic
def promote(actor, workspace_id, source_project_id, item_id, *, target_project_id, expected_version,
            target_workspace_id=None, target_state_id=None, acknowledge_audience=False):
    """Move one item to another project, keeping its UUID, creator and history.

    Another workspace must be named explicitly, for example from a personal inbox to a family project.
    """
    from work_ledger.models import WorkEvent
    from work_ledger.outbox import record
    _uuid(source_project_id)
    _uuid(item_id)
    _aware(expected_version)
    if _uuid(target_project_id) == source_project_id:
        raise ValidationError("Choose a different project")
    if type(acknowledge_audience) is not bool:
        raise ValidationError("Expected a boolean")
    # Fixed lock order, so opposite moves by different people cannot deadlock.
    workspaces = {source_project_id: workspace_id,
                  target_project_id: workspace_id if target_workspace_id is None else target_workspace_id}
    projects = {key: _scope(actor, workspaces[key], key) for key in sorted(workspaces)}
    source, target = projects[source_project_id], projects[target_project_id]
    item = _visible(source).select_related("state").select_for_update(of=("self",)).filter(pk=item_id).first()
    if item is None:
        # A retry after a lost response: the same person's identical move already happened.
        moved = _visible(target).select_related("state").filter(pk=item_id).first()
        if moved is not None and WorkEvent.objects.filter(
            kind=WorkEvent.Kind.PROMOTED, actor_id=actor.pk, item_id=item_id, prior_version=expected_version,
            source_project_id=source.pk, project_id=target.pk
        ).exists():
            return _view(moved)
        raise ObjectDoesNotExist("Work item unavailable")
    if item.updated_at != expected_version:
        raise EditConflict("Work item has changed; reload before moving")
    blockers = _promotion_blockers(item)
    if blockers:
        raise PromotionBlocked(blockers)
    if not acknowledge_audience and _audience(target) - _audience(source):
        raise AudienceConfirmationRequired("More people would be able to see this item")
    states = State.objects.select_for_update().filter(
        project=target, workspace_id=target.workspace_id, is_triage=False,
        group__in=(StateGroup.BACKLOG, StateGroup.UNSTARTED, StateGroup.STARTED))
    state = states.filter(default=True).first() if target_state_id is None else states.filter(pk=_uuid(target_state_id)).first()
    if state is None:
        raise ValidationError("Target project needs a matching open state")
    # Same advisory lock Issue.save takes when numbering new items in the target.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [convert_uuid_to_integer(target.pk)])
    last = IssueSequence.objects.filter(project=target).aggregate(value=Max("sequence"))["value"] or 0
    top = Issue.objects.filter(project=target, state=state).aggregate(value=Max("sort_order"))["value"]
    item.project = target
    item.state = state
    item.sequence_id = last + 1
    item.sort_order = top + 10000 if top is not None else 65535
    item.updated_by_id = actor.pk
    item.save(disable_auto_set_user=True)
    if item.updated_at <= expected_version:
        raise EditConflict("Unable to advance revision safely")
    IssueSequence.objects.create(issue=item, sequence=item.sequence_id, project=target)
    from . import details
    details.carry(item, actor, source, target)
    record(WorkEvent.Kind.PROMOTED, actor_id=actor.pk, item=item, prior_version=expected_version,
           source=source, changed_fields=("project", "state"))
    return _view(item)


@dataclass(frozen=True)
class Agenda:
    today: date
    overdue: tuple[WorkItem, ...]
    due_today: tuple[WorkItem, ...]
    upcoming: tuple[WorkItem, ...]
    truncated: tuple[str, ...]


def _memberships(actor):
    """Every project this person can use now, by the same rules _scope applies to one."""
    from work_ledger.models import PersonalSpace
    workspaces = WorkspaceMember.objects.filter(
        member_id=actor.pk, is_active=True, role__in=_ROLES, workspace__deleted_at__isnull=True
    ).exclude(workspace_id__in=PersonalSpace.objects.exclude(user_id=actor.pk).values("workspace_id"))
    return ProjectMember.objects.filter(
        workspace_id__in=workspaces.values("workspace_id"), member_id=actor.pk, is_active=True, role__in=_ROLES,
        project__archived_at__isnull=True, project__deleted_at__isnull=True)


def _across(memberships):
    """Every live item in these projects, by the same rules _visible applies to one project."""
    return Issue.issue_objects.filter(
        project_id__in=memberships.values("project_id"), workspace_id=F("project__workspace_id"),
        state__project_id=F("project_id"), state__workspace_id=F("workspace_id"), state__deleted_at__isnull=True)


@transaction.atomic
def agenda(actor, workspace_id=None, *, timezone_name, horizon_days=7, limit=50):
    """Open dated items by the person's own local date, in one workspace or everywhere they belong."""
    if workspace_id is None:
        _person(actor)
    else:
        _account(actor, workspace_id)
    if not isinstance(timezone_name, str) or timezone_name not in available_timezones():
        raise ValidationError("Unknown timezone")
    if type(horizon_days) is not int or not 1 <= horizon_days <= 90:
        raise ValidationError("Horizon must be 1–90 days")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValidationError("Limit must be 1–100")
    today = timezone.now().astimezone(ZoneInfo(timezone_name)).date()
    memberships = _memberships(actor)
    if workspace_id is not None:
        memberships = memberships.filter(workspace_id=workspace_id)
    items = (_across(memberships)
        .exclude(state__group__in=(StateGroup.COMPLETED, StateGroup.CANCELLED))
        .select_related("state").order_by("target_date", "created_at", "id"))
    buckets, truncated = {}, []
    for name, dates in (("overdue", Q(target_date__lt=today)), ("due_today", Q(target_date=today)),
                        ("upcoming", Q(target_date__gt=today, target_date__lte=today + timedelta(days=horizon_days)))):
        rows = list(items.filter(dates)[:limit + 1])
        if len(rows) > limit:
            truncated.append(name)
        buckets[name] = tuple(_view(row) for row in rows[:limit])
    return Agenda(today=today, truncated=tuple(truncated), **buckets)
