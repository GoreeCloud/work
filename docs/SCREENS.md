# Work's own screens

Status: test fixture only. Nothing is deployed, and production settings still refuse to start.

Built from the drawings that the founder approved on December 26, 2026.

## What there is

| Screen | Address | What it does |
| --- | --- | --- |
| Today | `/fixture/v1/today/` | Overdue, due today and finished today, with a bar that fills as the day gets done. Tabs show You, Family or Work |
| Inbox | `/fixture/v1/inbox/` | The person's own tasks without a day or a project |
| Upcoming | `/fixture/v1/upcoming/` | A strip of seven days, then every open task with a day |
| Projects | `/fixture/v1/projects/` | Every project, how far it is and who can see it |
| One project | `/fixture/v1/projects/ID/` | Its tasks, grouped by status |
| One task | `?task=ID` on any of these | Beside the list on a computer, on its own on a phone |
| No connection | `/fixture/v1/offline/` | Shown by the installed app. The same for everyone |

People can add a task, finish it and open it again, change its status, day, priority, name and notes, tick a step in the notes, and move it to another project.

## Rules it keeps

- **Privacy first.** Every read starts from the person's memberships at that moment. A task that someone may not see looks exactly like one that does not exist.
- **Work asks before others can see a task.** Moving it to a place with more people names them first.
- **Nothing is overwritten.** Every form carries the version it was made from. If the task changed in between, nothing is saved and the person sees the latest version.
- **It works without scripts.** Every action is an ordinary form. `work.js` adds movement, saves details at once, and keeps the list on the screen when the connection drops.
- **What people type stays text.** Notes are split into headings, steps, points and paragraphs; the words are always escaped.
- **Forms return only to Work's own screens.** Messages come from a fixed list, so an address cannot put words on a page.
- **The day follows the person's clock.** The browser's time zone is kept in the `work_tz` cookie. Without it, the account's time zone counts.

## The installed app

Work can be installed from the browser. The service worker keeps Work's own files and the offline page, and nothing else: no tasks, no sign-in pages and no answers from Identity. A new version is kept completely or not at all.

Set `WORK_APP_WITHDRAWN = True` to take a faulty version off every device. The worker then deletes what it kept and removes itself.

## You, Family and Work

A personal space is always You. A shared workspace counts as Work until someone says otherwise:

```sh
python manage.py work_space_area WORKSPACE_ID family
```

This changes only the color and the tab. It changes nobody's access.

## Movement

Finishing a task sends its tick up into the day bar. Finishing the last one drops the pieces into the planner. The request leaves first, so the movement never holds it back. With "reduce motion" switched on, nothing moves.

## Not there yet

Search, a day picker of its own, the calendar and board, the setup wizard and tips, settings, and tasks that can be changed offline. A real phone and a screen reader were not tried.
