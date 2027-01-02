# SPDX-License-Identifier: AGPL-3.0-only
"""Work's own screens, from the drawings approved on December 26, 2026. Fixture-only routes; see urls.py.

Every action is a plain form, so all of it works without scripts. work.js only adds movement and comfort.
"""
import re
from datetime import date, datetime, timedelta
from functools import wraps
from itertools import groupby
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4
from zoneinfo import available_timezones

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db import OperationalError
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse, QueryDict
from django.middleware.csrf import get_token
from django.template import Context, Engine
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe
from work_core import preferences as own
from work_core import screens as core
from work_core.limits import RateLimited, hit
from work_core.service import (AudienceConfirmationRequired, CaptureConflict, EditConflict, PromotionBlocked, TextNotEditable,
                               capture, edit, promote, read_text)

from . import look, pages

_ENGINE = Engine(dirs=[pages._HERE / "templates"])
SCREENS = ("work-today", "work-inbox", "work-upcoming", "work-projects", "work-project", "work-search")
KEPT = ("show", "day", "shown", "q", "find")  # What an address may carry back after a form.
LONGEST_SEARCH = 100
PRIORITIES = (("urgent", "Urgent"), ("high", "High"), ("medium", "Medium"), ("low", "Low"), ("none", "Normal"))
AREAS = {"you": "You", "family": "Family", "work": "Work"}
# Only fixed messages: the address can choose one, but can never supply its words.
NOTICES = {
    "changed": "This task was changed somewhere else, so nothing was saved. Here is the latest version.",
    "gone": "That task isn’t here anymore, or you can’t see it.",
    "invalid": "That couldn’t be saved. Check it and try again.",
    "no_title": "Give the task a name first.",
    "stays": "This task can’t be moved, because something else is attached to it or it is already done.",
    "formatted": "These notes have formatting that Work can’t change yet.",
    "slow": "That was a lot at once. Wait a minute, then try again.",
    "expired": "This page was open too long, so nothing was saved. Try again.",
    "to_inbox": "Added to your Inbox.",
    "no_day": "Added. It has no day yet, so you find it in its project.",
}
TIPS = ({"title": "Think of something?", "text": "Write it down here. Without a day it waits in your Inbox."},
        {"title": "Done? Tick it.", "text": "Each tick fills the next piece of your day at the top."},
        {"title": "Only family for now?", "text": "Press a tab to see just that part of your life."})
_ICON = {
    "inbox": '<path d="M4 13l2.500-8h11L20 13v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zM4 13h5a3 3 0 0 0 6 0h5"/>',
    "today": '<rect x="4" y="5" width="16" height="15" rx="3"/><path d="M8 3v4M16 3v4M8.500 13.500l2.500 2.500 4.500-5"/>',
    "upcoming": '<rect x="4" y="5" width="16" height="15" rx="3"/><path d="M8 3v4M16 3v4M4 10h16M8 14h3M13 14h3M8 17h3"/>',
    "projects": '<path d="M7 4h10a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM3 8h4M3 12h4M3 16h4M11 9h5M11 13h5"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>', "find": '<circle cx="11" cy="11" r="6.500"/><path d="M16 16l4.500 4.500"/>', "clock": '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
    "look": '<circle cx="12" cy="12" r="8"/><path d="M12 4v16M12 8h6.500M12 12h8M12 16h6.500"/>', "ai": '<path d="M12 4l1.800 5.200L19 11l-5.200 1.800L12 18l-1.800-5.200L5 11l5.200-1.800zM18.500 16v4M16.500 18h4"/>',
    "shot": '<path d="M4 9V6a2 2 0 0 1 2-2h3M15 4h3a2 2 0 0 1 2 2v3M20 15v3a2 2 0 0 1-2 2h-3M9 20H6a2 2 0 0 1-2-2v-3"/><circle cx="12" cy="12" r="3"/>', "guide": '<path d="M5 4h14v11l-5 5H5zM19 15h-5v5"/>',
    "labs": '<path d="M9 4h6M10 4v6l-5 8a1.500 1.500 0 0 0 1.300 2.200h11.400A1.500 1.500 0 0 0 19 18l-5-8V4M7.800 15h8.400"/>', "help": '<circle cx="12" cy="12" r="8"/><path d="M9.800 9.700a2.300 2.300 0 1 1 3.200 2.200c-.7.300-1 .8-1 1.600M12 16.200h.01"/>',
    "out": '<path d="M14 5H7a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h7M11 12h9M17 8.500l3.500 3.500-3.500 3.500"/>', "warn": '<path d="M12 5l8 14H4zM12 10v4M12 16.500h.01"/>', "info": '<circle cx="12" cy="12" r="8"/><path d="M12 11v5M12 8h.01"/>',
    "book": '<path d="M5 5h6a2 2 0 0 1 2 2v12a2 2 0 0 0-2-2H5zM19 5h-4a2 2 0 0 0-2 2"/><path d="M19 5v12h-4a2 2 0 0 0-2 2"/>', "sliders": '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    "back": '<path d="M15 5l-7 7 7 7"/>', "next": '<path d="M9 5l7 7-7 7"/>', "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "flag": '<path d="M6 21V4h11l-2.500 4L17 12H6"/>', "notes": '<path d="M5 6h14M5 11h14M5 16h8"/>', "status": '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
    "people": '<circle cx="9" cy="9" r="3"/><path d="M3.500 19a5.500 5.500 0 0 1 11 0M16 6.500a3 3 0 0 1 0 5.500M17.500 14.500a5.500 5.500 0 0 1 3 4.500"/>',
    "lock": '<rect x="5" y="11" width="14" height="9" rx="2.500"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "off": '<path d="M4 4l16 16M8.500 15.500a5 5 0 0 1 7 0M5 12a10 10 0 0 1 4-2.400M13 9.200A10 10 0 0 1 19 12M12 19h.01"/>'}
_MARK = {"you": '<path class="m-in" d="M12 17c-7-4-6-9.500-2.500-9.500 1.500 0 2.500 1.500 2.500 2 0-.5 1-2 2.500-2C18 7.500 19 13 12 17z"/>',
         "family": '<path class="m-line" d="M6.800 12.300L12 7.600l5.200 4.700M8.400 11.500v5h7.200v-5"/>',
         "work": '<rect class="m-in" x="7" y="10" width="10" height="7" rx="1.600"/><path class="m-line" d="M10 10V8.600a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1V10"/>'}
# Fixed drawings from this file only; nothing a person typed is ever marked safe.
ICONS = {name: mark_safe(f'<svg class="i" aria-hidden="true" viewBox="0 0 24 24">{art}</svg>') for name, art in _ICON.items()}
MARKS = {area: mark_safe(f'<svg class="m m-{area}" aria-hidden="true" viewBox="0 0 24 24"><circle cx="12" cy="12" r="11"/>{art}</svg>') for area, art in _MARK.items()}
TICK = mark_safe('<svg class="box" aria-hidden="true" viewBox="0 0 26 26"><rect class="b-open" x="3" y="3" width="20" height="20" rx="6"/>'
                 '<g class="b-done"><rect x="2" y="2" width="22" height="22" rx="7"/><path d="M7.500 13.500l3.800 3.800 7.200-8"/></g></svg>')


class SeeOther(HttpResponseRedirect):
    status_code = 303


# Words

def people(others):
    return "Only you" if not others else f"You and {others[0]}" if len(others) == 1 else f"You and {len(others)} others"


def names(who):
    return who[0] if len(who) == 1 else f"{who[0]} and {who[1]}" if len(who) == 2 else f"{who[0]} and {len(who) - 1} others"


def long_day(day):
    return f"{day:%A, %B} {day.day}"


def near(day, today, year=False):
    """How a person would say it: Yesterday, Today, Tomorrow, Dec 29."""
    word = {-1: "Yesterday", 0: "Today", 1: "Tomorrow"}.get((day - today).days)
    return word or f"{day:%b} {day.day}" + (f", {day.year}" if day.year != today.year else "")


def added(moment, today, timezone_name):
    minutes = int((timezone.now() - moment).total_seconds() // 60)
    if minutes < 60:
        return "Added just now" if minutes < 1 else f"Added {minutes} minute{'s' if minutes != 1 else ''} ago"
    day = core.local_date(timezone_name, moment)
    return "Added " + {0: "today", 1: "yesterday"}.get((today - day).days, f"{day:%B} {day.day}" + (f", {day.year}" if day.year != today.year else ""))


_STEP = re.compile(r"^(\s*[-*] \[)([ xX])(\] )(.*)$")


def note_blocks(text):
    """The notes as headings, steps, points and paragraphs. The words themselves are escaped by the template."""
    blocks, paragraph, step = [], [], 0

    def close():
        if paragraph:
            blocks.append({"kind": "text", "lines": tuple(paragraph)})
            paragraph.clear()
    for line in text.splitlines():
        found = _STEP.match(line)
        if found:
            close()
            blocks.append({"kind": "step", "number": step, "done": found[2] != " ", "text": found[4]})
            step += 1
        elif re.match(r"^#{1,6} \S", line):
            close()
            blocks.append({"kind": "heading", "text": line.lstrip("#").strip()})
        elif re.match(r"^\s*[-*] \S", line):
            close()
            blocks.append({"kind": "point", "text": line.strip()[2:]})
        elif line.strip():
            paragraph.append(line)
        else:
            close()
    close()
    return blocks


def flip_step(text, number):
    lines, step = text.splitlines(keepends=True), 0
    for at, line in enumerate(lines):
        end = line[len(line.rstrip("\r\n")):]
        found = _STEP.match(line.rstrip("\r\n"))
        if found:
            if step == number:
                lines[at] = found[1] + ("x" if found[2] == " " else " ") + found[3] + found[4] + end
                return "".join(lines)
            step += 1
    raise ValidationError("No such step")


# Addresses

def link(path, **values):
    values = {key: value for key, value in values.items() if value not in (None, "")}
    return path + (f"?{urlencode(values)}" if values else "")


def here(request):
    return {key: request.GET[key] for key in KEPT if request.GET.get(key)}


def back(raw):
    """Where a form came from: one of Work's own screens, or Today. Never another address."""
    parts = urlsplit(raw or "")
    try:
        known = not parts.scheme and not parts.netloc and resolve(parts.path).url_name in SCREENS
    except Resolver404:
        known = False
    if not known:
        return reverse("work-today"), {}
    query = QueryDict(parts.query)
    return parts.path, {key: query[key][:LONGEST_SEARCH if key == "q" else 40] for key in (*KEPT, "task") if query.get(key)}


def answer(request, notice=None, **changes):
    path, values = back(request.POST.get("next"))
    return SeeOther(link(path, **{**values, **changes, "notice": notice}))


def zone(request):
    """The one the person chose, else the browser's own when it told us, else the one in the account."""
    for name in (request.work.time_zone, request.COOKIES.get("work_tz", ""), request.user.user_timezone):
        if name in available_timezones():
            return name
    return "UTC"


def number(raw, highest):
    if len(raw) > 4 or not raw.isascii() or not raw.isdecimal() or not 1 <= int(raw) <= highest:
        raise ValidationError("Invalid number")
    return int(raw)


# Building a page

def _secure(response, scripts=True):
    script = "script-src 'self'; connect-src 'self'; worker-src 'self'; " if scripts else ""
    response["Content-Security-Policy"] = (f"default-src 'none'; {script}style-src 'self'; img-src 'self'; font-src 'self'; manifest-src 'self'; "
                                           "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
    for name, value in (("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "same-origin"), ("Cross-Origin-Opener-Policy", "same-origin")):
        response[name] = value
    return response


def _files(request=None):
    """What every page needs. Without a request, the page is the same for everyone and follows the device."""
    return {"look": look.read(request) if request else look.Look(), "sheets": [pages.asset_url(name) for name in (*pages.GC_UI, "work.css", "screens.css")], "script": pages.asset_url("work.js"),
            "icon": pages.asset_url("app-icon.svg"), "touch_icon": pages.asset_url("icon-192.png"), "favicon": reverse("work-favicon"),
            "manifest": reverse("work-manifest"), "worker": reverse("work-worker"), "scope": pages.scope(), "i": ICONS, "tick": TICK}


def problem(request, title, text, status, action=None):
    signed_in = request.user.is_authenticated
    return _secure(HttpResponse(_ENGINE.get_template("problem.html").render(Context({
        **_files(request), "title": title, "text": text, "home": reverse("work-today") if signed_in else reverse("work-sign-in-page"), "action": action or "Go to Today"})), status=status))


def row(entry, today, *, meta="place", due=True, base=""):
    late = entry.due is not None and entry.due < today and not entry.done
    return {"entry": entry, "mark": MARKS[entry.place.area] if meta == "place" else "", "meta": entry.place.name if meta == "place" else entry.code if meta == "code" else meta,
            "due": near(entry.due, today) if due and entry.due and not entry.done else "", "late": late, "flag": dict(PRIORITIES)[entry.priority] if entry.priority in ("urgent", "high") and not entry.done else "",
            "urgent": entry.priority == "urgent", "version": entry.version.isoformat(), "act": reverse("work-act", args=[entry.id, "reopen" if entry.done else "finish"]), "open": f"{base}{entry.id}"}


def segments(done, total, most):
    """The day bar: one piece for each task, or a fixed number of pieces when there are too many to tell apart."""
    if total <= most:
        return [at < done for at in range(total)]
    filled = done * most // total
    return [at < filled for at in range(most)]


def _tip(request, kind, tabs, **values):
    """The next tip, on Today only, and only when the thing it points at is on the page."""
    at, sections = request.work.next_tip, values.get("sections", ())
    if kind != "today" or not request.work.tips_on or not request.work.guide_ended_at or any(name in request.GET for name in ("task", "add", "notice")):
        return None
    there = {1: True, 2: any(section["rows"] and section.get("key") != "done" for section in sections), 3: bool(tabs)}.get(at)
    return {"number": at, "total": own.TIPS, "area": ("you", "work", "family")[at - 1], "last": at == own.TIPS, "action": reverse("work-tips"), **TIPS[at - 1]} if there else None


def _task_panel(request, zone_name, today, path, kept, known):
    """The open task, and the sheet for moving it when that was asked for."""
    entry = core.find(request.user, UUID(request.GET["task"]))
    at = (request.user, entry.place.workspace_id, entry.place.id)
    text = read_text(*at, entry.id)
    self_address = link(path, **kept, task=entry.id)
    editing = "edit" in request.GET and text.format == "markdown"
    panel = {"entry": entry, "mark": MARKS[entry.place.area], "version": entry.version.isoformat(), "blocks": note_blocks(text.text), "text": text.text, "editing": editing,
             "can_edit": text.format == "markdown", "close": link(path, **kept), "self": self_address, "edit": link(path, **kept, task=entry.id, edit=1), "move": link(path, **kept, task=entry.id, move=1),
             "states": [(state.pk, state.name, state.name == entry.state) for state in core.states(*at)], "priorities": [(value, label, value == entry.priority) for value, label in PRIORITIES],
             "due": near(entry.due, today) if entry.due else "No day", "late": entry.due is not None and entry.due < today and not entry.done, "people": people(entry.place.others), "alone": not entry.place.others,
             "act": {name: reverse("work-act", args=[entry.id, name]) for name in ("finish", "reopen", "facts", "words", "step", "move")}}
    sheet = None
    if "move" in request.GET:
        target = next((place for place in known if str(place.id) == request.GET.get("to")), None)
        sheet = {"targets": [{"place": place, "mark": MARKS[place.area], "people": people(place.others)} for place in known if place.id != entry.place.id]}
        fresh = [name for name in target.others if name not in entry.place.others] if target else []
        if fresh:
            sheet = {"target": target, "mark": MARKS[target.area], "people": people(target.others), "who": names(fresh), "alone": not entry.place.others}
    return panel, sheet


def show(request, kind, title, *, sub="", area=None, preset=None, due_today=False, status=200, **values):
    """One frame for every screen: places to go, the list, the open task and the sheet for a new one."""
    zone_name, path, kept = zone(request), request.path, here(request)
    today, known, counts = core.local_date(zone_name), core.places(request.user), core.counts(request.user, timezone_name=zone_name)
    shown_areas = [name for name in AREAS if any(place.area == name for place in known)]
    panel = sheet = None
    if request.GET.get("task"):
        panel, sheet = _task_panel(request, zone_name, today, path, kept, known)
    chosen = preset or next((place.id for place in known if place.inbox), None)
    left = {}
    progress = core.progress(request.user)
    for place in known:
        if not place.inbox:
            count = progress.get(place.id, core.Progress(0, 0))
            left.setdefault(place.area, []).append({"place": place, "mark": MARKS[place.area], "left": count.total - count.done, "url": reverse("work-project", args=[place.id]), "current": kind == "project" and place.id == preset})
    tabs = [{"key": key or "all", "label": AREAS.get(key, "All"), "url": link(path, show=key), "current": key == area} for key in (None, *shown_areas)] if len(shown_areas) > 1 else []
    context = {**_files(request), "kind": kind, "title": title, "sub": sub, "zone": "" if request.work.time_zone else zone_name, "tip": _tip(request, kind, tabs, **values), "find": reverse("work-search"), "here": link(path, **kept), "here_task": link(path, **kept, task=request.GET.get("task")),
               "notice": NOTICES.get(request.GET.get("notice", "")), "csrf_token": get_token(request), "panel": panel, "sheet": sheet,
               "nav": [{"key": key, "label": label, "url": reverse(f"work-{key}"), "count": counts.get(key), "icon": ICONS[key], "current": kind == key or (kind == "project" and key == "projects")}
                       for key, label in (("inbox", "Inbox"), ("today", "Today"), ("upcoming", "Upcoming"), ("projects", "Projects"))],
               "groups": [(AREAS[name], left[name]) for name in AREAS if name in left], "account": reverse("work-settings"),
               "person": request.user.display_name or request.user.email, "initials": "".join(word[0] for word in (request.user.display_name or request.user.email).split()[:2]).upper(),
               "tabs": tabs,
               "add": {"open": "add" in request.GET, "url": link(path, **kept, add=1), "close": link(path, **kept), "action": reverse("work-add"), "token": uuid4(), "today": due_today, "title": request.GET.get("q", "")[:LONGEST_SEARCH] if kind == "search" else "", "priorities": PRIORITIES[:4],
                       "places": [{"place": place, "area": AREAS[place.area], "people": people(place.others), "chosen": place.id == chosen} for place in known]}, **values}
    return _secure(HttpResponse(_ENGINE.get_template("screen.html").render(Context(context)), status=status))


def screen(view):
    """Only for someone signed in, never stored anywhere, and with an answer in words when something is wrong."""
    @wraps(view)
    def wrapped(request, **kwargs):
        if not getattr(settings, "WORK_IDENTITY_FIXTURE_ENABLED", False):
            return JsonResponse({"error": "unavailable"}, status=404)
        try:
            if not request.user.is_authenticated:
                return SeeOther(reverse("work-sign-in-page"))
            hit("read" if request.method in ("GET", "HEAD") else "write", request.user.pk)
            request.work = own.preference(request.user)
            return view(request, **kwargs)
        except RateLimited as reached:
            response = problem(request, "Too many tries", "Wait a minute, then try again.", 429, "Try again") if request.method != "POST" else answer(request, "slow")
            response["Retry-After"] = str(reached.retry_after)
            return response
        except (PermissionDenied, ObjectDoesNotExist, ValidationError, ValueError):
            return problem(request, "There’s nothing here", "It may have been moved or deleted, or you can’t see it.", 404)
        except OperationalError:
            return _secure(HttpResponse(_ENGINE.get_template("problem.html").render(Context({
                **_files(request), "title": "Work isn’t available right now", "text": "Your tasks are safe. Try again in a few minutes.", "home": request.path if request.method != "POST" else reverse("work-today"), "action": "Try again"})), status=503))
    return never_cache(wrapped)


# The screens

@screen
@require_safe
def today(request):
    if request.work.guide_ended_at is None:
        return SeeOther(reverse("work-guide"))
    area = request.GET.get("show") or None
    data = core.today(request.user, timezone_name=zone(request), area=area)
    base = link(request.path, **here(request), task="") + ("&" if area else "?") + "task="
    late, due, done = ([row(entry, data.date, base=base, due=name == "late") for entry in rows] for name, rows in (("late", data.overdue), ("due", data.due), ("done", data.done)))
    finished, total = len(done), len(late) + len(due) + len(done)
    return show(request, "today", "Today", sub=long_day(data.date), area=area, due_today=True, bar=segments(finished, total, 12), finished=finished, total=total, more=data.more,
                sections=[{"name": "Overdue", "rows": late, "late": True, "count": len(late)}, {"name": "Today", "rows": due, "count": len(due), "key": "due"}, {"name": "Done", "rows": done, "count": len(done), "key": "done"}],
                quiet=not late and not due, following=data.following and {"title": data.following.title, "day": near(data.following.due, data.date)})


@screen
@require_safe
def inbox(request):
    shown = number(request.GET.get("shown") or "100", 1000)
    zone_name = zone(request)
    day = core.local_date(zone_name)
    entries, more = core.inbox(request.user, limit=shown)
    rows = [row(entry, day, meta=added(entry.created, day, zone_name), base=request.path + "?task=") for entry in entries]
    count = f"{len(rows)}+" if more else str(len(rows))
    return show(request, "inbox", "Inbox", sub=f"{count} to sort. Only you see them." if rows else "Only you see what is in here.", sections=[{"name": "", "rows": rows}], quiet=not rows,
                hint="Open one to give it a day or a project." if rows else "", more_url=link(request.path, shown=min(shown + 100, 1000)) if more and shown < 1000 else "", more=more and shown >= 1000)


@screen
@require_safe
def upcoming(request):
    strip, entries, more = core.upcoming(request.user, timezone_name=zone(request), limit=1000)
    first = strip[0]
    chosen = date.fromisoformat(request.GET["day"]) if request.GET.get("day") else first + timedelta(days=1)
    if chosen not in strip:
        chosen = first
    base = link(request.path, **here(request)) + ("&" if here(request) else "?") + "task="
    areas = {day: [name for name in AREAS if any(entry.due == day and entry.place.area == name for entry in entries)] for day in strip}
    sections = []
    for day, group in groupby((entry for entry in entries if entry.due >= chosen), key=lambda entry: entry.due):
        rows = [row(entry, first, base=base, due=False) for entry in group]
        word = {0: "Today, ", 1: "Tomorrow, "}.get((day - first).days)
        sections.append({"name": f"{word}{day:%A}" if word else long_day(day) + (f", {day.year}" if day.year != first.year else ""), "rows": rows, "count": len(rows)})
    span = f"{first:%B} {first.day} to {strip[-1]:%B} {strip[-1].day}"
    return show(request, "upcoming", "Upcoming", sub=span, sections=sections, quiet=not sections, more=more,
                days=[{"name": f"{day:%a}", "long": long_day(day), "number": day.day, "areas": areas[day], "said": ", ".join(AREAS[name] for name in areas[day]), "url": link(request.path, day=day.isoformat()), "current": day == chosen} for day in strip])


@screen
@require_safe
def projects(request):
    known, progress = core.places(request.user), core.progress(request.user)
    groups = []
    for area, label in AREAS.items():
        rows = []
        for place in known:
            if place.area == area and not place.inbox:
                count = progress.get(place.id, core.Progress(0, 0))
                rows.append({"place": place, "mark": MARKS[area], "count": count, "bar": segments(count.done, count.total, 8) if count.total else [], "people": people(place.others), "alone": not place.others, "url": reverse("work-project", args=[place.id])})
        if rows:
            groups.append({"name": label, "area": area, "rows": rows})
    total = sum(len(group["rows"]) for group in groups)
    return show(request, "projects", "Projects", sub=f"{total} open" if total else "", project_groups=groups, quiet=not groups)


@screen
@require_safe
def project(request, project_id):
    shown = number(request.GET.get("shown") or "100", 1000)
    place, entries, more = core.project(request.user, project_id, limit=shown)
    if place.inbox:
        return SeeOther(reverse("work-inbox"))
    day = core.local_date(zone(request))
    base = link(request.path, **here(request)) + ("&" if here(request) else "?") + "task="
    sections = []
    for (name, _), group in groupby(entries, key=lambda entry: (entry.state, entry.group)):
        rows = [row(entry, day, meta="code", base=base) for entry in group]
        sections.append({"name": name, "rows": rows, "count": len(rows), "late": name.casefold() == "blocked"})
    count = core.progress(request.user).get(place.id, core.Progress(0, 0))
    return show(request, "project", place.name, sub=people(place.others) + (f". {count.done} of {count.total} done" if count.total else ""), alone=not place.others, title_mark=MARKS[place.area], preset=place.id, sections=sections,
                quiet=not entries, up=reverse("work-projects"), more_url=link(request.path, shown=min(shown + 100, 1000)) if more and shown < 1000 else "", more=more and shown >= 1000)


LISTS = {"finished": "Finished this week", "no-day": "Without a day", "shared": "Shared with others"}


def found_day(found, today):
    """Saturday, March 3 or nothing: when a found task is due, or when it was finished."""
    day = found.finished if found.entry.done else found.entry.due
    if day is None:
        return ""
    away = (day - today).days
    return {-1: "Yesterday", 0: "Today", 1: "Tomorrow"}.get(away) or (f"{day:%A}" if 1 < away < 7 and not found.entry.done else f"{day:%B} {day.day}" + (f", {day.year}" if day.year != today.year else ""))


@screen
@require_safe
def search(request):
    words, kind = request.GET.get("q", "").replace("\0", "")[:LONGEST_SEARCH].strip(), request.GET.get("find") or None
    if kind not in (None, *LISTS):
        raise ValidationError("Unknown list")
    day, sections, more = core.local_date(zone(request)), [], False
    if words or kind:
        entries, more = core.search(request.user, words, kind=kind, timezone_name=zone(request))
        base = link(request.path, **here(request)) + "&task="
        for group, rows in groupby(entries, key=lambda found: "Done" if found.entry.done else "Cancelled" if found.entry.group == "cancelled" else "Open"):
            rows = [{**row(found.entry, day, base=base, due=False), "pieces": found.title, "notes": found.notes, "when": found_day(found, day)} for found in rows]
            sections.append({"name": LISTS[kind] if kind and not words else group, "rows": rows, "count": len(rows)})
    return show(request, "search", "Search", sections=sections, more=more, words=words, asked=bool(words or kind), quiet=bool(words or kind) and not sections, list_name=LISTS.get(kind, ""),
                lists=[{"label": label, "url": link(request.path, find=key), "icon": ICONS[icon]} for (key, label), icon in zip(LISTS.items(), ("clock", "upcoming", "people"))])


@require_safe
def start(request):
    """The start page of the installed app."""
    return SeeOther(reverse("work-today"))


# What people do

def _only(request, *allowed):
    if set(request.POST) - {"csrfmiddlewaretoken", "next", *allowed} or any(len(values) > 1 for _, values in request.POST.lists()):
        raise ValidationError("Unknown fields")
    return request.POST


@screen
@require_POST
@csrf_protect
def add(request):
    data = _only(request, "token", "title", "today", "project", "priority", "text")
    if not data.get("title", "").strip():
        return answer(request, "no_title", add=1)
    try:
        place = next(place for place in core.places(request.user) if str(place.id) == data.get("project"))
        due = core.local_date(zone(request)) if data.get("today") == "1" else None
        capture(request.user, place.workspace_id, place.id, UUID(data["token"]), data["title"], priority=data.get("priority") or "none", due_date=due, text=data.get("text", "").replace("\r\n", "\n"))
    except (StopIteration, KeyError, ValueError, ValidationError, CaptureConflict):
        return answer(request, "invalid", add=1)
    path, _ = back(data.get("next"))
    seen = due or resolve(path).url_name == "work-inbox" and place.inbox or resolve(path).kwargs.get("project_id") == place.id
    return answer(request, None if seen else "to_inbox" if place.inbox else "no_day")


@screen
@require_POST
@csrf_protect
def act(request, item_id, action):
    try:
        entry = core.find(request.user, item_id)
        at = (request.user, entry.place.workspace_id, entry.place.id, entry.id)
        data = _only(request, "version", *{"facts": ("state", "due", "priority"), "words": ("title", "text"), "step": ("number",), "move": ("project", "sure")}.get(action, ()))
        version = datetime.fromisoformat(data["version"])
        if action in ("finish", "reopen"):
            core.finish(*at, expected_version=version, done=action == "finish")
        elif action == "facts":
            edit(*at, expected_version=version, priority=data["priority"], due_date=date.fromisoformat(data["due"]) if data["due"] else None, state_id=UUID(data["state"]))
        elif action == "words":
            edit(*at, expected_version=version, title=data["title"], text=data["text"].replace("\r\n", "\n"))
        elif action == "step":
            text = read_text(*at)
            if text.format != "markdown":
                raise TextNotEditable
            edit(*at, expected_version=version, text=flip_step(text.text, number(str(int(data["number"]) + 1), 9999) - 1))
        else:
            target = next(place for place in core.places(request.user) if str(place.id) == data["project"])
            try:
                promote(*at, target_project_id=target.id, target_workspace_id=target.workspace_id, expected_version=version, acknowledge_audience=data.get("sure") == "1")
            except AudienceConfirmationRequired:
                return answer(request, task=entry.id, move=1, to=target.id)
            return answer(request, task=None)
    except EditConflict:
        return answer(request, "changed")
    except PromotionBlocked:
        return answer(request, "stays")
    except TextNotEditable:
        return answer(request, "formatted")
    except ObjectDoesNotExist:
        return answer(request, "gone", task=None)
    except (StopIteration, KeyError, ValueError, ValidationError):
        return answer(request, "invalid")
    return answer(request)


# The installed app

def _open(view):
    """Needs no sign-in and holds nothing private, but stays behind the fixture gate."""
    @wraps(view)
    def wrapped(request):
        if not getattr(settings, "WORK_IDENTITY_FIXTURE_ENABLED", False):
            return JsonResponse({"error": "unavailable"}, status=404)
        return view(request)
    return require_safe(wrapped)


@_open
def offline(request):
    """Shown by the browser itself when there is no connection. The same for everyone."""
    response = _secure(HttpResponse(_ENGINE.get_template("offline.html").render(Context({**_files(), "home": reverse("work-today")}))))
    response["Cache-Control"] = "no-cache"
    return response


@_open
def worker(request):
    response = HttpResponse(pages.worker(), content_type="text/javascript; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; connect-src 'self'"
    return response
