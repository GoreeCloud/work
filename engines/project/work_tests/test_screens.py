# SPDX-License-Identifier: AGPL-3.0-only
"""Work's own screens, used the way a person's browser uses them without scripts."""
import json
import re
from datetime import datetime, timedelta
from io import StringIO
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from bs4 import BeautifulSoup
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.core.management import CommandError, call_command
from django.db import OperationalError, connection
from django.utils import timezone
from plane.db.models import DEFAULT_STATES, CycleIssue, Description, Issue, IssueActivity, IssueAssignee, IssueComment, IssueRelation, Label, Project, ProjectMember, State, User, Workspace, WorkspaceMember
from work_core import details, plans, projects
from work_core import screens as core
from work_core.personal import ensure_personal_space
from work_core.service import _audience, capture, read, read_text
from work_ledger.models import Preference, ProblemReport, WorkEvent
from work_tests.test_identity_sign_in import account, provider  # noqa: F401
from work_tests.test_sign_in_page import HTML, Person
from work_web import pages, screens

pytestmark = pytest.mark.django_db
ROOT = "/"


class Reader(Person):
    def open(self, name="your-work/", **data):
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


def shared(name, project, *people, network=0, identifier=None):
    workspace = Workspace.objects.create(name=name, slug=uuid4().hex, owner=people[0])
    place = Project.objects.create(name=project, identifier=identifier or project[:4].upper(), workspace=workspace, network=network)
    for person in people:
        WorkspaceMember.objects.create(workspace=workspace, member=person, role=20)
        ProjectMember.objects.create(project=place, member=person, role=20)
    for state in DEFAULT_STATES:
        if state["group"] != "triage":
            State.objects.create(project=place, **state)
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
    home, server = shared("Home", "Home repairs", sam, dana, identifier="HOME"), shared("Lab", "Home server", sam, identifier="SRV")
    secret = shared("Dana only", "Surprise party", dana)
    today = core.local_date("America/Chicago")

    def task(title, place=None, days=None, person=sam, **values):
        """Without a place, a draft. In a project, something for the person who adds it."""
        if place:
            values = {"assignees": [person.pk], **values}
        place = place or own.inbox
        return capture(person, place.workspace_id, place.pk, uuid4(), title, due_date=None if days is None else today + timedelta(days=days), **values)
    return SimpleNamespace(sam=sam, dana=dana, reader=reader, own=own, inbox=own.inbox, home=home, server=server, secret=secret, today=today, task=task, provider=provider)


def titles(page):
    return [title.get_text() for title in page.select("#list .row-title")]


def titles_in(part):
    return [title.get_text() for title in part.select(".row-title")]


def heads(page):
    return {" ".join(head.get_text().split()): [title.get_text() for title in head.find_parent("section").select(".row-title")] for head in page.select("#list section > h2")}


def current(world, item):
    return Issue.objects.select_related("state").get(pk=item.id)


# Who may see it

def test_only_for_signed_in_people_and_only_behind_the_gate(world, settings):
    item = world.task("Private thought", world.server, 0)
    stranger = Reader()
    for path in ("your-work/", "drafts/", "projects/", "projects/new/", f"projects/{world.server.pk}/", f"projects/{world.server.pk}/steps/", f"items/{item.id}/finish/"):
        response = stranger.client.get(ROOT + path, secure=True, HTTP_ACCEPT=HTML)
        assert (response.status_code, response["Location"]) == (303, ROOT + "sign-in/") and b"Private thought" not in response.content
    settings.WORK_IDENTITY_FIXTURE_ENABLED = False
    for path in ("your-work/", "offline/", "worker.js"):
        assert world.reader.client.get(ROOT + path, secure=True).status_code == 404


def test_another_persons_things_look_like_nothing(world):
    hidden = world.task("Balloons for the surprise", world.secret, 0, person=world.dana)
    for name in ("your-work/", "projects/", "drafts/"):
        assert "surprise" not in world.reader.open(name).get_text().casefold()
    missing = world.reader.visit(ROOT + "your-work/", task=uuid4())
    for path, data in (("your-work/", {"task": hidden.id}), (f"projects/{world.secret.pk}/", {}), (f"projects/{world.secret.pk}/details/", {}), (f"projects/{world.secret.pk}/steps/", {})):
        response, page = world.reader.visit(ROOT + path, **data)
        assert response.status_code == 404 and page.h1.get_text() == missing[1].h1.get_text() == "There’s nothing here"
    form = world.reader.tick(world.reader.open(task=world.task("Mine", world.server, 0).id), "Mine")
    form["action"] = f"{ROOT}items/{hidden.id}/finish/"
    assert notice(world.reader.send(form)) == "gone" and current(world, hidden).state.group == "backlog"
    # Losing access works at once.
    mine = world.task("Fix the gate", world.home, 0)
    assert "Fix the gate" in titles(world.reader.open())
    ProjectMember.objects.filter(project=world.home, member=world.sam).update(is_active=False)
    assert "Fix the gate" not in titles(world.reader.open())
    with pytest.raises(ObjectDoesNotExist):
        core.find(world.sam, mine.id)


def test_people_shown_are_exactly_those_the_service_would_let_in(world):
    public = shared("Club", "Open plans", world.sam, network=2)
    WorkspaceMember.objects.create(workspace=public.workspace, member=world.dana, role=20)
    WorkspaceMember.objects.create(workspace=world.own.workspace, member=world.dana, role=20)  # Must stay without effect.
    for place in core.places(world.sam):
        project = Project.objects.get(pk=place.id)
        assert len(place.others) == len(_audience(project) - {world.sam.pk}), place.name
    page = world.reader.open("projects/").get_text(" ")
    assert page.count("2 people") == 2 and "Only you" in page


# The screens

def test_your_work_is_what_was_given_to_you(world):
    for title, days, priority in (("Late", -1, "low"), ("Soon", 0, "none"), ("First", 0, "urgent"), ("Far", 400, "none"), ("Undated", None, "none")):
        world.task(title, world.home, days, priority=priority)
    world.task("For Dana", world.home, 0, assignees=[world.dana.pk])
    world.task("For nobody", world.home, 0, assignees=())
    world.task("A draft with a date", days=0)
    gone = world.task("Was done", world.home, -1)
    core.finish(world.sam, gone.workspace_id, gone.project_id, gone.id, expected_version=gone.version)
    page = world.reader.open()
    assert heads(page) == {"Late 1": ["Late"], "Today 2": ["First", "Soon"], "Later 1": ["Far"], "No date 1": ["Undated"]}
    assert "Yesterday" in page.main.get_text() and page.select_one("main .flag.late") is not None and "Home repairs" in page.main.get_text()
    assert [draft.b.get_text() for draft in page.select(".beside li")] == ["A draft with a date"]
    assert page.select_one(".p-yours b").get_text().startswith("5") and page.select_one(".p-drafts b").get_text().startswith("1")


def test_weeks_end_on_sunday():
    from datetime import date
    when = lambda due, today: screens._when(SimpleNamespace(due=due), today)  # noqa: E731
    friday = date(2027, 1, 8)
    assert [when(friday + timedelta(days=add), friday) for add in (-1, 0, 1, 2, 3, 9, 10)] == ["Late", "Today", "This week", "This week", "Next week", "Next week", "Later"]
    assert when(date(2027, 1, 11), date(2027, 1, 10)) == "Next week" and when(None, friday) == "No date"


def test_day_follows_the_persons_clock(world, monkeypatch):
    moment = timezone.now().replace(hour=3, minute=0)
    monkeypatch.setattr(core.timezone, "now", lambda: moment)
    assert core.local_date("America/Chicago") == moment.date() - timedelta(days=1) and core.local_date("Asia/Tokyo") == moment.date()
    capture(world.sam, world.server.workspace_id, world.server.pk, uuid4(), "Morning run", due_date=moment.date(), assignees=[world.sam.pk])
    assert heads(world.reader.open()) != {"Today 1": ["Morning run"]}
    world.reader.client.cookies["work_tz"] = "Asia/Tokyo"
    assert heads(world.reader.open()) == {"Today 1": ["Morning run"]}
    world.reader.client.cookies["work_tz"] = "../../etc/passwd"
    assert heads(world.reader.open()) != {"Today 1": ["Morning run"]}


def test_empty_screens_say_what_belongs_there(world):
    assert "Nothing waits for you" in world.reader.open().main.get_text() and world.reader.open().select(".tk path")
    assert "No drafts" in world.reader.open("drafts/").main.get_text()
    empty = world.reader.open(f"projects/{world.server.pk}/", **{"as": "list"}).main.get_text()
    assert "Nothing here yet" in empty and "0 of 0" not in empty
    assert "Nothing in it yet" in world.reader.open("projects/").main.get_text()
    world.task("One", world.server)
    page = world.reader.open(f"projects/{world.server.pk}/", priority="urgent")
    assert "Nothing matches" in page.main.get_text() and titles(world.reader.open(page.select_one(".quiet a")["href"])) == ["One"]


def test_drafts_projects_and_one_project(world):
    world.task("Sort me", text="First line\nsecond")
    world.task("In a project", world.server)
    moving = world.task("Being done", world.server, priority="high")
    started = State.objects.get(project=world.server, group="started")
    Issue.objects.filter(pk=moving.id).update(state=started)
    done = world.task("Finished", world.server)
    core.finish(world.sam, done.workspace_id, done.project_id, done.id, expected_version=done.version)
    drafts = world.reader.open("drafts/")
    assert [draft.get_text("|") for draft in drafts.select("main .drafts a")] == ["Sort me|First line second|Today"] and "Only you can see these" in drafts.main.get_text()
    listed = world.reader.open("projects/").main.get_text()
    assert "1 of 3 done" in listed and "Sort me" not in listed and "Inbox" not in listed
    page = world.reader.open(f"projects/{world.server.pk}/")
    assert list(heads(page).values()) == [["Being done"], ["In a project"], ["Finished"]] and re.search(r"SRV-\d", page.main.get_text())
    assert world.reader.client.get(f"{ROOT}projects/{world.inbox.pk}/", secure=True)["Location"] == ROOT + "drafts/"


def test_board_shows_every_step_in_order_and_is_remembered(world):
    place = projects.create(world.sam, uuid4(), "Website", "WEB", "globe", "coral", world.home.workspace_id)
    for name, step in (("One", "To do"), ("Two", "In review"), ("Three", "Done")):
        world.task(name, place, state_id=State.objects.get(project=place, name=step).pk)
    response, page = world.reader.visit(f"{ROOT}projects/{place.pk}/", **{"as": "board"})
    assert [(" ".join(lane.h2.get_text().split()), titles_in(lane)) for lane in page.select(".lane")] == [("Backlog 0", []), ("To do 1", ["One"]), ("In progress 0", []), ("In review 1", ["Two"]), ("Done 1", ["Three"])]
    assert [lane["class"][1] for lane in page.select(".lane")] == ["k-backlog", "k-todo", "k-half", "k-most", "k-done"]
    cookie = response.cookies["work_as"]
    assert cookie.value == "board" and cookie["httponly"] and cookie["secure"]
    assert world.reader.open(f"projects/{world.server.pk}/").select(".lane") and not world.reader.open(f"projects/{place.pk}/", **{"as": "list"}).select(".lane")
    world.reader.client.cookies["work_as"] = "<x>"
    assert not world.reader.open(f"projects/{place.pk}/").select(".lane")
    # The list starts with what is closest to done.
    assert list(heads(world.reader.open(f"projects/{place.pk}/"))) == ["In review 1", "To do 1", "Done 1"]
    # A board keeps only the newest finished items and says how many more there are.
    state = State.objects.get(project=place, name="Done")
    Issue.objects.bulk_create([Issue(project=place, workspace_id=place.workspace_id, name=f"Old {at}", state=state, sequence_id=100 + at, completed_at=timezone.now() - timedelta(days=1)) for at in range(35)])
    lane = world.reader.open(f"projects/{place.pk}/", **{"as": "board"}).select(".lane")[-1]
    assert len(titles_in(lane)) == core.RECENT and "6 more in the list" in lane.get_text()


def test_dropping_an_item_on_a_step(world):
    item = world.task("Carry me", world.home)
    page = world.reader.open(f"projects/{world.home.pk}/", **{"as": "board"})
    slip, target = page.select_one(".slips li"), next(lane for lane in page.select(".lane") if "In Progress" in lane.h2.get_text())
    form = page.select_one("#dropped")
    form["action"] = slip["data-move"]
    assert notice(world.reader.send(form, version=slip["data-version"], state=target["data-state"])) is None and current(world, item).state.name == "In Progress"
    assert notice(world.reader.send(form, version=slip["data-version"], state=target["data-state"])) == "changed"


def test_filter(world):
    label = details.label(world.sam, world.home.workspace_id, world.home.pk, "Garden")
    world.task("Mine", world.home, labels=[label.id])
    world.task("Hers", world.home, assignees=[world.dana.pk], priority="high")
    world.task("Free", world.home, assignees=())
    page, address = world.reader.open(f"projects/{world.home.pk}/", **{"as": "list"}), f"projects/{world.home.pk}/"
    assert [option.get_text() for option in page.select("[name=who] option")] == ["Any", "Me", "Nobody", "Dana", "Sam Example"]
    for values, found in (({"who": world.sam.pk}, ["Mine"]), ({"who": "nobody"}, ["Free"]), ({"label": label.id}, ["Mine"]), ({"priority": "high"}, ["Hers"]), ({"who": world.dana.pk, "label": label.id}, []), ({"who": uuid4()}, [])):
        assert titles(world.reader.open(address, **values)) == found, values
    filtered = world.reader.open(address, who=world.sam.pk)
    assert filtered.select_one(".filter summary b").get_text().startswith("1") and titles(world.reader.open(filtered.select(".views a")[1]["href"])) == ["Mine"]
    for bad in ({"who": "x"}, {"label": "x"}, {"priority": "huge"}):
        assert world.reader.visit(ROOT + address, **bad)[0].status_code == 404


def test_long_lists_say_so(world):
    rows = [Issue(project=world.inbox, workspace=world.own.workspace, name=f"Task {at}", state=State.objects.get(project=world.inbox, default=True), sequence_id=at) for at in range(1, 103)]
    Issue.objects.bulk_create(rows)
    page = world.reader.open("drafts/")
    more = page.find("a", string="Show more")
    assert len(page.select("main .drafts li")) == 100 and len(world.reader.open(more["href"]).select("main .drafts li")) == 102
    Issue.objects.filter(project=world.inbox).update(project=world.server, state=State.objects.get(project=world.server, default=True), workspace=world.server.workspace)
    page = world.reader.open(f"projects/{world.server.pk}/")
    assert len(titles(page)) == 100 and len(titles(world.reader.open(page.find("a", string="Show more")["href"]))) == 102


def test_every_link_and_picture_leads_somewhere(world):
    item = world.task("Look around", world.home, 0, text="# Plan\n- [ ] One\n- two\nthree")
    world.task("Waiting")
    details.comment(world.dana, item.id, uuid4(), "Hello")
    world.task("A part", world.home, parent_id=item.id)
    todo, seen = [ROOT, f"{ROOT}your-work/?task={item.id}", f"{ROOT}offline/", f"{ROOT}your-work/?notice=changed", f"{ROOT}your-work/?notice=<script>"], set()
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
    assert all(address.startswith("/") for address in seen) and 40 < len(seen) < 400


def screens_soup(response):
    from bs4 import BeautifulSoup
    return BeautifulSoup(response.content, "html.parser")


def test_pages_are_private_and_locked_down(world):
    response, _ = world.reader.visit(ROOT + "your-work/")
    assert "no-store" in response["Cache-Control"] and "private" in response["Cache-Control"] and response["X-Frame-Options"] == "DENY"
    assert response["Content-Security-Policy"] == ("default-src 'none'; script-src 'self'; connect-src 'self'; worker-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
                                                   "manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


# What people do

def test_finish_and_open_again(world):
    item = world.task("Buy candles", world.home, 0)
    page = world.reader.open()
    form = world.reader.tick(page, "Buy candles")
    assert world.reader.send(form)["Location"] == ROOT + "your-work/" and current(world, item).state.group == "completed"
    # The same press again, as after a lost answer, changes nothing.
    version = current(world, item).updated_at
    assert notice(world.reader.send(form)) is None and current(world, item).updated_at == version
    world.reader.send(world.reader.tick(world.reader.open(f"projects/{world.home.pk}/"), "Buy candles"))
    assert current(world, item).state.group == "backlog" and current(world, item).completed_at is None
    # A page from before that change cannot finish it by accident.
    assert notice(world.reader.send(form)) == "changed" and current(world, item).state.group == "backlog"


def test_add(world):
    page = world.reader.open(f"projects/{world.home.pk}/", add=1)
    assert page.select_one("#add").has_attr("open") and page.select_one("#add-people").get_text(strip=True) == "You and Dana can see it."
    form = page.select_one("#add form")
    label = details.label(world.sam, world.home.workspace_id, world.home.pk, "Garden")
    assert [option.get_text() for option in form.select("[name=person] option")] == ["Nobody yet", "Dana", "Sam Example"] and form.select_one("[name=person] [selected]").get_text() == "Sam Example"
    started = State.objects.get(project=world.home, group="started")
    values = {"title": "  Paint the door ", "text": "Red.\r\n- [ ] Buy paint", "priority": "high", "due": world.today.isoformat(), "state": started.pk, "person": world.dana.pk, "label": label.id, "size": "3", "draft": "0"}
    for _ in range(2):  # The same page sent twice adds one item.
        assert notice(world.reader.send(form, **values)) is None
    made = Issue.objects.get(name="Paint the door")
    assert (made.project_id, made.state_id, made.priority, made.target_date, made.estimate_point.value) == (world.home.pk, started.pk, "high", world.today, "3")
    assert list(made.issue_assignee.values_list("assignee_id", flat=True)) == [world.dana.pk] and list(made.label_issue.values_list("label_id", flat=True)) == [label.id]
    assert read_text(world.sam, made.workspace_id, made.project_id, made.pk).text == "Red.\n- [ ] Buy paint"
    assert notice(world.reader.send(form, title="   ", draft="0")) == "no_title"
    # Another project was chosen than the one the lists were made for: what belongs to the first one is left out.
    form = world.reader.open("your-work/").select_one("#add form")
    shown = form.select_one("[name=for]")["value"]
    other = next(place for place in (world.home, world.server) if str(place.pk) != shown)
    assert notice(world.reader.send(form, title="Elsewhere", project=other.pk, draft="0")) == "added"
    made = Issue.objects.get(name="Elsewhere")
    assert made.project_id == other.pk and not made.issue_assignee.exists()
    assert notice(world.reader.send(world.reader.open("your-work/").select_one("#add form"), title="Mine", draft="0")) is None and "Mine" in titles(world.reader.open())
    before = Issue.objects.count()
    for bad in ({"project": world.secret.pk}, {"project": world.inbox.pk}, {"project": "x"}, {"token": "x"}, {"priority": "huge"}, {"title": "x" * 256}, {"extra": "1"}, {"size": "99"}, {"due": "soon"}, {"state": uuid4()}, {"person": uuid4()}, {"label": uuid4()}):
        form = world.reader.open("your-work/").select_one("#add form")
        response = world.reader.send(form, **{"title": "Bad", "draft": "0", **bad})
        assert response.status_code == 404 or notice(response) == "invalid", bad
    assert Issue.objects.count() == before


def test_drafts_are_private_until_they_are_moved(world):
    form = world.reader.open("your-work/").select_one("#add form")
    assert notice(world.reader.send(form, title="Not ready", text="Rough", draft="1")) == "drafted"
    form = world.reader.open("drafts/").select_one("#add form")
    assert not form.select("select") and notice(world.reader.send(form, title="Second", draft="1")) is None
    made = Issue.objects.get(name="Not ready")
    assert made.project_id == world.inbox.pk and not made.issue_assignee.exists() and not IssueActivity.objects.filter(issue=made).exists()
    page = world.reader.open("drafts/", task=made.pk)
    assert page.select_one(".task.is-draft") and not page.select(".props, .say-it, .stage") and "Rough" in page.select_one(".task").get_text()
    for action, values in (("comment", {"token": uuid4(), "text": "x"}), ("part", {"token": uuid4(), "title": "x"}), ("link", {"kind": "related", "code": "1"})):
        assert notice(act(world, made.pk, action, **values)) == "invalid"
    asked = world.reader.send(world.reader.open("drafts/", task=made.pk, move=1).select_one("#move form"), project=world.home.pk)
    question = world.reader.open(asked["Location"]).select_one("#move")
    assert "Share this with Dana?" in question.get_text() 
    response = world.reader.send(question.form)
    made.refresh_from_db()
    assert made.project_id == world.home.pk and response["Location"] == f"{ROOT}projects/{world.home.pk}/?task={made.pk}"
    assert list(made.issue_assignee.values_list("assignee_id", flat=True)) == [world.sam.pk]
    assert "moved this here from your drafts" in world.reader.open(response["Location"]).get_text()


def act(world, item_id, action, person=None, **values):
    """Send one change the way a form would, with any fields at all."""
    token = world.reader.open("projects/").find("input", attrs={"name": "csrfmiddlewaretoken"})["value"]
    return world.reader.client.post(f"{ROOT}items/{item_id}/{action}/", {"csrfmiddlewaretoken": token, "next": ROOT + "your-work/", **values}, secure=True, HTTP_ACCEPT=HTML, HTTP_REFERER="https://testserver" + ROOT)


def fact(page, title):
    return next(prop for prop in page.select(".props details") if prop.span.get_text() == title)


def test_changing_an_item(world):
    item, address = world.task("Old name", world.home, 0, text="Intro\n\n- [ ] One\n* [x] Two\nEnd"), f"projects/{world.home.pk}/"
    started = State.objects.get(project=world.home, group="started")

    def panel():
        return world.reader.open(address, task=item.id)
    first = panel()
    response = world.reader.send(first.select_one(".stage form"), state=started.pk)
    assert notice(response) is None and f"task={item.id}" in response["Location"] and current(world, item).state_id == started.pk
    assert notice(world.reader.send(fact(first, "Priority").form, priority="low")) == "changed" and current(world, item).priority == "none"
    world.reader.send(fact(panel(), "Priority").form, priority="urgent")
    world.reader.send(fact(panel(), "Dates").form, start=(world.today - timedelta(days=2)).isoformat(), due=world.today.isoformat())
    world.reader.send(fact(panel(), "Size").form, size="8")
    world.reader.send(fact(panel(), "People").form, person=[world.sam.pk, world.dana.pk])
    world.reader.send(fact(panel(), "Labels").form, fresh=" Garden  work ")
    now = current(world, item)
    assert (now.priority, now.start_date, now.target_date, now.estimate_point.value) == ("urgent", world.today - timedelta(days=2), world.today, "8")
    assert set(now.issue_assignee.values_list("assignee_id", flat=True)) == {world.sam.pk, world.dana.pk} and Label.objects.get(project=world.home).name == "Garden work"
    page = panel()
    assert fact(page, "People").b.get_text(" ", strip=True).count("Dana") and "8 points" in page.get_text() and "Garden work" in fact(page, "Labels").b.get_text()
    world.reader.send(fact(page, "People").form, person=[])
    world.reader.send(fact(panel(), "Size").form, size="")
    world.reader.send(fact(panel(), "Labels").form, label=[], fresh="")
    now = current(world, item)
    assert not now.issue_assignee.exists() and now.estimate_point_id is None and not now.label_issue.exists()
    told = [line.get_text() for line in panel().select(".happened li p")]
    for words in ("Sam Example added this", "moved this to In Progress", "set the priority to Urgent", "set the size to 8", "gave this to Dana", "took this off Dana", "added the label Garden work", "took the size off"):
        assert any(words in line for line in told), words
    for title, bad in (("Dates", {"start": "", "due": "tomorrow"}), ("Priority", {"priority": "huge"}), ("Size", {"size": "4"}), ("People", {"person": world.provider and uuid4()}), ("Labels", {"label": uuid4(), "fresh": ""})):
        assert notice(world.reader.send(fact(panel(), title).form, **bad)) == "invalid", title
    for bad in (State.objects.filter(project=world.server).first().pk, "x"):
        assert notice(world.reader.send(panel().select_one(".stage form"), state=bad)) == "invalid"
    assert notice(world.reader.send(fact(panel(), "Dates").form, start=world.today.isoformat(), due=(world.today - timedelta(days=1)).isoformat())) == "dates"
    steps = panel().select(".step")
    assert [step.get_text().strip() for step in steps] == ["One", "Two"] and [step.button["aria-pressed"] for step in steps] == ["false", "true"]
    world.reader.send(steps[0])
    world.reader.send(panel().select(".step")[1])
    assert read_text(world.sam, item.workspace_id, item.project_id, item.id).text == "Intro\n\n- [x] One\n* [ ] Two\nEnd"
    words = world.reader.open(address, task=item.id, edit=1).select_one(".words")
    world.reader.send(words, title="New name", text="\nStarts with an empty line")
    assert current(world, item).name == "New name" and read_text(world.sam, item.workspace_id, item.project_id, item.id).text == "\nStarts with an empty line"
    # Showing it for editing and saving it unchanged keeps every character. The old words are not copied into the history.
    world.reader.send(world.reader.open(address, task=item.id, edit=1).select_one(".words"))
    assert read_text(world.sam, item.workspace_id, item.project_id, item.id).text == "\nStarts with an empty line"
    assert "changed the name from “Old name”" in panel().get_text() and not IssueActivity.objects.filter(issue_id=item.id, old_value__contains="Intro").exists()


def test_a_failed_change_leaves_no_new_label(world):
    item = world.task("Plain", world.home)
    form = fact(world.reader.open(f"projects/{world.home.pk}/", task=item.id), "Labels").form
    world.reader.send(world.reader.open(f"projects/{world.home.pk}/", task=item.id).select_one(".stage form"), state=State.objects.get(project=world.home, group="started").pk)
    assert notice(world.reader.send(form, fresh="Leftover")) == "changed" and not Label.objects.exists()
    first = details.label(world.sam, world.home.workspace_id, world.home.pk, "Garden")
    assert details.label(world.sam, world.home.workspace_id, world.home.pk, " garden ") == first
    for bad in ("", "  ", "x" * 41, "a\0b", None):
        with pytest.raises(Exception):
            details.label(world.sam, world.home.workspace_id, world.home.pk, bad)


def test_parts_of_an_item(world):
    item, address = world.task("Big thing", world.home), f"projects/{world.home.pk}/"
    form = world.reader.open(address, task=item.id).select_one(".quick")
    for _ in range(2):
        assert notice(world.reader.send(form, title="Small thing")) is None
    world.reader.send(world.reader.open(address, task=item.id).select_one(".quick"), title="Other thing")
    page = world.reader.open(address, task=item.id)
    assert titles(page) == ["Big thing"] and titles_in(page.select_one(".inner")) == ["Small thing", "Other thing"]
    world.reader.send(world.reader.tick(page, "Small thing"))
    page = world.reader.open(address, task=item.id)
    assert "1 of 2" in page.select_one(".task").get_text() and "1/2" in page.find(id="list").get_text() and "0 of 1 done" in world.reader.open("projects/").main.get_text()
    part = world.reader.open(page.select(".inner a.row")[1]["href"])
    assert part.select_one("#task-title").get_text() == "Other thing" and "Part of Big thing" in part.get_text()
    assert notice(world.reader.send(world.reader.open(address, task=item.id).select_one(".quick"), title=" ")) == "no_title"
    with pytest.raises(Exception):
        capture(world.sam, world.server.workspace_id, world.server.pk, uuid4(), "Wrong place", parent_id=item.id)


def test_comments(world):
    item, address = world.task("Talk about it", world.home), f"projects/{world.home.pk}/"
    version = current(world, item).updated_at
    form = world.reader.open(address, task=item.id).select_one(".say-it")
    for _ in range(2):
        assert notice(world.reader.send(form, text="First <b>line</b>\r\nsecond")) is None
    details.comment(world.dana, item.id, uuid4(), "From Dana")
    page = world.reader.open(address, task=item.id)
    said = page.select(".said")
    assert len(said) == 2 and "First <b>line</b>" in said[0].get_text() and said[0].select(".said br, br") and said[0].form and not said[1].form
    assert current(world, item).updated_at == version  # A comment makes nobody else's open page stale.
    other = IssueComment.objects.get(actor=world.dana)
    assert notice(world.reader.send(said[0].form, comment=other.pk)) == "gone" and IssueComment.objects.filter(pk=other.pk).exists()
    assert notice(world.reader.send(said[0].form)) is None
    gone = IssueComment.all_objects.get(actor=world.sam)
    assert gone.deleted_at and "First" not in gone.comment_html + gone.comment_stripped + Description.all_objects.get(pk=gone.description_id).description_html
    page = world.reader.open(address, task=item.id)
    assert len(page.select(".said")) == 1 and "First" not in page.get_text()
    for bad, word in (("   ", "no_words"), ("x" * 10001, "invalid")):
        assert notice(world.reader.send(page.select_one(".say-it"), text=bad)) == word
    with pytest.raises(ObjectDoesNotExist):
        details.comment(world.sam, world.task("Hidden", world.secret, person=world.dana).id, uuid4(), "Let me in")
    assert set(WorkEvent.objects.filter(item_id=item.id).values_list("kind", flat=True)) == {"item.captured", "item.edited"} and all("First" not in str(event.changed_fields) for event in WorkEvent.objects.all())


def test_links_between_items(world):
    first, second, address = world.task("First", world.home), world.task("Second", world.home), f"projects/{world.home.pk}/"
    code = lambda item: f"HOME-{current(world, item).sequence_id}"  # noqa: E731
    form = world.reader.open(address, task=first.id).select_one(".new-link form")
    assert notice(world.reader.send(form, kind="waits", code=code(second).lower())) is None
    assert f"Waits for {code(second)}" in world.reader.open(address, task=first.id).select_one(".linked").get_text() and f"Holds up {code(first)}" in world.reader.open(address, task=second.id).select_one(".linked").get_text()
    for kind, bad in (("waits", code(second)), ("holds", code(second)), ("waits", code(first)), ("waits", "HOME-999"), ("waits", "SRV-1"), ("waits", "x"), ("waits", ""), ("eats", code(second)), ("waits", "HOME-²")):
        assert notice(world.reader.send(form, kind=kind, code=bad)) == "no_link", (kind, bad)
    relation = IssueRelation.objects.get()
    assert (relation.issue_id, relation.related_issue_id, relation.relation_type) == (first.id, second.id, "blocked_by")
    other = world.task("Third", world.home)
    stranger = world.reader.open(address, task=second.id).select_one(".linked form")
    stranger["action"] = stranger["action"].replace(str(second.id), str(other.id))
    assert notice(world.reader.send(stranger)) == "gone" and IssueRelation.objects.exists()
    world.reader.send(world.reader.open(address, task=second.id).select_one(".linked form"))
    assert not IssueRelation.objects.exists() and not world.reader.open(address, task=first.id).select(".linked")
    # A link made elsewhere to something this person cannot see stays unmentioned.
    hidden = world.task("Surprise cake", world.secret, person=world.dana)
    IssueRelation.objects.create(issue_id=first.id, related_issue_id=hidden.id, project=world.home, relation_type="blocked_by")
    assert "Surprise" not in world.reader.open(address, task=first.id).get_text() and not world.reader.open(address, task=first.id).select(".linked")


def test_formatted_notes_are_shown_but_never_damaged(world):
    item = world.task("From elsewhere", world.home, 0)
    Issue.objects.filter(pk=item.id).update(description_html="<p>Bold <strong>words</strong></p>")
    page = world.reader.open("your-work/", task=item.id, edit=1)
    assert page.select_one(".words") is None and "Bold words" in page.select_one(".task-head").get_text() and "Change the words" not in page.get_text()
    response = world.reader.client.post(f"{ROOT}items/{item.id}/words/", {"csrfmiddlewaretoken": page.find("input", attrs={"name": "csrfmiddlewaretoken"})["value"], "version": read(world.sam, item.workspace_id, item.project_id, item.id).version.isoformat(),
                                        "title": "x", "text": "x", "next": ROOT + "your-work/"}, secure=True, HTTP_ACCEPT=HTML, HTTP_REFERER="https://testserver/")
    assert notice(response) == "formatted" and current(world, item).description_html.startswith("<p>Bold")


def test_moving_asks_before_anyone_else_can_see_it(world):
    item = world.task("Return the library books", world.server)
    page = world.reader.open(f"projects/{world.server.pk}/", task=item.id, move=1)
    form = page.select_one("#move form")
    assert [button.b.get_text() for button in form.find_all("button")] == ["Home repairs"]
    asked = world.reader.send(form, project=world.home.pk)
    assert current(world, item).project_id == world.server.pk
    question = world.reader.open(asked["Location"]).select_one("#move")
    text = " ".join(question.get_text(" ").split())
    assert "Share this with Dana?" in text and "Only you can see “Return the library books” now." in text and "Keep it private" in text and "task=" in question.find("a")["href"]
    world.reader.send(question.form)
    now = current(world, item)
    assert now.project_id == world.home.pk and list(IssueAssignee.objects.filter(issue=now).values_list("assignee_id", "project_id")) == [(world.sam.pk, world.home.pk)]
    assert "moved this here from Home server" in world.reader.open(f"projects/{world.home.pk}/", task=item.id).get_text()
    # Back to where fewer people are: nobody new sees it, and who cannot follow is taken off.
    world.reader.send(fact(world.reader.open(f"projects/{world.home.pk}/", task=item.id), "People").form, person=[world.sam.pk, world.dana.pk])
    assert notice(world.reader.send(world.reader.open(f"projects/{world.home.pk}/", task=item.id, move=1).select_one("#move form"), project=world.server.pk)) is None
    now = current(world, item)
    assert now.project_id == world.server.pk and list(now.issue_assignee.values_list("assignee_id", flat=True)) == [world.sam.pk]
    for bad in (world.secret.pk, world.inbox.pk, "x"):
        assert notice(world.reader.send(world.reader.open(f"projects/{world.server.pk}/", task=item.id, move=1).select_one("#move form"), project=bad)) == "invalid"
    details.comment(world.sam, item.id, uuid4(), "Said here")
    assert notice(world.reader.send(world.reader.open(f"projects/{world.server.pk}/", task=item.id, move=1).select_one("#move form"), project=world.home.pk, sure="1")) == "stays"


def test_what_people_type_stays_text(world):
    nasty = '"><script>alert(1)</script><img src=x onerror=alert(1)> {{ 7|add:7 }} {% csrf_token %}'
    item = world.task(nasty, world.home, 0, text=f"{nasty}\n- [ ] {nasty}\n# {nasty}\n- {nasty}")
    Project.objects.filter(pk=world.home.pk).update(name=nasty)
    User.objects.filter(pk=world.dana.pk).update(display_name=nasty)
    details.comment(world.dana, item.id, uuid4(), nasty)
    details.label(world.sam, world.home.workspace_id, world.home.pk, nasty[:40])
    world.task(nasty, text=nasty)
    State.objects.filter(project=world.home, group="started").update(name=nasty)
    Project.objects.filter(pk=world.home.pk).update(logo_props={"icon": {"name": nasty, "color": nasty}})
    for path, data in (("your-work/", {}), ("your-work/", {"task": item.id}), ("your-work/", {"task": item.id, "edit": 1}), ("drafts/", {}), ("projects/", {}), (f"projects/{world.home.pk}/", {}), (f"projects/{world.home.pk}/", {"as": "board"}), (f"projects/{world.home.pk}/details/", {}), (f"projects/{world.home.pk}/steps/", {}), ("your-work/", {"task": world.task("Mine").id, "move": 1, "to": world.home.pk})):
        response, page = world.reader.visit(ROOT + path, **data)
        assert response.status_code == 200 and b"<script>alert" not in response.content and b"<img src=x" not in response.content
        assert nasty in page.get_text() or any(nasty == tag.get("value") for tag in page.find_all("input"))


@pytest.mark.parametrize("address", ["https://evil.example/your-work/", "//evil.example/your-work/", "/favicon.ico", "javascript:alert(1)", "/session/sign-out/", "", "\\\\evil.example", "/nowhere/"])
def test_forms_return_only_to_works_own_screens(world, address):
    world.task("Go", world.home, 0)
    form = world.reader.tick(world.reader.open(), "Go")
    assert world.reader.send(form, next=address)["Location"] == ROOT + "your-work/"


def test_changes_need_a_fresh_token_and_the_right_method(world):
    item = world.task("Stay", world.home, 0)
    form = world.reader.tick(world.reader.open(), "Stay")
    response = world.reader.send(form, csrfmiddlewaretoken="x" * 64)
    assert response["Location"] == ROOT + "your-work/?notice=expired" and current(world, item).state.group == "backlog"
    assert "open too long" in world.reader.open(response["Location"]).get_text()
    assert world.reader.client.get(form["action"], secure=True).status_code == 405 and world.reader.client.post(ROOT + "your-work/", secure=True).status_code in (403, 405)


def test_limits_and_outages_are_explained(world, settings, monkeypatch):
    world.task("Quick", world.home, 0)
    form = world.reader.tick(world.reader.open(), "Quick")
    settings.WORK_RATE_LIMITS = {"write": (0, 60)}
    assert notice(world.reader.send(form)) == "slow"
    settings.WORK_RATE_LIMITS = {"read": (0, 60)}
    response, page = world.reader.visit(ROOT + "your-work/")
    assert response.status_code == 429 and int(response["Retry-After"]) > 0 and page.h1.get_text() == "Too many tries"
    settings.WORK_RATE_LIMITS = {}

    def down(*args, **kwargs):
        raise OperationalError("host 10.0.0.9 refused")
    monkeypatch.setattr(core, "yours", down)
    response, page = world.reader.visit(ROOT + "your-work/")
    assert response.status_code == 503 and page.h1.get_text() == "Work isn’t available right now" and b"10.0.0.9" not in response.content


# The setup guide

@pytest.fixture
def newcomer(world):
    Preference.objects.all().delete()
    return world


def step(page):
    return page.find("input", attrs={"name": "step"})["value"]


def press(reader, page, go, **changes):
    """Press one of the guide's buttons, wherever its form is on the page."""
    button = page.find("button", attrs={"name": "go", "value": go})
    form = page.find(id=button["form"]) if button.has_attr("form") else button.find_parent("form")
    fields = {"picture": "phone", "color": "green"} if form.get("id") == "about" else {}
    return reader.send(form, go=go, **{**fields, **changes})


def test_first_visit_opens_the_guide_and_it_goes_on_where_it_stopped(newcomer):
    reader, guide = newcomer.reader, ROOT + "guide/"
    assert reader.visit(ROOT)[0]["Location"] == ROOT + "your-work/" and reader.visit(ROOT + "your-work/")[0]["Location"] == guide
    page = reader.open(guide)
    assert page.h1.get_text() == "Welcome to Work, Sam" and step(page) == "1" and "Back" not in page.main.get_text() and "Every project, moving forward." in page.main.get_text()
    assert press(reader, page, "next")["Location"] == guide
    page = reader.open(guide)
    assert step(page) == "2" and press(reader, page, "back").status_code == 303 and step(reader.open(guide)) == "1"
    press(reader, reader.open(guide), "next")
    page = reader.open(guide)
    for _ in range(2):  # The same page sent twice makes one project.
        assert press(reader, page, "next", name=" Garden  plan ", key="", workspace=newcomer.home.workspace_id)["Location"] == guide
    made = Project.objects.get(name="Garden plan")
    assert (made.identifier, made.logo_props["icon"]) == ("GARD", {"name": "phone", "color": "#1FA971"})
    page = reader.open(guide)
    assert step(page) == "3" and [row.b.get_text() for row in page.select(".steps li")] == ["Backlog", "To do", "In progress", "In review", "Done"]
    press(reader, page, "back")
    page = reader.open(guide)
    assert page.select_one("[name=name]")["value"] == "Garden plan" and page.select_one("[name=picture][checked]")["value"] == "phone"
    press(reader, page, "next", name="Garden", key="gdn")
    assert Project.objects.filter(workspace=newcomer.home.workspace).count() == 2 and Project.objects.get(pk=made.pk).identifier == "GDN"
    press(reader, reader.open(guide), "next")
    page = reader.open(guide)
    assert step(page) == "4"
    for _ in range(2):
        press(reader, page, "add", title="Buy <b>seeds</b>")
    page = reader.open(guide)
    assert [row.get_text("|", strip=True) for row in page.select(".g-things li")] == ["Buy <b>seeds</b>|GDN-1"] and not page.select(".g-things b")
    assert press(reader, page, "next", title="Typed but not added")["Location"] == f"{ROOT}projects/{made.pk}/"
    assert titles(reader.open(f"projects/{made.pk}/")) == ["Buy <b>seeds</b>", "Typed but not added"] and reader.open().h1.get_text() == "Your work"


def test_guide_can_be_skipped_and_opened_again(newcomer):
    reader = newcomer.reader
    press(reader, reader.open("guide/"), "next")
    assert press(reader, reader.open("guide/"), "skip")["Location"] == ROOT + "your-work/" and reader.open()
    form = next(form for form in reader.open("settings/guide/").select("#task form") if "Open the setup guide again" in form.get_text())
    assert reader.send(form)["Location"] == ROOT + "guide/" and step(reader.open("guide/")) == "1"
    assert reader.open().h1.get_text() == "Your work"  # Opening it again never locks anyone out of Work.
    Preference.objects.update(guide_step=4, guide_project_id=uuid4())  # The project is gone by now.
    assert step(reader.open("guide/")) == "2"
    page = reader.open("guide/")
    for bad in ({"step": "9"}, {"extra": "1"}):
        assert press(reader, page, "back", **bad).status_code == 404
    assert reader.send(page.select_one(".g-steps form"), go="elsewhere").status_code == 404


def test_guide_without_a_shared_workspace_stays_private(newcomer):
    WorkspaceMember.objects.filter(member=newcomer.sam).exclude(workspace=newcomer.own.workspace).update(is_active=False)
    reader = newcomer.reader
    press(reader, reader.open("guide/"), "next")
    press(reader, reader.open("guide/"), "next", name="Alone", key="")
    made = Project.objects.get(name="Alone")
    assert made.workspace_id == newcomer.own.workspace_id and made.network == 0 and not next(place for place in core.places(newcomer.sam) if place.id == made.pk).others
    world_item = newcomer.task("Just me", made, assignees=())
    Preference.objects.update(guide_ended_at=timezone.now())
    assert titles(reader.open()) == ["Just me"] and world_item  # Nobody else could do it, so it needs no name on it.


# Making and changing a project

def test_new_project_is_for_the_people_already_in_the_workspace(world):
    kim = User.objects.create(username="kim", email="kim@example.invalid", display_name="Kim")
    WorkspaceMember.objects.create(workspace=world.home.workspace, member=kim, role=15)
    WorkspaceMember.objects.create(workspace=world.home.workspace, member=User.objects.create(username="guest", email="g@example.invalid"), role=5)
    people, spaces = User.objects.count(), Workspace.objects.count()
    form = world.reader.open("projects/new/").select_one("#about")
    values = {"name": "Website relaunch", "key": "", "picture": "globe", "color": "coral", "workspace": world.home.workspace_id}
    response = world.reader.send(form, **values)
    made = Project.objects.get(name="Website relaunch")
    assert response["Location"] == f"{ROOT}projects/{made.pk}/steps/?new=1" and made.identifier == "WEBS"
    assert dict(ProjectMember.objects.filter(project=made).values_list("member__username", "role")) == {world.sam.username: 20, "dana": 20, "kim": 15}
    assert (User.objects.count(), Workspace.objects.count()) == (people, spaces)
    assert State.objects.get(project=made, default=True).name == "To do"
    for changes, words in (({"name": "Home repairs"}, "this name already"), ({"name": "Other", "key": "HOME"}, "short name already"), ({"name": " "}, "couldn’t be saved"), ({"key": "1X"}, "couldn’t be saved"), ({"key": "A-B"}, "couldn’t be saved"), ({"picture": "skull"}, "couldn’t be saved"), ({"color": "red"}, "couldn’t be saved"), ({"workspace": world.secret.workspace_id}, "couldn’t be saved"), ({"token": "x"}, "couldn’t be saved")):
        response = world.reader.send(world.reader.open("projects/new/").select_one("#about"), **{**values, "name": "Fresh", **changes})
        assert response.status_code == 400 and words in response.content.decode(), changes
    assert BeautifulSoup(response.content, "html.parser").select_one("[name=name]")["value"] == "Fresh" and not Project.objects.filter(name="Fresh").exists()
    for name, key in (("Website relaunch", "WEBS"), ("Move to the new office", "MTTNO"), ("2027 plans", "2027"), ("Über uns", "BER"), ("日本", "")):
        from work_web.personal import suggested_key
        assert suggested_key(name) in (key, f"P{key}"), name


def test_only_people_who_lead_a_project_change_it(world):
    ProjectMember.objects.filter(project=world.home, member=world.sam).update(role=15)
    page = world.reader.open(f"projects/{world.home.pk}/")
    assert not page.select(".of-project .menu")
    for path in ("details/", "steps/"):
        assert world.reader.visit(f"{ROOT}projects/{world.home.pk}/{path}")[0].status_code == 404
    step_id = State.objects.filter(project=world.home).first().pk
    at = (world.sam, world.home.workspace_id, world.home.pk)
    for job in (lambda: projects.add_step(*at, "New"), lambda: projects.rename_step(*at, step_id, "New"), lambda: projects.remove_step(*at, step_id), lambda: projects.order_steps(*at, []), lambda: projects.change(*at, "New", "NEW", "globe", "coral")):
        with pytest.raises(PermissionDenied):
            job()


def test_name_and_picture(world):
    address = f"projects/{world.home.pk}/details/"
    item = world.task("Numbered", world.home)
    form = world.reader.open(address).select_one("#about")
    assert world.reader.send(form, name="House", key="hs", picture="building", color="sky")["Location"] == f"{ROOT}projects/{world.home.pk}/"
    page = world.reader.open(f"projects/{world.home.pk}/")
    assert page.h1.get_text() == "House" and page.select_one(".of-project .pic.c-sky") and f"HS-{current(world, item).sequence_id}" in page.main.get_text()
    Project.objects.filter(pk=world.server.pk).update(workspace=world.home.workspace)
    response = world.reader.send(world.reader.open(address).select_one("#about"), key="SRV", picture="globe", color="coral")
    assert response.status_code == 400 and "short name already" in response.content.decode()


def test_steps(world):
    place = projects.create(world.sam, uuid4(), "Website", "WEB", "globe", "coral", world.home.workspace_id)
    address = f"projects/{place.pk}/steps/"

    def names():
        return [row.b.get_text() for row in world.reader.open(address).select(".steps li")]

    def send(go, name=None, **values):
        page = world.reader.open(address)
        row = next((row for row in page.select(".steps li") if row.b.get_text() == name), None)
        form = row.form if row else page.select_one(".add-step form") if go == "add" else page.select_one("#order")
        return notice(world.reader.send(form, go=go, **values))
    page = world.reader.open(address)
    world.reader.send(page.select_one(".add-step form"), go="add", name="On hold")
    assert names() == ["Backlog", "To do", "In progress", "In review", "On hold", "Done"]
    assert send("down", "Backlog") is None and send("up", "Done") is None and names() == ["To do", "Backlog", "In progress", "In review", "Done", "On hold"]
    form = next(row for row in world.reader.open(address).select(".steps li") if row.b.get_text() == "In review").form
    assert notice(world.reader.send(form, go="rename", name="Check")) is None and "Check" in names()
    assert notice(world.reader.send(form, go="rename", name="on HOLD")) == "step_taken" and notice(world.reader.send(form, go="rename", name=" ")) == "invalid"
    ids = [row["data-step"] for row in world.reader.open(address).select(".steps li")]
    assert send("order", order=",".join(reversed(ids))) is None and names() == ["On hold", "Done", "Check", "In progress", "Backlog", "To do"]
    for bad in (ids[:-1], [*ids, ids[0]], [*ids[:-1], uuid4()], ["x"]):
        assert send("order", order=",".join(map(str, bad))) == "invalid"
    world.task("In the way", place, state_id=State.objects.get(project=place, name="Check").pk)
    assert send("remove", "Check") == "step_used" and send("remove", "Done") == "step_needed"
    assert send("remove", "To do") is None and State.objects.get(project=place, default=True).name == "Backlog" and send("remove", "Backlog") == "step_needed"
    other = State.objects.filter(project=world.server).first().pk
    for go in ("rename", "remove", "up"):
        assert notice(world.reader.send(form, go=go, step=other, name="Mine now")) in ("invalid", "step_needed")
    assert notice(world.reader.send(form, go="rename", name="Checked", **{"from": "guide"})) is None
    for at in range(20):
        world.reader.send(world.reader.open(address).select_one(".add-step form"), go="add", name=f"More {at}")
    assert len(names()) == projects.MOST_STEPS


def test_an_item_deleted_for_good_takes_its_history_along(world):
    item = world.task("Old", world.home)
    details.comment(world.sam, item.id, uuid4(), "Words")
    assert IssueActivity.objects.filter(issue_id=item.id).exists()
    Issue.objects.filter(pk=item.id).delete(soft=False)
    assert not IssueActivity.all_objects.filter(actor=world.sam).exists() and not IssueComment.all_objects.exists()
    connection.check_constraints()


# Tips

def test_tips_come_one_at_a_time_and_only_when_their_control_is_there(world):
    reader = world.reader
    Preference.objects.update(tips_on=True)

    def tip():
        found = reader.open().select_one("#tip")
        return found and (found["data-tip"], found.h2.get_text())
    assert tip() == ("1", "Something to do?")
    form = reader.open().select_one("#tip form")
    assert not reader.open("drafts/").select("#tip") and not reader.open(add=1).select("#tip") and not reader.open(task=world.task("Later").id).select("#tip")
    assert reader.send(form, go="next").status_code == 303 and tip() is None  # Nothing to tick yet, so the second tip waits.
    world.task("Water the plants", world.home, 0)
    assert tip() == ("2", "Done? Tick it.")
    reader.send(reader.open().select_one("#tip form"), go="next")
    reader.send(form, go="next")  # An older page cannot bring a tip back.
    page = reader.open()
    assert tip()[0] == "3" and [button.get_text() for button in page.select("#tip button")] == ["Done"] and page.select(".t-drafts") and page.select(".p-drafts a")
    reader.send(page.select_one("#tip form"), go="next")
    assert tip() is None
    again = next(form for form in reader.open("settings/guide/").select("#task form") if "Show the tips again" in form.get_text())
    assert reader.send(again)["Location"] == ROOT + "your-work/" and tip()[0] == "1"
    reader.send(reader.open().select_one("#tip form"), go="off")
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
    number = current(world, done).sequence_id
    assert titles(world.reader.open("search/", q=f"home-{number}")) == ["Choose a PAINT color"] and titles(world.reader.open("search/", q="DANA-1")) == titles(world.reader.open("search/", q="SURP-1")) == []
    for words, found in (("white door", []), ("brushes RECEIPT", ["Return the brushes"]), ("<old>", ["Return the brushes"]), ("paint &", ["Return the brushes"]), ("%", []), ("_", []), ("\\", [])):
        assert titles(world.reader.open("search/", q=words)) == found, words
    form = world.reader.open("drafts/", task=world.task("Notes that change", text="old words").id, edit=1).select_one("form.words")
    world.reader.send(form, text="new & better words")
    assert titles(world.reader.open("search/", q="better &")) == ["Notes that change"] and titles(world.reader.open("search/", q="old words")) == []
    assert titles(world.reader.open("search/", q="paint", task=done.id)) and world.reader.visit(ROOT + "search/", find="everything")[0].status_code == 404
    assert len(world.reader.open("search/", q="a" * 500).find("input", attrs={"name": "q"})["value"]) == 100


def test_search_lists_and_adding_what_was_not_found(world):
    plain = world.task("No day yet")
    world.task("Free", world.home, 1, assignees=())
    world.task("Taken", world.home, 1)
    old, new = world.task("Finished long ago"), world.task("Finished today")
    for item in (old, new):
        core.finish(world.sam, world.own.workspace_id, world.inbox.pk, item.id, expected_version=item.version)
    Issue.objects.filter(pk=old.id).update(completed_at=timezone.now() - timedelta(days=8))
    page = world.reader.open("search/")
    assert [link.span.get_text() for link in page.select("main .picks a")] == ["Finished this week", "Without a date", "Nobody has it"]
    assert [titles(world.reader.open(link["href"])) for link in page.select("main .picks a")] == [["Finished today"], ["No day yet"], ["Free"]]
    page = world.reader.open("search/", q="Buy <candles>")
    assert page.select_one(".quiet h2").get_text() == "Nothing found" and "“Buy <candles>”" in page.get_text()
    page = world.reader.open(page.select_one(".quiet a")["href"])
    assert page.select_one("#add .title")["value"] == "Buy <candles>" and page.dialog.has_attr("open")
    assert "added" == notice(world.reader.send(page.dialog.form, draft="0")) and "Buy <candles>" in titles(world.reader.open())
    assert plain


def test_marked_pieces_keep_the_text_exactly():
    for text, words in (("Straße und STRASSE", ("strasse",)), ("İstanbul paint", ("paint",)), ("aaaa", ("aa", "a")), ("", ("a",)), ("abcabc", ("bc", "ca"))):
        pieces = core._marked(text, words)
        assert "".join(piece for piece, _ in pieces) == text and all(piece for piece, _ in pieces)


# Settings

def test_every_part_of_the_settings_opens(world):
    from work_web.personal import SECTIONS
    page = world.reader.open("settings/")
    assert [row.get_text() for row in page.select("main .sets a > span, main .sets button > span")] == ["Time zone", "Look", "AI", "Screenshots", "Setup guide and tips", "GoreeCloud Labs", "Support", "Sign out"]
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
    page = world.reader.open("your-work/")
    assert page.html["data-gc-theme"] == "auto" and not page.html.has_attr("data-solid") and len(page.select("meta[name=theme-color]")) == 2
    response = choose(world, "look", theme="dark", glass="1")
    cookie = response.cookies["work_look"]
    assert cookie.value == "dark.10" and cookie["secure"] and cookie["samesite"] == "Lax"
    page = world.reader.open("your-work/")
    assert page.html["data-gc-theme"] == "dark" and page.html.has_attr("data-still") and not page.html.has_attr("data-solid") and len(page.select("meta[name=theme-color]")) == 1
    for value in ('dark"><script>', "dark", "purple.11", "dark.1", "dark.111", ""):
        world.reader.client.cookies["work_look"] = value
        assert world.reader.open("your-work/").html["data-gc-theme"] == "auto"
    assert choose(world, "look", theme="<x>").cookies["work_look"].value == "auto.00"


def test_choices_are_saved_for_one_person(world):
    other = Preference.objects.create(user=world.dana)
    assert choose(world, "time-zone", follow="fixed", time_zone="Asia/Tokyo").status_code == 303
    page = world.reader.open("your-work/")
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
    world.task("Private thought", world.home, 0)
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
    world.task("Private thought", world.home, 0)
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
    people = [details.Who(uuid4(), name) for name in ("Ann Lee", "B", "C")]
    assert screens.audience(()) == "Only you" and screens.audience(people[:1]) == "You and Ann Lee" and screens.audience(people[:2]) == "You and 2 others"
    assert screens.names(people) == "Ann Lee and 2 others" and screens.initials("Ann Lee Poe") == "AL" and screens.initials(" ") == "?" and pages.TYPES[".js"].startswith("text/javascript")


def test_nothing_in_work_is_about_family(world):
    """Work is for projects. Personal and family tasks have products of their own."""
    import re as find
    from pathlib import Path
    root = Path(screens.__file__).parent
    for path in [*root.glob("*.py"), *root.glob("templates/*"), root / "assets/work.js", root / "assets/screens.css", root.parent / "work_core/screens.py", root.parent / "work_core/preferences.py"]:
        assert not find.search(r"family(?!:)|dentist|entire life", path.read_text().casefold()), path.name
    assert "Every project, moving forward." in Reader().client.get(ROOT + "sign-in/", secure=True).content.decode()
    assert Reader().client.get(ROOT + "work.webmanifest", secure=True).json()["description"] == "Every project, moving forward."


# Cycles, modules and views

@pytest.fixture
def planned(world):
    """Two cycles, the first one running now, with three items: one done yesterday, one late, one without a date."""
    day, home = world.today, world.home
    first = plans.save_cycle(world.sam, home.pk, "Cycle 1", day - timedelta(days=4), day + timedelta(days=5))
    second = plans.save_cycle(world.sam, home.pk, "Cycle 2", day + timedelta(days=6), day + timedelta(days=12))
    done, late, free = world.task("Paint the door", home), world.task("Fix the lamp", home, -1), world.task("Oil the gate", home, assignees=[world.dana.pk])
    for item in (done, late, free):
        plans.set_cycle(world.sam, item.id, first)
    core.finish(world.sam, home.workspace_id, home.pk, done.id, expected_version=done.version)
    Issue.objects.filter(pk=done.id).update(completed_at=timezone.now() - timedelta(days=1))
    return SimpleNamespace(first=first, second=second, done=done, late=late, free=free, url=f"projects/{home.pk}/")


def test_a_cycle_shows_what_is_in_it_and_how_it_goes(world, planned):
    world.task("Not in a cycle", world.home)
    page = world.reader.open(planned.url + "cycles/")
    assert page.select_one(".plan-head h2").get_text() == "Cycle 1" and "1 of 3 done, 5 days left." in page.select_one(".plan-head p").get_text()
    assert set(titles_in(page.select_one(".plan-list"))) == {"Paint the door", "Fix the lamp", "Oil the gate"}
    assert titles_in(page.select_one(".plan-list .phone")) == ["Fix the lamp"] and not page.select(".over")
    assert page.select_one(".burn")["aria-label"].startswith("3 items at the start, 2 open today") and page.select_one(".b-now").get_text() == "2 open"
    assert [" ".join(row.get_text(" ").split()) for row in page.select(".team li")] == ["SE Sam Example Sam 1 of 2 done", "D Dana Dana 0 of 1 done"]
    assert plans.open_by_day(world.sam, world.home.pk, planned.first, world.today, "America/Chicago") == (3, (3, 3, 3, 2, 2))
    later = world.reader.open(planned.url + f"cycles/{planned.second}/")
    assert "Nothing in it yet, starts in 6 days." in later.get_text() and not later.select(".burn")
    # The engine's own list stays as it was, and a part shows up where it was put.
    part = capture(world.sam, world.home.workspace_id, world.home.pk, uuid4(), "Buy the oil", parent_id=planned.free.id)
    plans.set_cycle(world.sam, part.id, planned.first)
    assert "Buy the oil" in titles(world.reader.open(planned.url + "cycles/")) and "Buy the oil" not in titles(world.reader.open(planned.url, **{"as": "list"}))


def test_days_of_a_cycle_follow_the_persons_own_clock(world, planned):
    """Done at 11 at night in Chicago is the next day in UTC, and still counts for that evening."""
    at = datetime.combine(world.today - timedelta(days=2), datetime.min.time(), ZoneInfo("America/Chicago")).replace(hour=23)
    Issue.objects.filter(pk=planned.done.id).update(completed_at=at)
    assert plans.open_by_day(world.sam, world.home.pk, planned.first, world.today, "America/Chicago")[1] == (3, 3, 2, 2, 2)
    assert plans.open_by_day(world.sam, world.home.pk, planned.first, world.today, "UTC")[1][:4] == (3, 3, 3, 2)


def test_making_changing_and_removing_a_cycle(world):
    url, day = f"projects/{world.home.pk}/cycles/", world.today
    assert "No cycles yet" in world.reader.open(url).get_text()
    form = world.reader.open(url, new=1).select_one("#plan form")
    assert form.select_one("[name=name]")["value"] == "Cycle 1" and form.select_one("[name=start]")["value"] == day.isoformat()
    made = world.reader.send(form)
    assert notice(made) is None and world.reader.open(made["Location"]).select_one(".plan-head h2").get_text() == "Cycle 1"
    following = world.reader.open(url, new=1).select_one("#plan form")
    assert following.select_one("[name=name]")["value"] == "Cycle 2" and following.select_one("[name=start]")["value"] == (day + timedelta(days=14)).isoformat()
    assert notice(world.reader.send(following, start=day.isoformat())) == "overlap"
    for bad in ({"name": " "}, {"end": (day - timedelta(days=1)).isoformat()}, {"start": "soon"}, {"end": (day + timedelta(days=900)).isoformat()}):
        assert notice(world.reader.send(following, **bad)) == "cycle_days"
    item = world.task("Stays", world.home)
    plans.set_cycle(world.sam, item.id, plans.cycles(world.sam, world.home.pk, day)[0].id)
    sheet = world.reader.open(made["Location"], edit=1).select("#plan form")
    assert notice(world.reader.send(sheet[0], name="First weeks")) is None and "First weeks" in world.reader.open(url).get_text()
    assert notice(world.reader.send(sheet[1])) is None and "No cycles yet" in world.reader.open(url).get_text()
    assert "Stays" in titles(world.reader.open(f"projects/{world.home.pk}/", **{"as": "list"})) and plans.planned(world.sam, item.id)[0] is None
    assert not CycleIssue.objects.filter(issue_id=item.id).exists(), "nothing invisible holds the item in this project"


def test_what_is_open_when_a_cycle_is_over_goes_where_the_person_says(world, planned):
    day = world.today
    plans.save_cycle(world.sam, world.home.pk, "Cycle 1", day - timedelta(days=9), day - timedelta(days=1), planned.first)
    url = planned.url + f"cycles/{planned.first}/"
    form = world.reader.open(url).select_one(".over")
    assert "2 items are still open" in form.get_text() and [button.get_text() for button in form.find_all("button")] == ["To Cycle 2", "Out of the cycle"]
    assert notice(world.reader.send(form, to=planned.second)) is None
    page = world.reader.open(url)
    assert titles_in(page.select_one(".plan-list")) == ["Paint the door"] and not page.select(".over")
    assert set(titles(world.reader.open(planned.url + f"cycles/{planned.second}/"))) == {"Fix the lamp", "Oil the gate"}
    assert plans.close_cycle(world.sam, world.home.pk, planned.second) == 2 and plans.planned(world.sam, planned.late.id)[0] is None
    assert "Cycle 1 is over" not in world.reader.open(url).get_text()


def test_an_item_is_in_one_cycle_and_in_any_number_of_modules(world, planned):
    url = planned.url
    launch, content = (plans.save_module(world.sam, world.home.pk, name) for name in ("Launch", "Content"))
    panel = world.reader.open(url, task=planned.late.id)
    choose = next(form for form in panel.select("#task form") if form["action"].endswith("/cycle/"))
    assert choose.select_one("[aria-current]").get_text().startswith("Cycle 1")
    for _ in range(2):  # Sent twice, told once.
        assert notice(world.reader.send(choose, cycle=planned.second)) is None
    assert plans.planned(world.sam, planned.late.id)[0] == planned.second and CycleIssue.objects.filter(issue_id=planned.late.id).count() == 1
    pick = next(form for form in panel.select("#task form") if form["action"].endswith("/modules/"))
    world.reader.send(pick, module=[launch, content])
    assert plans.planned(world.sam, planned.late.id)[1] == {launch, content}
    world.reader.send(pick, module=[content])
    assert plans.planned(world.sam, planned.late.id)[1] == {content}
    said = world.reader.open(url, task=planned.late.id).select_one(".happened").get_text()
    for words in ("put this in Cycle 2", "added this to the module Launch", "took this out of the module Launch"):
        assert said.count(words) == 1
    assert current(world, planned.late).updated_at == planned.late.version, "a plan does not make anyone's open page stale"
    # It cannot leave the project while something of this project holds on to it.
    move = world.reader.open(url, task=planned.late.id, move=1).select_one("#move form")
    assert notice(world.reader.send(move, project=world.server.pk)) == "stays"


def test_modules(world, planned):
    url = planned.url + "modules/"
    assert "No modules yet" in world.reader.open(url).get_text()
    form = world.reader.open(url, new=1).select_one("#plan form")
    assert notice(world.reader.send(form, name="Launch pages", text="What people see first.", lead=world.dana.pk, due=(world.today - timedelta(days=1)).isoformat())) is None
    assert notice(world.reader.send(form, name="launch PAGES")) == "name_used"
    for bad in ({"name": ""}, {"name": "x", "lead": uuid4()}, {"name": "x", "due": "never"}):
        assert notice(world.reader.send(form, **bad)) == "invalid"
    module = plans.modules(world.sam, world.home.pk)[0]
    for item in (planned.done, planned.late):
        plans.set_modules(world.sam, item.id, [module.id])
    card = world.reader.open(url).select_one(".modules a")
    assert "1 of 2 done" in card.get_text() and card.select_one(".late").get_text().startswith("Due Yesterday") and "Dana" in card.get_text()
    page = world.reader.open(card["href"])
    assert set(titles(page)) == {"Paint the door", "Fix the lamp"}
    add = page.select_one("#add form")
    assert notice(world.reader.send(add, title="Choose a color")) is None, "an item made here belongs here"
    assert "Choose a color" in titles(world.reader.open(card["href"]))
    sheet = world.reader.open(card["href"], edit=1).select("#plan form")
    assert sheet[0].select_one("[name=lead] [selected]").get_text() == "Dana" and notice(world.reader.send(sheet[1])) is None
    assert "No modules yet" in world.reader.open(url).get_text() and current(world, planned.late).deleted_at is None


def test_a_new_item_on_the_page_of_a_cycle_is_in_it(world, planned):
    form = world.reader.open(planned.url + "cycles/").select_one("#add form")
    assert notice(world.reader.send(form, title="Sand the floor")) is None
    assert "Sand the floor" in titles(world.reader.open(planned.url + "cycles/"))
    # Another project was chosen in the sheet: the cycle of this one means nothing there.
    assert notice(world.reader.send(form, title="Back up the photos", project=world.server.pk, token=uuid4())) == "added"
    # A cycle that is gone stops the whole thing, so nothing ends up in the wrong place.
    plans.remove_cycle(world.sam, world.home.pk, planned.first)
    assert notice(world.reader.send(form, title="Lost", token=uuid4())) == "invalid" and not Issue.objects.filter(name="Lost").exists()


def test_views_keep_a_filter_and_private_ones_stay_private(world, planned):
    url = planned.url + "views/"
    label = details.label(world.sam, world.home.workspace_id, world.home.pk, "Garden")
    filtered = world.reader.open(planned.url, due="late", **{"as": "list"})
    assert titles(filtered) == ["Fix the lamp"]
    form = world.reader.open(filtered.find("a", string="Keep this as a view")["href"]).select_one("#plan form")
    assert form.select_one("[name=due] [selected]")["value"] == "late"
    assert notice(world.reader.send(form, name="Late")) is None and notice(world.reader.send(form, name="late")) == "name_used"
    fresh = world.reader.open(url, new=1).select_one("#plan form")
    assert notice(world.reader.send(fresh, name="Everything")) == "no_filter" and notice(world.reader.send(fresh, name="Odd", label=uuid4())) == "invalid"
    assert notice(world.reader.send(fresh, name="Mine", who="me", open="1", private="1")) is None and notice(world.reader.send(fresh, name="Garden", label=label.id)) is None
    page = world.reader.open(url)
    assert {row.b.get_text(): (row.small.get_text(), row.em.get_text()) for row in page.select(".kept a")} == {
        "Late": ("Due before today", "1 item"), "Garden": ("Label Garden", "0 items"), "Mine": ("Yours, not done", "1 item")}
    assert titles(world.reader.open(next(row for row in page.select(".kept a") if row.b.get_text() == "Mine")["href"])) == ["Fix the lamp"]
    assert {view.name for view in plans.views(world.dana, world.home.pk)} == {"Late", "Garden"}, "nobody sees another person's own view"
    mine = next(view for view in plans.views(world.sam, world.home.pk) if view.private)
    with pytest.raises(ObjectDoesNotExist):
        plans.remove_view(world.dana, world.home.pk, mine.id)
    assert plans.save_view(world.dana, world.home.pk, "Mine", {"who": "me"}), "and its name is not given away"
    world.reader.send(next(form for form in page.select(".kept form") if "Late" in form.button["aria-label"]))
    assert "Late" not in [row.b.get_text() for row in world.reader.open(url).select(".kept a")]


@pytest.mark.parametrize("values", [{"stage": "x"}, {"due": "never"}, {"open": "2"}, {"who": "them"}])
def test_an_unknown_filter_is_refused(world, values):
    assert world.reader.visit(f"/projects/{world.home.pk}/", **values)[0].status_code == 404


def test_filter_by_step_and_date(world):
    page = world.reader.open(f"projects/{world.home.pk}/", **{"as": "list"})
    for title, days in (("Late", -1), ("Soon", 6), ("Far", 7), ("Never", None)):
        world.task(title, world.home, days)
    steps = {option.get_text(): option["value"] for option in page.select("[name=stage] option")}
    url = f"projects/{world.home.pk}/"
    for values, found in (({"due": "week"}, ["Soon"]), ({"due": "none"}, ["Never"]), ({"due": "late"}, ["Late"]), ({"stage": steps["In Progress"]}, []), ({"stage": steps["Backlog"], "due": "late"}, ["Late"])):
        assert titles(world.reader.open(url, **{"as": "list"}, **values)) == found, values


def test_plans_of_others_look_like_nothing(world, planned):
    day, secret = world.today, world.secret
    cycle, module = plans.save_cycle(world.dana, secret.pk, "Balloons", day, day), plans.save_module(world.dana, secret.pk, "Cake")
    view = plans.save_view(world.dana, secret.pk, "Party", {"who": "me"})
    hidden = world.task("Guest list", secret, person=world.dana)
    for path in (f"projects/{secret.pk}/cycles/", f"projects/{secret.pk}/cycles/{cycle}/", f"projects/{secret.pk}/modules/", f"projects/{secret.pk}/views/", f"{planned.url}cycles/{cycle}/", f"{planned.url}modules/{module}/", f"projects/{world.inbox.pk}/cycles/"):
        assert world.reader.visit(ROOT + path)[0].status_code == 404, path
    form = world.reader.open(planned.url + "cycles/", new=1).select_one("#plan form")
    for values in ({"go": "uncycle", "id": cycle}, {"go": "unmodule", "id": module}, {"go": "unview", "id": view}, {"go": "close", "id": cycle}, {"go": "close", "id": planned.first, "to": cycle}, {"id": cycle}):
        assert notice(world.reader.send(form, **values)) == "gone", values
    for change in (lambda: plans.set_cycle(world.sam, hidden.id, planned.first), lambda: plans.set_cycle(world.sam, planned.late.id, cycle), lambda: plans.set_modules(world.sam, planned.late.id, [module]), lambda: plans.save_cycle(world.sam, secret.pk, "x", day, day)):
        with pytest.raises(ObjectDoesNotExist):
            change()
    assert {row.name for row in plans.cycles(world.dana, secret.pk, day)} == {"Balloons"} and plans.planned(world.sam, planned.late.id) == (planned.first, set())


def test_someone_who_can_only_look_plans_nothing(world, planned):
    ProjectMember.objects.filter(project=world.home, member=world.sam).update(role=5)
    with pytest.raises(ObjectDoesNotExist):
        plans.remove_cycle(world.sam, world.home.pk, planned.first)
    assert world.reader.visit(f"/{planned.url}cycles/")[0].status_code == 404
