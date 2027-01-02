# SPDX-License-Identifier: AGPL-3.0-only
"""What belongs to one work item: its people, labels, size, parts, links, comments and history.

All of it lives in the engine's own records. Nothing here checks who is asking except the functions that take an item ID;
the others run inside service.py, after it has checked the person and locked the item.
"""
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID, uuid5

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from plane.db.models import (Description, Estimate, EstimatePoint, IssueActivity, IssueAssignee, IssueComment, IssueLabel,
                             IssueRelation, Label, ProjectMember, State, User, WorkspaceMember)
from plane.db.models.state import StateGroup

from .service import _ROLES, _across, _memberships, _person, _scope, _uuid, _visible
from .text import checked, readable, to_body

SIZES = ("1", "2", "3", "5", "8", "13")
COLORS = ("#FF6B4A", "#2478AE", "#FFC83D", "#1FA971", "#B9A5F0", "#8FD3F4", "#5B7185")
LONGEST_LABEL, LONGEST_COMMENT, MOST = 40, 10_000, 100
LINKS = {"waits": "Waits for", "holds": "Holds up", "related": "Related to"}


@dataclass(frozen=True)
class Who:
    id: UUID
    name: str


@dataclass(frozen=True)
class Tag:
    id: UUID
    name: str
    color: str


@dataclass(frozen=True)
class Linked:
    id: UUID
    kind: str
    item_id: UUID
    code: str
    title: str
    state_id: UUID


@dataclass(frozen=True)
class Happened:
    """A comment, or one change. `text` is only for comments; a change is told from its field and values."""
    id: UUID
    at: datetime
    who: Who | None
    comment: bool
    text: str = ""
    verb: str = ""
    field: str = ""
    old: str = ""
    new: str = ""


# Values

def check_dates(start, due):
    for day in (start, due):
        if day is not None and type(day) is not date:
            raise ValidationError("Expected a date")
    if start and due and start > due:
        raise ValidationError("It cannot start after it is due")


def parent_of(project, parent_id):
    if parent_id is None:
        return None
    parent = _visible(project).filter(pk=_uuid(parent_id)).first()
    if parent is None:
        raise ValidationError("Unknown parent")
    return parent


def members(project):
    """People who can use this project now, by the rule _scope applies. In a personal space that is its owner alone."""
    from work_ledger.models import PersonalSpace
    active = {"is_active": True, "role__in": _ROLES, "member__is_active": True, "member__is_bot": False}
    found = ProjectMember.objects.filter(
        project_id=project.pk, **active,
        member_id__in=WorkspaceMember.objects.filter(workspace_id=project.workspace_id, **active).values("member_id"))
    owner = PersonalSpace.objects.filter(workspace_id=project.workspace_id).values_list("user_id", flat=True).first()
    if owner is not None:
        found = found.filter(member_id=owner)
    rows = found.values_list("member_id", "member__display_name", "member__email")
    return {key: Who(key, name or email) for key, name, email in sorted(rows, key=lambda row: ((row[1] or row[2]).casefold(), str(row[0])))}


def labels(project):
    return {row.pk: Tag(row.pk, row.name, row.color) for row in Label.objects.filter(project=project).order_by("sort_order", "name")}


def sizes(project):
    """The sizes this project uses: its own when it came with some, else Work's."""
    if project.estimate_id is None:
        return SIZES
    return tuple(EstimatePoint.objects.filter(estimate_id=project.estimate_id).order_by("key", "value").values_list("value", flat=True))


def size_point(project, actor, value):
    if not value:
        return None
    if value not in sizes(project):
        raise ValidationError("Unknown size")
    if project.estimate_id is None:
        by = {"created_by_id": actor.pk}
        estimate = Estimate(name="Size", type="points", project=project, last_used=True)
        estimate.save(**by)
        for key, size in enumerate(SIZES):
            EstimatePoint(estimate=estimate, project=project, key=key, value=size).save(**by)
        project.estimate = estimate
        type(project).objects.filter(pk=project.pk).update(estimate=estimate)
    return EstimatePoint.objects.filter(estimate_id=project.estimate_id, value=value).first()


def _replace(model, field, item, actor, wanted):
    """Make the live rows of one kind match `wanted`. Returns the added and the removed keys."""
    rows = model.objects.filter(issue=item)
    now = set(rows.values_list(field, flat=True))
    gone, fresh = now - wanted, wanted - now
    rows.filter(**{f"{field}__in": gone}).update(deleted_at=timezone.now())
    for key in sorted(fresh, key=str):
        model(issue=item, project_id=item.project_id, **{field: key}).save(created_by_id=actor.pk)
    return fresh, gone


def _names(known, keys):
    return sorted((known[key].name for key in keys if key in known), key=str.casefold)


def set_people(item, actor, chosen):
    wanted, can = {_uuid(key) for key in chosen}, members(item.project)
    was = set(IssueAssignee.objects.filter(issue=item).values_list("assignee_id", flat=True))
    if wanted - set(can) - was:  # Someone who lost access may stay until they are taken off, but nobody new without it.
        raise ValidationError("Everyone must be able to use this project")
    fresh, gone = _replace(IssueAssignee, "assignee_id", item, actor, wanted)
    left = {user.pk: Who(user.pk, user.display_name or user.email) for user in User.objects.filter(pk__in=gone - set(can))}
    return [("assignees", "", name) for name in _names(can, fresh)] + [("assignees", name, "") for name in _names(can | left, gone)]


def set_labels(item, actor, chosen):
    wanted, can = {_uuid(key) for key in chosen}, labels(item.project)
    if wanted - set(can):
        raise ValidationError("Labels must belong to this project")
    fresh, gone = _replace(IssueLabel, "label_id", item, actor, wanted)
    return [("labels", "", name) for name in _names(can, fresh)] + [("labels", name, "") for name in _names(can, gone)]


@transaction.atomic
def label(actor, workspace_id, project_id, name):
    """The project's label with this name, made now if there is none yet."""
    project = _scope(actor, workspace_id, project_id)
    name = " ".join(name.split()) if isinstance(name, str) and "\0" not in name else ""
    if not name or len(name) > LONGEST_LABEL:
        raise ValidationError("A label needs a short name")
    known = labels(project)
    for tag in known.values():
        if tag.name.casefold() == name.casefold():
            return tag
    if len(known) >= MOST:
        raise ValidationError("Too many labels")
    made = Label(name=name, project=project, workspace_id=workspace_id, color=COLORS[len(known) % len(COLORS)])
    made.save(created_by_id=actor.pk)
    return Tag(made.pk, made.name, made.color)


# History

def _said(field, value):
    if value is None:
        return ""
    if field == "state":
        return value.name
    if field == "estimate_point":
        return value.value
    return value.isoformat() if isinstance(value, date) else str(value)


def remember(item, actor, changes, verb="updated"):
    """Write down who changed what, in the engine's own activity records. A personal space keeps no such history."""
    from work_ledger.models import PersonalSpace
    if not changes or PersonalSpace.objects.filter(workspace_id=item.workspace_id).exists():
        return
    epoch = timezone.now().timestamp()
    for field, old, new in changes:
        # The text itself is not copied: an old version would otherwise outlive the moment someone removed it.
        old, new = ("", "") if field == "description_html" else (_said(field, old), _said(field, new))
        IssueActivity(issue=item, project_id=item.project_id, actor_id=actor.pk, verb=verb, field="description" if field == "description_html" else field,
                      old_value=old, new_value=new, epoch=epoch).save(created_by_id=actor.pk)


def carry(item, actor, source, target):
    """After a move: people who can use the new project stay on the item, and its history comes along."""
    IssueActivity.objects.filter(issue=item).update(project=target, workspace_id=target.workspace_id)
    people = IssueAssignee.objects.filter(issue=item)
    people.update(project=target, workspace_id=target.workspace_id)
    stay = set(people.values_list("assignee_id", flat=True)) & set(members(target))
    from work_ledger.models import PersonalSpace
    draft = PersonalSpace.objects.filter(inbox_id=source.pk).exists()
    remember(item, actor, [("project", "" if draft else source.name, target.name), *set_people(item, actor, stay)])


# One item, from the outside

def _open_item(actor, item_id):
    """An item this person can use, with its project locked for them. Anything else looks like it does not exist."""
    _person(actor)
    row = _across(_memberships(actor)).select_related("state").filter(pk=_uuid(item_id)).first()
    if row is None:
        raise ObjectDoesNotExist("Work item unavailable")
    project = _scope(actor, row.workspace_id, row.project_id)
    row.project = project
    return project, row


def _record(actor, item, name):
    """These changes leave the item's own revision alone, so nobody's open page goes stale because of a comment."""
    from work_ledger.models import WorkEvent
    from work_ledger.outbox import record
    record(WorkEvent.Kind.EDITED, actor_id=actor.pk, item=item, prior_version=item.updated_at, changed_fields=(name,))


@transaction.atomic
def comment(actor, item_id, token, text):
    """Say something about an item. The same page sent twice says it once."""
    project, item = _open_item(actor, item_id)
    text = checked(text).strip()
    if not text or len(text) > LONGEST_COMMENT:
        raise ValidationError("A comment needs words, but not too many")
    key = uuid5(_uuid(token), f"{actor.pk}:{item.pk}")
    if IssueComment._base_manager.filter(pk=key).exists():
        return key
    IssueComment(id=key, issue=item, project=project, actor_id=actor.pk, comment_html=to_body(text)).save(created_by_id=actor.pk)
    _record(actor, item, "comments")
    return key


@transaction.atomic
def uncomment(actor, item_id, comment_id):
    """Take back one's own comment. Its words are emptied at once, not only hidden."""
    _, item = _open_item(actor, item_id)
    rows = IssueComment.objects.filter(pk=_uuid(comment_id), issue=item, actor_id=actor.pk)
    row = rows.first()
    if row is None:
        raise ObjectDoesNotExist("Comment unavailable")
    now = timezone.now()
    Description.objects.filter(pk=row.description_id).update(description_html="<p></p>", description_stripped="", description_json={}, deleted_at=now)
    rows.update(comment_html="<p></p>", comment_stripped="", comment_json={}, deleted_at=now)
    _record(actor, item, "comments")


@transaction.atomic
def link(actor, item_id, kind, code):
    """Tie two items of one project together, by the number people see, such as WEB-34."""
    project, item = _open_item(actor, item_id)
    key, _, number = (code or "").strip().upper().rpartition("-")
    if kind not in LINKS or key not in ("", project.identifier) or not number.isascii() or not number.isdecimal() or len(number) > 9:
        raise ValidationError("Write the number of an item in this project")
    other = _visible(project).filter(sequence_id=int(number)).exclude(pk=item.pk).first()
    if other is None:
        raise ValidationError("No such item in this project")
    if IssueRelation.objects.filter(Q(issue=item, related_issue=other) | Q(issue=other, related_issue=item)).exists():
        raise ValidationError("These are linked already")
    first, second = (other, item) if kind == "holds" else (item, other)
    IssueRelation(issue=first, related_issue=second, project=project, relation_type="relates_to" if kind == "related" else "blocked_by").save(created_by_id=actor.pk)
    _record(actor, item, "links")


@transaction.atomic
def unlink(actor, item_id, link_id):
    _, item = _open_item(actor, item_id)
    if not IssueRelation.objects.filter(Q(issue=item) | Q(related_issue=item), pk=_uuid(link_id)).update(deleted_at=timezone.now()):
        raise ObjectDoesNotExist("Link unavailable")
    _record(actor, item, "links")


@transaction.atomic
def links(actor, item_id):
    _, item = _open_item(actor, item_id)
    can = _across(_memberships(actor))
    found = []
    for row in IssueRelation.objects.filter(Q(issue=item) | Q(related_issue=item), relation_type__in=("blocked_by", "relates_to")).order_by("created_at", "id"):
        mine = row.issue_id == item.pk
        other = can.select_related("project").filter(pk=row.related_issue_id if mine else row.issue_id).first()
        if other is not None:  # Made elsewhere, to something this person cannot see: not even its number is shown.
            kind = "related" if row.relation_type == "relates_to" else "waits" if mine else "holds"
            found.append(Linked(row.pk, kind, other.pk, f"{other.project.identifier}-{other.sequence_id}", other.name, other.state_id))
    return tuple(found)


@transaction.atomic
def happened(actor, item_id, *, limit=MOST):
    """Comments and changes together, oldest first. When there are too many, the newest are kept."""
    _, item = _open_item(actor, item_id)
    def who(row):
        return Who(row.actor_id, row.actor.display_name or row.actor.email) if row.actor_id else None
    found = [Happened(row.pk, row.created_at, who(row), True, text=readable(row.comment_html)[0])
             for row in IssueComment.objects.filter(issue=item).select_related("actor").order_by("-created_at", "id")[:limit + 1]]
    found += [Happened(row.pk, row.created_at, who(row), False, verb=row.verb, field=row.field or "", old=row.old_value or "", new=row.new_value or "")
              for row in IssueActivity.objects.filter(issue=item).exclude(field="comment").select_related("actor").order_by("-created_at", "id")[:limit + 1]]
    found.sort(key=lambda row: (row.at, str(row.id)))
    return tuple(found[-limit:]), len(found) > limit


# A project and its steps

KINDS = {StateGroup.BACKLOG: "backlog", StateGroup.UNSTARTED: "todo", StateGroup.COMPLETED: "done", StateGroup.CANCELLED: "off"}


@dataclass(frozen=True)
class Step:
    """`kind` decides the shape: backlog, todo, half, most, done or off."""
    id: UUID
    name: str
    group: str
    kind: str
    default: bool
    items: int = 0


def steps_of(project_ids):
    """Every project's steps in the order its people gave them."""
    found = {key: [] for key in project_ids}
    for row in State.objects.filter(project_id__in=project_ids, is_triage=False).order_by("sequence", "created_at", "id"):
        begun = any(step.group == StateGroup.STARTED for step in found[row.project_id])
        kind = KINDS.get(row.group) or ("most" if begun else "half")
        found[row.project_id].append(Step(row.pk, row.name, row.group, kind, row.default))
    return {key: tuple(rows) for key, rows in found.items()}
