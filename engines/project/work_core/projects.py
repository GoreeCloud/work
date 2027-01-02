# SPDX-License-Identifier: AGPL-3.0-only
"""Making a project and choosing how work moves through it. Nobody gains an account or a workspace here."""
import re
from uuid import uuid5

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from plane.db.models import Issue, Project, ProjectIdentifier, ProjectMember, State, Workspace, WorkspaceMember
from plane.db.models.state import StateGroup

from .details import Step, steps_of
from .service import _ROLES, _account, _person, _scope, _uuid

PICTURES = {"globe": "Website", "phone": "App", "building": "Building", "page": "Document", "layers": "Layers"}
COLORS = {"coral": "#FF6B4A", "yellow": "#FFC83D", "green": "#1FA971", "sky": "#8FD3F4", "lilac": "#B9A5F0"}
# Approved by the founder on January 1, 2027.
STANDARD = (("Backlog", StateGroup.BACKLOG, "#5B7185"), ("To do", StateGroup.UNSTARTED, "#8FD3F4"), ("In progress", StateGroup.STARTED, "#FFC83D"),
            ("In review", StateGroup.STARTED, "#FF6B4A"), ("Done", StateGroup.COMPLETED, "#1FA971"))
MOST_STEPS = 12
_KEY = re.compile(r"[A-Z][A-Z0-9]{0,6}")
_OPEN = (StateGroup.BACKLOG, StateGroup.UNSTARTED)


class Taken(Exception):
    """Another project in the same workspace already has this name or short name."""

    def __init__(self, what):
        super().__init__(what)
        self.what = what


class StepInUse(Exception):
    """Items are still in this step."""


def _words(name, longest):
    name = " ".join(name.split()) if isinstance(name, str) and "\0" not in name else ""
    if not name or len(name) > longest:
        raise ValidationError("Needs a name")
    return name


def _checked(name, key, picture, color):
    key = key.strip().upper() if isinstance(key, str) else ""
    if not _KEY.fullmatch(key) or picture not in PICTURES or color not in COLORS:
        raise ValidationError("Invalid short name, picture or color")
    return _words(name, 80), key, {"in_use": "icon", "icon": {"name": picture, "color": COLORS[color]}}


def _free(workspace_id, name, key, but=None):
    others = Project.objects.filter(workspace_id=workspace_id).exclude(pk=but)
    if others.filter(name=name).exists():
        raise Taken("name")
    if others.filter(identifier=key).exists():
        raise Taken("key")


@transaction.atomic
def homes(actor):
    """Workspaces where this person may start a project: the shared ones, or else their own space."""
    from work_ledger.models import PersonalSpace
    from .personal import ensure_personal_space
    _person(actor)
    own = ensure_personal_space(actor)
    rows = Workspace.objects.filter(pk__in=WorkspaceMember.objects.filter(
        member_id=actor.pk, is_active=True, role__in=_ROLES).exclude(
        workspace_id__in=PersonalSpace.objects.values("workspace_id")).values("workspace_id")).order_by("name", "id")
    return [(row.pk, row.name) for row in rows] or [(own.workspace_id, "Only you")]


@transaction.atomic
def create(actor, token, name, key, picture, color, workspace_id):
    """A new project for everyone who is already in this workspace. Sending the same page twice makes one."""
    from work_ledger.models import PersonalSpace
    name, key, look = _checked(name, key, picture, color)
    _account(actor, _uuid(workspace_id))
    # One at a time in a workspace, so that two people cannot take one name together.
    Workspace.objects.select_for_update().get(pk=workspace_id)
    project_id = uuid5(_uuid(token), str(actor.pk))
    if Project._base_manager.filter(pk=project_id).exists():
        return change(actor, workspace_id, project_id, name, key, picture, color)
    _free(workspace_id, name, key)
    by = {"created_by_id": actor.pk}
    personal = PersonalSpace.objects.filter(workspace_id=workspace_id).exists()
    project = Project(id=project_id, name=name, identifier=key, workspace_id=workspace_id, network=0 if personal else 2, logo_props=look, cycle_view=True, module_view=True, issue_views_view=True)
    project.save(**by)
    ProjectIdentifier.objects.create(name=key, project=project, workspace_id=workspace_id)
    for member_id, role in WorkspaceMember.objects.filter(workspace_id=workspace_id, is_active=True, role__in=_ROLES).values_list("member_id", "role"):
        ProjectMember(project=project, member_id=member_id, role=20 if member_id == actor.pk else role).save(**by)
    for at, (step, group, shade) in enumerate(STANDARD):
        State(project=project, name=step, group=group, color=shade, sequence=(at + 1) * 15000, default=group == StateGroup.UNSTARTED).save(**by)
    return project


def _led(actor, workspace_id, project_id):
    """The project, for someone who leads it. Its picture, short name and steps are the same for everyone in it."""
    project = _scope(actor, workspace_id, project_id)
    if not leads(actor, project.pk):
        raise PermissionDenied("Only people who lead this project can change it")
    return project


def leads(actor, project_id):
    return ProjectMember.objects.filter(project_id=project_id, member_id=actor.pk, is_active=True, role=20).exists()


@transaction.atomic
def change(actor, workspace_id, project_id, name, key, picture, color):
    name, key, look = _checked(name, key, picture, color)
    Workspace.objects.select_for_update().get(pk=_uuid(workspace_id))
    project = _led(actor, workspace_id, project_id)
    _free(workspace_id, name, key, project.pk)
    if key != project.identifier:
        ProjectIdentifier.objects.filter(project=project).update(name=key)
    project.name, project.identifier, project.logo_props = name, key, look
    project.updated_by_id = actor.pk
    project.save(disable_auto_set_user=True)
    return project


@transaction.atomic
def steps(actor, workspace_id, project_id):
    """The steps with how many items are in each, counting every one that a removed step would leave without a home."""
    project = _scope(actor, workspace_id, project_id)
    used = dict(Issue.objects.filter(project=project).order_by().values_list("state_id").annotate(n=Count("id")))
    return tuple(Step(step.id, step.name, step.group, step.kind, step.default, used.get(step.id, 0)) for step in steps_of([project.pk])[project.pk])


def _step(project, step_id):
    row = State.objects.select_for_update().filter(pk=_uuid(step_id), project=project, is_triage=False).first()
    if row is None:
        raise ValidationError("Unknown step")
    return row


@transaction.atomic
def add_step(actor, workspace_id, project_id, name):
    """A new step for work that has begun, just before the finished ones."""
    project = _led(actor, workspace_id, project_id)
    name, rows = _words(name, 40), list(State.objects.select_for_update().filter(project=project, is_triage=False).order_by("sequence", "created_at", "id"))
    if any(row.name.casefold() == name.casefold() for row in rows):
        raise Taken("step")
    if len(rows) >= MOST_STEPS:
        raise ValidationError("Too many steps")
    made = State(project=project, name=name, group=StateGroup.STARTED, color="#FF6B4A")
    made.save(created_by_id=actor.pk)
    at = next((at for at, row in enumerate(rows) if row.group in (StateGroup.COMPLETED, StateGroup.CANCELLED)), len(rows))
    _order([*rows[:at], made, *rows[at:]])


def _order(rows):
    for at, row in enumerate(rows):
        State.objects.filter(pk=row.pk).update(sequence=(at + 1) * 15000)


@transaction.atomic
def rename_step(actor, workspace_id, project_id, step_id, name):
    project, name = _led(actor, workspace_id, project_id), _words(name, 40)
    row = _step(project, step_id)
    if any(other.casefold() == name.casefold() for other in State.objects.filter(project=project).exclude(pk=row.pk).values_list("name", flat=True)):
        raise Taken("step")
    row.name = name
    row.save(disable_auto_set_user=True)


@transaction.atomic
def order_steps(actor, workspace_id, project_id, step_ids):
    """Put the steps in this order. It has to name every one of them, so an old page cannot drop a new step."""
    project = _led(actor, workspace_id, project_id)
    rows = {row.pk: row for row in State.objects.select_for_update().filter(project=project, is_triage=False)}
    if len(step_ids) != len(rows) or set(step_ids) != set(rows):
        raise ValidationError("The steps have changed")
    _order([rows[key] for key in step_ids])


@transaction.atomic
def remove_step(actor, workspace_id, project_id, step_id):
    """Only an empty step goes. A project keeps one step to begin in and one to finish in."""
    project = _led(actor, workspace_id, project_id)
    row = _step(project, step_id)
    if Issue._base_manager.filter(state=row, deleted_at__isnull=True).exists():
        raise StepInUse
    rest = State.objects.filter(project=project, is_triage=False).exclude(pk=row.pk)
    first = rest.filter(group__in=_OPEN).order_by("sequence").first()
    if first is None or not rest.filter(group=StateGroup.COMPLETED).exists():
        raise ValidationError("A project needs a step to begin in and one to finish in")
    State.objects.filter(pk=row.pk).update(deleted_at=timezone.now(), default=False)
    if row.default:
        State.objects.filter(pk=first.pk).update(default=True)
