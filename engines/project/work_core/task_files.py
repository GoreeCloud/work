# SPDX-License-Identifier: AGPL-3.0-only
"""Read a copy of the Markdown "Task Projects" folder. Never writes to it and never guesses.

A value counts only where the file labels it. Anything missing or contradictory becomes a
problem that a person settles in a decisions file.
"""
import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

STATUSES = ("planned", "ready", "in-progress", "blocked", "completed", "cancelled")
PRIORITIES = ("Critical", "High", "Normal", "Low", "Optional")
MAX_BYTES = 5 * 1024 * 1024

_ID = r"[A-Z]{2,12}-\d{1,6}"
_NAME = re.compile(rf"({_ID})-[a-z0-9][a-z0-9-]*\.md")
_STATUS_WORD = r"(planned|ready|in[- ]progress|blocked|completed|cancelled)\b"
_PRIORITY_WORD = r"(Critical|High|Normal|Low|Optional)\b"
_LABEL = r"\b{}\b[*]*[ \t]*[:|]?[*]*[ \t]*"
_STATUS = re.compile(_LABEL.format("Status") + r"(?:Open;[ \t]*)?" + f"(?i:{_STATUS_WORD})")
_PRIORITY = re.compile(_LABEL.format("Priority") + f"(?i:{_PRIORITY_WORD})")
_DEADLINE = re.compile(r"\bDeadline\b[*]*[ \t]*[:|][*]*[ \t]*([^|\n]*)")
_NO_DEADLINE = re.compile(r"(?i)(none|no deadline|unassigned|not assigned)\b")
_LAST_ISSUED = re.compile(rf"(?i:last[ -]issued)[^\n]{{0,20}}?\b({_ID})\b")


class TaskFilesError(Exception):
    """The folder cannot be read as a Task Projects copy."""


@dataclass
class Task:
    id: str
    path: str
    text: str = field(repr=False)
    title: str = ""
    status: str | None = None
    priority: str | None = None
    due: date | None = None

    @property
    def number(self):
        return int(self.id.rsplit("-", 1)[1])

    @property
    def sha256(self):
        return digest(self.text)


@dataclass
class TaskProject:
    name: str
    prefix: str
    path: str
    text: str = field(repr=False)
    last_issued: int
    tasks: list[Task]

    @property
    def sha256(self):
        return digest(self.text)


@dataclass
class Plan:
    projects: list[TaskProject]
    problems: list[str]
    notes: list[str]

    @property
    def tasks(self):
        return [task for project in self.projects for task in project.tasks]


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read(path, name):
    if path.is_symlink() or not path.is_file():
        raise TaskFilesError(f"{name}: not an ordinary file")
    if path.stat().st_size > MAX_BYTES:
        raise TaskFilesError(f"{name}: larger than {MAX_BYTES} bytes")
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise TaskFilesError(f"{name}: not UTF-8") from None
    if "\0" in text:
        raise TaskFilesError(f"{name}: contains a null character")
    return text


def _status(word):
    return word.lower().replace(" ", "-")


def _stated(pattern, text, normal):
    return {normal(word) for word in pattern.findall(text)}


def _row(index, task_id):
    """This task's own line in the index, without links and remarks in brackets."""
    for line in index.splitlines():
        if re.match(rf"\s*(?:[-*|]\s*)+\[?{re.escape(task_id)}\b", line):
            return line
    return ""


def _in_row(row, word, normal):
    plain = re.sub(r"\([^()]*\)", "", row)
    return {normal(found) for found in re.findall(rf"[|:;,—]\s*(?i:{word})", plain)}


def _title(text, task_id, row, filename):
    heading = next((line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("#")), "")
    separator = r"[\s—–:-]*"
    match = re.search(rf"\b{re.escape(task_id)}(?:\s+[—–-]\s+|\s+|:\s*)(\S.*)", heading)
    if match:
        return match[1].strip()
    cells = [cell.strip() for cell in re.sub(r"\]\([^()]*\)", "]", row).strip(" |").split("|")]
    for cell in cells:
        words = re.sub(rf"^[-*\s]*\[?{re.escape(task_id)}{separator}", "", cell).split("]")[0].strip("[] ")
        if words and not re.fullmatch(f"(?i:{_STATUS_WORD}|{_PRIORITY_WORD})", words):
            return words
    return filename[len(task_id) + 1:-3].replace("-", " ").capitalize()


def _choose(name, header, row, text, default=None):
    """One clear value, or a problem; and a note when it is not simply what the header says."""
    pattern, word, normal = ((_STATUS, _STATUS_WORD, _status) if name == "status"
                             else (_PRIORITY, _PRIORITY_WORD, str.capitalize))
    listed = _in_row(row, word, normal)
    for source, found in (("its header", _stated(pattern, header, normal)), ("the index", listed),
                          ("the only label in the file", _stated(pattern, text, normal))):
        if len(found) == 1:
            value = found.pop()
            other = listed - {value}
            if other:
                return value, None, f"{name} is {value} in {source} but {' and '.join(sorted(other))} in the index"
            return value, None, None if source == "its header" else f"{name} {value} comes from {source}"
        if found:
            return None, f"{name} is stated as {' and '.join(sorted(found))} in {source}", None
    if default:
        return default, None, f"no {name} stated; using {default}"
    return None, f"no recognized {name}", None


def _task(path, name, index, decision, problems, notes):
    text = _read(path, name)
    task = Task(_NAME.fullmatch(path.name)[1], name, text)
    header = re.split(r"(?m)^##\s", text, maxsplit=1)[0]
    row = _row(index, task.id)
    if not row:
        notes.append(f"{task.id}: has no line of its own in the index")
    task.title = _title(text, task.id, row, path.name)
    if len(task.title) > 255:
        problems.append(f"{task.id}: title is longer than 255 characters")
    # The Task Projects README makes Normal the default priority. It gives no default status.
    for field_name, default in (("status", None), ("priority", "Normal")):
        if field_name in decision:
            setattr(task, field_name, decision[field_name])
            notes.append(f"{task.id}: {field_name} {decision[field_name]} by decision")
            continue
        value, problem, note = _choose(field_name, header, row, text, default)
        setattr(task, field_name, value)
        if problem:
            problems.append(f"{task.id}: {problem}")
        if note:
            notes.append(f"{task.id}: {note}")
    for stated in {value.strip() for value in _DEADLINE.findall(header)} - {""}:
        found = re.match(r"(\d{4}-\d{2}-\d{2})\b", stated)
        try:
            if found and task.due in (None, date.fromisoformat(found[1])):
                task.due = date.fromisoformat(found[1])
                continue
        except ValueError:
            found = True
        if found or not _NO_DEADLINE.match(stated):
            problems.append(f"{task.id}: deadline not understood")
    return task


def _check_decisions(decisions):
    if not isinstance(decisions, dict):
        raise TaskFilesError("Decisions must be an object keyed by task ID")
    allowed = {"status": STATUSES, "priority": PRIORITIES}
    for task_id, choice in decisions.items():
        if not isinstance(choice, dict) or not choice or any(
                key not in allowed or value not in allowed[key] for key, value in choice.items()):
            raise TaskFilesError(f"Decision for {task_id} is not valid")


def read_folder(folder, decisions=None):
    decisions = {} if decisions is None else decisions
    _check_decisions(decisions)
    root = Path(folder)
    if not root.is_dir():
        raise TaskFilesError("The folder does not exist")
    projects, problems, notes = [], [], []
    for entry in sorted(root.iterdir()):
        if entry.name == "README.md":
            notes.append("README.md: rules for the folder, not a task; not imported")
            continue
        if entry.is_symlink() or not entry.is_dir():
            raise TaskFilesError(f"{entry.name}: unexpected file")
        index_path = entry / "INDEX.md"
        if not index_path.exists():
            raise TaskFilesError(f"{entry.name}: has no INDEX.md")
        index, tasks = _read(index_path, f"{entry.name}/INDEX.md"), []
        for path in sorted(entry.iterdir()):
            if path == index_path:
                continue
            if not _NAME.fullmatch(path.name):
                raise TaskFilesError(f"{entry.name}/{path.name}: unexpected file")
            tasks.append(_task(path, f"{entry.name}/{path.name}", index,
                               decisions.get(_NAME.fullmatch(path.name)[1], {}), problems, notes))
        tasks.sort(key=lambda task: task.number)
        # Distinct textual IDs can denote the same destination item number.
        # Report aliases in the read-only plan instead of waiting for a database conflict.
        numbers = {}
        for task in tasks:
            if task.number == 0:
                problems.append(f"{task.id}: task number must be positive")
            numbers.setdefault(task.number, set()).add(task.id)
        for number, ids in sorted(numbers.items()):
            if len(ids) > 1:
                problems.append(f"{entry.name}: task number {number} has multiple IDs: {', '.join(sorted(ids))}")
        issued = {found for found in _LAST_ISSUED.findall(index)}
        prefixes = {task.id.rsplit("-", 1)[0] for task in tasks} | {found.rsplit("-", 1)[0] for found in issued}
        if len(issued) != 1 or len(prefixes) != 1:
            problems.append(f"{entry.name}: needs one ID prefix and one last issued ID")
            continue
        last = int(issued.pop().rsplit("-", 1)[1])
        if tasks and tasks[-1].number > last:
            problems.append(f"{entry.name}: {tasks[-1].id} is newer than the last issued ID")
        for listed in sorted(set(re.findall(rf"\]\(({_ID})-[^()/]*\.md\)", index)) - {task.id for task in tasks}):
            notes.append(f"{listed}: listed in the index but has no file")
        projects.append(TaskProject(entry.name, prefixes.pop(), f"{entry.name}/INDEX.md", index, last, tasks))
    for kind, values in (("ID prefix", [project.prefix for project in projects]),
                         ("task ID", [task.id for project in projects for task in project.tasks])):
        for value in sorted({value for value in values if values.count(value) > 1}):
            problems.append(f"{value}: {kind} used more than once")
    unknown = decisions.keys() - {task.id for project in projects for task in project.tasks}
    if unknown:
        raise TaskFilesError(f"Decisions name unknown tasks: {', '.join(sorted(unknown))}")
    if not projects and not problems:
        raise TaskFilesError("The folder holds no projects")
    return Plan(projects, problems, notes)
