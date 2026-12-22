# SPDX-License-Identifier: AGPL-3.0-only
"""A private inbox for each person, and the list of places they can use."""
from dataclasses import dataclass
from uuid import UUID, uuid4

from django.db import transaction
from plane.db.models import (DEFAULT_STATES, Project, ProjectIdentifier, ProjectMember, State, Workspace,
                             WorkspaceMember)

from .service import _memberships, _person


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


@transaction.atomic
def ensure_personal_space(actor):
    """Return this person's space, creating it once. A deleted one is never silently replaced."""
    from work_ledger.models import PersonalSpace
    _person(actor)  # Locks the account, so two sign-ins cannot both create one.
    existing = PersonalSpace.objects.filter(user_id=actor.pk).first()
    if existing is not None:
        return existing
    by = {"created_by_id": actor.pk}
    # The address is random: it must not reveal whose space it is.
    workspace = Workspace(name="Personal", slug=f"personal-{uuid4().hex}", owner_id=actor.pk)
    workspace.save(**by)
    WorkspaceMember(workspace=workspace, member_id=actor.pk, role=20).save(**by)
    inbox = Project(name="Inbox", identifier="INBOX", workspace=workspace, network=0)
    inbox.save(**by)
    ProjectIdentifier.objects.create(name=inbox.identifier, project=inbox, workspace=workspace)
    ProjectMember(project=inbox, member_id=actor.pk, role=20).save(**by)
    for state in DEFAULT_STATES:
        if state["group"] != "triage":
            State(project=inbox, **state).save(**by)
    return PersonalSpace.objects.create(user_id=actor.pk, workspace=workspace, inbox=inbox)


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
