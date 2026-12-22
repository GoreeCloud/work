# SPDX-License-Identifier: AGPL-3.0-only
"""Internal, test-only work item service. No HTTP routes or independent task store."""
from dataclasses import dataclass
import hashlib
import json
from datetime import date, datetime
from uuid import UUID, uuid5

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError, ObjectDoesNotExist
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from plane.db.models import Issue, Project, ProjectMember, State, User, WorkspaceMember
from plane.db.models.state import StateGroup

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


class CaptureConflict(Exception):
    """Capture token is already used for different or unavailable content."""


def _uuid(value):
    if not isinstance(value, UUID):
        raise ValidationError("Expected a UUID")
    return value


def _scope(actor, workspace_id, project_id):
    if not getattr(settings, "WORK_ITEM_CORE_FIXTURE_ENABLED", False):
        raise PermissionDenied("Work core fixture is disabled")
    if not isinstance(actor, User) or not actor.is_authenticated or not actor.pk:
        raise PermissionDenied("Authentication required")
    _uuid(workspace_id)
    _uuid(project_id)
    # Recheck authoritative user and explicit memberships, never trust a client role.
    if not User.objects.select_for_update().filter(pk=actor.pk, is_active=True, is_bot=False).exists():
        raise PermissionDenied("Active human account required")
    if not WorkspaceMember.objects.select_for_update().filter(
        workspace_id=workspace_id, member_id=actor.pk, is_active=True,
        role__in=_ROLES, deleted_at__isnull=True
    ).exists():
        raise PermissionDenied("Workspace access required")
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
def capture(actor, workspace_id, project_id, capture_token, title, *, priority="none", due_date=None):
    project = _scope(actor, workspace_id, project_id)
    _uuid(capture_token)
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 255:
        raise ValidationError("Title must contain 1–255 characters")
    title = title.strip()
    if not isinstance(priority, str) or priority not in _PRIORITIES:
        raise ValidationError("Invalid priority")
    if due_date is not None and type(due_date) is not date:
        raise ValidationError("Expected a date")
    # Stable per-actor, per-project capture identity. Never duplicate an existing row.
    item_id = uuid5(_NAMESPACE, f"{actor.pk}:{workspace_id}:{project_id}:{capture_token}")
    # Store only a request digest and the scoped item UUID; never a duplicate task.
    from work_ledger.models import CaptureReceipt
    payload = json.dumps([str(item_id), title, priority, due_date.isoformat() if due_date else None],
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
    state = State.objects.filter(project=project, workspace_id=workspace_id,
                                 default=True, is_triage=False, group__in=(StateGroup.BACKLOG, StateGroup.UNSTARTED)).first()
    if state is None:
        raise ValidationError("Project needs a default open state")
    issue = Issue(id=item_id, project=project, workspace_id=workspace_id,
                  state=state, name=title, priority=priority, target_date=due_date)
    issue.save(created_by_id=actor.pk)
    CaptureReceipt.objects.create(item_id=item_id, request_digest=digest)
    return _view(issue)


@transaction.atomic
def read(actor, workspace_id, project_id, item_id):
    project = _scope(actor, workspace_id, project_id)
    item = _visible(project).select_related("state").filter(pk=_uuid(item_id)).first()
    if item is None:
        raise ObjectDoesNotExist("Work item unavailable")
    return _view(item)


@transaction.atomic
def inbox(actor, workspace_id, project_id, *, limit=50):
    project = _scope(actor, workspace_id, project_id)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValidationError("Limit must be 1–100")
    rows = list(_visible(project).exclude(state__group__in=(StateGroup.COMPLETED, StateGroup.CANCELLED))
                .select_related("state").order_by("-created_at", "id")[:limit+1])
    return tuple(_view(item) for item in rows[:limit]), len(rows) > limit


class EditConflict(Exception):
    """The client read a revision that is no longer current."""


_UNSET = object()


def _aware(value):
    if not isinstance(value, datetime) or timezone.is_naive(value):
        raise ValidationError("Expected a timezone-aware datetime")
    return value


@transaction.atomic
def edit(actor, workspace_id, project_id, item_id, *, expected_version,
         title=_UNSET, priority=_UNSET, due_date=_UNSET, state_id=_UNSET):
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
        state = State.objects.select_for_update().filter(pk=_uuid(state_id), project=project,
                    workspace_id=workspace_id, is_triage=False,
                    group__in=(StateGroup.BACKLOG, StateGroup.UNSTARTED, StateGroup.STARTED,
                               StateGroup.COMPLETED, StateGroup.CANCELLED)).first()
        if state is None:
            raise ValidationError("State must belong to this project")
        changes["state"] = state
    changed = False
    for field, value in changes.items():
        if getattr(item, field) != value:
            setattr(item, field, value)
            changed = True
    if changed:
        item.updated_by_id = actor.pk
        item.save(disable_auto_set_user=True)
        if item.updated_at <= expected_version:
            raise EditConflict("Unable to advance revision safely")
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
