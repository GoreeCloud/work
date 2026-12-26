# SPDX-License-Identifier: AGPL-3.0-only
"""What Work's own screens show. Every read starts from the person's current memberships, like the service itself."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo, available_timezones

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.utils import timezone
from plane.db.models import ProjectMember, State, WorkspaceMember
from plane.db.models.state import StateGroup

from .service import _across, _memberships, _person, _scope, edit, read

AREAS = ("you", "family", "work")
CLOSED = (StateGroup.COMPLETED, StateGroup.CANCELLED)
PAGE = 100
_URGENCY = Case(*(When(priority=name, then=Value(rank)) for rank, name in enumerate(("urgent", "high", "medium", "low"))),
                default=Value(4), output_field=IntegerField())


@dataclass(frozen=True)
class Place:
    """A project this person can use. `others` are the other people who can see what is in it."""
    id: UUID
    workspace_id: UUID
    name: str
    area: str
    inbox: bool
    others: tuple[str, ...]


@dataclass(frozen=True)
class Entry:
    id: UUID
    place: Place
    title: str
    priority: str
    due: date | None
    state: str
    group: str
    code: str
    created: datetime
    version: datetime

    @property
    def done(self):
        return self.group == StateGroup.COMPLETED


@dataclass(frozen=True)
class Today:
    date: date
    overdue: tuple[Entry, ...]
    due: tuple[Entry, ...]
    done: tuple[Entry, ...]
    following: Entry | None
    more: bool


@dataclass(frozen=True)
class Progress:
    done: int
    total: int


def local_date(timezone_name, moment=None):
    if not isinstance(timezone_name, str) or timezone_name not in available_timezones():
        raise ValidationError("Unknown timezone")
    return (moment or timezone.now()).astimezone(ZoneInfo(timezone_name)).date()


@transaction.atomic
def places(actor):
    """Every usable project, the person's own first, with who else can see it."""
    from work_ledger.models import PersonalSpace, SpaceArea
    _person(actor)
    projects = [row.project for row in _memberships(actor).select_related("project")]
    workspaces = {project.workspace_id for project in projects}
    own = PersonalSpace.objects.filter(user_id=actor.pk).first()
    areas = dict(SpaceArea.objects.filter(workspace_id__in=workspaces).values_list("workspace_id", "area"))
    # The same rule as service._audience, for all projects at once.
    active, private, public = {"is_active": True, "member__is_active": True}, defaultdict(dict), defaultdict(dict)
    for key, person, name in ProjectMember.objects.filter(project_id__in=[p.pk for p in projects], **active).values_list("project_id", "member_id", "member__display_name"):
        private[key][person] = name
    for key, person, name in WorkspaceMember.objects.filter(workspace_id__in=workspaces, **active).values_list("workspace_id", "member_id", "member__display_name"):
        public[key][person] = name
    found = []
    for project in projects:
        mine = own is not None and project.workspace_id == own.workspace_id
        people = {} if mine else private[project.pk] if project.network == 0 else public[project.workspace_id]
        found.append(Place(project.pk, project.workspace_id, project.name, "you" if mine else areas.get(project.workspace_id, "work"),
                           mine and project.pk == own.inbox_id,
                           tuple(sorted((name for person, name in people.items() if person != actor.pk), key=str.casefold))))
    return tuple(sorted(found, key=lambda place: (not place.inbox, AREAS.index(place.area), place.name.casefold(), str(place.id))))


def _entries(rows, known):
    return tuple(Entry(row.pk, known[row.project_id], row.name, row.priority, row.target_date, row.state.name, row.state.group,
                       f"{row.project.identifier}-{row.sequence_id}", row.created_at, row.updated_at) for row in rows)


def _chosen(actor, area):
    known = {place.id: place for place in places(actor)}
    if area is not None and area not in AREAS:
        raise ValidationError("Unknown area")
    ids = [place.id for place in known.values() if area in (None, place.area)]
    return known, _across(_memberships(actor).filter(project_id__in=ids)).select_related("state", "project")


@transaction.atomic
def today(actor, *, timezone_name, area=None):
    """Overdue, due today, finished today, and what comes next."""
    day = local_date(timezone_name)
    known, items = _chosen(actor, area)
    start, end = (datetime.combine(day + timedelta(days=add), time(), ZoneInfo(timezone_name)) for add in (0, 1))
    pending = items.exclude(state__group__in=CLOSED)
    overdue = list(pending.filter(target_date__lt=day).order_by("target_date", _URGENCY, "created_at", "id")[:PAGE + 1])
    due = list(pending.filter(target_date=day).order_by(_URGENCY, "created_at", "id")[:PAGE + 1])
    done = list(items.filter(state__group=StateGroup.COMPLETED, completed_at__gte=start, completed_at__lt=end).order_by("-completed_at", "id")[:PAGE + 1])
    following = _entries(pending.filter(target_date__gt=day).order_by("target_date", _URGENCY, "created_at", "id")[:1], known)
    return Today(day, *(_entries(rows[:PAGE], known) for rows in (overdue, due, done)), following[0] if following else None,
                 any(len(rows) > PAGE for rows in (overdue, due, done)))


@transaction.atomic
def upcoming(actor, *, timezone_name, days=7, limit=PAGE):
    """Open tasks from today on, soonest first. `days` is only the length of the strip of days above the list."""
    day = local_date(timezone_name)
    known, items = _chosen(actor, None)
    rows = list(items.exclude(state__group__in=CLOSED).filter(target_date__gte=day).order_by("target_date", _URGENCY, "created_at", "id")[:_page(limit) + 1])
    return tuple(day + timedelta(days=add) for add in range(days)), _entries(rows[:limit], known), len(rows) > limit


def _page(limit):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValidationError("Limit must be 1–1000")
    return limit


@transaction.atomic
def project(actor, project_id, *, limit=PAGE):
    """One project: open tasks with what is being worked on first, then the finished ones."""
    known, items = _chosen(actor, None)
    if project_id not in known:
        raise ObjectDoesNotExist("Project unavailable")
    order = Case(When(state__group=StateGroup.STARTED, then=Value(0)), When(state__group=StateGroup.UNSTARTED, then=Value(1)),
                 When(state__group=StateGroup.BACKLOG, then=Value(2)), When(state__group=StateGroup.COMPLETED, then=Value(3)),
                 default=Value(4), output_field=IntegerField())
    rows = list(items.filter(project_id=project_id).order_by(order, "state__sequence", "state_id", "target_date", _URGENCY, "created_at", "id")[:_page(limit) + 1])
    return known[project_id], _entries(rows[:limit], known), len(rows) > limit


@transaction.atomic
def inbox(actor, *, limit=PAGE):
    """The person's own unsorted tasks: in their inbox, still open and without a day. Newest first."""
    known, items = _chosen(actor, "you")
    own = [place.id for place in known.values() if place.inbox]
    rows = list(items.filter(project_id__in=own, target_date__isnull=True).exclude(state__group__in=CLOSED).order_by("-created_at", "id")[:_page(limit) + 1])
    return _entries(rows[:limit], known), len(rows) > limit


@transaction.atomic
def progress(actor):
    """How far each project is. Cancelled tasks count as neither done nor to do."""
    _, items = _chosen(actor, None)
    counts = items.exclude(state__group=StateGroup.CANCELLED).order_by().values("project_id").annotate(
        total=Count("id"), done=Count("id", filter=Q(state__group=StateGroup.COMPLETED)))
    return {row["project_id"]: Progress(row["done"], row["total"]) for row in counts}


@transaction.atomic
def counts(actor, *, timezone_name):
    """The numbers beside Inbox, Today and Upcoming."""
    day = local_date(timezone_name)
    known, items = _chosen(actor, None)
    own = [place.id for place in known.values() if place.inbox]
    return items.exclude(state__group__in=CLOSED).order_by().aggregate(
        inbox=Count("id", filter=Q(project_id__in=own, target_date__isnull=True)),
        today=Count("id", filter=Q(target_date__lte=day)), upcoming=Count("id", filter=Q(target_date__gt=day)))


@transaction.atomic
def find(actor, item_id):
    """One task by its ID alone. A task the person cannot use looks exactly like one that does not exist."""
    known, items = _chosen(actor, None)
    if not isinstance(item_id, UUID):
        raise ValidationError("Expected a UUID")
    row = items.filter(pk=item_id).first()
    if row is None:
        raise ObjectDoesNotExist("Work item unavailable")
    return _entries([row], known)[0]


@transaction.atomic
def states(actor, workspace_id, project_id):
    """The states a task in this project can have, in working order."""
    place = _scope(actor, workspace_id, project_id)
    rank = {group: at for at, group in enumerate((StateGroup.BACKLOG, StateGroup.UNSTARTED, StateGroup.STARTED, *CLOSED))}
    found = State.objects.filter(project=place, workspace_id=workspace_id, is_triage=False, group__in=rank)
    return tuple(sorted(found, key=lambda state: (rank[state.group], state.sequence, str(state.pk))))


@transaction.atomic
def finish(actor, workspace_id, project_id, item_id, *, expected_version, done=True):
    """Finish a task or open it again. Repeating the same request changes nothing."""
    if type(done) is not bool:
        raise ValidationError("Expected a boolean")
    item = read(actor, workspace_id, project_id, item_id)
    if (item.state == StateGroup.COMPLETED) is done:
        return item
    options = [state for state in states(actor, workspace_id, project_id)
               if (state.group == StateGroup.COMPLETED if done else state.default and state.group not in CLOSED)]
    if not options:
        raise ValidationError("Project needs a finished state and a default open state")
    return edit(actor, workspace_id, project_id, item_id, expected_version=expected_version, state_id=options[0].pk)

