# SPDX-License-Identifier: AGPL-3.0-only
"""The setup guide, the tips, the settings and problem reports, from the drawings approved on January 1, 2027.

Like the other screens, all of it works with plain forms. See urls.py for the addresses.
"""
from uuid import UUID, uuid4
from zoneinfo import available_timezones

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.template import Context
from django.urls import reverse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST
from work_core import preferences as own
from work_core import projects as making
from work_core import screens as core
from work_core.limits import RateLimited, hit
from work_core.service import capture

from work_identity.admission import NO_EMAIL

from . import look
from .screens import _ENGINE, ICONS, NOTICES, STEPS, TONES, SeeOther, _files, _only, _secure, answer, link, screen, show

SOURCE = "https://github.com/GoreeCloud/work"
SECURITY = "https://github.com/GoreeCloud/support/security/advisories/new"  # The one place for security problems until Support itself runs.
SECTIONS = {"profile": "Profile", "time-zone": "Time zone", "look": "Look", "ai": "AI", "screenshots": "Screenshots", "guide": "Setup guide and tips",
            "labs": "GoreeCloud Labs", "support": "Support", "report": "Report a problem", "sent": "Thank you", "security": "Report a security problem", "help": "How Work works"}
UP = {"report": "support", "sent": "support", "security": "support", "help": "support"}
SHOTS = {"block": "Blocked", "leave": "Until I leave", "always": "Allowed"}


def given_name(user):
    return (user.display_name or "").split()[0] if (user.display_name or "").split() else ""


# A project and its steps: in the guide, and later from the project itself

HINTS = {"backlog": "Ideas for later", "todo": "Agreed, not started", "half": "Someone is on it", "most": "Waiting for a second look", "done": "Finished", "off": "Not going to happen"}


def suggested_key(name):
    """The first letters of the words, or of the word, as people would shorten it themselves."""
    words = ["".join(ch for ch in word if ch.isascii() and ch.isalnum()) for word in name.upper().split()]
    words = [word for word in words if word]
    key = "".join(word[0] for word in words)[:5] if len(words) > 2 else words[0][:4] if words else ""
    return key if key[:1].isalpha() else f"P{key}"[:5]


def _look_values(place=None):
    name, color = (place.picture, TONES.get(place.color.upper())) if place else ("globe", "coral")
    return {"pictures": [(key, label, ICONS[key], key == name) for key, label in making.PICTURES.items()], "colors": [(key, key.capitalize(), key == color) for key in making.COLORS]}


def _place(user, project_id):
    return next((place for place in core.places(user) if place.id == project_id and not place.inbox), None) if project_id else None


def _save_project(request, data, project_id=None):
    """Make the project or change it. Returns it, and the notice to show when that did not work."""
    name, key = data.get("name", ""), data.get("key", "").strip() or suggested_key(data.get("name", ""))
    look_ = (data.get("picture"), data.get("color"))
    try:
        place = _place(request.user, project_id)
        if project_id:
            return making.change(request.user, place.workspace_id, place.id, name, key, *look_), None
        homes = making.homes(request.user)
        home = next(key_ for key_, _ in homes if str(key_) == data.get("workspace", str(homes[0][0])))
        return making.create(request.user, UUID(data.get("token", "")), name, key, *look_, home), None
    except making.Taken as taken:
        return None, f"{taken.what}_taken"
    except (StopIteration, AttributeError, ValidationError, ValueError):
        return None, "invalid"


def _step_rows(place, user):
    rows = making.steps(user, place.workspace_id, place.id)
    return [{"step": step, "art": STEPS[step.kind], "hint": HINTS[step.kind], "first": at == 0, "last": at == len(rows) - 1} for at, step in enumerate(rows)]


def _setup(request, page, *, place=None, status=200, **values):
    """One frame for the guide and for the same pages opened from a project."""
    context = {**_files(request), "page": page, "total": own.GUIDE_STEPS, "marks": range(1, own.GUIDE_STEPS + 1), "place": place, "token": uuid4(), "name": given_name(request.user), "notice": NOTICES.get(values.pop("notice", None) or request.GET.get("notice", "")), "csrf_token": get_token(request), "guide": False, **values}
    if page == "project":
        context |= {**_look_values(place), "homes": making.homes(request.user) if place is None else ()}
    elif page == "steps":
        context |= {"rows": _step_rows(place, request.user), "steps_action": reverse("work-steps", args=[place.id])}
    return _secure(HttpResponse(_ENGINE.get_template("guide.html").render(Context(context)), status=status))


@screen
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def new_project(request):
    if request.method == "POST":
        made, trouble = _save_project(request, _only(request, "token", "name", "key", "picture", "color", "workspace"))
        return SeeOther(reverse("work-steps", args=[made.pk]) + "?new=1") if made else _again(request, trouble)
    return _setup(request, "project", up=reverse("work-projects"), action=reverse("work-new-project"), next_word="Next")


def _again(request, trouble, place=None, **values):
    """The same page with what was typed still on it."""
    values = {"up": reverse("work-projects"), "action": request.path, "next_word": "Next", **values}
    return _setup(request, "project", place=place, status=400, notice=trouble, typed={key: request.POST.get(key, "") for key in ("name", "key", "picture", "color", "workspace")}, **values)


def _own_project(request, project_id):
    """Only people who lead a project get these pages; for everyone else they do not exist."""
    place = _place(request.user, project_id)
    if place is None or not making.leads(request.user, place.id):
        raise ValidationError("Unknown project")
    return place


@screen
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def project_details(request, project_id):
    place, up = _own_project(request, project_id), reverse("work-project", args=[project_id])
    if request.method == "POST":
        made, trouble = _save_project(request, _only(request, "token", "name", "key", "picture", "color"), place.id)
        return SeeOther(up) if made else _again(request, trouble, place, up=up, next_word="Save")
    return _setup(request, "project", place=place, up=up, action=request.path, next_word="Save")


@screen
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def project_steps(request, project_id):
    place, up = _own_project(request, project_id), reverse("work-project", args=[project_id])
    if request.method != "POST":
        return _setup(request, "steps", place=place, up=up, done=up, next_word="Looks right" if "new" in request.GET else "Done", fresh="new" in request.GET)
    data, notice = _only(request, "go", "step", "name", "order", "from"), None
    at, go = (request.user, place.workspace_id, place.id), data.get("go")
    try:
        if go == "add":
            making.add_step(*at, data.get("name", ""))
        elif go == "rename":
            making.rename_step(*at, UUID(data["step"]), data.get("name", ""))
        elif go == "remove":
            making.remove_step(*at, UUID(data["step"]))
        elif go in ("up", "down", "order"):
            order = [UUID(key) for key in data.get("order", "").split(",")] if go == "order" else [step.id for step in making.steps(*at)]
            if go != "order":
                here = order.index(UUID(data["step"]))
                there = max(0, min(len(order) - 1, here + (1 if go == "down" else -1)))
                order[here], order[there] = order[there], order[here]
            making.order_steps(*at, order)
        else:
            raise ValidationError("Unknown change")
    except making.Taken:
        notice = "step_taken"
    except making.StepInUse:
        notice = "step_used"
    except (KeyError, ValueError, ValidationError):
        notice = "step_needed" if go == "remove" else "invalid"
    return SeeOther(link(reverse("work-guide"), notice=notice) if data.get("from") == "guide" else link(request.path, new=1 if data.get("from") == "new" else None, notice=notice))


# The guide

@screen
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def guide(request):
    place = _place(request.user, request.work.guide_project_id)
    if place is not None and not making.leads(request.user, place.id):
        place = None
    if request.method == "POST":
        return _guide_answer(request, place)
    step = request.work.guide_step if place else min(request.work.guide_step, 2)
    common = {"guide": True, "step": step, "place": place, "action": reverse("work-guide")}
    if step == 1:
        return _setup(request, "welcome", **common, next_word="Set up your first project")
    if step == 2:
        return _setup(request, "project", **common, next_word="Next")
    if step == 3:
        return _setup(request, "steps", **common, next_word="Looks right")
    _, columns = core.project(request.user, place.id, limit=10)
    things = sorted((entry for column in columns for entry in column.entries), key=lambda entry: entry.created)
    return _setup(request, "things", **common, next_word="Open my project", things=[{"entry": entry, "art": STEPS[entry.step.kind]} for entry in things], empty=STEPS["todo"])


def _guide_answer(request, place):
    data = _only(request, "step", "go", "token", "name", "key", "picture", "color", "workspace", "title")
    step, go = int(data["step"]) if data.get("step", "") in ("1", "2", "3", "4") else 0, data.get("go")
    if not step or go not in ("next", "back", "skip", "add"):
        raise ValidationError("Unknown step")
    if step == 2 and go == "next":
        made, trouble = _save_project(request, data, place and place.id)
        if trouble:
            return _again(request, trouble, place, guide=True, step=2, action=reverse("work-guide"), up=None)
        own.guide_to(request.user, 3, made.pk)
        return SeeOther(reverse("work-guide"))
    if step > 2 and place is None and go != "skip":
        own.guide_to(request.user, 2)
        return SeeOther(reverse("work-guide"))
    if step == 4 and go != "skip" and data.get("title", "").strip():  # Typed but not added yet: it is kept all the same.
        try:
            capture(request.user, place.workspace_id, place.id, UUID(data.get("token", "")), data["title"])
        except (ValidationError, ValueError):
            return SeeOther(reverse("work-guide") + "?notice=invalid")
    if go == "add":
        return SeeOther(reverse("work-guide"))
    target = own.GUIDE_STEPS + 1 if go == "skip" else step + (1 if go == "next" else -1)
    own.guide_to(request.user, max(1, target))
    if target > own.GUIDE_STEPS:
        return SeeOther(reverse("work-project", args=[place.id]) if place and go == "next" else reverse("work-yours"))
    return SeeOther(reverse("work-guide"))


@screen
@require_POST
@csrf_protect
def tips(request):
    data = _only(request, "tip", "go")
    if data.get("go") == "off":
        own.change(request.user, tips_on=False)
    elif data.get("go") == "next" and data.get("tip", "") in ("1", "2", "3"):
        own.tip_seen(request.user, int(data["tip"]))
    else:
        raise ValidationError("Unknown tip")
    return answer(request)


# The settings

def _page(request, section=None, *, status=200, **values):
    found, chosen = request.work, look.read(request)
    link = {name: reverse("work-setting", args=[name]) for name in SECTIONS}
    rows = [("Your day", [("time-zone", "clock", found.time_zone.replace("_", " ") or "This device")]),
            ("This app", [("look", "look", look.THEMES[chosen.theme]), ("ai", "ai", "Off"), ("screenshots", "shot", SHOTS[found.screenshots]), ("guide", "guide", ""), ("labs", "labs", "")]),
            ("Help", [("support", "help", "")])]
    account = getattr(settings, "WORK_IDENTITY_ACCOUNT_URL", "")
    return show(request, "settings", "Settings", status=status, section=section, section_title=SECTIONS.get(section), section_address=link.get(section), section_up=link[UP[section]] if section in UP else reverse("work-settings"),
                setting_rows=[(name, [{"key": key, "label": SECTIONS[key], "icon": icon, "value": value, "url": link[key], "current": key == (UP.get(section) or section)} for key, icon, value in group]) for name, group in rows],
                link=link, sign_out=reverse("work-sign-out"), choice=found, look_now=chosen, source=SOURCE, security=SECURITY, version=own.VERSION, account_page=account,
                email="" if request.user.email.endswith(NO_EMAIL) else request.user.email, zones=sorted(available_timezones()) if section == "time-zone" else (), guide_address=reverse("work-guide"), **values)


@screen
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def setting(request, section=None):
    if section is not None and section not in SECTIONS:
        raise ValidationError("Unknown section")
    if request.method != "POST":
        return _page(request, section, **(_report_values() if section == "report" else {}))
    saved = SeeOther(reverse("work-setting", args=[section]) if section else reverse("work-settings"))
    if section == "time-zone":
        data = _only(request, "follow", "time_zone")
        own.change(request.user, time_zone="" if data.get("follow") == "device" else data.get("time_zone", ""))
    elif section == "look":
        data = _only(request, "theme", "glass", "movement")
        look.write(saved, data.get("theme"), data.get("glass") == "1", data.get("movement") == "1")
    elif section == "screenshots":
        own.change(request.user, screenshots=_only(request, "screenshots").get("screenshots"))
    elif section == "guide":
        data = _only(request, "tips", "again")
        if data.get("again") == "guide":
            own.guide_to(request.user, 1)
            return SeeOther(reverse("work-guide"))
        if data.get("again") == "tips":
            own.change(request.user, tips_on=True, next_tip=1)
            return SeeOther(reverse("work-yours"))
        own.change(request.user, tips_on=data.get("tips") == "1")
    elif section == "report":
        return _report(request)
    else:
        raise ValidationError("Nothing to save here")
    return saved


# Problem reports

def _report_values(data=None, **values):
    data = data or {}
    return {"report": {"token": data.get("token") or uuid4(), "wrong": data.get("wrong", ""), "before": data.get("before", ""), "details": not data or data.get("details") == "1", "screen": data.get("screen", "")}, **values}


def _report(request):
    data = _only(request, "token", "wrong", "before", "details", "screen", "go")
    words = (data.get("wrong", ""), data.get("before", "").replace("\r\n", "\n"))
    details = {"version": own.VERSION, "browser": request.headers.get("User-Agent", ""), "screen": data.get("screen", "")} if data.get("details") == "1" else {}
    if data.get("go") == "change":
        return _page(request, "report", **_report_values(data))
    try:
        ready = own.checked_report(*words, details)
        if data.get("go") == "look":
            return _page(request, "report", **_report_values(data, preview=ready))
        if data.get("go") != "send":
            raise ValidationError("Unknown step")
        hit("report", request.user.pk)
        own.report(request.user, UUID(data["token"]), *words, details)
    except (ValidationError, KeyError, ValueError):
        return _page(request, "report", **_report_values(data, trouble="That couldn’t be sent. Say in a few words what went wrong."), status=400)
    except RateLimited:
        return _page(request, "report", **_report_values(data, trouble="That was your fifth report this hour. Your words are still here. Try again later."), status=429)
    return SeeOther(reverse("work-setting", args=["sent"]))
