# SPDX-License-Identifier: AGPL-3.0-only
"""Work's own screens, used the way a person's browser uses them without scripts."""
import json
import re
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from django.core.exceptions import ObjectDoesNotExist
from django.core.management import CommandError, call_command
from django.db import OperationalError
from django.utils import timezone
from plane.db.models import DEFAULT_STATES, Issue, Project, ProjectMember, State, User, Workspace, WorkspaceMember
from work_core import screens as core
from work_core.personal import ensure_personal_space
from work_core.service import _audience, capture, read, read_text
from work_ledger.models import SpaceArea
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
    assert page.select_one(".bar")["aria-label"] == "1 of 4 done today" and len(page.select(".bar i")) == 4 and len(page.select(".bar .on")) == 1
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
