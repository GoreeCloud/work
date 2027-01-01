# SPDX-License-Identifier: AGPL-3.0-only
"""A private inbox for each person, a way back when it was deleted, and the list of places they can use."""
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from secrets import token_hex
from uuid import UUID

from django.apps import apps
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.utils import timezone
from plane.db.models import (DEFAULT_STATES, Issue, IssueSequence, Project, ProjectIdentifier, ProjectMember, State,
                             Workspace, WorkspaceMember)

from .service import _memberships, _person, _scope

# The engine deletes the contents of a workspace in the background, after the workspace itself.
SETTLE = timedelta(minutes=10)


@dataclass(frozen=True)
class SpaceProject:
    id: UUID
    name: str
    inbox: bool


@dataclass(frozen=True)
class Space:
    id: UUID
    name: str
    personal: bool
    projects: tuple[SpaceProject, ...]


@dataclass(frozen=True)
class SpaceState:
    """state is "none", "ready", "inbox_deleted" or "deleted"; items counts what a restore would bring back."""
    state: str
    deleted_at: datetime | None = None
    gone_for_good_at: datetime | None = None
    items: int = 0


def _new_inbox(workspace, actor):
    by = {"created_by_id": actor.pk}
    inbox = Project(name="Inbox", identifier="INBOX", workspace=workspace, network=0)
    inbox.save(**by)
    ProjectIdentifier.objects.create(name=inbox.identifier, project=inbox, workspace=workspace)
    ProjectMember(project=inbox, member_id=actor.pk, role=20).save(**by)
    for state in DEFAULT_STATES:
        if state["group"] != "triage":
            State(project=inbox, **state).save(**by)
    return inbox


def _new_space(actor):
    by = {"created_by_id": actor.pk}
    # The address is random: it must not reveal whose space it is. The engine adds twelve characters when it deletes
    # a workspace and allows 48 in all, so a longer one could not be deleted.
    workspace = Workspace(name="Personal", slug=f"personal-{token_hex(12)}", owner_id=actor.pk)
    workspace.save(**by)
    WorkspaceMember(workspace=workspace, member_id=actor.pk, role=20).save(**by)
    return workspace, _new_inbox(workspace, actor)


@transaction.atomic
def ensure_personal_space(actor):
    """Return this person's space, creating it once. A deleted one is not replaced while it can still be restored."""
    from work_ledger.models import PersonalSpace
    _person(actor)  # Locks the account, so two sign-ins cannot both create one.
    existing = PersonalSpace.objects.filter(user_id=actor.pk).first()
    if existing is not None:
        return existing
    workspace, inbox = _new_space(actor)
    return PersonalSpace.objects.create(user_id=actor.pk, workspace=workspace, inbox=inbox)


def _own(actor):
    """This person's space with its workspace and inbox, deleted or not. Call inside a transaction."""
    from work_ledger.models import PersonalSpace
    _person(actor)
    space = PersonalSpace.objects.filter(user_id=actor.pk).first()
    if space is None:
        return None, None, None
    return (space, Workspace._base_manager.select_for_update().get(pk=space.workspace_id),
            Project._base_manager.select_for_update().get(pk=space.inbox_id))


def _deleted_with(root, column):
    """What the engine deleted because it deleted root. Anything deleted before that was deleted on purpose."""
    for model in apps.get_models():
        columns = {field.attname for field in model._meta.concrete_fields}
        if {column, "deleted_at"} <= columns:
            yield model, model._base_manager.filter(**{column: root.pk}, deleted_at__gte=root.deleted_at)


def _state(workspace, inbox):
    if workspace is None:
        return SpaceState("none")
    root, column = (workspace, "workspace_id") if workspace.deleted_at else (inbox, "project_id")
    if root.deleted_at is None:
        return SpaceState("ready")
    items = sum(rows.count() for model, rows in _deleted_with(root, column) if model is Issue)
    if root is workspace and inbox.deleted_at and inbox.deleted_at < workspace.deleted_at:
        items += sum(rows.filter(deleted_at__lt=workspace.deleted_at).count()
                     for model, rows in _deleted_with(inbox, "project_id") if model is Issue)
    first = min(moment for moment in (workspace.deleted_at, inbox.deleted_at) if moment)
    return SpaceState("deleted" if root is workspace else "inbox_deleted", root.deleted_at,
                      first + timedelta(days=settings.HARD_DELETE_AFTER_DAYS), items)


@transaction.atomic
def space_state(actor):
    return _state(*_own(actor)[1:])


def _settled(state):
    if state.state == "none":
        raise ValidationError("This person has no personal space; the next sign-in makes one")
    if state.state == "ready":
        raise ValidationError("This personal space is not deleted")
    if timezone.now() - state.deleted_at < SETTLE:
        raise ValidationError("Deleted less than ten minutes ago; the engine may still be at work. Try again later")


def _undelete(root, column, owner_id):
    for model, rows in _deleted_with(root, column):
        keys = list(rows.values_list("pk", flat=True))
        rows = model._base_manager.filter(pk__in=keys)
        rows.update(deleted_at=None)
        # Deleting also forgets who made these. In a personal space it was always the owner.
        if model in (WorkspaceMember, Project, ProjectMember, State, Issue):
            rows.filter(created_by_id__isnull=True).update(created_by_id=owner_id)
    type(root)._base_manager.filter(pk=root.pk).update(deleted_at=None, created_by_id=owner_id)
    # It also forgets which number belongs to which item. An item deleted earlier on purpose stays without one.
    live = Issue._base_manager.filter(project_id=OuterRef("project_id"), sequence_id=OuterRef("sequence"),
                                      deleted_at__isnull=True)
    IssueSequence._base_manager.filter(**{column: root.pk}, issue_id__isnull=True).update(
        issue_id=Subquery(live.values("pk")[:1]))


@transaction.atomic
def restore_space(actor):
    """Bring a deleted space back with everything that was deleted with it. Returns how many items came back."""
    space, workspace, inbox = _own(actor)
    state = _state(workspace, inbox)
    _settled(state)
    if workspace.deleted_at:
        _undelete(workspace, "workspace_id", actor.pk)
        Workspace._base_manager.filter(pk=workspace.pk).update(slug=re.sub(r"__\d+$", "", workspace.slug))
        inbox = Project._base_manager.get(pk=inbox.pk)
    if inbox.deleted_at:  # Deleted by itself, before or without the workspace.
        _undelete(inbox, "project_id", actor.pk)
    try:
        _scope(actor, workspace.pk, inbox.pk)
    except PermissionDenied:
        raise ValidationError("The owner could still not use this space, so nothing was changed") from None
    return state.items


@transaction.atomic
def replace_space(actor):
    """Give this person an empty space instead of the deleted one. Returns how many items stay deleted."""
    space, workspace, inbox = _own(actor)
    state = _state(workspace, inbox)
    _settled(state)
    if workspace.deleted_at:
        space.workspace, space.inbox = _new_space(actor)
    else:
        space.inbox = _new_inbox(workspace, actor)
    space.save(update_fields=["workspace", "inbox"])
    return state.items


@transaction.atomic
def spaces(actor):
    """Workspaces and projects this person can use now, personal space first."""
    from work_ledger.models import PersonalSpace
    _person(actor)
    own = PersonalSpace.objects.filter(user_id=actor.pk).first()
    found = {}
    for row in _memberships(actor).select_related("project", "workspace").order_by("project__name", "project_id"):
        found.setdefault(row.workspace, []).append(
            SpaceProject(row.project_id, row.project.name, own is not None and row.project_id == own.inbox_id))
    result = [Space(workspace.pk, workspace.name, own is not None and workspace.pk == own.workspace_id, tuple(projects))
              for workspace, projects in found.items()]
    return tuple(sorted(result, key=lambda space: (not space.personal, space.name.casefold(), str(space.id))))
