# SPDX-License-Identifier: AGPL-3.0-only
"""Work's own screens, used the way a person's browser uses them without scripts."""
import json
import re
from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from bs4 import BeautifulSoup
from django.core.exceptions import ObjectDoesNotExist
from django.core.management import CommandError, call_command
from django.db import OperationalError
from django.utils import timezone
from plane.db.models import DEFAULT_STATES, Issue, Project, ProjectMember, State, User, Workspace, WorkspaceMember
from work_core import screens as core
from work_core.personal import ensure_personal_space
from work_core.service import _audience, capture, read, read_text
from work_ledger.models import PersonalArea, Preference, ProblemReport, SpaceArea
from work_tests.test_identity_sign_in import account, provider  # noqa: F401
from work_tests.test_sign_in_page import HTML, Person
from work_web import pages, screens

pytestmark = pytest.mark.django_db
ROOT = "/fixture/v1/"


class Reader(Person):
    def open(self, name="today/", **data):
        response, page = self.visit(ROOT + name if not name.startswith("/") else name, **data)
        assert response.status_code == 200, (name, response.status_code, response.get("Location"))
        return page

    def send(self, form, **changes):
        fields = {field["name"]: field.get("value", "") for field in form.find_all("input") if field.get("type") != "checkbox" or field.has_attr("checked")}
        fields |= {area["name"]: area.get_text().removeprefix("\n") for area in form.find_all("textarea")}
        fields |= {choice["name"]: (choice.find("option", selected=True) or choice.option)["value"] for choice in form.find_all("select")}
        fields = {key: value for key, value in {**fields, **changes}.items() if value is not None}
        return self.client.post(form["action"], fields, secure=True, HTTP_ACCEPT=HTML, HTTP_REFERER="https://testserver" + ROOT)

    def tick(self, page, title):
        return page.find("button", attrs={"aria-label": re.compile(rf"^(Finish|Open again): {re.escape(title)}$")}).find_parent("form")


def notice(response):
    assert response.status_code == 303, (response.status_code, response.content[:300])
    return parse_qs(urlsplit(response["Location"]).query).get("notice", [None])[0]


def shared(name, project, *people, network=0, area=None, identifier=None):
    workspace = Workspace.objects.create(name=name, slug=uuid4().hex, owner=people[0])
    place = Project.objects.create(name=project, identifier=identifier or project[:4].upper(), workspace=workspace, network=network)
    for person in people:
        WorkspaceMember.objects.create(workspace=workspace, member=person, role=20)
        ProjectMember.objects.create(project=place, member=person, role=20)
    for state in DEFAULT_STATES:
        if state["group"] != "triage":
            State.objects.create(project=place, **state)
    if area:
        SpaceArea.objects.create(workspace=workspace, area=area)
    return place


@pytest.fixture
def world(provider, settings):  # noqa: F811
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = True
    sam, dana = account(display_name="Sam Example", first_name="Sam"), User.objects.create(username="dana", email="dana@example.invalid", display_name="Dana")
    User.objects.filter(pk=sam.pk).update(user_timezone="America/Chicago")
    sam.refresh_from_db()
    reader = Reader()
    reader.sign_in(provider)
    own = ensure_personal_space(sam)
    Preference.objects.create(user=sam, guide_ended_at=timezone.now(), tips_on=False)  # The guide and the tips have tests of their own below.
    home, server = shared("Home", "Home repairs", sam, dana, area="family", identifier="HOME"), shared("Lab", "Home server", sam, area="work", identifier="SRV")
    secret = shared("Dana only", "Surprise party", dana, area="family")
    today = core.local_date("America/Chicago")

    def task(title, place=None, days=None, person=sam, **values):
        place = place or own.inbox
        return capture(person, place.workspace_id, place.pk, uuid4(), title, due_date=None if days is None else today + timedelta(days=days), **values)
    return SimpleNamespace(sam=sam, dana=dana, reader=reader, own=own, inbox=own.inbox, home=home, server=server, secret=secret, today=today, task=task, provider=provider)


def titles(page):
    return [title.get_text() for title in page.select("main .row-title")]


def heads(page):
    return {" ".join(head.get_text().split()): [title.get_text() for title in head.find_parent("section").select(".row-title")] for head in page.select("main section > h2")}


def current(world, item):
    return Issue.objects.select_related("state").get(pk=item.id)


# Who may see it

def test_only_for_signed_in_people_and_only_behind_the_gate(world, settings):
    item = world.task("Private thought", days=0)
    stranger = Reader()
    for path in ("today/", "inbox/", "upcoming/", "projects/", f"projects/{world.server.pk}/", f"tasks/{item.id}/finish/"):
        response = stranger.client.get(ROOT + path, secure=True, HTTP_ACCEPT=HTML)
        assert (response.status_code, response["Location"]) == (303, ROOT + "sign-in/") and b"Private thought" not in response.content
    settings.WORK_IDENTITY_FIXTURE_ENABLED = False
    for path in ("today/", "offline/", "worker.js"):
        assert world.reader.client.get(ROOT + path, secure=True).status_code == 404


def test_another_persons_things_look_like_nothing(world):
    hidden = world.task("Balloons for the surprise", world.secret, 0, person=world.dana)
    for name in ("today/", "upcoming/", "projects/", "inbox/"):
        assert "surprise" not in world.reader.open(name).get_text().casefold()
    missing = world.reader.visit(ROOT + "today/", task=uuid4())
    for path, data in (("today/", {"task": hidden.id}), (f"projects/{world.secret.pk}/", {})):
        response, page = world.reader.visit(ROOT + path, **data)
        assert response.status_code == 404 and page.h1.get_text() == missing[1].h1.get_text() == "There’s nothing here"
    form = world.reader.tick(world.reader.open("today/", task=world.task("Mine", days=0).id), "Mine")
    form["action"] = f"{ROOT}tasks/{hidden.id}/finish/"
    assert notice(world.reader.send(form)) == "gone" and current(world, hidden).state.group == "backlog"
    # Losing access works at once.
    mine = world.task("Fix the gate", world.home, 0)
    assert "Fix the gate" in titles(world.reader.open())
    ProjectMember.objects.filter(project=world.home, member=world.sam).update(is_active=False)
    assert "Fix the gate" not in titles(world.reader.open())
    with pytest.raises(ObjectDoesNotExist):
        core.find(world.sam, mine.id)


def test_people_shown_are_exactly_those_the_service_would_let_in(world):
    public = shared("Club", "Open plans", world.sam, network=2, area="family")
    WorkspaceMember.objects.create(workspace=public.workspace, member=world.dana, role=20)
    WorkspaceMember.objects.create(workspace=world.own.workspace, member=world.dana, role=20)  # Must stay without effect.
    for place in core.places(world.sam):
        project = Project.objects.get(pk=place.id)
        assert len(place.others) == len(_audience(project) - {world.sam.pk}), place.name
    page = world.reader.open("projects/").get_text(" ")
    assert page.count("You and Dana") >= 2 and "Only you" in page


# The screens

def test_today(world):
    for title, days, priority in (("Late", -1, "low"), ("Soon", 0, "none"), ("First", 0, "urgent"), ("Later", 3, "none"), ("Undated", None, "none")):
        world.task(title, world.server, days, priority=priority)
    gone = world.task("Was yesterday", world.server, -1)
    core.finish(world.sam, gone.workspace_id, gone.project_id, gone.id, expected_version=gone.version)
    old = world.task("Long done", world.server, -9)
    core.finish(world.sam, old.workspace_id, old.project_id, old.id, expected_version=old.version)
    Issue.objects.filter(pk=old.id).update(completed_at=timezone.now() - timedelta(days=2))
    page = world.reader.open()
    assert heads(page) == {"Overdue 1": ["Late"], "Today 2": ["First", "Soon"], "Done 1": ["Was yesterday"]}
    assert page.select_one(".bar")["aria-label"] == "1 of 4 done today" and len(page.select("main .bar i")) == 4 and len(page.select(".bar .on")) == 1
    assert "Yesterday" in page.main.get_text() and page.select_one("section:has(.tick) .flag") is not None


def test_day_follows_the_persons_clock(world, monkeypatch):
    moment = timezone.now().replace(hour=3, minute=0)
    monkeypatch.setattr(core.timezone, "now", lambda: moment)
    assert core.local_date("America/Chicago") == moment.date() - timedelta(days=1) and core.local_date("Asia/Tokyo") == moment.date()
    capture(world.sam, world.inbox.workspace_id, world.inbox.pk, uuid4(), "Morning run", due_date=moment.date())
    assert titles(world.reader.open()) == []
    world.reader.client.cookies["work_tz"] = "Asia/Tokyo"
    assert titles(world.reader.open()) == ["Morning run"]
    world.reader.client.cookies["work_tz"] = "../../etc/passwd"
    assert titles(world.reader.open()) == []


def test_quiet_days(world):
    assert "Nothing planned for today" in world.reader.open().main.get_text()
    item = world.task("Only one", days=0)
    world.task("Wrap the presents", days=1)
    core.finish(world.sam, item.workspace_id, item.project_id, item.id, expected_version=item.version)
    page = world.reader.open()
    assert "That was everything" in page.main.get_text() and "Tomorrow starts with “Wrap the presents”" in page.main.get_text() and page.select(".tk path")
    assert "Your Inbox is empty" in world.reader.open("inbox/").main.get_text()
    empty = world.reader.open(f"projects/{world.server.pk}/").main.get_text()
    assert "No tasks here yet" in empty and "0 of 0" not in empty


def test_areas(world):
    for title, place in (("Mine", None), ("Ours", world.home), ("Job", world.server)):
        world.task(title, place, 0)
    page = world.reader.open()
    assert [tab.get_text() for tab in page.select(".tabs a")] == ["All", "You", "Family", "Work"]
    assert {tab.get_text(): titles(world.reader.open(tab["href"])) for tab in page.select(".tabs a")} == {"All": ["Mine", "Ours", "Job"], "You": ["Mine"], "Family": ["Ours"], "Work": ["Job"]}
    assert world.reader.visit(ROOT + "today/", show="everyone")[0].status_code == 404
    call_command("work_space_area", str(world.server.workspace_id), "family", stdout=open("/dev/null", "w"))
    assert titles(world.reader.open(show="family")) == ["Ours", "Job"]
    for target in (world.own.workspace_id, uuid4()):
        with pytest.raises(CommandError):
            call_command("work_space_area", str(target), "work")


def test_inbox_upcoming_projects_and_one_project(world):
    world.task("Sort me")
    world.task("Has a day", days=2)
    world.task("In a project", world.server)
    moving = world.task("Being done", world.server, priority="high")
    started = State.objects.get(project=world.server, group="started")
    Issue.objects.filter(pk=moving.id).update(state=started)
    done = world.task("Finished", world.server)
    core.finish(world.sam, done.workspace_id, done.project_id, done.id, expected_version=done.version)
    world.task("Next year", world.home, 400)
    inbox = world.reader.open("inbox/")
    assert titles(inbox) == ["Sort me"] and "Added just now" in inbox.main.get_text()
    ahead = world.reader.open("upcoming/")
    assert titles(ahead) == ["Has a day", "Next year"] and len(ahead.select(".days a")) == 7 and len(ahead.select(".dots i")) == 1
    last = ahead.select(".days a")[-1]
    assert titles(world.reader.open(last["href"])) == ["Next year"]
    assert "1 of 3 done" in world.reader.open("projects/").main.get_text() and "Sort me" not in world.reader.open("projects/").main.get_text()
    page = world.reader.open(f"projects/{world.server.pk}/")
    assert [title for group in heads(page).values() for title in group] == ["Being done", "In a project", "Finished"] and re.search(r"SRV-\d", page.main.get_text())
    assert world.reader.client.get(f"{ROOT}projects/{world.inbox.pk}/", secure=True)["Location"] == ROOT + "inbox/"


def test_long_lists_say_so(world):
    rows = [Issue(project=world.inbox, workspace=world.own.workspace, name=f"Task {at}", state=State.objects.get(project=world.inbox, default=True), sequence_id=at) for at in range(1, 103)]
    Issue.objects.bulk_create(rows)
    page = world.reader.open("inbox/")
    more = page.find("a", string="Show more")
    assert len(titles(page)) == 100 and "100+ to sort" in page.main.get_text() and len(titles(world.reader.open(more["href"]))) == 102


def test_every_link_and_picture_leads_somewhere(world):
    item = world.task("Look around", world.home, 0, text="# Plan\n- [ ] One\n- two\nthree")
    world.task("Waiting")
    todo, seen = [ROOT, f"{ROOT}today/?task={item.id}", f"{ROOT}offline/", f"{ROOT}today/?notice=changed", f"{ROOT}today/?notice=<script>"], set()
    while todo:
        address = todo.pop()
        if address in seen or address.startswith("#"):
            continue
        if address.startswith("https://github.com/GoreeCloud/"):
            continue  # The source code and the private security form: the only ways out of Work.
        seen.add(address)
        response = world.reader.client.get(address, secure=True, HTTP_ACCEPT=HTML)
        if response.status_code == 303:
            todo.append(response["Location"])
            continue
        assert response.status_code == 200, address
        if "text/html" not in response["Content-Type"]:
            continue
        page = screens_soup(response)
        assert not page.find_all(style=True) and not page.find_all("style") and not [script for script in page.find_all("script") if not script.get("src") or script.string]
        assert not page.find_all(lambda tag: any(name.startswith("on") for name in tag.attrs))
        assert len(page.find_all("h1")) == 1 and len(page.find_all("main")) == 1 and page.title.get_text().strip()
        ids = [tag["id"] for tag in page.find_all(id=True)]
        assert len(ids) == len(set(ids)), address
        for control in page.find_all(["a", "button"]):
            assert control.get_text().strip() or control.get("aria-label"), control
        for field in page.find_all(["input", "select", "textarea"]):
            assert field.get("type") == "hidden" or field.find_parent("label") or page.find("label", attrs={"for": field.get("id")}), field
        todo += [tag["href"] for tag in page.find_all(["a", "link"])] + [tag["src"] for tag in page.find_all(["img", "script"])]
    assert all(address.startswith("/") for address in seen) and 25 < len(seen) < 200


def screens_soup(response):
    from bs4 import BeautifulSoup
    return BeautifulSoup(response.content, "html.parser")


def test_pages_are_private_and_locked_down(world):
    response, _ = world.reader.visit(ROOT + "today/")
    assert "no-store" in response["Cache-Control"] and "private" in response["Cache-Control"] and response["X-Frame-Options"] == "DENY"
    assert response["Content-Security-Policy"] == ("default-src 'none'; script-src 'self'; connect-src 'self'; worker-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
                                                   "manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


# What people do

def test_finish_and_open_again(world):
    item = world.task("Buy candles", days=0)
    page = world.reader.open()
    form = world.reader.tick(page, "Buy candles")
    assert world.reader.send(form)["Location"] == ROOT + "today/" and current(world, item).state.group == "completed"
    # The same press again, as after a lost answer, changes nothing.
    version = current(world, item).updated_at
    assert notice(world.reader.send(form)) is None and current(world, item).updated_at == version
    world.reader.send(world.reader.tick(world.reader.open(), "Buy candles"))
    assert current(world, item).state.group == "backlog" and current(world, item).completed_at is None
    # A page from before that change cannot finish it by accident.
    assert notice(world.reader.send(form)) == "changed" and current(world, item).state.group == "backlog"


def test_add(world):
    form = world.reader.open("today/").select_one("#add form")
    assert world.reader.send(form, title="  Buy milk  ")["Location"] == ROOT + "today/"
    world.reader.send(form, title="Buy milk")
    made = Issue.objects.get(name="Buy milk")
    assert (made.target_date, made.project_id, made.created_by_id) == (world.today, world.inbox.pk, world.sam.pk)
    page = world.reader.open("inbox/", add=1)
    assert page.select_one("#add").has_attr("open")
    form = page.select_one("#add form")
    assert notice(world.reader.send(form, title="   ")) == "no_title"
    assert notice(world.reader.send(form, title="Loose thought")) is None and "Loose thought" in titles(world.reader.open("inbox/"))
    place = world.reader.open(f"projects/{world.home.pk}/").select_one("#add form")
    assert notice(world.reader.send(place, title="Paint the door", priority="high", text="Red.\r\n- [ ] Buy paint")) is None
    made = Issue.objects.get(name="Paint the door")
    assert made.project_id == world.home.pk and made.priority == "high" and read_text(world.sam, made.workspace_id, made.project_id, made.pk).text == "Red.\n- [ ] Buy paint"
    form = world.reader.open("today/").select_one("#add form")
    assert notice(world.reader.send(form, title="No day", today=None, project=world.home.pk)) == "no_day"
    form = world.reader.open("today/").select_one("#add form")
    assert notice(world.reader.send(form, title="No day either", today=None)) == "to_inbox"
    before = Issue.objects.count()
    for bad in ({"project": world.secret.pk}, {"project": "x"}, {"token": "x"}, {"priority": "huge"}, {"title": "x" * 256}, {"extra": "1"}):
        form = world.reader.open("today/").select_one("#add form")
        response = world.reader.send(form, **{"title": "Bad", **bad})
        assert response.status_code == 404 or notice(response) == "invalid", bad
    assert Issue.objects.count() == before


def test_words_and_details(world):
    item = world.task("Old name", world.home, 0, text="Intro\n\n- [ ] One\n* [x] Two\nEnd")
    page = world.reader.open("today/", task=item.id)
    facts = page.select_one(".facts")
    started = State.objects.get(project=world.home, group="started")
    response = world.reader.send(facts, state=started.pk, due="", priority="urgent")
    assert notice(response) is None and f"task={item.id}" in response["Location"]
    now = current(world, item)
    assert (now.state_id, now.target_date, now.priority) == (started.pk, None, "urgent")
    assert notice(world.reader.send(facts, priority="low")) == "changed" and current(world, item).priority == "urgent"
    page = world.reader.open("today/", task=item.id)
    for bad in ({"due": "tomorrow"}, {"priority": "huge"}, {"state": State.objects.filter(project=world.server).first().pk}, {"state": "x"}):
        assert notice(world.reader.send(page.select_one(".facts"), **bad)) == "invalid", bad
    steps = page.select(".step")
    assert [step.get_text().strip() for step in steps] == ["One", "Two"] and [step.button["aria-pressed"] for step in steps] == ["false", "true"]
    world.reader.send(steps[0])
    world.reader.send(world.reader.open("today/", task=item.id).select(".step")[1])
    assert read_text(world.sam, item.workspace_id, item.project_id, item.id).text == "Intro\n\n- [x] One\n* [ ] Two\nEnd"
    words = world.reader.open("today/", task=item.id, edit=1).select_one(".words")
    world.reader.send(words, title="New name", text="\nStarts with an empty line")
    assert current(world, item).name == "New name" and read_text(world.sam, item.workspace_id, item.project_id, item.id).text == "\nStarts with an empty line"
    # Showing it for editing and saving it unchanged keeps every character.
    world.reader.send(world.reader.open("today/", task=item.id, edit=1).select_one(".words"))
    assert read_text(world.sam, item.workspace_id, item.project_id, item.id).text == "\nStarts with an empty line"


def test_formatted_notes_are_shown_but_never_damaged(world):
    item = world.task("From elsewhere", days=0)
    Issue.objects.filter(pk=item.id).update(description_html="<p>Bold <strong>words</strong></p>")
    page = world.reader.open("today/", task=item.id, edit=1)
    assert page.select_one(".words") is None and "Bold words" in page.select_one(".notes").get_text() and page.find("a", string=re.compile("Edit")) is None
    response = world.reader.client.post(f"{ROOT}tasks/{item.id}/words/", {"csrfmiddlewaretoken": page.find("input", attrs={"name": "csrfmiddlewaretoken"})["value"], "version": read(world.sam, item.workspace_id, item.project_id, item.id).version.isoformat(),
                                        "title": "x", "text": "x", "next": ROOT + "today/"}, secure=True, HTTP_ACCEPT=HTML, HTTP_REFERER="https://testserver/")
    assert notice(response) == "formatted" and current(world, item).description_html.startswith("<p>Bold")


def test_moving_asks_before_anyone_else_can_see_it(world):
    item = world.task("Return the library books")
    page = world.reader.open("inbox/", task=item.id, move=1)
    form = page.select_one("#move form")
    assert [button.b.get_text() for button in form.find_all("button")] == ["Home repairs", "Home server"]
    asked = world.reader.send(form, project=world.home.pk)
    assert current(world, item).project_id == world.inbox.pk
    question = world.reader.open(asked["Location"]).select_one("#move")
    text = " ".join(question.get_text(" ").split())
    assert "Share this with Dana?" in text and "Only you can see “Return the library books” now." in text and "Keep it private" in text
    assert "task=" in question.find("a")["href"]
    assert world.reader.send(question.form)["Location"] == ROOT + "inbox/" and current(world, item).project_id == world.home.pk
    # A project only this person sees needs no question.
    plain = world.task("Update the switch")
    form = world.reader.open("inbox/", task=plain.id, move=1).select_one("#move form")
    assert world.reader.send(form, project=world.server.pk)["Location"] == ROOT + "inbox/" and current(world, plain).project_id == world.server.pk
    assert notice(world.reader.send(world.reader.open(f"projects/{world.server.pk}/", task=plain.id, move=1).select_one("#move form"), project=world.secret.pk)) == "invalid"


def test_what_people_type_stays_text(world):
    nasty = '"><script>alert(1)</script><img src=x onerror=alert(1)> {{ 7|add:7 }} {% csrf_token %}'
    item = world.task(nasty, world.home, 0, text=f"{nasty}\n- [ ] {nasty}\n# {nasty}\n- {nasty}")
    Project.objects.filter(pk=world.home.pk).update(name=nasty)
    User.objects.filter(pk=world.dana.pk).update(display_name=nasty)
    for path, data in (("today/", {}), ("today/", {"task": item.id}), ("today/", {"task": item.id, "edit": 1}), ("projects/", {}), (f"projects/{world.home.pk}/", {}), ("today/", {"task": world.task("Mine").id, "move": 1, "to": world.home.pk})):
        response, page = world.reader.visit(ROOT + path, **data)
        assert response.status_code == 200 and b"<script>alert" not in response.content and b"<img src=x" not in response.content
        assert nasty in page.get_text() or nasty in str([tag.attrs for tag in page.find_all("input")])


@pytest.mark.parametrize("address", ["https://evil.example/fixture/v1/today/", "//evil.example/fixture/v1/today/", "/favicon.ico", "javascript:alert(1)", "/fixture/v1/session/sign-out/", "", "\\\\evil.example", "/nowhere/"])
def test_forms_return_only_to_works_own_screens(world, address):
    world.task("Go", days=0)
    form = world.reader.tick(world.reader.open(), "Go")
    assert world.reader.send(form, next=address)["Location"] == ROOT + "today/"


def test_changes_need_a_fresh_token_and_the_right_method(world):
    item = world.task("Stay", days=0)
    form = world.reader.tick(world.reader.open(), "Stay")
    response = world.reader.send(form, csrfmiddlewaretoken="x" * 64)
    assert response["Location"] == ROOT + "today/?notice=expired" and current(world, item).state.group == "backlog"
    assert "open too long" in world.reader.open(response["Location"]).get_text()
    assert world.reader.client.get(form["action"], secure=True).status_code == 405 and world.reader.client.post(ROOT + "today/", secure=True).status_code in (403, 405)


def test_limits_and_outages_are_explained(world, settings, monkeypatch):
    world.task("Quick", days=0)
    form = world.reader.tick(world.reader.open(), "Quick")
    settings.WORK_RATE_LIMITS = {"write": (0, 60)}
    assert notice(world.reader.send(form)) == "slow"
    settings.WORK_RATE_LIMITS = {"read": (0, 60)}
    response, page = world.reader.visit(ROOT + "today/")
    assert response.status_code == 429 and int(response["Retry-After"]) > 0 and page.h1.get_text() == "Too many tries"
    settings.WORK_RATE_LIMITS = {}

    def down(*args, **kwargs):
        raise OperationalError("host 10.0.0.9 refused")
    monkeypatch.setattr(core, "today", down)
    response, page = world.reader.visit(ROOT + "today/")
    assert response.status_code == 503 and page.h1.get_text() == "Work isn’t available right now" and b"10.0.0.9" not in response.content


# The setup guide

@pytest.fixture
def newcomer(world):
    Preference.objects.all().delete()
    return world


def step(page):
    return page.find("input", attrs={"name": "step"})["value"]


def test_first_visit_opens_the_guide_and_it_goes_on_where_it_stopped(newcomer):
    reader, guide = newcomer.reader, ROOT + "guide/"
    for path in ("", "today/"):
        assert reader.visit(reader.visit(ROOT + path)[0]["Location"])[0]["Location" if not path else "Content-Type"]
    assert reader.visit(ROOT + "today/")[0]["Location"] == guide
    page = reader.open(guide)
    assert page.h1.get_text() == "Welcome to Work, Sam" and step(page) == "1" and "Back" not in page.form.get_text()
    assert reader.send(page.form, go="next")["Location"] == guide
    page = reader.open(guide)
    assert step(page) == "2" and [row.get_text() for row in page.select(".areas b")] == ["Personal", "Home", "Lab"]
    assert [row.get_text() for row in page.select(".areas b + span")] == ["Always yours. Only you see it.", "With Dana", "Only you"]
    assert reader.send(page.form, go="back").status_code == 303 and step(reader.open(guide)) == "1"
    for _ in range(3):
        reader.send(reader.open(guide).form, go="next")
    page = reader.open(guide)
    assert step(page) == "4" and "Skip" not in page.form.get_text() and "Only Work’s own files are kept" in page.get_text()
    assert reader.send(page.form, go="next")["Location"] == ROOT + "today/"
    assert reader.open("today/").h1.get_text() == "Today"


def test_guide_can_be_skipped_and_opened_again(newcomer):
    reader = newcomer.reader
    reader.send(reader.open("guide/").form, go="next")
    assert reader.send(reader.open("guide/").form, go="skip")["Location"] == ROOT + "today/" and reader.open("today/")
    form = next(form for form in reader.open("settings/guide/").select("#task form") if "Open the setup guide again" in form.get_text())
    assert reader.send(form)["Location"] == ROOT + "guide/" and step(reader.open("guide/")) == "1"
    assert reader.open("today/").h1.get_text() == "Today"  # Opening it again never locks anyone out of Work.


def test_first_things_land_in_the_inbox_once_and_are_never_lost(newcomer):
    reader = newcomer.reader
    own_step(newcomer, 3)
    form = reader.open("guide/").form
    assert reader.send(form, thing1=" Call the dentist ", thing2="", thing3="<b>Cake</b>", go="next").status_code == 303
    reader.send(form, thing1=" Call the dentist ", thing2="", thing3="<b>Cake</b>", go="next")
    own_step(newcomer, 3)
    reader.send(reader.open("guide/").form, thing1="Typed before going back", go="back")
    page = reader.open("inbox/")
    assert sorted(titles(page)) == ["<b>Cake</b>", "Call the dentist", "Typed before going back"] and not page.select("main .row-title b")
    own_step(newcomer, 3)
    response = reader.send(reader.open("guide/").form, thing1="x" * 256, go="next")
    assert response["Location"] == ROOT + "guide/?notice=invalid" and "couldn’t be saved" in reader.open(response["Location"]).get_text()


def own_step(world, number):
    Preference.objects.update_or_create(user=world.sam, defaults={"guide_step": number})


def test_sorting_spaces_is_personal_and_gives_no_access(newcomer):
    reader, home, secret = newcomer.reader, newcomer.home.workspace_id, newcomer.secret.workspace_id
    reader.open("guide/")
    own_step(newcomer, 2)
    form = reader.open("guide/").form
    fields = {"step": "2", "go": "next", "csrfmiddlewaretoken": form.input["value"]}

    def post(**changes):
        return reader.client.post(form["action"], {**fields, **changes}, secure=True, HTTP_ACCEPT=HTML, HTTP_REFERER="https://testserver" + ROOT)
    before = {area.workspace_id: area.area for area in SpaceArea.objects.all()}
    assert post(**{f"area_{home}": "work", f"area_{newcomer.server.workspace_id}": "family"})["Location"] == ROOT + "guide/"
    assert {place.name: place.area for place in core.places(newcomer.sam)} == {"Inbox": "you", "Home repairs": "work", "Home server": "family"}
    assert {place.name: place.area for place in core.places(newcomer.dana)} == {"Home repairs": "family", "Surprise party": "family"}
    assert {area.workspace_id: area.area for area in SpaceArea.objects.all()} == before
    for bad in ({f"area_{secret}": "work"}, {f"area_{newcomer.own.workspace_id}": "work"}, {f"area_{home}": "you"}, {"area_x": "work"}):
        own_step(newcomer, 2)
        assert post(**bad)["Location"] == ROOT + "guide/?notice=invalid", bad
    assert PersonalArea.objects.count() == 2
    for bad in ({"step": "9"}, {"go": "elsewhere"}, {"extra": "1"}):
        assert post(**bad).status_code == 404


# Tips

def test_tips_come_one_at_a_time_and_only_when_their_control_is_there(world):
    reader = world.reader
    Preference.objects.update(tips_on=True)

    def tip():
        found = reader.open("today/").select_one("#tip")
        return found and (found["data-tip"], found.h2.get_text())
    assert tip() == ("1", "Think of something?")
    form = reader.open("today/").select_one("#tip form")
    assert not reader.open("inbox/").select("#tip") and not reader.open("today/", add=1).select("#tip") and not reader.open("today/", task=world.task("Later").id).select("#tip")
    assert reader.send(form, go="next").status_code == 303 and tip() is None  # Nothing to tick yet, so the second tip waits.
    world.task("Water the plants", days=0)
    assert tip() == ("2", "Done? Tick it.")
    reader.send(reader.open("today/").select_one("#tip form"), go="next")
    reader.send(form, go="next")  # An older page cannot bring a tip back.
    page = reader.open("today/")
    assert tip()[0] == "3" and [button.get_text() for button in page.select("#tip button")] == ["Done"]
    reader.send(page.select_one("#tip form"), go="next")
    assert tip() is None
    again = next(form for form in reader.open("settings/guide/").select("#task form") if "Show the tips again" in form.get_text())
    assert reader.send(again)["Location"] == ROOT + "today/" and tip()[0] == "1"
    reader.send(reader.open("today/").select_one("#tip form"), go="off")
    assert tip() is None and not Preference.objects.get(user=world.sam).tips_on


# Search

def test_search_finds_names_and_notes_of_visible_tasks_only(world, caplog):
    world.task("Paint the garden door", world.home, 2)
    world.task("Return the brushes", text="Bring all of them back to the shop, and take the receipt for the white paint & the <old> ones.")
    world.task("Paint for the surprise", world.secret, 0, person=world.dana)
    done = world.task("Choose a PAINT color", world.home)
    core.finish(world.sam, world.home.workspace_id, world.home.pk, done.id, expected_version=done.version)
    with caplog.at_level("INFO"):
        page = world.reader.open("search/", q="paint")
    assert heads(page) == {"Open 2": ["Paint the garden door", "Return the brushes"], "Done 1": ["Choose a PAINT color"]}
    assert "surprise" not in page.get_text() and "q=paint" not in caplog.text
    assert [hit.get_text() for hit in page.select("mark")] == ["Paint", "paint", "PAINT"]
    assert page.select_one(".row-notes").get_text() == "…take the receipt for the white paint & the <old> ones."
    for words, found in (("white door", []), ("brushes RECEIPT", ["Return the brushes"]), ("<old>", ["Return the brushes"]), ("paint &", ["Return the brushes"]), ("%", []), ("_", []), ("\\", [])):
        assert titles(world.reader.open("search/", q=words)) == found, words
    form = world.reader.open("today/", task=world.task("Notes that change", text="old words").id, edit=1).select_one("form.words")
    world.reader.send(form, text="new & better words")
    assert titles(world.reader.open("search/", q="better &")) == ["Notes that change"] and titles(world.reader.open("search/", q="old words")) == []
    assert titles(world.reader.open("search/", q="paint", task=done.id)) and world.reader.visit(ROOT + "search/", find="everything")[0].status_code == 404
    assert len(world.reader.open("search/", q="a" * 500).find("input", attrs={"name": "q"})["value"]) == 100


def test_search_lists_and_adding_what_was_not_found(world):
    plain = world.task("No day yet")
    world.task("Shared", world.home, 1)
    old, new = world.task("Finished long ago"), world.task("Finished today")
    for item in (old, new):
        core.finish(world.sam, world.own.workspace_id, world.inbox.pk, item.id, expected_version=item.version)
    Issue.objects.filter(pk=old.id).update(completed_at=timezone.now() - timedelta(days=8))
    page = world.reader.open("search/")
    assert page.h2.get_text() == "You" or [link.span.get_text() for link in page.select("main .picks a")] == ["Finished this week", "Without a day", "Shared with others"]
    assert [titles(world.reader.open(link["href"])) for link in page.select("main .picks a")] == [["Finished today"], ["No day yet"], ["Shared"]]
    page = world.reader.open("search/", q="Buy <candles>")
    assert page.select_one(".quiet h2").get_text() == "Nothing found" and "“Buy <candles>”" in page.get_text()
    page = world.reader.open(page.select_one(".quiet a")["href"])
    assert page.find(id="new-title")["value"] == "Buy <candles>" and page.dialog.has_attr("open")
    assert "to_inbox" == notice(world.reader.send(page.dialog.form)) and "Buy <candles>" in titles(world.reader.open("inbox/"))
    assert plain


def test_marked_pieces_keep_the_text_exactly():
    for text, words in (("Straße und STRASSE", ("strasse",)), ("İstanbul paint", ("paint",)), ("aaaa", ("aa", "a")), ("", ("a",)), ("abcabc", ("bc", "ca"))):
        pieces = core._marked(text, words)
        assert "".join(piece for piece, _ in pieces) == text and all(piece for piece, _ in pieces)


# Settings

def test_every_part_of_the_settings_opens(world):
    from work_web.personal import SECTIONS
    page = world.reader.open("settings/")
    assert [row.get_text() for row in page.select("main .sets a > span, main .sets button > span")] == ["Time zone", "Family and work", "Look", "AI", "Screenshots", "Setup guide and tips", "GoreeCloud Labs", "Support", "Sign out"]
    for section in SECTIONS:
        assert world.reader.open(f"settings/{section}/").select_one("main h1").get_text() == SECTIONS[section]
    assert world.reader.visit(ROOT + "settings/secrets/")[0].status_code == 404
    assert "no AI features yet" in world.reader.open("settings/ai/").get_text() and "Nothing to try right now" in world.reader.open("settings/labs/").get_text()
    assert world.sam.email in world.reader.open("settings/profile/").get_text()
    form = next(form for form in page.select("main form") if "Sign out" in form.get_text())
    assert world.reader.send(form).status_code == 303 and not world.reader.signed_in


def choose(world, section, **values):
    form = world.reader.open(f"settings/{section}/").select_one("#task form")
    fields = {"csrfmiddlewaretoken": form.input["value"], **values}
    return world.reader.client.post(form["action"], fields, secure=True, HTTP_ACCEPT=HTML, HTTP_REFERER="https://testserver" + ROOT)


def test_look_stays_on_this_device_and_takes_only_fixed_words(world):
    page = world.reader.open("today/")
    assert page.html["data-gc-theme"] == "auto" and not page.html.has_attr("data-solid") and len(page.select("meta[name=theme-color]")) == 2
    response = choose(world, "look", theme="dark", glass="1")
    cookie = response.cookies["work_look"]
    assert cookie.value == "dark.10" and cookie["secure"] and cookie["samesite"] == "Lax"
    page = world.reader.open("today/")
    assert page.html["data-gc-theme"] == "dark" and page.html.has_attr("data-still") and not page.html.has_attr("data-solid") and len(page.select("meta[name=theme-color]")) == 1
    for value in ('dark"><script>', "dark", "purple.11", "dark.1", "dark.111", ""):
        world.reader.client.cookies["work_look"] = value
        assert world.reader.open("today/").html["data-gc-theme"] == "auto"
    assert choose(world, "look", theme="<x>").cookies["work_look"].value == "auto.00"


def test_choices_are_saved_for_one_person(world):
    other = Preference.objects.create(user=world.dana)
    assert choose(world, "time-zone", follow="fixed", time_zone="Asia/Tokyo").status_code == 303
    page = world.reader.open("today/")
    assert page.body["data-zone"] == "" and page.select_one(".top-line p").get_text().startswith(screens.long_day(core.local_date("Asia/Tokyo")))
    assert choose(world, "time-zone", follow="fixed", time_zone="Mars/Base").status_code == 404
    choose(world, "time-zone", follow="device", time_zone="Asia/Tokyo")
    choose(world, "screenshots", screenshots="block")
    assert choose(world, "screenshots", screenshots="maybe").status_code == 404 and choose(world, "screenshots", guide_step="4").status_code == 404
    choose(world, "guide", tips="1")
    mine = Preference.objects.get(user=world.sam)
    assert (mine.time_zone, mine.screenshots, mine.tips_on) == ("", "block", True) and Preference.objects.get(pk=other.pk).screenshots == "always"
    assert "Blocked" in world.reader.open("settings/").get_text()
    assert world.reader.client.post(ROOT + "settings/", {}, secure=True).status_code == 403


# Problem reports

def reports(*args):
    out = StringIO()
    call_command("work_reports", *args, stdout=out)
    return out.getvalue()


def test_report_is_shown_first_sent_once_and_read_only_by_the_operator(world):
    world.task("Private thought", days=0)
    form = world.reader.open("settings/report/").select_one("#task form")
    typed = {"wrong": "The bar stays <empty>", "before": "I ticked\r\ntwo tasks", "details": "1", "screen": "390 x 844", "go": "look"}
    page = BeautifulSoup(world.reader.send(form, **typed).content, "html.parser")
    shown = page.select_one(".look-over").get_text("|")
    assert all(text in shown for text in ("The bar stays <empty>", "I ticked", "Version: 0.1.0", "390 x 844", "Sam Example")) and "Private thought" not in page.main.get_text()
    assert ProblemReport.objects.count() == 0
    changed = BeautifulSoup(world.reader.send(page.select_one("#task form"), go="change").content, "html.parser")
    assert changed.find("input", attrs={"name": "wrong"})["value"] == "The bar stays <empty>"
    for _ in range(2):
        assert world.reader.send(page.select_one("#task form"), go="send")["Location"] == ROOT + "settings/sent/"
    report = ProblemReport.objects.get()
    assert (report.user, report.wrong, report.before) == (world.sam, "The bar stays <empty>", "I ticked\ntwo tasks") and set(report.details) == {"version", "screen"}
    assert "reports=1" in reports("list") and "Sam Example" in reports("show", str(report.pk)) and "I ticked\ntwo tasks" in reports("show", str(report.pk))
    for path in ("settings/", "settings/support/", "settings/report/", "settings/sent/"):
        assert "stays" not in world.reader.open(path).get_text()
    assert "deleted=1" in reports("delete", str(report.pk)) and ProblemReport.objects.count() == 0
    with pytest.raises(CommandError):
        reports("show", str(report.pk))


def test_report_without_details_limits_and_mistakes(world):
    form = world.reader.open("settings/report/").select_one("#task form")
    fields = {"before": "", "details": None, "go": "send"}
    response = world.reader.send(form, wrong="  ", **fields)
    assert response.status_code == 400 and "Say in a few words" in response.content.decode() and world.reader.send(form, wrong="x" * 201, **fields).status_code == 400
    assert world.reader.send(form, wrong="\x1b[2JTidy\u202e", **fields).status_code == 303
    report = ProblemReport.objects.get()
    assert report.details == {} and "\x1b" not in reports("list") + reports("show", str(report.pk)) and "\u202e" not in reports("list")
    for number in range(4):
        world.reader.send(world.reader.open("settings/report/").select_one("#task form"), wrong=f"Number {number}", **fields)
    response = world.reader.send(world.reader.open("settings/report/").select_one("#task form"), wrong="One too many", **fields)
    assert response.status_code == 429 and "One too many" in response.content.decode() and ProblemReport.objects.count() == 5
    User.objects.filter(pk=world.sam.pk).update(display_name="\x1b[31mSam")
    assert "\x1b" not in reports("show", str(report.pk))


# The installed app

def test_app_can_be_installed_and_keeps_nothing_private(world, settings):
    client = world.reader.client
    manifest = client.get(ROOT + "work.webmanifest", secure=True).json()
    assert manifest["id"] == "/" and manifest["start_url"] == manifest["scope"] == ROOT and manifest["display"] == "standalone"
    script = client.get(ROOT + "worker.js", secure=True)
    assert script["Content-Type"].startswith("text/javascript") and script["Cache-Control"] == "no-cache"
    first = script.content.decode().splitlines()[0]
    values = json.loads(first.removeprefix("const WORK = ").removesuffix(";"))
    assert values["OFFLINE"] in values["KEPT"] and set(values["NEVER"]) == {ROOT + "sign-in/", ROOT + "session/"}
    # Everything that is kept is the same for everyone and can be read without signing in.
    world.task("Private thought", days=0)
    for address in values["KEPT"]:
        mine, theirs = client.get(address, secure=True), Reader().client.get(address, secure=True)
        assert mine.status_code == theirs.status_code == 200 and mine.content == theirs.content and b"Private thought" not in mine.content and b"Sam" not in mine.content[:20000]
    assert "Set-Cookie" not in client.get(values["OFFLINE"], secure=True).headers
    settings.WORK_APP_WITHDRAWN = True
    assert "unregister()" in client.get(ROOT + "worker.js", secure=True).content.decode()


def test_note_blocks_and_words():
    kinds = [block["kind"] for block in screens.note_blocks("# A\ntext\nmore\n\n- [ ] s\n- p\n#not a heading\n---\n- [ ]no space")]
    assert kinds == ["heading", "text", "step", "point", "text", "point"]
    assert screens.segments(3, 7, 12) == [True] * 3 + [False] * 4 and screens.segments(12, 20, 8) == [True] * 4 + [False] * 4 and screens.segments(19, 20, 8)[-1] is False and all(screens.segments(20, 20, 8))
    assert screens.people(()) == "Only you" and screens.people(("Dana",)) == "You and Dana" and screens.people(("A", "B")) == "You and 2 others"
    assert screens.names(["A", "B", "C"]) == "A and 2 others" and pages.TYPES[".js"].startswith("text/javascript")
