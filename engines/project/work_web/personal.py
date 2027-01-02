# SPDX-License-Identifier: AGPL-3.0-only
"""The setup guide, the tips, the settings and problem reports, from the drawings approved on January 1, 2027.

Like the other screens, all of it works with plain forms. Fixture-only routes; see urls.py.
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
from work_core import screens as core
from work_core.limits import RateLimited, hit

from . import look, pages
from .screens import _ENGINE, MARKS, NOTICES, SeeOther, _files, _only, _secure, answer, names, screen, show

SOURCE = "https://github.com/GoreeCloud/work"
SECURITY = "https://github.com/GoreeCloud/support/security/advisories/new"  # The one place for security problems until Support itself runs.
SECTIONS = {"profile": "Profile", "time-zone": "Time zone", "areas": "Family and work", "look": "Look", "ai": "AI", "screenshots": "Screenshots", "guide": "Setup guide and tips",
            "labs": "GoreeCloud Labs", "support": "Support", "report": "Report a problem", "sent": "Thank you", "security": "Report a security problem", "help": "How Work works"}
UP = {"report": "support", "sent": "support", "security": "support", "help": "support"}
SHOTS = {"block": "Blocked", "leave": "Until I leave", "always": "Allowed"}


def given_name(user):
    return (user.display_name or "").split()[0] if (user.display_name or "").split() else ""


def _spaces(user):
    return [{"space": space, "field": f"area_{space.id}", "marks": [MARKS["family"], MARKS["work"]], "people": "With " + names(space.others) if space.others else "Only you"}
            for space in core.shared_spaces(user)]


def _chosen_areas(data):
    return {UUID(name.removeprefix("area_")): value for name, value in data.items() if name.startswith("area_")}


# The guide

@screen
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def guide(request):
    if request.method == "POST":
        return _guide_answer(request)
    step = request.work.guide_step
    return _secure(HttpResponse(_ENGINE.get_template("guide.html").render(Context({
        **_files(request), "step": step, "steps": range(1, own.GUIDE_STEPS + 1), "total": own.GUIDE_STEPS, "name": given_name(request.user), "action": reverse("work-guide"),
        "mine": MARKS["you"], "spaces": _spaces(request.user) if step == 2 else (), "token": uuid4(), "things": range(1, own.FIRST_THINGS + 1),
        "notice": NOTICES.get(request.GET.get("notice", "")), "csrf_token": get_token(request)}))))


def _guide_answer(request):
    data = _only(request, "step", "go", "token", *(f"thing{at}" for at in range(1, own.FIRST_THINGS + 1)), *(name for name in request.POST if name.startswith("area_")))
    step, go = int(data["step"]) if data.get("step", "") in ("1", "2", "3", "4") else 0, data.get("go")
    if not step or go not in ("next", "back", "skip"):
        raise ValidationError("Unknown step")
    try:
        # What was chosen or typed is kept whichever way the person leaves the page.
        if step == 2:
            own.set_areas(request.user, _chosen_areas(data))
        elif step == 3:
            own.first_things(request.user, UUID(data.get("token", "")), [data.get(f"thing{at}", "") for at in range(1, own.FIRST_THINGS + 1)])
    except (ValidationError, ValueError):
        return SeeOther(reverse("work-guide") + "?notice=invalid")
    target = own.GUIDE_STEPS + 1 if go == "skip" else step + (1 if go == "next" else -1)
    own.guide_to(request.user, max(1, target))
    return SeeOther(reverse("work-today" if target > own.GUIDE_STEPS else "work-guide"))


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
    spaces = _spaces(request.user)
    link = {name: reverse("work-setting", args=[name]) for name in SECTIONS}
    rows = [("Your day", [("time-zone", "clock", found.time_zone.replace("_", " ") or "This device"), ("areas", "projects", f"{len(spaces) + 1} space{'s' if spaces else ''}")]),
            ("This app", [("look", "look", look.THEMES[chosen.theme]), ("ai", "ai", "Off"), ("screenshots", "shot", SHOTS[found.screenshots]), ("guide", "guide", ""), ("labs", "labs", "")]),
            ("Help", [("support", "help", "")])]
    account = getattr(settings, "WORK_IDENTITY_ACCOUNT_URL", "")
    return show(request, "settings", "Settings", status=status, section=section, section_title=SECTIONS.get(section), section_address=link.get(section), section_up=link[UP[section]] if section in UP else reverse("work-settings"),
                setting_rows=[(name, [{"key": key, "label": SECTIONS[key], "icon": icon, "value": value, "url": link[key], "current": key == (UP.get(section) or section)} for key, icon, value in group]) for name, group in rows],
                link=link, sign_out=reverse("work-sign-out"), help_marks=(MARKS["family"], MARKS["work"]), choice=found, look_now=chosen, spaces=spaces, mine=MARKS["you"], source=SOURCE, security=SECURITY, version=own.VERSION, account_page=account,
                email=request.user.email, zones=sorted(available_timezones()) if section == "time-zone" else (), guide_address=reverse("work-guide"), **values)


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
    elif section == "areas":
        own.set_areas(request.user, _chosen_areas(_only(request, *(name for name in request.POST if name.startswith("area_")))))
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
            return SeeOther(reverse("work-today"))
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
