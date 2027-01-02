# Work's own screens

Status: test fixture only. Nothing is deployed, and production settings still refuse to start.

Built from the drawings that the founder approved on December 26, 2026, and on January 1, 2027.

## What there is

| Screen | Address | What it does |
| --- | --- | --- |
| Today | `/fixture/v1/today/` | Overdue, due today and finished today, with a bar that fills as the day gets done. Tabs show You, Family or Work |
| Inbox | `/fixture/v1/inbox/` | The person's own tasks without a day or a project |
| Upcoming | `/fixture/v1/upcoming/` | A strip of seven days, then every open task with a day |
| Projects | `/fixture/v1/projects/` | Every project, how far it is and who can see it |
| One project | `/fixture/v1/projects/ID/` | Its tasks, grouped by status |
| One task | `?task=ID` on any of these | Beside the list on a computer, on its own on a phone |
| Search | `/fixture/v1/search/` | Names and notes of tasks the person can see, and three ready-made lists |
| Setup guide | `/fixture/v1/guide/` | Four steps, shown on the first visit |
| Settings | `/fixture/v1/settings/` | Profile, time zone, Family and Work, look, AI, screenshots, guide and tips, Labs, Support and signing out |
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

Each person can sort shared spaces differently in the guide or in the settings. That answer counts for them alone and outranks the operator's.

## Setup guide and tips

- **The guide opens on the first visit to Today.** It can be skipped, goes on where it stopped, and can be opened again from the settings without locking anyone out.
- **Nothing typed is lost.** First tasks are saved whichever way the person leaves the step, and sending the same page twice adds nothing twice.
- **The last step** offers to install Work where the browser supports it, and otherwise explains the browser's own menu.
- **Three tips** follow on Today, one at a time, each only when its control is on the page. The control keeps working. A tap beside it puts the tip away until the next visit. Without scripts, a tip is a plain note with the same buttons.

## Search

Every word must be in the name or the notes. Work does not keep what was searched for and leaves it out of its own request log. The words are in the page's address, so a reverse proxy in front of Work must leave the query of this page out of its logs, as it must for the sign-in callback.

## Settings

- **Look** is kept in the `work_look` cookie, one choice for each device. Everything else is kept with the account.
- **AI** says that Work has no AI features yet. Connecting a server or a key comes with the first feature that uses it, so that no unused secret is stored.
- **Screenshots** is saved for the later phone app. A browser cannot block them, and the page says so.
- **Profile** shows name and email address. With `WORK_IDENTITY_ACCOUNT_URL` set, it links to the page where the person changes them.
- **Labs** has nothing to try yet, and says so.

## Problem reports

A person sees the whole report before it is sent. Technical details can be left out. Reports stay in Work's database, and no page shows them. Only someone with access to the server can read them:

```sh
python manage.py work_reports list
python manage.py work_reports show REPORT_ID
python manage.py work_reports delete REPORT_ID
```

Reports stay until they are deleted, and they are part of every backup. A person can send five an hour. Security problems go to the private form of GoreeCloud Support instead.

## Movement

Finishing a task sends its tick up into the day bar. Finishing the last one drops the pieces into the planner. The request leaves first, so the movement never holds it back. With "reduce motion" switched on, nothing moves.

## Not there yet

A day picker of its own, the calendar and board, AI connections, and tasks that can be changed offline. A real phone and a screen reader were not tried.
