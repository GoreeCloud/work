# SPDX-License-Identifier: AGPL-3.0-only
"""What Work's own screens show. Every read starts from the person's current memberships, like the service itself."""
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo, available_timezones

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.db.models import Case, Count, Exists, F, IntegerField, OuterRef, Q, Value, When
from django.utils import timezone
from plane.db.models import CycleIssue, Issue, IssueAssignee, IssueLabel, ModuleIssue, ProjectMember, WorkspaceMember
from plane.db.models.state import StateGroup

from .details import Step, Tag, Who, steps_of
from .service import _across, _memberships, _person, _scope, edit, read
from .text import readable

CLOSED = (StateGroup.COMPLETED, StateGroup.CANCELLED)
PRIORITIES = ("urgent", "high", "medium", "low", "none")
PAGE = 100
RECENT = 30  # A board shows this many finished items; the list has all of them.
_URGENCY = Case(*(When(priority=name, then=Value(rank)) for rank, name in enumerate(PRIORITIES[:-1])),
                default=Value(4), output_field=IntegerField())


@dataclass(frozen=True)
class Place:
    """A project this person can use. `others` are the other people who can see what is in it."""
    id: UUID
    workspace_id: UUID
    workspace: str
    name: str
    key: str
    picture: str
    color: str
    inbox: bool
    others: tuple[Who, ...]


@dataclass(frozen=True)
class Entry:
    id: UUID
    place: Place
    title: str
    priority: str
    start: date | None
    due: date | None
    step: Step
    code: str
    created: datetime
    version: datetime
    people: tuple[Who, ...]
    labels: tuple[Tag, ...]
    size: str
    parts: int
    parts_done: int
    parent_id: UUID | None

    @property
    def done(self):
        return self.step.group == StateGroup.COMPLETED


@dataclass(frozen=True)
class Progress:
    done: int
    total: int


@dataclass(frozen=True)
class Column:
    step: Step
    entries: tuple[Entry, ...]
    total: int


@dataclass(frozen=True)
class Draft:
    entry: Entry
    begin: str


def local_date(timezone_name, moment=None):
    if not isinstance(timezone_name, str) or timezone_name not in available_timezones():
        raise ValidationError("Unknown timezone")
    return (moment or timezone.now()).astimezone(ZoneInfo(timezone_name)).date()


def _picture(project):
    icon = project.logo_props.get("icon") if isinstance(project.logo_props, dict) else None
    return (str(icon.get("name", "")), str(icon.get("color", ""))) if isinstance(icon, dict) else ("", "")


@transaction.atomic
def places(actor):
    """Every usable project with who else can see it, the person's drafts first."""
    from work_ledger.models import PersonalSpace
    _person(actor)
    projects = [row.project for row in _memberships(actor).select_related("project__workspace")]
    workspaces = {project.workspace_id for project in projects}
    own = PersonalSpace.objects.filter(user_id=actor.pk).first()
    # The same rule as service._audience, for all projects at once.
    active, private, public = {"is_active": True, "member__is_active": True}, defaultdict(dict), defaultdict(dict)
    for key, person, name, email in ProjectMember.objects.filter(project_id__in=[p.pk for p in projects], **active).values_list("project_id", "member_id", "member__display_name", "member__email"):
        private[key][person] = name or email
    for key, person, name, email in WorkspaceMember.objects.filter(workspace_id__in=workspaces, **active).values_list("workspace_id", "member_id", "member__display_name", "member__email"):
        public[key][person] = name or email
    found = []
    for project in projects:
        mine = own is not None and project.workspace_id == own.workspace_id
        people = {} if mine else private[project.pk] if project.network == 0 else public[project.workspace_id]
        found.append(Place(project.pk, project.workspace_id, "Only you" if mine else project.workspace.name, project.name, project.identifier, *_picture(project),
                           mine and project.pk == own.inbox_id,
                           tuple(sorted((Who(person, name) for person, name in people.items() if person != actor.pk), key=lambda who: (who.name.casefold(), str(who.id))))))
    return tuple(sorted(found, key=lambda place: (not place.inbox, place.workspace == "Only you", place.workspace.casefold(), str(place.workspace_id), place.name.casefold(), str(place.id))))


def _entries(rows, known):
    """Everything a row shows, read once for the whole list."""
    ids, steps, people, labels = [row.pk for row in rows], {}, defaultdict(list), defaultdict(list)
    for found in steps_of({row.project_id for row in rows}).values():
        steps |= {step.id: step for step in found}
    for item, key, name, email in IssueAssignee.objects.filter(issue_id__in=ids).order_by("created_at", "id").values_list("issue_id", "assignee_id", "assignee__display_name", "assignee__email"):
        people[item].append(Who(key, name or email))
    for item, key, name, color in IssueLabel.objects.filter(issue_id__in=ids, label__deleted_at__isnull=True).order_by("label__sort_order", "label__name").values_list("issue_id", "label_id", "label__name", "label__color"):
        labels[item].append(Tag(key, name, color))
    parts = {row["parent_id"]: row for row in Issue.issue_objects.filter(parent_id__in=ids).exclude(state__group=StateGroup.CANCELLED).order_by().values("parent_id").annotate(
        total=Count("id"), done=Count("id", filter=Q(state__group=StateGroup.COMPLETED)))}
    return tuple(Entry(row.pk, known[row.project_id], row.name, row.priority, row.start_date, row.target_date, steps[row.state_id], f"{row.project.identifier}-{row.sequence_id}", row.created_at, row.updated_at,
                       tuple(people[row.pk]), tuple(labels[row.pk]), row.estimate_point.value if row.estimate_point_id else "", parts.get(row.pk, {}).get("total", 0), parts.get(row.pk, {}).get("done", 0), row.parent_id) for row in rows)


def _chosen(actor):
    known = {place.id: place for place in places(actor)}
    return known, _across(_memberships(actor).filter(project_id__in=list(known))).select_related("state", "project", "estimate_point")


def _drafts(known):
    return [place.id for place in known.values() if place.inbox]


def _page(limit):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValidationError("Limit must be 1–1000")
    return limit


def _mine(actor, known, items):
    """Open items someone gave this person, and everything open in projects that only they can use."""
    alone = [place.id for place in known.values() if not place.inbox and place.workspace == "Only you"]
    given = IssueAssignee.objects.filter(issue_id=OuterRef("pk"), assignee_id=actor.pk)
    return items.exclude(state__group__in=CLOSED).exclude(project_id__in=_drafts(known)).filter(Exists(given) | Q(project_id__in=alone))


@transaction.atomic
def yours(actor, *, limit=PAGE):
    """This person's open work in every project, soonest first, then what has no date."""
    known, items = _chosen(actor)
    rows = list(_mine(actor, known, items).order_by(F("target_date").asc(nulls_last=True), _URGENCY, "created_at", "id")[:_page(limit) + 1])
    return _entries(rows[:limit], known), len(rows) > limit


@transaction.atomic
def drafts(actor, *, limit=PAGE):
    """Open notes in the person's own inbox, the last one changed first, each with how it begins."""
    known, items = _chosen(actor)
    rows = list(items.filter(project_id__in=_drafts(known)).exclude(state__group__in=CLOSED).order_by("-updated_at", "id")[:_page(limit) + 1])
    begins = [" ".join(readable(row.description_html)[0].split())[:200] for row in rows[:limit]]
    return tuple(Draft(*pair) for pair in zip(_entries(rows[:limit], known), begins)), len(rows) > limit


def _only(items, actor=None, today=None, who=None, label=None, priority=None, step=None, due=None, open=False, cycle=None, module=None):
    """The filter above a project. Unknown values simply find nothing."""
    who = actor.pk if who == "me" else who
    if who == "nobody":
        items = items.exclude(Exists(IssueAssignee.objects.filter(issue_id=OuterRef("pk"))))
    elif who:
        items = items.filter(Exists(IssueAssignee.objects.filter(issue_id=OuterRef("pk"), assignee_id=who)))
    if label:
        items = items.filter(Exists(IssueLabel.objects.filter(issue_id=OuterRef("pk"), label_id=label)))
    if priority:
        items = items.filter(priority=priority)
    if step:
        items = items.filter(state_id=step)
    if due or open:
        items = items.exclude(state__group__in=CLOSED)
    if due:
        items = items.filter(**{"late": {"target_date__lt": today}, "week": {"target_date__range": (today, today + timedelta(days=6))}, "none": {"target_date__isnull": True}}[due])
    if cycle:
        items = items.filter(Exists(CycleIssue.objects.filter(issue_id=OuterRef("pk"), cycle_id=cycle)))
    if module:
        items = items.filter(Exists(ModuleIssue.objects.filter(issue_id=OuterRef("pk"), module_id=module)))
    return items


@transaction.atomic
def count(actor, project_id, filters, today):
    """How many items each of these filters shows now."""
    known, items = _chosen(actor)
    if project_id not in known:
        raise ObjectDoesNotExist("Project unavailable")
    return [_only(items.filter(project_id=project_id, parent__isnull=True), actor, today, **only).count() for only in filters]


@transaction.atomic
def project(actor, project_id, *, limit=PAGE, board=False, today=None, **only):
    """One project by its steps: in the list what is closest to done comes first, on the board they stand in order.

    A cycle or a module shows exactly what was put in it, also when that is part of another item.
    """
    known, items = _chosen(actor)
    if project_id not in known:
        raise ObjectDoesNotExist("Project unavailable")
    steps = steps_of([project_id])[project_id]
    items = items.filter(project_id=project_id)
    items = _only(items if only.get("cycle") or only.get("module") else items.filter(parent__isnull=True), actor, today, **only)
    totals = dict(items.order_by().values_list("state_id").annotate(n=Count("id")))
    if not board:
        steps = (*(step for step in reversed(steps) if step.group not in CLOSED), *(step for step in steps if step.group in CLOSED))
    left, rows, sizes = _page(limit), [], []
    for step in steps:
        most = min(left, RECENT) if board and step.group in CLOSED else left
        order = ("-completed_at", "-updated_at", "id") if step.group in CLOSED else (F("target_date").asc(nulls_last=True), _URGENCY, "created_at", "id")
        found = list(items.filter(state_id=step.id).order_by(*order)[:most]) if most and step.id in totals else []
        rows += found
        sizes.append(len(found))
        left -= len(found)
    entries, columns = iter(_entries(rows, known)), []
    for step, size in zip(steps, sizes):
        columns.append(Column(step, tuple(next(entries) for _ in range(size)), totals.get(step.id, 0)))
    if not board:
        columns = [column for column in columns if column.total]
    else:
        columns = [column for column in columns if column.total or column.step.group != StateGroup.CANCELLED]
    return known[project_id], tuple(columns)


@transaction.atomic
def progress(actor):
    """How far each project is. Cancelled items count as neither done nor to do, and parts count with their item."""
    _, items = _chosen(actor)
    counts = items.filter(parent__isnull=True).exclude(state__group=StateGroup.CANCELLED).order_by().values("project_id").annotate(
        total=Count("id"), done=Count("id", filter=Q(state__group=StateGroup.COMPLETED)))
    return {row["project_id"]: Progress(row["done"], row["total"]) for row in counts}


@transaction.atomic
def counts(actor):
    """The numbers beside Your work and Drafts."""
    known, items = _chosen(actor)
    return {"yours": _mine(actor, known, items).count(), "drafts": items.filter(project_id__in=_drafts(known)).exclude(state__group__in=CLOSED).count()}


@transaction.atomic
def parts(actor, item_id):
    """An item's own parts, in the order they were added."""
    known, items = _chosen(actor)
    return _entries(list(items.filter(parent_id=item_id).order_by("created_at", "id")[:PAGE]), known)


@dataclass(frozen=True)
class Found:
    entry: Entry
    finished: date | None
    title: tuple[tuple[str, bool], ...]  # Pieces of the name, and whether each one matched.
    notes: tuple[tuple[str, bool], ...]  # The same for a short piece of the notes, or empty.


MOST_WORDS = 8


def _marked(text, words):
    """Split text into pieces that matched and pieces that did not. Nothing is added, changed or escaped here."""
    low, hits = text.lower(), []
    if len(low) != len(text):  # A few letters grow in lower case, which would move every position after them.
        low = "".join(ch.lower() if len(ch.lower()) == 1 else ch for ch in text)
    for word in words:
        at = low.find(word)
        while at >= 0:
            hits.append((at, at + len(word)))
            at = low.find(word, at + len(word))
    pieces, end = [], 0
    for start, stop in sorted(hits):
        if stop <= end:
            continue
        if start > end:
            pieces.append((text[end:start], False))
        pieces.append((text[max(start, end):stop], True))
        end = stop
    if end < len(text):
        pieces.append((text[end:], False))
    return tuple(pieces)


def _piece(body, words, around=34):
    """The part of the notes where a word was found."""
    text = " ".join(readable(body)[0].split())
    low = text.lower() if len(text.lower()) == len(text) else text
    at = min((spot for spot in (low.find(word) for word in words) if spot >= 0), default=None)
    if at is None:
        return ()
    start = max(0, at - around)
    if start:
        space = text.find(" ", start, at)
        start = space + 1 if space >= 0 else start
    stop = min(len(text), at + around + 40)
    return _marked(("…" if start else "") + text[start:stop] + ("…" if stop < len(text) else ""), words)


@transaction.atomic
def search(actor, words="", *, kind=None, timezone_name, limit=PAGE):
    """Look through the names and notes of items this person can see now. What was searched for is not kept."""
    wanted = tuple(dict.fromkeys(word.lower() for word in words.split()))[:MOST_WORDS]
    known, items = _chosen(actor)
    if kind == "finished":
        since = datetime.combine(local_date(timezone_name) - timedelta(days=6), time(), ZoneInfo(timezone_name))
        items = items.filter(state__group=StateGroup.COMPLETED, completed_at__gte=since)
    elif kind == "no-day":
        items = items.filter(target_date__isnull=True).exclude(state__group__in=CLOSED)
    elif kind == "nobody":
        items = items.filter(project_id__in=[place.id for place in known.values() if place.others]).exclude(state__group__in=CLOSED)
        items = items.exclude(Exists(IssueAssignee.objects.filter(issue_id=OuterRef("pk"))))
    elif kind is not None or not wanted:
        raise ValidationError("Nothing to look for")
    in_name = Q()
    numbered = re.fullmatch(r"([a-z][a-z0-9]{0,11})-([0-9]{1,9})", wanted[0]) if len(wanted) == 1 else None
    if numbered:  # A number such as WEB-24 leads straight to that item.
        items = items.filter(project__identifier=numbered[1].upper(), sequence_id=int(numbered[2]))
        wanted = ()
    for word in wanted:
        items = items.filter(Q(name__icontains=word) | Q(description_stripped__icontains=word))  # The engine keeps the notes as plain words there.
        in_name &= Q(name__icontains=word)
    group = Case(When(state__group=StateGroup.COMPLETED, then=Value(1)), When(state__group=StateGroup.CANCELLED, then=Value(2)), default=Value(0), output_field=IntegerField())
    best = Case(When(in_name, then=Value(0)), default=Value(1), output_field=IntegerField()) if wanted else Value(0)
    rows = list(items.annotate(_group=group, _best=best).order_by("_group", "_best", "-completed_at", "target_date", _URGENCY, "created_at", "id")[:_page(limit) + 1])
    shown = rows[:limit]
    return tuple(Found(entry, local_date(timezone_name, row.completed_at) if row.completed_at else None, _marked(row.name, wanted),
                       () if all(word in row.name.lower() for word in wanted) else _piece(row.description_html, wanted))
                 for entry, row in zip(_entries(shown, known), shown)), len(rows) > limit


@transaction.atomic
def find(actor, item_id):
    """One item by its ID alone. An item the person cannot use looks exactly like one that does not exist."""
    known, items = _chosen(actor)
    if not isinstance(item_id, UUID):
        raise ValidationError("Expected a UUID")
    row = items.filter(pk=item_id).first()
    if row is None:
        raise ObjectDoesNotExist("Work item unavailable")
    return _entries([row], known)[0]


@transaction.atomic
def states(actor, workspace_id, project_id):
    """The steps an item in this project can be in, in the order its people gave them."""
    return steps_of([_scope(actor, workspace_id, project_id).pk])[project_id]


@transaction.atomic
def finish(actor, workspace_id, project_id, item_id, *, expected_version, done=True):
    """Finish an item or open it again. Repeating the same request changes nothing."""
    if type(done) is not bool:
        raise ValidationError("Expected a boolean")
    item = read(actor, workspace_id, project_id, item_id)
    if (item.state == StateGroup.COMPLETED) is done:
        return item
    options = [state for state in states(actor, workspace_id, project_id)
               if (state.group == StateGroup.COMPLETED if done else state.default and state.group not in CLOSED)]
    if not options:
        raise ValidationError("Project needs a finished state and a default open state")
    return edit(actor, workspace_id, project_id, item_id, expected_version=expected_version, state_id=options[0].id)
