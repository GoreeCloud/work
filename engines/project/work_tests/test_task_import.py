# SPDX-License-Identifier: AGPL-3.0-only
"""Import invented Markdown tasks written in the styles the real folder uses."""
import json
from datetime import date
from io import StringIO
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from plane.db.models import Issue, IssueSequence, Project, State, User, Workspace, WorkspaceMember
from work_core.personal import ensure_personal_space
from work_core.service import agenda, capture, edit, inbox_page
from work_core.task_files import TaskFilesError, read_folder
from work_core.task_import import TaskImportError, compare, import_plan
from work_core.text import from_body, to_body
from work_ledger.models import ImportedRecord, WorkEvent

ALPHA = {
    "INDEX.md": "# Alpha\nLast issued ID: ALP-009.\n\n- [ALP-001 — Label style](ALP-001-label.md)\n"
                "- [ALP-002 — Prose style](ALP-002-prose.md)\n- [ALP-003 — Slug heading](ALP-003-slug-heading.md): blocked, Low\n"
                "- [ALP-005 — Bars](ALP-005-bars.md) — Critical; ready.\n",
    "ALP-001-label.md": "# ALP-001 — Label style\nOwner: Someone\nStatus: in progress. Waiting: for parts\nPriority: High\n"
                        "Deadline: 2026-12-31\n\n## Progress\nStatus: completed\n",
    "ALP-002-prose.md": "# Alpha — Alp 002 Prose\n| Field | Value |\n| --- | --- |\n| Status | Planning baseline; nothing built |\n\n"
                        "ID ALP-002. Owner: x. Status: planned (later). Priority: Critical. No deadline.\n",
    "ALP-003-slug-heading.md": "# Alpha — ALP-003-slug-heading\n| Status | Founder-directed plan |\n",
    "ALP-005-bars.md": "# ALP-005 — Bars\nID ALP-005 | Owner me | Status ready | Priority Critical | Deadline: Not assigned\n",
}
BETA = {
    "INDEX.md": "# Beta\n| Last issued ID | BET-002 |\n\n| ID | Status | Priority | Task |\n| --- | --- | --- | --- |\n"
                "| BET-002 | in-progress | Normal | [Table style](BET-002-table.md) |\n",
    "BET-002-table.md": "# BET-002 — Table <script>alert(1)</script> & \"quotes\"\r\n| **Status** | in-progress |\r\n"
                        "| Priority | High |\r\n| Deadline | None |\r\n\r\n&amp; é 🎁 </pre><b>tail\r\n",
}


def write(root, files):
    for name, content in files.items():
        if isinstance(content, dict):
            write(root / name, content)
        else:
            root.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(content.encode())
    return root


@pytest.fixture
def folder(tmp_path):
    return write(tmp_path / "tasks", {"README.md": "# Rules\n", "Alpha": ALPHA, "GoreeCloud Beta": BETA})


# Reading

def test_every_style_is_read_as_labelled(folder):
    plan = read_folder(folder)
    assert plan.problems == []
    assert [(task.id, task.status, task.priority, task.due, task.title) for task in plan.tasks] == [
        ("ALP-001", "in-progress", "High", date(2026, 12, 31), "Label style"),
        ("ALP-002", "planned", "Critical", None, "Prose style"),
        ("ALP-003", "blocked", "Low", None, "Slug heading"),
        ("ALP-005", "ready", "Critical", None, "Bars"),
        ("BET-002", "in-progress", "High", None, 'Table <script>alert(1)</script> & "quotes"')]
    assert [(project.prefix, project.last_issued) for project in plan.projects] == [("ALP", 9), ("BET", 2)]
    assert plan.notes == ["ALP-003: status blocked comes from the index", "ALP-003: priority Low comes from the index",
                          "BET-002: priority is High in its header but Normal in the index",
                          "README.md: rules for the folder, not a task; not imported"]


@pytest.mark.parametrize("text,problem", [
    ("# ALP-001 — A\nStatus: Active\nPriority: High\n", "no recognized status"),
    ("# ALP-001 — A\nStatus: Open; checking in progress, live use blocked\nPriority: High\n", "no recognized status"),
    ("# ALP-001 — A\n| Status | blocked |\nStatus: ready\nPriority: High\n", "status is stated as blocked and ready in its header"),
    ("# ALP-001 — A\nStatus: ready\nPriority: High. Priority: Low\n", "priority is stated as High and Low in its header"),
    ("# ALP-001 — A\nStatus: ready\nPriority: High\nDeadline: next week\n", "deadline not understood"),
    ("# ALP-001 — A\nStatus: ready\nPriority: High\nDeadline: 2026-02-31\n", "deadline not understood"),
    (f"# ALP-001 — {'x' * 256}\nStatus: ready\nPriority: High\n", "title is longer than 255 characters")])
def test_unclear_files_become_problems_not_guesses(folder, text, problem):
    (folder / "Alpha/ALP-001-label.md").write_text(text)
    assert read_folder(folder).problems == [f"ALP-001: {problem}"]


def test_a_file_missing_from_its_index_is_still_read(folder):
    (folder / "Alpha/ALP-007-later.md").write_text("# ALP-007 — Later\n\n## Record\nStatus: ready\nPriority: Low\n")
    plan = read_folder(folder)
    assert plan.problems == [] and (plan.tasks[4].status, plan.tasks[4].priority) == ("ready", "Low")
    assert plan.notes[2:5] == ["ALP-007: has no line of its own in the index",
                               "ALP-007: status ready comes from the only label in the file",
                               "ALP-007: priority Low comes from the only label in the file"]


def test_a_decision_settles_an_unclear_file(folder):
    (folder / "Alpha/ALP-001-label.md").write_text("# ALP-001 — A\nStatus: Active\n")
    plan = read_folder(folder, {"ALP-001": {"status": "blocked"}})
    assert plan.problems == [] and (plan.tasks[0].status, plan.tasks[0].priority) == ("blocked", "Normal")
    assert "ALP-001: status blocked by decision" in plan.notes
    assert "ALP-001: no priority stated; using Normal" in plan.notes
    for bad in ({"ALP-404": {"status": "ready"}}, {"ALP-001": {"status": "Active"}}, {"ALP-001": {}}, {"ALP-001": {"title": "x"}}, []):
        with pytest.raises(TaskFilesError):
            read_folder(folder, bad)


def test_numbering_problems_are_reported(folder):
    (folder / "GoreeCloud Beta/BET-003-new.md").write_text("# BET-003 — New\nStatus: ready\n")
    write(folder / "Gamma", {**BETA, "INDEX.md": BETA["INDEX.md"]})
    problems = read_folder(folder).problems
    assert "GoreeCloud Beta: BET-003 is newer than the last issued ID" in problems
    assert "BET: ID prefix used more than once" in problems and "BET-002: task ID used more than once" in problems
    (folder / "Alpha/INDEX.md").write_text("# Alpha\n")
    assert "Alpha: needs one ID prefix and one last issued ID" in read_folder(folder).problems
    (folder / "Alpha/INDEX.md").write_text("Last issued ID: OTHER-009\n")
    assert "Alpha: needs one ID prefix and one last issued ID" in read_folder(folder).problems


def test_remarks_in_brackets_are_not_values(folder):
    (folder / "Alpha/ALP-003-slug-heading.md").write_text("# ALP-003 — Slug\n")
    index = folder / "Alpha/INDEX.md"
    index.write_text(index.read_text().replace(": blocked, Low", ": blocked (then; ready), Low"))
    assert read_folder(folder).tasks[2].status == "blocked"


@pytest.mark.parametrize("name,content", [
    ("Alpha/notes.txt", b"x"), ("stray.md", b"x"), ("Alpha/ALP-006-bad.md", b"\xff"), ("Alpha/ALP-006-null.md", b"a\0b"),
    ("Empty/x.md", b"x")])
def test_unexpected_files_stop_the_read(folder, name, content):
    (folder / name).parent.mkdir(exist_ok=True)
    (folder / name).write_bytes(content)
    with pytest.raises(TaskFilesError):
        read_folder(folder)


def test_links_out_of_the_folder_are_refused(folder, tmp_path):
    (tmp_path / "secret").write_text("private")
    (folder / "Alpha/ALP-006-link.md").symlink_to(tmp_path / "secret")
    with pytest.raises(TaskFilesError, match="not an ordinary file"):
        read_folder(folder)


# Importing

def test_compare_notices_a_changed_status(team, folder):
    import_plan(*team, read_folder(folder))
    row = item("ALP-001")
    Issue.objects.filter(pk=row.pk).update(state=State.objects.get(project=row.project, name="Done"))
    assert compare(*team, read_folder(folder)) == ["ALP-001: different status"]


@pytest.fixture
def team(settings, db):
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = True
    owner = User.objects.create(username="owner", email="owner@example.invalid")
    workspace = Workspace.objects.create(name="Family", slug="import", owner=owner)
    WorkspaceMember.objects.create(workspace=workspace, member=owner, role=20)
    return owner, workspace.pk


def item(task_id):
    return Issue.objects.get(external_id=task_id)


def test_import_keeps_numbers_text_and_privacy(team, folder):
    before = {path: path.read_bytes() for path in folder.rglob("*.md")}
    plan = read_folder(folder)
    result = import_plan(*team, plan)
    assert len(result.created) == 7 and not (result.updated or result.unchanged or result.kept or result.missing)
    assert compare(*team, plan) == [] and {path: path.read_bytes() for path in folder.rglob("*.md")} == before
    rows = Issue.objects.order_by("project__identifier", "sequence_id").values_list(
        "project__identifier", "sequence_id", "state__name", "state__group", "priority")
    assert list(rows) == [("ALP", 1, "In Progress", "started", "high"), ("ALP", 2, "Backlog", "backlog", "urgent"),
                          ("ALP", 3, "Blocked", "unstarted", "low"), ("ALP", 5, "Todo", "unstarted", "urgent"),
                          ("BET", 2, "In Progress", "started", "high")]
    row = item("BET-002")
    assert from_body(row.description_html).encode() == before[folder / "GoreeCloud Beta/BET-002-table.md"]
    assert "<script" not in row.description_html and "<b>" not in row.description_html
    alpha = Project.objects.get(identifier="ALP")
    assert alpha.network == 0 and alpha.description == ALPHA["INDEX.md"] and alpha.name == "Alpha"
    # Finished numbers stay spent: the next new item is 10, not 4 or 6.
    new = capture(*team, alpha.pk, uuid4(), "New")
    assert Issue.objects.get(pk=new.id).sequence_id == 10
    assert set(WorkEvent.objects.values_list("kind", flat=True)) == {"item.imported", "item.captured"}
    assert "alert" not in str(list(WorkEvent.objects.values())) + str(list(ImportedRecord.objects.values()))
    assert agenda(*team, timezone_name="UTC", horizon_days=90).truncated == ()
    other = User.objects.create(username="other", email="other@example.invalid")
    WorkspaceMember.objects.create(workspace_id=team[1], member=other, role=20)
    with pytest.raises(PermissionDenied):
        inbox_page(other, team[1], alpha.pk)


def test_repeating_an_import_changes_only_what_changed(team, folder):
    import_plan(*team, read_folder(folder))
    versions = dict(Issue.objects.values_list("external_id", "updated_at"))
    again = import_plan(*team, read_folder(folder))
    assert len(again.unchanged) == 7 and not (again.created or again.updated)
    assert dict(Issue.objects.values_list("external_id", "updated_at")) == versions
    write(folder, {"Alpha": {
        "INDEX.md": ALPHA["INDEX.md"].replace("ALP-009", "ALP-010"),
        "ALP-001-label.md": ALPHA["ALP-001-label.md"].replace("Status: in progress", "Status: blocked"),
        "ALP-010-new.md": "# ALP-010 — New task\nStatus: ready\nPriority: Low\n"}})
    (folder / "Alpha/ALP-005-bars.md").unlink()
    result = import_plan(*team, read_folder(folder))
    assert (result.created, result.updated) == (["ALP-010"], ["Alpha/INDEX.md", "ALP-001"])
    assert result.missing == ["Alpha/ALP-005-bars.md"] and item("ALP-005").state.name == "Todo"
    assert item("ALP-001").state.name == "Blocked" and item("ALP-010").sequence_id == 10
    event = WorkEvent.objects.order_by("-id").filter(kind="item.edited").get()
    assert event.changed_fields == ["state", "text"] and event.prior_version == versions["ALP-001"]


def test_changes_made_in_work_are_never_overwritten(team, folder):
    import_plan(*team, read_folder(folder))
    row = item("ALP-001")
    edit(*team, row.project_id, row.pk, expected_version=row.updated_at, title="Renamed in Work")
    Issue.objects.filter(external_id="ALP-002").delete(soft=False)
    for name in ("ALP-001-label.md", "ALP-002-prose.md"):
        path = folder / "Alpha" / name
        path.write_text(path.read_text() + "more\n")
    result = import_plan(*team, read_folder(folder))
    assert result.kept == ["ALP-001", "ALP-002"] and not result.updated and item("ALP-001").name == "Renamed in Work"
    assert not Issue.objects.filter(external_id="ALP-002").exists()
    assert compare(*team, read_folder(folder)) == ["ALP-001: different title, text", "ALP-002: not in its project"]


def test_any_problem_undoes_the_whole_import(team, folder, monkeypatch):
    (folder / "GoreeCloud Beta/BET-002-table.md").write_text("# BET-002 — X\nStatus: Active\n")
    (folder / "GoreeCloud Beta/INDEX.md").write_text("Last issued ID: BET-002\n")
    with pytest.raises(TaskImportError, match="BET-002: no recognized status"):
        import_plan(*team, read_folder(folder))
    plan = read_folder(folder, {"BET-002": {"status": "ready"}})
    monkeypatch.setattr("work_core.task_import.to_body", lambda text: to_body(text[:-1]))
    with pytest.raises(TaskImportError, match="ALP-001: different text"):
        import_plan(*team, plan)
    monkeypatch.undo()
    Project.objects.create(name="Taken", identifier="BET", workspace_id=team[1])
    with pytest.raises(TaskImportError, match="already has a project with prefix BET"):
        import_plan(*team, plan)
    assert not Issue.objects.exists() and not ImportedRecord.objects.exists() and Project.objects.count() == 1


def test_a_number_used_in_work_is_not_reused(team, folder):
    import_plan(*team, read_folder(folder))
    alpha = Project.objects.get(identifier="ALP")
    capture(*team, alpha.pk, uuid4(), "Took number 10")
    write(folder / "Alpha", {"INDEX.md": ALPHA["INDEX.md"].replace("ALP-009", "ALP-010"),
                             "ALP-010-new.md": "# ALP-010 — New\nStatus: ready\n"})
    with pytest.raises(TaskImportError, match="ALP-010: Work has already used this number"):
        import_plan(*team, read_folder(folder))
    assert IssueSequence.objects.filter(project=alpha, sequence=10).count() == 1


def test_only_a_workspace_administrator_may_import(team, folder, settings):
    owner, workspace = team
    plan = read_folder(folder)
    WorkspaceMember.objects.filter(member=owner).update(role=15)
    with pytest.raises(PermissionDenied):
        import_plan(owner, workspace, plan)
    WorkspaceMember.objects.filter(member=owner).update(role=20)
    with pytest.raises(TaskImportError, match="not a personal one"):
        import_plan(owner, ensure_personal_space(owner).workspace_id, plan)
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = False
    with pytest.raises(PermissionDenied):
        import_plan(owner, workspace, plan)
    assert not Issue.objects.exists()


def test_missing_state_is_reported(team, folder):
    import_plan(*team, read_folder(folder))
    State.objects.filter(project__identifier="ALP", name="Blocked").update(name="Stuck")
    path = folder / "Alpha/ALP-001-label.md"
    path.write_text(path.read_text().replace("in progress", "blocked"))
    with pytest.raises(TaskImportError, match="no state named Blocked"):
        import_plan(*team, read_folder(folder))


def test_command(team, folder, tmp_path, settings):
    def run(*args):
        out = StringIO()
        try:
            call_command("work_import", *args, stdout=out)
        except CommandError as error:
            return out.getvalue() + f"error: {error}"
        return out.getvalue()
    target = ("--user", str(team[0].pk), "--workspace", str(team[1]))
    text = run("plan", str(folder), "--list")
    assert "ALP-001 | in-progress | High | 2026-12-31 | Label style" in text and "ready to import" in text
    assert "trial matched; nothing was kept" in run("trial", str(folder), *target)
    assert not Issue.objects.exists() and not Project.objects.exists() and not WorkEvent.objects.exists()
    assert "error: 2 differences" in run("compare", str(folder), *target)
    assert "created=7" in run("apply", str(folder), *target) and "matches" in run("compare", str(folder), *target)
    (folder / "Alpha/ALP-003-slug-heading.md").write_text("# x\n")
    (folder / "Alpha/INDEX.md").write_text("Last issued ID: ALP-009\n")
    assert "error: 1 problems to settle" in run("plan", str(folder))
    assert "error: nothing was imported" in run("apply", str(folder), *target)
    decisions = tmp_path / "decisions.json"
    decisions.write_text(json.dumps({"ALP-003": {"status": "blocked"}}))
    assert "ready to import" in run("plan", str(folder), "--decisions", str(decisions))
    assert "error" in run("trial", str(folder), "--user", str(uuid4()), "--workspace", str(team[1]))
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED = False
    assert "disabled" in run("plan", str(folder))
