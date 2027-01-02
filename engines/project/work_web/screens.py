# SPDX-License-Identifier: AGPL-3.0-only
"""Work's own screens, from the drawings approved on January 1, 2027. See urls.py for the addresses.

Every action is a plain form, so all of it works without scripts. work.js only adds movement and comfort.
"""
import re
from datetime import date, datetime, timedelta
from functools import wraps
from itertools import groupby
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, available_timezones

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db import OperationalError, transaction
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse, QueryDict
from django.middleware.csrf import get_token
from django.template import Context, Engine
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe
from work_core import details, plans
from work_core import preferences as own
from work_core import projects as making
from work_core import screens as core
from work_core.limits import RateLimited, hit
from work_core.service import (AudienceConfirmationRequired, CaptureConflict, EditConflict, PromotionBlocked, TextNotEditable,
                               _scope, capture, edit, promote, read_text)

from . import look, pages

_ENGINE = Engine(dirs=[pages._HERE / "templates"])
SCREENS = ("work-yours", "work-drafts", "work-projects", "work-project", "work-cycles", "work-cycle", "work-modules", "work-module", "work-views", "work-search")
FILTER = ("who", "label", "priority", "stage", "due", "open")  # "stage" is the step; "step" is where a new item goes.
KEPT = ("as", *FILTER, "shown", "q", "find")  # What an address may carry back after a form.
LONGEST_SEARCH = 100
VIEWS = ("list", "board")
VIEW_COOKIE = "work_as"
PRIORITIES = (("urgent", "Urgent"), ("high", "High"), ("medium", "Medium"), ("low", "Low"), ("none", "Normal"))
# Only fixed messages: the address can choose one, but can never supply its words.
NOTICES = {
    "changed": "Someone changed this in the meantime, so nothing was saved. Here is the latest version.",
    "gone": "That isn’t here anymore, or you can’t see it.",
    "invalid": "That couldn’t be saved. Check it and try again.",
    "no_title": "Say what needs doing first.",
    "no_words": "Write something first.",
    "stays": "This can’t be moved, because it has comments, labels, parts or links, is in a cycle or a module, or is already done.",
    "formatted": "This text has formatting that Work can’t change yet.",
    "slow": "That was a lot at once. Wait a minute, then try again.",
    "expired": "This page was open too long, so nothing was saved. Try again.",
    "added": "Added. You find it in its project.",
    "drafted": "Kept in your drafts. Only you can see it.",
    "dates": "It can’t start after it is due. Nothing was saved.",
    "no_link": "That can’t be linked. Write the number of another item in this project.",
    "name_taken": "There is a project with this name already.",
    "key_taken": "Another project uses this short name already.",
    "step_taken": "There is a step with this name already.",
    "step_used": "Items are still in this step. Move them first, then remove it.",
    "overlap": "Another cycle already has some of these days. Nothing was saved.",
    "cycle_days": "A cycle needs a name, a first day and a last day. Nothing was saved.",
    "name_used": "There is one with this name already. Nothing was saved.",
    "no_filter": "Choose at least one thing to look for.",
    "step_needed": "A project needs one step to begin in and one to finish in.",
}
TIPS = ({"title": "Something to do?", "text": "Add it here. You choose the project and who does it.", "tone": "coral"},
        {"title": "Done? Tick it.", "text": "Everyone in the project sees that it is finished.", "tone": "green"},
        {"title": "Not ready to share?", "text": "Write it under Drafts. Only you can see them.", "tone": "yellow"})
_ICON = {
    "list": '<path d="M4 6h16M4 12h16M4 18h16"/>', "board": '<path d="M5 4h3v16H5zM10.500 4h3v11h-3zM16 4h3v7h-3z"/>', "filter": '<path d="M4 7h16M7 12h10M10 17h4"/>',
    "drafts": '<path d="M4 20l1-4L16 5l3 3L8 19zM14 7l3 3"/>', "more": '<path d="M5 12h.01M12 12h.01M19 12h.01"/>', "down": '<path d="M6 9l6 6 6-6"/>', "up": '<path d="M6 15l6-6 6 6"/>',
    "parts": '<path d="M6 4v10a3 3 0 0 0 3 3h9M15 14l3 3-3 3"/>', "person": '<circle cx="12" cy="8" r="4"/><path d="M4.500 20a7.500 7.500 0 0 1 15 0"/>', "tag": '<path d="M4 4h8l8 8-8 8-8-8zM8.500 8.500h.01"/>',
    "size": '<path d="M5 19v-4M10 19v-7M15 19V8M20 19V5"/>', "send": '<path d="M5 12h13M12 6l6 6-6 6"/>', "grip": '<path d="M9 6h.01M15 6h.01M9 12h.01M15 12h.01M9 18h.01M15 18h.01"/>', "check": '<path d="M5 12.500l4.500 4.500L19 7.500"/>',
    "link": '<path d="M10 14l4-4M8.500 11.500l-2 2a3.500 3.500 0 0 0 5 5l2-2M15.500 12.500l2-2a3.500 3.500 0 0 0-5-5l-2 2"/>',
    "globe": '<circle cx="12" cy="12" r="8"/><path d="M4 12h16M12 4c3 3 3 13 0 16M12 4c-3 3-3 13 0 16"/>', "phone": '<rect x="7" y="3" width="10" height="18" rx="2.500"/><path d="M11 18h2"/>',
    "building": '<path d="M5 20V6h9v14M14 10h5v10M3 20h18M8 10h3M8 14h3"/>', "page": '<path d="M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6"/>', "layers": '<path d="M12 3l8 4.500-8 4.500-8-4.500zM4 12l8 4.500 8-4.500M4 16.500L12 21l8-4.500"/>',
    "yours": '<rect x="4" y="5" width="16" height="15" rx="3"/><path d="M8 3v4M16 3v4M8.500 13.500l2.500 2.500 4.500-5"/>',
    "date": '<rect x="4" y="5" width="16" height="15" rx="3"/><path d="M8 3v4M16 3v4M4 10h16M8 14h3M13 14h3M8 17h3"/>',
    "projects": '<path d="M7 4h10a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM3 8h4M3 12h4M3 16h4M11 9h5M11 13h5"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>', "find": '<circle cx="11" cy="11" r="6.500"/><path d="M16 16l4.500 4.500"/>', "clock": '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
    "look": '<circle cx="12" cy="12" r="8"/><path d="M12 4v16M12 8h6.500M12 12h8M12 16h6.500"/>', "ai": '<path d="M12 4l1.800 5.200L19 11l-5.200 1.800L12 18l-1.800-5.200L5 11l5.200-1.800zM18.500 16v4M16.500 18h4"/>',
    "shot": '<path d="M4 9V6a2 2 0 0 1 2-2h3M15 4h3a2 2 0 0 1 2 2v3M20 15v3a2 2 0 0 1-2 2h-3M9 20H6a2 2 0 0 1-2-2v-3"/><circle cx="12" cy="12" r="3"/>', "guide": '<path d="M5 4h14v11l-5 5H5zM19 15h-5v5"/>',
    "labs": '<path d="M9 4h6M10 4v6l-5 8a1.500 1.500 0 0 0 1.300 2.200h11.400A1.500 1.500 0 0 0 19 18l-5-8V4M7.800 15h8.400"/>', "help": '<circle cx="12" cy="12" r="8"/><path d="M9.800 9.700a2.300 2.300 0 1 1 3.200 2.200c-.7.300-1 .8-1 1.600M12 16.200h.01"/>',
    "out": '<path d="M14 5H7a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h7M11 12h9M17 8.500l3.500 3.500-3.500 3.500"/>', "warn": '<path d="M12 5l8 14H4zM12 10v4M12 16.500h.01"/>', "info": '<circle cx="12" cy="12" r="8"/><path d="M12 11v5M12 8h.01"/>',
    "book": '<path d="M5 5h6a2 2 0 0 1 2 2v12a2 2 0 0 0-2-2H5zM19 5h-4a2 2 0 0 0-2 2"/><path d="M19 5v12h-4a2 2 0 0 0-2 2"/>', "sliders": '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    "back": '<path d="M15 5l-7 7 7 7"/>', "next": '<path d="M9 5l7 7-7 7"/>', "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "cycle": '<path d="M19 8a8 8 0 1 0 1 5M20 4v5h-5"/>', "view": '<path d="M3 12s3.500-6 9-6 9 6 9 6-3.500 6-9 6-9-6-9-6z"/><circle cx="12" cy="12" r="2.500"/>', "item": '<rect x="4" y="4" width="16" height="16" rx="4"/><path d="M8.500 12l2.500 2.500 4.500-5"/>',
    "flag": '<path d="M6 21V4h11l-2.500 4L17 12H6"/>', "notes": '<path d="M5 6h14M5 11h14M5 16h8"/>', "status": '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
    "people": '<circle cx="9" cy="9" r="3"/><path d="M3.500 19a5.500 5.500 0 0 1 11 0M16 6.500a3 3 0 0 1 0 5.500M17.500 14.500a5.500 5.500 0 0 1 3 4.500"/>',
    "lock": '<rect x="5" y="11" width="14" height="9" rx="2.500"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "off": '<path d="M4 4l16 16M8.500 15.500a5 5 0 0 1 7 0M5 12a10 10 0 0 1 4-2.400M13 9.200A10 10 0 0 1 19 12M12 19h.01"/>'}
_STEP_ART = {"backlog": '<circle class="st-dash" cx="12" cy="12" r="9"/>', "todo": '<circle class="st-ring" cx="12" cy="12" r="9"/>',
             "half": '<circle class="st-ring st-half" cx="12" cy="12" r="9"/><path class="st-pie" d="M12 6.500a5.500 5.500 0 0 1 0 11z"/>', "most": '<circle class="st-ring st-most" cx="12" cy="12" r="9"/><path class="st-pie" d="M12 12V6.500a5.500 5.500 0 1 1-5.500 5.500z"/>',
             "done": '<circle class="st-done" cx="12" cy="12" r="10"/><path class="st-tick" d="M7.500 12.400l3.200 3.200 6-6.700"/>', "off": '<circle class="st-dash" cx="12" cy="12" r="9"/><path class="st-cross" d="M9 9l6 6M15 9l-6 6"/>'}
TONES = {color: name for name, color in making.COLORS.items()} | {"#2478AE": "blue", "#5B7185": "slate"}
# Fixed drawings from this file only; nothing a person typed is ever marked safe.
ICONS = {name: mark_safe(f'<svg class="i" aria-hidden="true" viewBox="0 0 24 24">{art}</svg>') for name, art in _ICON.items()}
STEPS = {kind: mark_safe(f'<svg class="st" aria-hidden="true" viewBox="0 0 24 24">{art}</svg>') for kind, art in _STEP_ART.items()}
TICK = mark_safe('<svg class="box" aria-hidden="true" viewBox="0 0 26 26"><rect class="b-open" x="3" y="3" width="20" height="20" rx="6"/>'
                 '<g class="b-done"><rect x="2" y="2" width="22" height="22" rx="7"/><path d="M7.500 13.500l3.800 3.800 7.200-8"/></g></svg>')


class SeeOther(HttpResponseRedirect):
    status_code = 303


# Words

def names(who):
    who = [person.name for person in who]
    return who[0] if len(who) == 1 else f"{who[0]} and {who[1]}" if len(who) == 2 else f"{who[0]} and {len(who) - 1} others"


def audience(others):
    return f"You and {names(others)}" if len(others) < 2 and others else f"You and {len(others)} others" if others else "Only you"


def initials(name):
    return "".join(word[0] for word in name.split()[:2]).upper() or "?"


def face(who):
    """A person as two letters on a color. The color follows their account, so it is the same everywhere."""
    return {"id": who.id, "name": who.name, "initials": initials(who.name), "tone": who.id.int % 8}


def picture(place):
    """A project's own picture and color, or a planner in a color that stays the same."""
    return {"icon": ICONS[place.picture if place.picture in making.PICTURES else "projects"], "tone": TONES.get(place.color.upper()) or list(making.COLORS)[place.id.int % len(making.COLORS)]}


def long_day(day):
    return f"{day:%A, %B} {day.day}"


def near(day, today, year=False):
    """How a person would say it: Yesterday, Today, Tomorrow, Dec 29."""
    word = {-1: "Yesterday", 0: "Today", 1: "Tomorrow"}.get((day - today).days)
    return word or f"{day:%b} {day.day}" + (f", {day.year}" if day.year != today.year else "")


def ago(moment, today, timezone_name):
    minutes = int((timezone.now() - moment).total_seconds() // 60)
    if minutes < 60:
        return "just now" if minutes < 1 else f"{minutes} minute{'s' if minutes != 1 else ''} ago"
    local = moment.astimezone(ZoneInfo(timezone_name))
    clock = f"{local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"
    return {0: f"today, {clock}", 1: f"yesterday, {clock}"}.get((today - local.date()).days, near(local.date(), today))


def _dated(value):
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return value
    return f"{day:%b} {day.day}, {day.year}"


def told(change):
    """One line of an item's history. The engine's own records from elsewhere are told in general words."""
    old, new = change.old, change.new
    if change.verb == "created" and not change.field:
        return "added this"
    if change.field == "state":
        return f"moved this to {new}"
    if change.field == "name":
        return f"changed the name from “{old}”"
    if change.field in ("description", "description_html"):
        return "changed the text"
    if change.field == "priority":
        return f"set the priority to {dict(PRIORITIES).get(new, new)}"
    if change.field in ("target_date", "start_date"):
        what = "due" if change.field == "target_date" else "start"
        return f"set the {what} date to {_dated(new)}" if new else f"took the {what} date off"
    if change.field == "estimate_point":
        return f"set the size to {new}" if new else "took the size off"
    if change.field == "assignees":
        return f"gave this to {new}" if new else f"took this off {old}"
    if change.field == "labels":
        return f"added the label {new}" if new else f"took off the label {old}"
    if change.field == "cycles":
        return f"put this in {new}" if new else f"took this out of {old}"
    if change.field == "modules":
        return f"added this to the module {new}" if new else f"took this out of the module {old}"
    if change.field == "project":
        return f"moved this here from {old or 'your drafts'}"
    return "changed this"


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
    """Where a form came from: one of Work's own screens, or Your work. Never another address."""
    parts = urlsplit(raw or "")
    try:
        known = not parts.scheme and not parts.netloc and resolve(parts.path).url_name in SCREENS
    except Resolver404:
        known = False
    if not known:
        return reverse("work-yours"), {}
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
            "manifest": reverse("work-manifest"), "worker": reverse("work-worker"), "scope": pages.scope(), "i": ICONS, "tick": TICK, "steps_art": STEPS}


def problem(request, title, text, status, action=None):
    signed_in = request.user.is_authenticated
    return _secure(HttpResponse(_ENGINE.get_template("problem.html").render(Context({
        **_files(request), "title": title, "text": text, "home": reverse("work-yours") if signed_in else reverse("work-sign-in-page"), "action": action or "Go to your work"})), status=status))


def _plain(title, text, status, action):
    """For a request that never reached a screen: it asks nothing about the person, because that may be what failed."""
    return _secure(HttpResponse(_ENGINE.get_template("problem.html").render(Context({
        **_files(), "title": title, "text": text, "home": reverse("work-start"), "action": action})), status=status))


def nothing_here(request, exception=None):
    return _plain("There’s nothing here", "It may have been moved or deleted, or you can’t see it.", 404, "Go to your work")


def broken(request):
    return _plain("Work isn’t available right now", "Your work is safe. Try again in a few minutes.", 500, "Try again")


def row(entry, today, *, meta="labels", base=""):
    late = entry.due is not None and entry.due < today and not entry.done
    return {"entry": entry, "step": STEPS[entry.step.kind], "place": entry.place.name if meta == "place" else "", "tags": [tag(label) for label in entry.labels] if meta == "labels" else (),
            "due": near(entry.due, today) if entry.due and not entry.done else "", "late": late, "now": entry.due == today and not entry.done,
            "flag": dict(PRIORITIES)[entry.priority] if entry.priority in ("urgent", "high") and not entry.done else "", "urgent": entry.priority == "urgent",
            "faces": [face(who) for who in entry.people[:3]], "others": max(0, len(entry.people) - 3), "version": entry.version.isoformat(),
            "act": reverse("work-act", args=[entry.id, "reopen" if entry.done else "finish"]), "move": reverse("work-act", args=[entry.id, "state"]), "open": f"{base}{entry.id}"}


def tag(label):
    return {"id": label.id, "name": label.name, "tone": TONES.get(label.color.upper(), "slate")}


def segments(done, total, most=14):
    """One piece for each item, or a fixed number of pieces when there are too many to tell apart."""
    if total <= most:
        return [at < done for at in range(total)]
    filled = done * most // total
    return [at < filled for at in range(most)]


def _tip(request, kind, **values):
    """The next tip, only where the thing it points at is on the page."""
    at = request.work.next_tip
    if not request.work.tips_on or not request.work.guide_ended_at or any(name in request.GET for name in ("task", "add", "notice")):
        return None
    there = {1: kind in ("yours", "project"), 2: kind in ("yours", "project") and any(section["rows"] and not section.get("closed") for section in values.get("sections", ())), 3: kind == "yours"}.get(at)
    return {"number": at, "total": own.TIPS, "last": at == own.TIPS, "action": reverse("work-tips"), **TIPS[at - 1]} if there else None


PARTS = (("items", "Items", "item", "work-project"), ("cycles", "Cycles", "cycle", "work-cycles"), ("modules", "Modules", "layers", "work-modules"), ("views", "Views", "view", "work-views"))


def parts_of(request, place, current):
    """What a project is made of, for the tabs on a phone and the places at the side of a computer."""
    return [{"label": label, "icon": ICONS[icon], "url": reverse(name, args=[place.id]), "current": key == current} for key, label, icon, name in PARTS]


def parsed(only):
    """A filter from an address or a view, ready for the list. Something that is not an ID finds nothing to hold on to and is refused."""
    found = {("step" if key == "stage" else key): value for key, value in only.items() if value}
    if found.get("priority") not in (None, *dict(PRIORITIES)) or found.get("due") not in (None, "late", "week", "none") or found.get("open") not in (None, "1"):
        raise ValidationError("Unknown filter")
    return {key: value if key in ("priority", "due") or value in ("nobody", "me") and key == "who" else bool(value) if key == "open" else UUID(value) for key, value in found.items()}


def filters(can):
    """The choices above a list, for the filter itself and for a new view."""
    return [("who", "Person", [("me", "Me"), ("nobody", "Nobody"), *((str(who.id), who.name) for who in can["people"])]), ("stage", "Step", [(str(step.id), step.name) for step in can["steps"]]), ("label", "Label", [(str(label.id), label.name) for label in can["labels"]]),
            ("priority", "Priority", PRIORITIES), ("due", "Due", [("late", "Late"), ("week", "In the next 7 days"), ("none", "No date")]), ("open", "Done or not", [("1", "Not done")])]


def _project(actor, place):
    return _scope(actor, place.workspace_id, place.id)


@transaction.atomic
def _choices(actor, place):
    """What someone can choose for an item in this project."""
    found = _project(actor, place)
    return {"steps": details.steps_of([place.id])[place.id], "people": list(details.members(found).values()), "labels": list(details.labels(found).values()), "sizes": details.sizes(found)}


def _task_panel(request, zone_name, today, kept, known):
    """The open item, and the sheet for moving it when that was asked for."""
    entry, path, user = core.find(request.user, UUID(request.GET["task"])), request.path, request.user
    at = (user, entry.place.workspace_id, entry.place.id)
    text, self_address, draft = read_text(*at, entry.id), link(path, **kept, task=entry.id), entry.place.inbox
    can, on = _choices(user, entry.place), {"people": {who.id for who in entry.people}, "labels": {label.id for label in entry.labels}}
    base = link(path, **kept, task="") + ("&" if kept else "?") + "task="
    happened, older = ((), False) if draft else details.happened(user, entry.id)
    links = () if draft else details.links(user, entry.id)
    in_cycle, in_modules = (None, set()) if draft else plans.planned(user, entry.id)
    cycles, modules = ((), ()) if draft else (plans.cycles(user, entry.place.id, today), plans.modules(user, entry.place.id))
    kinds = {step.id: step.kind for step in can["steps"]}
    span = " to ".join(near(day, today) for day in (entry.start, entry.due) if day)
    panel = {"entry": entry, "draft": draft, "picture": picture(entry.place), "step": STEPS[entry.step.kind], "version": entry.version.isoformat(), "blocks": note_blocks(text.text), "text": text.text,
             "editing": "edit" in request.GET and text.format == "markdown", "can_edit": text.format == "markdown", "close": link(path, **kept), "self": self_address, "edit": link(path, **kept, task=entry.id, edit=1), "move": link(path, **kept, task=entry.id, move=1),
             "states": [{"step": step, "art": STEPS[step.kind], "on": step.id == entry.step.id} for step in can["steps"]], "faces": [face(who) for who in entry.people],
             "people": [{**face(who), "on": who.id in on["people"]} for who in can["people"]] + [{**face(who), "on": True} for who in entry.people if who.id not in {person.id for person in can["people"]}],
             "priorities": [(value, label, value == entry.priority) for value, label in PRIORITIES], "priority": dict(PRIORITIES).get(entry.priority, "Normal"), "flagged": entry.priority in ("urgent", "high"),
             "span": span, "only": "" if entry.start and entry.due or not span else "from " if entry.start else "", "late": entry.due is not None and entry.due < today and not entry.done,
             "tags": [tag(label) for label in entry.labels], "labels": [{**tag(label), "on": label.id in on["labels"]} for label in can["labels"]], "sizes": [(size, size == entry.size) for size in can["sizes"]],
             "parts": [row(part, today, base=base) for part in core.parts(user, entry.id)], "parent": core.find(user, entry.parent_id) if entry.parent_id else None, "base": base, "token": uuid4(),
             "cycles": [(cycle.id, cycle.name, f"{cycle.start:%b} {cycle.start.day} to {cycle.end:%b} {cycle.end.day}", cycle.id == in_cycle) for cycle in cycles if cycle.when != "over" or cycle.id == in_cycle], "cycle": next((cycle.name for cycle in cycles if cycle.id == in_cycle), ""),
             "modules": [(module.id, module.name, module.id in in_modules) for module in modules], "module": ", ".join(module.name for module in modules if module.id in in_modules),
             "links": [{"link": found, "word": details.LINKS[found.kind], "art": STEPS[kinds.get(found.state_id, "todo")], "open": f"{base}{found.item_id}"} for found in links], "link_kinds": details.LINKS.items(),
             "happened": [{"who": change.who and face(change.who), "when": ago(change.at, today, zone_name), "comment": change.comment, "lines": change.text.splitlines(), "said": "" if change.comment else told(change), "id": change.id, "mine": change.comment and change.who is not None and change.who.id == user.pk} for change in happened],
             "older": older, "act": {name: reverse("work-act", args=[entry.id, name]) for name in ("finish", "reopen", *FIELDS)}}
    sheet = None
    if "move" in request.GET:
        target = next((place for place in known if str(place.id) == request.GET.get("to")), None)
        sheet = {"targets": [{"place": place, "picture": picture(place), "people": audience(place.others)} for place in known if place.id != entry.place.id and not place.inbox]}
        seen = {who.id for who in entry.place.others}
        fresh = [who for who in target.others if who.id not in seen] if target else []
        if fresh:
            sheet = {"target": target, "picture": picture(target), "people": audience(target.others), "who": names(fresh), "alone": not entry.place.others}
    return panel, sheet


def _add_sheet(request, kind, known, kept, preset, into=()):
    """The sheet for a new item or a new draft. States, people and labels belong to the chosen project."""
    open_, path = "add" in request.GET, request.path
    places = [place for place in known if not place.inbox]
    chosen = next((place for place in places if str(place.id) == request.GET.get("to")), None) or next((place for place in places if place.id == preset), places[0] if places else None)
    draft = kind == "drafts" or chosen is None
    sheet = {"open": open_, "draft": draft, "url": link(path, **kept, add=1), "close": link(path, **kept), "action": reverse("work-add"), "token": uuid4(), "title": request.GET.get("q", "")[:LONGEST_SEARCH] if kind == "search" else "",
             "priorities": PRIORITIES[:4], "places": places, "chosen": chosen, "new_project": reverse("work-new-project"), "has_inbox": any(place.inbox for place in known)}
    if not draft:
        can = _choices(request.user, chosen)
        step = request.GET.get("step", "")
        sheet |= {"picture": picture(chosen), "steps": [(step_.id, step_.name, str(step_.id) == step or not step and step_.default) for step_ in can["steps"]], "people": [(who.id, who.name, who.id == request.user.pk) for who in can["people"]], "labels": can["labels"], "sizes": can["sizes"], "audience": audience(chosen.others), "into": into if chosen.id == preset else ()}
    return sheet


def show(request, kind, title, *, sub="", preset=None, status=200, into=(), **values):
    """One frame for every screen: places to go, the list, the open item and the sheet for a new one."""
    zone_name, path, kept = zone(request), request.path, here(request)
    today, known, counts = core.local_date(zone_name), core.places(request.user), core.counts(request.user)
    panel = sheet = None
    if request.GET.get("task"):
        panel, sheet = _task_panel(request, zone_name, today, kept, known)
    places = [{"place": place, "picture": picture(place), "url": reverse("work-project", args=[place.id]), "current": kind == "project" and place.id == preset} for place in known if not place.inbox]
    me = face(details.Who(request.user.pk, request.user.display_name or request.user.email))
    context = {**_files(request), "kind": kind, "title": title, "sub": sub, "zone": "" if request.work.time_zone else zone_name, "tip": _tip(request, kind, **values), "here": link(path, **kept), "here_task": link(path, **kept, task=request.GET.get("task")),
               "notice": NOTICES.get(request.GET.get("notice", "")), "csrf_token": get_token(request), "panel": panel, "sheet": sheet, "home": reverse("work-yours"), "find": reverse("work-search"), "account": reverse("work-settings"), "new_project": reverse("work-new-project"),
               "nav": [{"key": key, "label": label, "url": reverse(f"work-{key}"), "count": counts.get(key), "icon": ICONS[icon], "current": kind == key or (kind, key) in (("project", "projects"), ("drafts", "yours"))}
                       for key, label, icon in (("yours", "Your work", "yours"), ("drafts", "Drafts", "drafts"), ("projects", "Projects", "projects"), ("search", "Search", "find"))],
               "side_places": places, "me": me, "person": me["name"], "add": _add_sheet(request, kind, known, kept, preset, into), **values}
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
                **_files(request), "title": "Work isn’t available right now", "text": "Your work is safe. Try again in a few minutes.", "home": request.path if request.method != "POST" else reverse("work-yours"), "action": "Try again"})), status=503))
    return never_cache(wrapped)


# The screens

def _when(entry, today):
    """Which part of Your work an item belongs to."""
    if entry.due is None:
        return "No date"
    away, week = (entry.due - today).days, today + timedelta(days=6 - today.weekday())
    return "Late" if away < 0 else "Today" if away == 0 else "This week" if entry.due <= week else "Next week" if entry.due <= week + timedelta(days=7) else "Later"


def _draft_rows(request, day, zone_name, limit=core.PAGE):
    found, more = core.drafts(request.user, limit=limit)
    return [{"entry": draft.entry, "begin": draft.begin, "when": near(draft.entry.version.astimezone(ZoneInfo(zone_name)).date(), day), "open": link(reverse("work-drafts"), task=draft.entry.id)} for draft in found], more


@screen
@require_safe
def yours(request):
    if request.work.guide_ended_at is None:
        return SeeOther(reverse("work-guide"))
    zone_name, shown = zone(request), number(request.GET.get("shown") or "100", 1000)
    day = core.local_date(zone_name)
    entries, more = core.yours(request.user, limit=shown)
    base = link(request.path, **here(request)) + ("&" if here(request) else "?") + "task="
    sections = []
    for name, group in groupby(entries, key=lambda entry: _when(entry, day)):
        rows = [{**row(entry, day, meta="place", base=base), "faces": (), "others": 0} for entry in group]
        sections.append({"name": name, "rows": rows, "count": len(rows), "late": name == "Late"})
    drafts, _ = _draft_rows(request, day, zone_name, 5)
    return show(request, "yours", "Your work", sub=long_day(day), sections=sections, quiet=not entries, drafts=drafts, drafts_url=reverse("work-drafts"), beside=not request.GET.get("task"),
                more_url=link(request.path, shown=min(shown + 100, 1000)) if more and shown < 1000 else "", more=more and shown >= 1000)


@screen
@require_safe
def drafts(request):
    zone_name, shown = zone(request), number(request.GET.get("shown") or "100", 1000)
    rows, more = _draft_rows(request, core.local_date(zone_name), zone_name, shown)
    return show(request, "drafts", "Drafts", sub="Notes before they are ready", drafts=rows, quiet=not rows, more_url=link(request.path, shown=min(shown + 100, 1000)) if more and shown < 1000 else "", more=more and shown >= 1000)


@screen
@require_safe
def projects(request):
    known, progress = [place for place in core.places(request.user) if not place.inbox], core.progress(request.user)
    groups = []
    for name, places in groupby(known, key=lambda place: (place.workspace_id, place.workspace)):
        rows = []
        for place in places:
            count, people = progress.get(place.id, core.Progress(0, 0)), (details.Who(request.user.pk, request.user.display_name or request.user.email), *place.others)
            rows.append({"place": place, "picture": picture(place), "count": count, "bar": segments(count.done, count.total), "faces": [face(who) for who in people[:5]], "others": max(0, len(people) - 5), "alone": not place.others, "url": reverse("work-project", args=[place.id])})
        groups.append({"name": name[1], "rows": rows})
    return show(request, "projects", "Projects", sub=groups[0]["name"] if len(groups) == 1 else f"{len(known)} projects" if known else "", project_groups=groups, quiet=not groups)


@screen
@require_safe
def project(request, project_id):
    shown, asked = number(request.GET.get("shown") or "100", 1000), request.GET.get("as")
    view = asked if asked in VIEWS else request.COOKIES.get(VIEW_COOKIE) if request.COOKIES.get(VIEW_COOKIE) in VIEWS else "list"
    only = {name: request.GET.get(name) or None for name in FILTER}
    day = core.local_date(zone(request))
    place, columns = core.project(request.user, project_id, limit=1000 if view == "board" else shown, board=view == "board", today=day, **parsed(only))
    if place.inbox:
        return SeeOther(reverse("work-drafts"))
    kept = here(request)
    base, sections = link(request.path, **kept) + ("&" if kept else "?") + "task=", []
    for column in columns:
        rows = [row(entry, day, base=base) for entry in column.entries]
        sections.append({"name": column.step.name, "id": column.step.id, "kind": column.step.kind, "rows": rows, "count": column.total, "closed": column.step.group in core.CLOSED, "hidden": column.total - len(rows), "add": link(request.path, **kept, add=1, step=column.step.id)})
    left, can, filtered = sum(section["hidden"] for section in sections), _choices(request.user, place), {key: value for key, value in only.items() if value}
    response = show(request, "project", place.name, preset=place.id, picture=picture(place), sections=sections, board=view == "board", quiet=not any(section["count"] for section in sections) and view == "list", filtered=len(filtered), up=reverse("work-projects"),
                    views=[{"label": label, "icon": ICONS[name], "url": link(request.path, **{"as": name}, **filtered), "current": view == name} for name, label in (("list", "List"), ("board", "Board"))],
                    filters=filters(can), only=only, part="items", parts=parts_of(request, place, "items"), keep_view=link(reverse("work-views", args=[place.id]), new=1, **filtered), clear=link(request.path, **{"as": asked}), asked=asked or "",
                    leads=making.leads(request.user, place.id), about=reverse("work-project-details", args=[place.id]), steps_url=reverse("work-steps", args=[place.id]), everything=link(request.path, **{"as": "list"}, **filtered),
                    more_url=link(request.path, **{**kept, "shown": min(shown + 100, 1000)}) if left and view == "list" and shown < 1000 else "", more=bool(left) and view == "list" and shown >= 1000)
    if asked in VIEWS:  # The next project opens the same way, on this device.
        response.set_cookie(VIEW_COOKIE, asked, max_age=365 * 24 * 3600, secure=True, httponly=True, samesite="Lax", path="/")
    return response


LISTS = {"finished": "Finished this week", "no-day": "Without a date", "nobody": "Nobody has it"}


def found_day(found, today):
    """Saturday, March 3 or nothing: when a found item is due, or when it was finished."""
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
        for group, rows in groupby(entries, key=lambda found: "Done" if found.entry.done else "Cancelled" if found.entry.step.kind == "off" else "Open"):
            rows = [{**row(found.entry, day, meta="place", base=base), "pieces": found.title, "notes": found.notes, "when": found_day(found, day), "due": ""} for found in rows]
            for found in rows:
                found["place"] = "Drafts" if found["entry"].place.inbox else found["place"]
            sections.append({"name": LISTS[kind] if kind and not words else group, "rows": rows, "count": len(rows)})
    return show(request, "search", "Search", sections=sections, more=more, words=words, asked=bool(words or kind), quiet=bool(words or kind) and not sections, list_name=LISTS.get(kind, ""),
                lists=[{"label": label, "url": link(request.path, find=key), "icon": ICONS[icon]} for (key, label), icon in zip(LISTS.items(), ("check", "date", "person"))])


@require_safe
def start(request):
    """The start page of the installed app."""
    return SeeOther(reverse("work-yours"))


# What people do

def _only(request, *allowed, several=()):
    """Every field has a name that is expected here, and only the named ones may come more than once."""
    if set(request.POST) - {"csrfmiddlewaretoken", "next", *allowed, *several} or any(len(values) > 1 and name not in several for name, values in request.POST.lists()):
        raise ValidationError("Unknown fields")
    return request.POST


def _day(raw):
    return date.fromisoformat(raw) if raw else None


@screen
@require_POST
@csrf_protect
def add(request):
    data = _only(request, "token", "title", "project", "for", "state", "person", "due", "priority", "label", "size", "text", "draft", "cycle", "module")
    title, text, draft = data.get("title", ""), data.get("text", "").replace("\r\n", "\n"), data.get("draft") == "1"
    if not title.strip():
        return answer(request, "no_title", add=1)
    try:
        place = next(place for place in core.places(request.user) if (place.inbox if draft else str(place.id) == data.get("project") and not place.inbox))
        more = {}
        if not draft:
            more = {"priority": data.get("priority") or "none", "due_date": _day(data.get("due")), "size": data.get("size", "")}
            if data.get("for") == data.get("project"):  # States, people and labels shown for another project mean nothing here.
                more |= {"state_id": UUID(data["state"]) if data.get("state") else None, "assignees": [UUID(data["person"])] if data.get("person") else (), "labels": [UUID(data["label"])] if data.get("label") else ()}
        with transaction.atomic():  # An item made on the page of a cycle or a module belongs to it from the start.
            made = capture(request.user, place.workspace_id, place.id, UUID(data["token"]), title, text=text, **more)
            if not draft and data.get("for") == data.get("project"):
                if data.get("cycle"):
                    plans.set_cycle(request.user, made.id, UUID(data["cycle"]))
                if data.get("module"):
                    plans.set_modules(request.user, made.id, [UUID(data["module"])])
    except (StopIteration, KeyError, ValueError, ValidationError, ObjectDoesNotExist, CaptureConflict):
        return answer(request, "invalid", add=1)
    found = resolve(back(data.get("next"))[0])
    seen = draft and found.url_name == "work-drafts" or found.kwargs.get("project_id") == place.id or found.url_name == "work-yours" and more.get("assignees") == [request.user.pk]
    return answer(request, None if seen else "drafted" if draft else "added")


FIELDS = {"state": ("version", "state"), "people": ("version",), "priority": ("version", "priority"), "dates": ("version", "start", "due"), "labels": ("version", "fresh"), "size": ("version", "size"), "words": ("version", "title", "text"),
          "step": ("version", "number"), "move": ("version", "project", "sure"), "part": ("token", "title"), "comment": ("token", "text"), "uncomment": ("comment",), "link": ("kind", "code"), "unlink": ("link",), "cycle": ("cycle",), "modules": ()}
SEVERAL = {"people": ("person",), "labels": ("label",), "modules": ("module",)}


@screen
@require_POST
@csrf_protect
def act(request, item_id, action):
    try:
        entry = core.find(request.user, item_id)
        at = (request.user, entry.place.workspace_id, entry.place.id, entry.id)
        data = _only(request, *FIELDS.get(action, ("version",)), several=SEVERAL.get(action, ()))
        if action in ("part", "comment", "uncomment", "link", "unlink", "cycle", "modules"):
            return _attached(request, entry, action, data)
        version = datetime.fromisoformat(data["version"])
        if action in ("finish", "reopen"):
            core.finish(*at, expected_version=version, done=action == "finish")
        elif action == "state":
            edit(*at, expected_version=version, state_id=UUID(data["state"]))
        elif action == "people":
            edit(*at, expected_version=version, assignees=[UUID(key) for key in data.getlist("person")])
        elif action == "priority":
            edit(*at, expected_version=version, priority=data["priority"])
        elif action == "dates":
            start, due = _day(data["start"]), _day(data["due"])
            if start and due and start > due:
                return answer(request, "dates")
            edit(*at, expected_version=version, start_date=start, due_date=due)
        elif action == "labels":
            chosen = [UUID(key) for key in data.getlist("label")]
            with transaction.atomic():  # A new label stays only when the item could be saved with it.
                if data.get("fresh", "").strip():
                    chosen.append(details.label(*at[:3], data["fresh"]).id)
                edit(*at, expected_version=version, labels=chosen)
        elif action == "size":
            edit(*at, expected_version=version, size=data["size"])
        elif action == "words":
            edit(*at, expected_version=version, title=data["title"], text=data["text"].replace("\r\n", "\n"))
        elif action == "step":
            text = read_text(*at)
            if text.format != "markdown":
                raise TextNotEditable
            edit(*at, expected_version=version, text=flip_step(text.text, number(str(int(data["number"]) + 1), 9999) - 1))
        else:
            return _move(request, entry, at, version, data)
    except EditConflict:
        return answer(request, "changed")
    except PromotionBlocked:
        return answer(request, "stays")
    except TextNotEditable:
        return answer(request, "formatted")
    except ObjectDoesNotExist:
        return answer(request, "gone", task=None)
    except (StopIteration, KeyError, ValueError, ValidationError, CaptureConflict):
        return answer(request, "invalid")
    return answer(request)


def _attached(request, entry, action, data):
    """Parts, comments, links and plans leave the item itself as it is, so they need no version."""
    if entry.place.inbox:
        raise ValidationError("A draft has only its words")
    if action == "part":
        if not data.get("title", "").strip():
            return answer(request, "no_title")
        capture(request.user, entry.place.workspace_id, entry.place.id, UUID(data["token"]), data["title"], parent_id=entry.id)
    elif action == "comment":
        if not data.get("text", "").strip():
            return answer(request, "no_words")
        details.comment(request.user, entry.id, UUID(data["token"]), data["text"].replace("\r\n", "\n"))
    elif action == "uncomment":
        details.uncomment(request.user, entry.id, UUID(data["comment"]))
    elif action == "link":
        try:
            details.link(request.user, entry.id, data.get("kind"), data.get("code"))
        except ValidationError:
            return answer(request, "no_link")
    elif action == "cycle":
        plans.set_cycle(request.user, entry.id, UUID(data["cycle"]) if data["cycle"] else None)
    elif action == "modules":
        plans.set_modules(request.user, entry.id, [UUID(key) for key in data.getlist("module")])
    else:
        details.unlink(request.user, entry.id, UUID(data["link"]))
    return answer(request)


def _move(request, entry, at, version, data):
    target = next(place for place in core.places(request.user) if str(place.id) == data["project"] and not place.inbox)
    try:
        with transaction.atomic():
            moved = promote(*at, target_project_id=target.id, target_workspace_id=target.workspace_id, expected_version=version, acknowledge_audience=data.get("sure") == "1")
            if entry.place.inbox:  # What was someone's own draft is theirs to do, until they give it to someone else.
                edit(request.user, target.workspace_id, target.id, entry.id, expected_version=moved.version, assignees=[request.user.pk])
    except AudienceConfirmationRequired:
        return answer(request, task=entry.id, move=1, to=target.id)
    return SeeOther(link(reverse("work-project", args=[target.id]), task=entry.id))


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
    response = _secure(HttpResponse(_ENGINE.get_template("offline.html").render(Context({**_files(), "home": reverse("work-yours")}))))
    response["Cache-Control"] = "no-cache"
    return response


@_open
def worker(request):
    response = HttpResponse(pages.worker(), content_type="text/javascript; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; connect-src 'self'"
    return response
