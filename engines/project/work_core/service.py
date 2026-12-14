# SPDX-License-Identifier: AGPL-3.0-only
"""Internal, test-only work item service. No HTTP routes or independent task store."""
from dataclasses import dataclass
from datetime import date
from uuid import UUID, uuid5

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError, ObjectDoesNotExist
from django.db import transaction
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
                    issue.priority, issue.target_date, issue.state.group)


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
    existing = Issue._base_manager.filter(pk=item_id).first()
    if existing is not None:
        visible = _visible(project).select_related("state").filter(pk=item_id, created_by_id=actor.pk).first()
        if visible is None or (visible.name, visible.priority, visible.target_date) != (title, priority, due_date):
            raise CaptureConflict("Capture token cannot be reused")
        return _view(visible)
    state = State.objects.filter(project=project, workspace_id=workspace_id,
                                 default=True, is_triage=False, group__in=(StateGroup.BACKLOG, StateGroup.UNSTARTED)).first()
    if state is None:
        raise ValidationError("Project needs a default open state")
    issue = Issue(id=item_id, project=project, workspace_id=workspace_id,
                  state=state, name=title, priority=priority, target_date=due_date)
    issue.save(created_by_id=actor.pk)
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
