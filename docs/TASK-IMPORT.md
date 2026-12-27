# Import the task records

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Test-only development candidate |
| Internal revision | rev.3 |
| External version | 0.1.0 |
| Last edited | 2026-12-27T21:11:18+00:00 |
| Location | GoreeCloud/work/docs/TASK-IMPORT.md |
| Format | UTF-8 Markdown |

Brings the Markdown files in GoreeCloud Drive `Task Projects` into Work. **Those files remain the authority** until Work reaches Candidate and a verified takeover. Importing does not change that, and the command never writes to them.

## Commands

Work on a copy of the folder, not the live one. WORKSPACE is a shared workspace, and USER one of its administrators.

```sh
python manage.py work_import plan FOLDER --list
python manage.py work_import trial FOLDER --user USER --workspace WORKSPACE
python manage.py work_import apply FOLDER --user USER --workspace WORKSPACE
python manage.py work_import compare FOLDER --user USER --workspace WORKSPACE
```

- **plan** reads the folder and reports. It does not use the database.
- **trial** does the whole import, checks it, and then undoes it.
- **apply** imports. Run it again to bring in what has changed since.
- **compare** lists every difference between the folder and Work.

## What becomes what

| Markdown | Work |
| --- | --- |
| Project folder | A private project. Only the person importing is a member. |
| `INDEX.md` | The project's description |
| Task file | One item, holding the file's exact text |
| `BKP-006` | Item 6 in project BKP |
| Last issued ID | New items start after it, so finished numbers are never reused |
| planned, ready, in-progress | Backlog, Todo, In Progress |
| blocked, completed, cancelled | Blocked, Done, Cancelled |
| Critical, High, Normal, Low, Optional | urgent, high, medium, low, none |

The text is stored escaped, so nothing in a file can run in a browser. Links stay as written. The folder's `README.md` holds rules, not a task, and is not imported.

## When a file is unclear

Status and priority are read from the task's header, then its line in the index, then the only such label in the file. The plan says when a value did not come from the header. A missing priority becomes Normal, as the folder's rules say.

A missing, contradictory or unknown value is a **problem**, and nothing is imported until it is settled. Fix the file, or settle it in a decisions file passed with `--decisions`:

```json
{"ABC-001": {"status": "blocked", "priority": "High"}}
```

Keep passing the same decisions file on later runs.

Item numbers must be positive and unique within a project. Differently padded IDs such as `DEMO-001` and `DEMO-1` refer to the same item number; the plan reports the collision before database access. Correct the source numbering rather than overriding it with a status or priority decision.

## Running it again

- A file that has not changed is skipped.
- A changed file updates its item, unless the item was changed or deleted in Work. Those are listed and left alone.
- A file that is gone is listed. Its item stays as it is, and a person closes it.
- Any failure undoes the whole run.

## Evidence

On isolated PostgreSQL 16, 27 cases passed with invented tasks. A trial with a private copy of the real folder then imported 130 tasks in 43 projects into a disposable database. Everything matched, a second run changed nothing, and the copy was unchanged. A copy taken later brought in exactly its 22 changed files and one new task.

The trial needed one decision: a task whose status is not in the folder's vocabulary.

Imported text can be read and edited through the API; see [Unified work-item core](WORK-ITEM-CORE.md).

Not covered: Work as the authority, and writing changes back to Markdown.
