# SPDX-License-Identifier: AGPL-3.0-only
"""Cycles say when, modules say what something belongs to, and views keep a filter. All of them live in the engine's own records.

Everyone who can change a project's items can plan with them. Removing one never removes an item.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as tz
from uuid import UUID
from zoneinfo import ZoneInfo

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from plane.db.models import Cycle, CycleIssue, IssueAssignee, IssueView, Module, ModuleIssue
from plane.db.models.state import StateGroup

from .details import Who, _open_item, _record, labels, members, remember, steps_of
from .service import _across, _memberships, _person, _scope, _uuid, _visible

LONGEST, MOST, LONGEST_TEXT, LONGEST_CYCLE = 60, 100, 500, timedelta(days=366)
LATE, WEEK, NO_DATE = "late", "week", "none"
PRIORITIES = ("urgent", "high", "medium", "low", "none")


class Overlap(Exception):
    """Another cycle already has some of these days."""


class NameTaken(Exception):
    """Another module or view in this project has this name."""


@dataclass(frozen=True)
class CycleInfo:
    """`when` is "over", "now" or "next"."""
    id: UUID
    name: str
    start: date
    end: date
    when: str
    done: int
    total: int
    left: int  # Open items, which a cycle that is over still holds on to.


@dataclass(frozen=True)
class ModuleInfo:
    id: UUID
    name: str
    text: str
    lead: Who | None
    due: date | None
    done: int
    total: int


@dataclass(frozen=True)
class ViewInfo:
    id: UUID
    name: str
    only: dict
    private: bool
    mine: bool


def _project(actor, project_id):
    """The project, checked and locked for this person. Drafts have no plans."""
    from work_ledger.models import PersonalSpace
    _person(actor)
    workspace = _memberships(actor).filter(project_id=_uuid(project_id)).values_list("workspace_id", flat=True).first()
    if workspace is None or PersonalSpace.objects.filter(inbox_id=project_id).exists():
        raise ObjectDoesNotExist("Project unavailable")
    return _scope(actor, workspace, project_id)


def _words(text, longest, needed=True):
    text = " ".join(text.split()) if isinstance(text, str) and "\0" not in text else None
    if text is None or len(text) > longest or needed and not text:
        raise ValidationError("Needs a name")
    return text


def _one(model, project, key):
    row = model.objects.select_for_update().filter(pk=_uuid(key), project=project, archived_at__isnull=True).first()
    if row is None:
        raise ObjectDoesNotExist("Unavailable")
    return row


def _named(model, project, name, but=None):
    if model.objects.filter(project=project, name__iexact=name).exclude(pk=but).exists():
        raise NameTaken
    if but is None and model.objects.filter(project=project).count() >= MOST:
        raise ValidationError("Too many")


def _counts(actor, project, model, field):
    """Cancelled items count as neither done nor to do. Items the person cannot see are not counted."""
    can = _across(_memberships(actor)).filter(project=project).exclude(state__group=StateGroup.CANCELLED)
    return {row[field]: row for row in model.objects.filter(project=project, issue__in=can).order_by().values(field).annotate(
        total=Count("id"), done=Count("id", filter=Q(issue__state__group=StateGroup.COMPLETED)))}


# Cycles

def _cycle(row, today, counts):
    start, end, count = row.start_date.date(), row.end_date.date(), counts.get(row.pk, {"total": 0, "done": 0})
    return CycleInfo(row.pk, row.name, start, end, "over" if end < today else "next" if start > today else "now", count["done"], count["total"], count["total"] - count["done"])


@transaction.atomic
def cycles(actor, project_id, today):
    """Every cycle with its days, the newest first."""
    project = _project(actor, project_id)
    counts = _counts(actor, project, CycleIssue, "cycle_id")
    return tuple(_cycle(row, today, counts) for row in Cycle.objects.filter(
        project=project, archived_at__isnull=True, start_date__isnull=False, end_date__isnull=False).order_by("-start_date", "id")[:MOST])


def _span(start, end):
    if type(start) is not date or type(end) is not date or start > end or end - start > LONGEST_CYCLE:
        raise ValidationError("A cycle needs a first and a last day")
    return datetime.combine(start, time(), tz.utc), datetime.combine(end, time(23, 59, 59), tz.utc)


@transaction.atomic
def save_cycle(actor, project_id, name, start, end, cycle_id=None):
    """A new cycle, or new days or another name for one. Two cycles never share a day."""
    project, name, (begins, ends) = _project(actor, project_id), _words(name, LONGEST), _span(start, end)
    others = Cycle.objects.filter(project=project, archived_at__isnull=True).exclude(pk=cycle_id)
    if others.filter(start_date__lte=ends, end_date__gte=begins).exists():
        raise Overlap
    if cycle_id is None and others.count() >= MOST:
        raise ValidationError("Too many cycles")
    row = Cycle(project=project, owned_by_id=actor.pk) if cycle_id is None else _one(Cycle, project, cycle_id)
    row.name, row.start_date, row.end_date, row.updated_by_id = name, begins, ends, actor.pk
    row.save(**({"created_by_id": actor.pk} if cycle_id is None else {"disable_auto_set_user": True}))
    return row.pk


def _gone(rows):
    return rows.update(deleted_at=timezone.now())


@transaction.atomic
def remove_cycle(actor, project_id, cycle_id):
    project = _project(actor, project_id)
    row = _one(Cycle, project, cycle_id)
    _gone(CycleIssue.objects.filter(cycle=row))
    _gone(Cycle.objects.filter(pk=row.pk))


@transaction.atomic
def close_cycle(actor, project_id, cycle_id, next_id=None):
    """What is still open in a cycle moves to another one, or out of it. What is done stays where it was done."""
    project = _project(actor, project_id)
    row, to = _one(Cycle, project, cycle_id), None if next_id is None else _one(Cycle, project, next_id)
    if to is not None and to.pk == row.pk:
        raise ValidationError("Choose another cycle")
    open_ = _visible(project).exclude(state__group__in=(StateGroup.COMPLETED, StateGroup.CANCELLED))
    moved = list(CycleIssue.objects.filter(cycle=row, issue__in=open_).select_related("issue"))
    for entry in moved:
        _put(entry.issue, project, actor, to)
    return len(moved)


def _put(item, project, actor, cycle):
    rows = CycleIssue.objects.filter(issue=item)
    before = rows.select_related("cycle").first()
    if (before.cycle_id if before else None) == (cycle.pk if cycle else None):
        return
    _gone(rows)
    if cycle is not None:
        CycleIssue(issue=item, cycle=cycle, project=project).save(created_by_id=actor.pk)
    remember(item, actor, [("cycles", before.cycle.name if before else "", cycle.name if cycle else "")])
    _record(actor, item, "cycle")


@transaction.atomic
def set_cycle(actor, item_id, cycle_id):
    """An item is in one cycle at a time, or in none."""
    project, item = _open_item(actor, item_id)
    _project(actor, project.pk)
    _put(item, project, actor, None if cycle_id is None else _one(Cycle, project, cycle_id))


@transaction.atomic
def open_by_day(actor, project_id, cycle_id, today, zone_name):
    """How many of the cycle's items were still open at the end of each day so far, first the number it holds in all."""
    project = _project(actor, project_id)
    row = _one(Cycle, project, cycle_id)
    start, end, zone = row.start_date.date(), row.end_date.date(), ZoneInfo(zone_name)
    items = _visible(project).filter(issue_cycle__cycle=row, issue_cycle__deleted_at__isnull=True).exclude(state__group=StateGroup.CANCELLED)
    rows = list(items.values_list("state__group", "completed_at"))
    finished = [moment.astimezone(zone).date() if moment else start for group, moment in rows if group == StateGroup.COMPLETED]
    last = min(end, today)
    return len(rows), tuple(len(rows) - sum(day <= start + timedelta(days=at) for day in finished) for at in range((last - start).days + 1)) if last >= start else ()


@transaction.atomic
def shares(actor, project_id, cycle_id):
    """Who has what in a cycle: everyone with an item in it, with how many of theirs are done."""
    project = _project(actor, project_id)
    row, found = _one(Cycle, project, cycle_id), defaultdict(lambda: [0, 0])
    items = _visible(project).filter(issue_cycle__cycle=row, issue_cycle__deleted_at__isnull=True).exclude(state__group=StateGroup.CANCELLED)
    for key, name, email, group in IssueAssignee.objects.filter(issue__in=items).values_list("assignee_id", "assignee__display_name", "assignee__email", "issue__state__group"):
        found[Who(key, name or email)][0] += group == StateGroup.COMPLETED
        found[Who(key, name or email)][1] += 1
    return tuple((who, done, total) for who, (done, total) in sorted(found.items(), key=lambda pair: (-pair[1][1], pair[0].name.casefold(), str(pair[0].id))))


# Modules

def _module(row, counts):
    lead, count = row.lead, counts.get(row.pk, {"total": 0, "done": 0})
    return ModuleInfo(row.pk, row.name, row.description, Who(lead.pk, lead.display_name or lead.email) if lead else None, row.target_date, count["done"], count["total"])


@transaction.atomic
def modules(actor, project_id):
    project = _project(actor, project_id)
    counts = _counts(actor, project, ModuleIssue, "module_id")
    return tuple(_module(row, counts) for row in Module.objects.filter(project=project, archived_at__isnull=True).select_related("lead").order_by("-sort_order", "id")[:MOST])


@transaction.atomic
def save_module(actor, project_id, name, text="", lead=None, due=None, module_id=None):
    project, name, text = _project(actor, project_id), _words(name, LONGEST), _words(text, LONGEST_TEXT, needed=False)
    if due is not None and type(due) is not date:
        raise ValidationError("Expected a date")
    _named(Module, project, name, module_id)
    row = Module(project=project) if module_id is None else _one(Module, project, module_id)
    if lead is not None and _uuid(lead) not in members(project) and lead != row.lead_id:
        raise ValidationError("Only someone in this project can look after it")
    row.name, row.description, row.lead_id, row.target_date, row.updated_by_id = name, text, lead, due, actor.pk
    row.save(**({"created_by_id": actor.pk} if module_id is None else {"disable_auto_set_user": True}))
    return row.pk


@transaction.atomic
def remove_module(actor, project_id, module_id):
    project = _project(actor, project_id)
    row = _one(Module, project, module_id)
    _gone(ModuleIssue.objects.filter(module=row))
    _gone(Module.objects.filter(pk=row.pk))


@transaction.atomic
def set_modules(actor, item_id, chosen):
    """An item can belong to more than one module."""
    project, item = _open_item(actor, item_id)
    _project(actor, project.pk)
    wanted = {row.pk: row for row in (_one(Module, project, key) for key in chosen)}
    rows = ModuleIssue.objects.filter(issue=item).select_related("module")
    now = {row.module_id: row.module for row in rows}
    gone, fresh = now.keys() - wanted.keys(), wanted.keys() - now.keys()
    if not gone and not fresh:
        return
    _gone(ModuleIssue.objects.filter(issue=item, module_id__in=gone))
    for key in sorted(fresh, key=str):
        ModuleIssue(issue=item, module=wanted[key], project=project).save(created_by_id=actor.pk)
    remember(item, actor, [("modules", "", wanted[key].name) for key in sorted(fresh, key=lambda key: wanted[key].name.casefold())]
             + [("modules", now[key].name, "") for key in sorted(gone, key=lambda key: now[key].name.casefold())])
    _record(actor, item, "modules")


@transaction.atomic
def planned(actor, item_id):
    """The cycle and the modules one item is in, by ID."""
    _, item = _open_item(actor, item_id)
    return (CycleIssue.objects.filter(issue=item, cycle__deleted_at__isnull=True).values_list("cycle_id", flat=True).first(),
            set(ModuleIssue.objects.filter(issue=item, module__deleted_at__isnull=True).values_list("module_id", flat=True)))


# Views

def check_filter(actor, project, only):
    """Only what the filter above a list can hold, and only things of this project."""
    allowed = {"who", "label", "priority", "step", "due", "open"}
    only = {key: value for key, value in only.items() if value}
    if not only or set(only) - allowed or not all(isinstance(value, str) for value in only.values()):
        raise ValidationError("A view needs a filter")
    known = {"who": {"nobody", "me", *map(str, members(project))}, "label": set(map(str, labels(project))), "priority": set(PRIORITIES),
             "step": {str(step.id) for step in steps_of([project.pk])[project.pk]}, "due": {LATE, WEEK, NO_DATE}, "open": {"1"}}
    if any(value not in known[key] for key, value in only.items()):
        raise ValidationError("Unknown filter")
    return only


@transaction.atomic
def views(actor, project_id):
    """Views for everyone in the project, and this person's own. Nobody else's private one is ever listed."""
    project = _project(actor, project_id)
    rows = IssueView.objects.filter(Q(access=1) | Q(owned_by_id=actor.pk), project=project, archived_at__isnull=True).order_by("sort_order", "id")[:2 * MOST]
    return tuple(ViewInfo(row.pk, row.name, dict(row.rich_filters["work"]), row.access == 0, row.owned_by_id == actor.pk)
                 for row in rows if isinstance(row.rich_filters, dict) and isinstance(row.rich_filters.get("work"), dict))


@transaction.atomic
def save_view(actor, project_id, name, only, private=False):
    project, name = _project(actor, project_id), _words(name, LONGEST)
    only = check_filter(actor, project, only)
    seen = IssueView.objects.filter(Q(access=1) | Q(owned_by_id=actor.pk), project=project)
    if seen.filter(name__iexact=name).exists():
        raise NameTaken
    if IssueView.objects.filter(project=project, owned_by_id=actor.pk).count() >= MOST:
        raise ValidationError("Too many views")
    row = IssueView(project=project, workspace_id=project.workspace_id, name=name, owned_by_id=actor.pk, access=0 if private else 1, rich_filters={"work": only})
    row.save(created_by_id=actor.pk)
    return row.pk


@transaction.atomic
def remove_view(actor, project_id, view_id):
    """One's own view, or one that everyone has."""
    project = _project(actor, project_id)
    if not _gone(IssueView.objects.filter(Q(access=1) | Q(owned_by_id=actor.pk), pk=_uuid(view_id), project=project)):
        raise ObjectDoesNotExist("View unavailable")
