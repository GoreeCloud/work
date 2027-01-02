# Personal spaces and request limits

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Test-only development candidate |
| Internal revision | rev.4 |
| External version | 0.1.0 |
| Last edited | 2027-01-02T08:01:45+00:00 |
| Location | GoreeCloud/work/docs/PERSONAL-SPACES.md |
| Format | UTF-8 Markdown |

Everything here runs only with the fixture settings.

## Personal space

Each person gets one private workspace with an Inbox the first time they sign in. It has the usual states (Backlog, Todo, In Progress, Done, Cancelled) and a random address that does not reveal whose it is.

- **Only its owner can use it.** Work checks this separately from memberships, so adding someone to a personal workspace by any other route does not open it.
- **It is created once.** If it is deleted, Work does not quietly make a new one while the old one can still be restored. Restoring or replacing it is an operator decision.
- **Database operators can still read it.** Items are not encrypted.

## Restoring or replacing a deleted space

A deleted space is hidden at first. The engine removes it for good after 60 days (`HARD_DELETE_AFTER_DAYS`). Until then:

```sh
python manage.py work_personal_space status --user ACCOUNT_UUID
python manage.py work_personal_space restore --user ACCOUNT_UUID --apply
python manage.py work_personal_space replace --user ACCOUNT_UUID --apply
```

Without `--apply`, the command only shows what it would do. It prints counts and dates, never titles.

- **Restore** brings back the space with everything that was deleted with it. What the owner had deleted before stays deleted. It also works when only the Inbox was deleted. If the owner could still not use the space afterwards, nothing is changed.
- **Replace** gives the person an empty space. The old one stays deleted, and no command brings it back after that.
- **Wait ten minutes after the deletion.** The engine deletes the contents in the background, and a restore during that work would be undone. The command refuses earlier. If the background worker was down, let it finish first.
- **After 60 days,** nothing is left to restore, and the next sign-in makes a new, empty space.

Addresses of personal spaces are now 33 characters. The earlier ones had 41, and the engine failed halfway when it deleted such a space.

## Moving items between spaces

Work shows the open items of this Inbox as the person's drafts. An item can move from a personal inbox to a shared project, or back, and stays the same item. Work's own screens offer only the way into a project. The caller must name the other workspace. The [promotion rules](WORK-ITEM-CORE.md) apply: membership in both places, a current revision, no attached records, and a confirmation if more people would see it.

## Routes

| Route | What it returns |
| --- | --- |
| `GET /fixture/v1/spaces/` | Workspaces and projects the person can use, personal first |
| `GET /fixture/v1/agenda/` | Overdue, today and upcoming items from all of them |
| `GET /fixture/v1/workspaces/{id}/agenda/` | The same for one workspace |

## Request limits

| Scope | Limit | Counted per |
| --- | --- | --- |
| Starting a sign-in | 20 in 10 minutes | Network address |
| Sign-in callback | 40 in 10 minutes | Network address |
| Session status and sign-out | 240 a minute | Network address |
| Sign-out notices from Identity | 600 a minute | Network address |
| Asking Identity for new signing keys | 6 a minute | All of Work |
| Problem reports | 5 an hour | Account |
| API reads | 300 a minute | Account |
| API writes | 60 a minute | Account |

Over the limit, the answer is 429 with `Retry-After`. Change limits with `WORK_RATE_LIMITS`.

- Counts are kept in PostgreSQL and are exact when requests arrive together. Addresses and accounts are stored only as keyed hashes, and old counts are removed as new ones arrive.
- Windows are fixed, so a burst across a boundary can reach twice the limit.
- **Behind a reverse proxy, set `WORK_TRUSTED_PROXIES`** to the proxy's networks. Without it, every visitor counts as the proxy and shares one limit. Work ignores forwarded addresses from anyone else. The imported engine's own helper trusts them from anyone, so Work does not use it.
- A family behind one home connection shares the sign-in limits.

## Evidence

On isolated PostgreSQL 16, 23 cases passed, including simultaneous first sign-ins, simultaneous requests at the limit, and spaces deleted with the engine's own code and then restored row for row.
