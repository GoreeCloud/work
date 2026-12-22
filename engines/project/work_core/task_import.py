# SPDX-License-Identifier: AGPL-3.0-only
"""Bring a read Task Projects plan into one workspace, all or nothing, and prove it matches.

Each folder becomes a private project and each file one item. Items keep their numbers, so
BKP-006 is still BKP-6, and hold the file's exact text. Running it again changes only what
changed in the files, and never overwrites something edited in Work.
"""
import html
from dataclasses import dataclass, field

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max
from plane.db.models import (DEFAULT_STATES, Issue, IssueSequence, Project, ProjectIdentifier, ProjectMember, State,
                             WorkspaceMember)

from .service import _account
from .task_files import digest

SOURCE = "goreecloud-task-projects"
_STATE_NAMES = {"planned": "Backlog", "ready": "Todo", "in-progress": "In Progress", "blocked": "Blocked",
                "completed": "Done", "cancelled": "Cancelled"}
_PRIORITY = {"Critical": "urgent", "High": "high", "Normal": "medium", "Low": "low", "Optional": "none"}
_OPEN, _CLOSE = '<pre data-work-source="markdown">', "</pre>"


class TaskImportError(Exception):
    """Nothing was changed. Reasons lists every cause found."""

    def __init__(self, reasons):
        self.reasons = tuple(reasons)
        super().__init__("; ".join(self.reasons))


@dataclass
class Result:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def to_body(text):
    """Store Markdown as inert, escaped text, so nothing in a file can run in a browser."""
    return _OPEN + html.escape(text) + _CLOSE


def from_body(body):
    if not (body.startswith(_OPEN) and body.endswith(_CLOSE)):
        return None
    return html.unescape(body[len(_OPEN):-len(_CLOSE)])


def _administrator(actor, workspace_id):
    from work_ledger.models import PersonalSpace
    _account(actor, workspace_id)
    if not WorkspaceMember.objects.filter(workspace_id=workspace_id, member_id=actor.pk, role=20, is_active=True,
                                          workspace__deleted_at__isnull=True).exists():
        raise PermissionDenied("Workspace administrator required")
    if PersonalSpace.objects.filter(workspace_id=workspace_id).exists():
        raise TaskImportError(["Choose a shared workspace, not a personal one"])


def _new_project(actor, workspace_id, source):
    if Project.objects.filter(workspace_id=workspace_id, identifier=source.prefix).exists():
        raise TaskImportError([f"{source.name}: this workspace already has a project with prefix {source.prefix}"])
    by = {"created_by_id": actor.pk}
    project = Project(name=source.name, identifier=source.prefix, workspace_id=workspace_id, network=0,
                      description=source.text, external_source=SOURCE, external_id=source.name)
    project.save(**by)
    ProjectIdentifier.objects.create(name=project.identifier, project=project, workspace_id=workspace_id)
    ProjectMember(project=project, member_id=actor.pk, role=20).save(**by)
    for state in DEFAULT_STATES:
        if state["group"] != "triage":
            State(project=project, **state).save(**by)
    State(project=project, name="Blocked", color="#E5484D", group="unstarted").save(**by)
    return project


def _values(project, task):
    states = State.objects.filter(project=project, name=_STATE_NAMES[task.status])
    state = states.first()
    if state is None:
        raise TaskImportError([f"{task.id}: its project has no state named {_STATE_NAMES[task.status]}"])
    return {"name": task.title, "state": state, "priority": _PRIORITY[task.priority], "target_date": task.due,
            "description_html": to_body(task.text)}


def _new_item(actor, project, task):
    from work_ledger.models import WorkEvent
    from work_ledger.outbox import record
    if IssueSequence.objects.filter(project=project, sequence=task.number, issue__isnull=False).exists():
        raise TaskImportError([f"{task.id}: Work has already used this number for another item"])
    item = Issue(project=project, workspace_id=project.workspace_id, external_source=SOURCE, external_id=task.id,
                 **_values(project, task))
    item.save(created_by_id=actor.pk)
    # Issue.save hands out the next free number; the task keeps the one it already has.
    Issue.objects.filter(pk=item.pk).update(sequence_id=task.number)
    IssueSequence.objects.filter(issue=item).update(sequence=task.number)
    record(WorkEvent.Kind.IMPORTED, actor_id=actor.pk, item=item)
    return item


def _update_item(actor, item, task):
    from work_ledger.models import WorkEvent
    from work_ledger.outbox import record
    public = {"name": "title", "state": "state", "priority": "priority", "target_date": "due_date",
              "description_html": "body"}
    changed, before = [], item.updated_at
    for name, value in _values(item.project, task).items():
        if getattr(item, name) != value:
            setattr(item, name, value)
            changed.append(public[name])
    if changed:
        item.updated_by_id = actor.pk
        item.save(disable_auto_set_user=True)
        record(WorkEvent.Kind.EDITED, actor_id=actor.pk, item=item, prior_version=before, changed_fields=changed)
    return bool(changed)


def _fingerprint(task):
    """Everything the import takes from a task, including decisions made outside its file."""
    return digest("\n".join((task.title, task.status, task.priority, str(task.due), task.sha256)))


def _reserve(project, last_issued):
    """Numbers up to the last issued one are spent, even when their task is finished and gone."""
    if (IssueSequence.objects.filter(project=project).aggregate(top=Max("sequence"))["top"] or 0) < last_issued:
        IssueSequence.objects.create(project=project, issue=None, sequence=last_issued)


@transaction.atomic
def import_plan(actor, workspace_id, plan):
    """Apply a plan without problems. Any failure undoes everything."""
    from work_ledger.models import ImportedRecord
    if plan.problems:
        raise TaskImportError(plan.problems)
    _administrator(actor, workspace_id)
    result = Result()
    records = {row.path: row for row in ImportedRecord.objects.select_for_update().filter(workspace_id=workspace_id)}
    seen = set()

    def settle(path, name, fingerprint, find, create, update):
        seen.add(path)
        record = records.get(path)
        if record is None:
            target = create()
            ImportedRecord.objects.create(workspace_id=workspace_id, path=path, target_id=target.pk,
                                          fingerprint=fingerprint, version=target.updated_at)
            result.created.append(name)
            return target
        target = find(record.target_id)
        if target is None or target.updated_at != record.version:
            result.kept.append(name)  # Changed or deleted in Work since the last import.
        elif record.fingerprint == fingerprint:
            result.unchanged.append(name)
        else:
            update(target)
            record.fingerprint, record.version = fingerprint, target.updated_at
            record.save(update_fields=["fingerprint", "version"])
            result.updated.append(name)
        return target

    for source in plan.projects:
        def change_index(project, source=source):
            project.description = source.text
            project.updated_by_id = actor.pk
            project.save(disable_auto_set_user=True)
        project = settle(
            source.path, source.path, source.sha256,
            lambda pk: Project.objects.select_for_update().filter(pk=pk, workspace_id=workspace_id).first(),
            lambda source=source: _new_project(actor, workspace_id, source), change_index)
        if project is None:
            raise TaskImportError([f"{source.name}: its project was deleted in Work"])
        for task in source.tasks:
            settle(task.path, task.id, _fingerprint(task),
                   lambda pk: Issue.objects.select_for_update(of=("self",)).filter(pk=pk).first(),
                   lambda project=project, task=task: _new_item(actor, project, task),
                   lambda item, task=task: _update_item(actor, item, task))
        _reserve(project, source.last_issued)
    # A finished task's file is deleted at the source. Say so; closing the item stays a person's decision.
    result.missing.extend(sorted(records.keys() - seen))
    differences = compare(actor, workspace_id, plan, skip=result.kept)
    if differences:
        raise TaskImportError(differences)
    return result


@transaction.atomic
def compare(actor, workspace_id, plan, skip=()):
    """List every way the workspace differs from the plan. Empty means it matches exactly."""
    from work_ledger.models import ImportedRecord
    _administrator(actor, workspace_id)
    if plan.problems:
        return list(plan.problems)
    records = dict(ImportedRecord.objects.filter(workspace_id=workspace_id).values_list("path", "target_id"))
    found = []
    for source in plan.projects:
        project = Project.objects.filter(pk=records.get(source.path), workspace_id=workspace_id).first()
        if project is None:
            found.append(f"{source.path}: not in Work")
            continue
        wrong = [name for name, same in (
            ("prefix", project.identifier == source.prefix), ("privacy", project.network == 0),
            ("text", source.path in skip or project.description == source.text),
            ("last issued number", (IssueSequence.objects.filter(project=project).aggregate(
                top=Max("sequence"))["top"] or 0) >= source.last_issued)) if not same]
        if wrong:
            found.append(f"{source.path}: different {', '.join(wrong)}")
        for task in source.tasks:
            if task.id in skip:
                continue
            item = Issue.objects.select_related("state").filter(pk=records.get(task.path), project=project).first()
            if item is None:
                found.append(f"{task.id}: not in its project")
                continue
            wrong = [name for name, same in (
                ("number", item.sequence_id == task.number and IssueSequence.objects.filter(
                    issue=item, project=project, sequence=task.number).count() == 1),
                ("title", item.name == task.title), ("status", item.state.name == _STATE_NAMES[task.status]),
                ("priority", item.priority == _PRIORITY[task.priority]), ("due date", item.target_date == task.due),
                ("text", from_body(item.description_html) == task.text)) if not same]
            if wrong:
                found.append(f"{task.id}: different {', '.join(wrong)}")
    return found
