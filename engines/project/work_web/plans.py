# SPDX-License-Identifier: AGPL-3.0-only
"""Cycles, modules and views of one project, from the drawings approved on January 1, 2027. See urls.py for the addresses.

Plain pages and forms, like the other screens. A view is only an address with a filter in it.
"""
from datetime import date, timedelta
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.urls import reverse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe
from work_core import plans
from work_core import projects as making
from work_core import screens as core

from . import screens as web
from .screens import PRIORITIES, SeeOther, _choices, _only, answer, face, here, link, near, parts_of, picture, row, screen, segments, show, zone

WIDTH, HEIGHT, LEFT, RIGHT, TOP, FLOOR = 350, 188, 30, 342, 14, 162


def _place(request, project_id):
    place = next((place for place in core.places(request.user) if place.id == project_id and not place.inbox), None)
    if place is None:
        raise ObjectDoesNotExist("Project unavailable")
    return place


def _frame(request, place, part, **values):
    """A project's page with one of its parts open."""
    return show(request, "project", place.name, preset=place.id, picture=picture(place), part=part, parts=parts_of(request, place, part), up=reverse("work-projects"),
                leads=making.leads(request.user, place.id), about=reverse("work-project-details", args=[place.id]), steps_url=reverse("work-steps", args=[place.id]),
                plan_action=reverse("work-plan", args=[place.id]), **values)


def short(day, today):
    """Jan 4. The year only where it would be missed."""
    return near(day, today) if abs((day - today).days) > 180 else f"{day:%b} {day.day}"


def left(cycle, today):
    """How a person would say what is left of it."""
    if cycle.when == "over":
        return "it is over"
    away = ((cycle.start if cycle.when == "next" else cycle.end) - today).days
    if cycle.when == "next":
        return "starts tomorrow" if away == 1 else f"starts in {away} days"
    return {0: "ends today", 1: "1 day left", 7: "a week left"}.get(away, f"{away} days left")


def said(cycle, today):
    return f"{short(cycle.start, today)} to {short(cycle.end, today)}. " + (f"{cycle.done} of {cycle.total} done, {left(cycle, today)}." if cycle.total else f"Nothing in it yet, {left(cycle, today)}.")


def chart(cycle, total, days, today):
    """Lines in a fixed box: the plan from everything to nothing, and what was really open at the end of each day."""
    span = max(1, (cycle.end - cycle.start).days)

    def x(day):
        return round(LEFT + (RIGHT - LEFT) * day / span, 1)

    def y(count):
        return round(FLOOR - (FLOOR - TOP) * count / total, 1)
    at, now = len(days) - 1, days[-1]
    middle = LEFT + 62 < x(at) < RIGHT - 62 and cycle.start < today < cycle.end
    return {"grid": [(y(count), count) for count in sorted({0, total // 2, total}) if count == 0 or count == total or total >= 4], "plan": f"M{x(0)} {y(total)}L{x(span)} {y(0)}",
            "line": " ".join(f"{x(day)},{y(count)}" for day, count in enumerate(days)), "dot": (x(at), y(now)), "now": now, "word": (x(at) + (11 if x(at) < RIGHT - 70 else -11), y(now) - 9 if y(now) > TOP + 14 else y(now) + 22), "end": x(at) >= RIGHT - 70,
            "first": short(cycle.start, today), "last": short(cycle.end, today), "today": x(at) if middle else None,
            "told": f"{total} items at the start, {now} open {'today' if cycle.when == 'now' else 'at the end'}, planned to reach 0 on {short(cycle.end, today)}"}


def _suggested(found, today):
    """The next free days, as long as the last cycle was."""
    last = max(found, key=lambda cycle: cycle.end, default=None)
    start = today if last is None or last.end < today else last.end + timedelta(days=1)
    length = last.end - last.start if last else timedelta(days=13)
    number = max([int(cycle.name.rsplit(" ", 1)[-1]) for cycle in found if cycle.name.rsplit(" ", 1)[-1].isdecimal() and len(cycle.name) < 30] or [len(found)]) + 1
    return {"name": f"Cycle {number}", "start": start, "end": start + length}


@screen
@require_safe
def cycles(request, project_id, cycle_id=None):
    place, zone_name = _place(request, project_id), zone(request)
    today = core.local_date(zone_name)
    found = plans.cycles(request.user, place.id, today)
    home = reverse("work-cycles", args=[place.id])
    chosen = next((cycle for cycle in found if cycle.id == cycle_id), None)
    if cycle_id and chosen is None:
        raise ObjectDoesNotExist("Cycle unavailable")
    chosen = chosen or next((cycle for cycle in found if cycle.when == "now"), None) or next((cycle for cycle in reversed(found) if cycle.when == "next"), None) or (found[0] if found else None)
    values, sheet = {}, None
    if "new" in request.GET:
        sheet = {"kind": "cycle", "title": "New cycle", **_suggested(found, today)}
    if chosen:
        own = reverse("work-cycle", args=[place.id, chosen.id])
        if "edit" in request.GET:
            sheet = {"kind": "cycle", "title": "Change this cycle", "id": chosen.id, "name": chosen.name, "start": chosen.start, "end": chosen.end, "remove": "uncycle", "stay": "Its items stay in the project."}
        _, columns = core.project(request.user, place.id, limit=1000, cycle=chosen.id)
        base = link(request.path, **here(request), task="") + ("&" if here(request) else "?") + "task="
        sections = [{"name": column.step.name, "rows": [row(entry, today, base=base) for entry in column.entries], "count": column.total, "closed": column.step.group in core.CLOSED} for column in columns]
        total, days = plans.open_by_day(request.user, place.id, chosen.id, today, zone_name)
        following = next((cycle for cycle in reversed(found) if cycle.start > chosen.end), None)
        before = next((cycle for cycle in found if cycle.end < chosen.start), None)
        values = {"cycle": chosen, "said": said(chosen, today), "sections": sections, "chart": chart(chosen, total, days, today) if total and days else None,
                  "team": [{"face": face(who), "name": (who.name.split() or ["?"])[0], "done": done, "total": all_, "bar": segments(done, all_)} for who, done, all_ in plans.shares(request.user, place.id, chosen.id)],
                  "soon": [item for section in sections if not section["closed"] for item in section["rows"] if item["late"] or item["now"]][:5], "before": before and (before.name, reverse("work-cycle", args=[place.id, before.id])), "after": following and (following.name, reverse("work-cycle", args=[place.id, following.id])),
                  "following": following, "over": chosen.when == "over" and chosen.left, "edit_url": link(own, edit=1)}
    return _frame(request, place, "cycles", plan_sheet=sheet, close=request.path, new_plan=link(home, new=1), into=(("cycle", chosen.id),) if chosen else (), plus=None if chosen else {"url": link(home, new=1), "label": "New cycle"},
                  cycles=[{"cycle": cycle, "said": f"{short(cycle.start, today)} to {short(cycle.end, today)}", "url": reverse("work-cycle", args=[place.id, cycle.id]), "current": chosen is cycle} for cycle in found], **values)


@screen
@require_safe
def modules(request, project_id, module_id=None):
    place, today = _place(request, project_id), core.local_date(zone(request))
    found = plans.modules(request.user, place.id)
    home, sheet, values, chosen = reverse("work-modules", args=[place.id]), None, {}, next((module for module in found if module.id == module_id), None)
    if module_id and chosen is None:
        raise ObjectDoesNotExist("Module unavailable")
    people = _choices(request.user, place)["people"]
    if "new" in request.GET:
        sheet = {"kind": "module", "title": "New module", "people": people}
    if chosen:
        if "edit" in request.GET:
            sheet = {"kind": "module", "title": "Change this module", "id": chosen.id, "name": chosen.name, "text": chosen.text, "lead": chosen.lead, "due": chosen.due, "people": people, "remove": "unmodule", "stay": "Its items stay in the project."}
        _, columns = core.project(request.user, place.id, limit=1000, module=chosen.id)
        base = link(request.path, **here(request), task="") + ("&" if here(request) else "?") + "task="
        values = {"sections": [{"name": column.step.name, "rows": [row(entry, today, base=base) for entry in column.entries], "count": column.total, "closed": column.step.group in core.CLOSED} for column in columns], "edit_url": link(request.path, edit=1)}
    return _frame(request, place, "modules", plan_sheet=sheet, close=request.path, into=(("module", chosen.id),) if chosen else (), plus=None if chosen else {"url": link(home, new=1), "label": "New module"}, all_url=home,
                  module=chosen and _module(chosen, place, today), modules=[] if chosen else [_module(module, place, today) for module in found], **values)


def _module(module, place, today):
    return {"module": module, "url": reverse("work-module", args=[place.id, module.id]), "lead": module.lead and face(module.lead), "due": near(module.due, today) if module.due else "", "late": bool(module.due and module.due < today and module.done < module.total), "bar": segments(module.done, module.total)}


def told(only, can):
    """A view's filter in words: In review, Dana's, late."""
    steps, people, labels = ({str(thing.id): thing.name for thing in can[name]} for name in ("steps", "people", "labels"))
    said_ = [steps.get(only.get("step"), ""), {"nobody": "No person chosen", "me": "Yours"}.get(only.get("who")) or people.get(only.get("who"), ""), f"Label {labels[only['label']]}" if only.get("label") in labels else "",
             f"{dict(PRIORITIES)[only['priority']]} priority" if only.get("priority") in dict(PRIORITIES) else "", {"late": "Due before today", "week": "Due in the next 7 days", "none": "No date"}.get(only.get("due"), ""), "not done" if only.get("open") and not only.get("due") else ""]
    said_ = [word for word in said_ if word]
    return ", ".join([said_[0][:1].upper() + said_[0][1:], *said_[1:]]) if said_ else "Its person, step or label is gone"


def _asked(only):
    """The same filter as the address of the list carries it."""
    return {"stage" if key == "step" else key: value for key, value in only.items()}


@screen
@require_safe
def views(request, project_id):
    place, today = _place(request, project_id), core.local_date(zone(request))
    found, can, sheet = plans.views(request.user, place.id), _choices(request.user, place), None
    counts = core.count(request.user, place.id, [web.parsed(view.only) for view in found], today)
    rows = [{"view": view, "said": told(view.only, can), "count": count, "url": link(reverse("work-project", args=[place.id]), **{"as": "list"}, **_asked(view.only)), "late": view.only.get("due") == "late"} for view, count in zip(found, counts)]
    if "new" in request.GET:
        sheet = {"kind": "view", "title": "New view", "filters": web.filters(can), "only": [(name, request.GET.get(name, "")) for name in web.FILTER], "alone": not place.others}
    return _frame(request, place, "views", plan_sheet=sheet, close=request.path, plus={"url": link(request.path, new=1), "label": "New view"}, shared_views=[item for item in rows if not item["view"].private], own_views=[item for item in rows if item["view"].private], no_views=not rows)


@screen
@require_POST
@csrf_protect
def plan(request, project_id):
    """Every form of these three pages."""
    place, data = _place(request, project_id), _only(request, "go", "id", "name", "text", "start", "end", "lead", "due", "to", "private", *web.FILTER)
    go, user = data.get("go"), request.user
    homes = {"cycle": "work-cycles", "uncycle": "work-cycles", "close": "work-cycles", "module": "work-modules", "unmodule": "work-modules", "view": "work-views", "unview": "work-views"}
    try:
        home, key = reverse(homes[go], args=[place.id]), UUID(data["id"]) if data.get("id") else None
        again = link(reverse(homes[go][:-1], args=[place.id, key]) if key and go in ("cycle", "module") else home, **{"edit" if key else "new": 1})
        if go == "cycle":
            key = plans.save_cycle(user, place.id, data["name"], date.fromisoformat(data["start"]), date.fromisoformat(data["end"]), key)
            return SeeOther(reverse("work-cycle", args=[place.id, key]))
        if go == "module":
            key = plans.save_module(user, place.id, data["name"], data.get("text", ""), UUID(data["lead"]) if data.get("lead") else None, date.fromisoformat(data["due"]) if data.get("due") else None, key)
            return SeeOther(reverse("work-module", args=[place.id, key]))
        if go == "view":
            only = {"step" if name == "stage" else name: data.get(name, "") for name in web.FILTER}
            if not any(only.values()):
                return SeeOther(f"{again}&notice=no_filter")
            plans.save_view(user, place.id, data["name"], only, private=data.get("private") == "1")
            return SeeOther(home)
        if go == "close":
            plans.close_cycle(user, place.id, key, UUID(data["to"]) if data.get("to") else None)
            return SeeOther(reverse("work-cycle", args=[place.id, key]))
        {"uncycle": plans.remove_cycle, "unmodule": plans.remove_module, "unview": plans.remove_view}[go](user, place.id, key)
        return SeeOther(home)
    except plans.Overlap:
        return SeeOther(f"{again}&notice=overlap")
    except plans.NameTaken:
        return SeeOther(f"{again}&notice=name_used")
    except ObjectDoesNotExist:
        return SeeOther(link(reverse("work-project", args=[place.id]), notice="gone"))
    except (KeyError, ValueError, ValidationError):
        return answer(request, "invalid") if go not in ("cycle", "module", "view") else SeeOther(f"{again}&notice=" + ("cycle_days" if go == "cycle" else "invalid"))

