# Work's own screens

Status: test fixture only. Nothing is deployed, and production settings still refuse to start.

Built from the drawings that the founder approved on January 1, 2027. Work is a project tool. Personal and family tasks belong to GoreeCloud Tasks and GoreeCloud Family.

## What there is

| Screen | Address | What it does |
| --- | --- | --- |
| Your work | `/fixture/v1/your-work/` | Everything open that someone gave to this person, from all projects: late, today, this week, next week, later, without a date |
| Drafts | `/fixture/v1/drafts/` | The person's own notes. Nobody else can see them |
| Projects | `/fixture/v1/projects/` | Every project, how far it is and who can see it |
| One project | `/fixture/v1/projects/ID/` | Its items as a list or as a board, with a filter for person, label and priority |
| New project, its name and picture, its steps | `.../projects/new/`, `.../details/`, `.../steps/` | For people who lead the project |
| One item | `?task=ID` on any of these | Beside the list on a computer, on its own on a phone or in a narrow window |
| Search | `/fixture/v1/search/` | Names and text of everything the person can see, a number such as WEB-24, and three ready-made lists |
| Setup guide | `/fixture/v1/guide/` | Four steps, shown on the first visit |
| Settings | `/fixture/v1/settings/` | Profile, time zone, look, AI, screenshots, guide and tips, Labs, Support and signing out |
| No connection | `/fixture/v1/offline/` | Shown by the installed app. The same for everyone |

An item has a step, people, a priority, a start and a due date, a size, labels, text, sub-items, links to other items, comments and its history.

## Projects

- **A new project is for the people who are already in the workspace.** Making one adds no account and lets nobody into a workspace. Someone without a shared workspace gets a private project.
- **Steps:** Backlog, To do, In progress, In review and Done. Each project can rename, move, add and remove its own. A step with items in it cannot be removed, and a project keeps one step to begin in and one to finish in.
- **Who may change a project:** only people who lead it change its name, picture and steps. Everyone in it can change its items.
- **The board** shows every step in its own column, like a ruled planner page. It shows the newest 30 finished items; the list has all of them. On a computer, a mouse can carry an item to another step. Everywhere else, and without scripts, the item's own step button does the same.

## Items

- **History** is kept in the engine's own activity records: who changed what, and when. When the text changes, only that fact is kept, not the old text.
- **A comment** can be deleted by the person who wrote it. Its words are emptied at once, not only hidden.
- **Sub-items** are ordinary items with a parent. They show under it, in search and in Your work, and do not count twice in the progress of a project.
- **Links** stay inside one project. A link made elsewhere to something the person cannot see is not shown at all.
- **Moving** an item takes its people and its history along. People who cannot use the new project are taken off. An item with comments, labels, sub-items or links stays where it is.
- **Deleting for good:** the engine leaves history rows behind, which the database then refuses. Work removes them together with the item.

## Rules it keeps

- **Privacy first.** Every read starts from the person's memberships at that moment. Something that a person may not see looks exactly like something that does not exist.
- **Work asks before others can see an item.** Moving it to a place with more people names them first.
- **Nothing is overwritten.** Every form that changes an item carries the version it was made from. If the item changed in between, nothing is saved and the person sees the latest version. Comments, sub-items and links do not change that version.
- **It works without scripts.** Every action is an ordinary form. `work.js` adds movement and comfort, and keeps the list on the screen when the connection drops.
- **What people type stays text.** Text is split into headings, boxes to tick, points and paragraphs; the words are always escaped.
- **Forms return only to Work's own screens.** Messages come from a fixed list, so an address cannot put words on a page.
- **The day follows the person's clock.** The browser's time zone is kept in the `work_tz` cookie. Without it, the account's time zone counts.

## The installed app

Work can be installed from the browser. The service worker keeps Work's own files and the offline page, and nothing else: no items, no sign-in pages and no answers from Identity. A new version is kept completely or not at all.

Set `WORK_APP_WITHDRAWN = True` to take a faulty version off every device. The worker then deletes what it kept and removes itself.

## Setup guide and tips

- **The guide opens on the first visit to Your work.** It makes the first project, its steps and its first items. It can be skipped, goes on where it stopped, and can be opened again from the settings without locking anyone out.
- **Nothing typed is lost.** An item that was typed but not added is kept when the person goes on, and sending the same page twice adds nothing twice.
- **Three tips** follow, one at a time, each only when its control is on the page. The control keeps working. A tap beside it puts the tip away until the next visit. Without scripts, a tip is a plain note with the same buttons.

## Search

Every word must be in the name or the text. Work does not keep what was searched for and leaves it out of its own request log. The words are in the page's address, so a reverse proxy in front of Work must leave the query of this page out of its logs, as it must for the sign-in callback.

## Settings

- **Look** is kept in the `work_look` cookie, one choice for each device. List or board is kept the same way, in `work_as`. Everything else is kept with the account.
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

Finishing an item turns its step into a tick, and the row closes. Finishing the last one under Your work stamps the ticks into the planner. The request leaves first, so the movement never holds it back. With "reduce motion" switched on, nothing moves.

## Not there yet

Cycles, modules, saved views and pages come next. Attached files, an inbox for messages, following an item, mentions, intake, calendar, timeline and analytics follow later. So do AI connections, changes made offline, and deleting an item. A real phone and a screen reader were not tried.
