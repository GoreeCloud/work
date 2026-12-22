# Personal spaces and request limits

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Test-only development candidate |
| Internal revision | rev.1 |
| External version | 0.1.0 |
| Last edited | 2026-12-22T11:41:51+00:00 |
| Location | GoreeCloud/work/docs/PERSONAL-SPACES.md |
| Format | UTF-8 Markdown |

Everything here runs only with the fixture settings.

## Personal space

Each person gets one private workspace with an Inbox the first time they sign in. It has the usual states (Backlog, Todo, In Progress, Done, Cancelled) and a random address that does not reveal whose it is.

- **Only its owner can use it.** Work checks this separately from memberships, so adding someone to a personal workspace by any other route does not open it.
- **It is created once.** If it is deleted, Work does not quietly make a new one. Restoring or replacing it is an operator decision, and there is no command for that yet.
- **Database operators can still read it.** Items are not encrypted.

## Moving items between spaces

An item can move from a personal inbox to a shared project, or back, and stays the same item. The caller must name the other workspace. The [promotion rules](WORK-ITEM-CORE.md) apply: membership in both places, a current revision, no attached records, and a confirmation if more people would see it.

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
| API reads | 300 a minute | Account |
| API writes | 60 a minute | Account |

Over the limit, the answer is 429 with `Retry-After`. Change limits with `WORK_RATE_LIMITS`.

- Counts are kept in PostgreSQL and are exact when requests arrive together. Addresses and accounts are stored only as keyed hashes, and old counts are removed as new ones arrive.
- Windows are fixed, so a burst across a boundary can reach twice the limit.
- **Behind a reverse proxy, set `WORK_TRUSTED_PROXIES`** to the proxy's networks. Without it, every visitor counts as the proxy and shares one limit. Work ignores forwarded addresses from anyone else. The imported engine's own helper trusts them from anyone, so Work does not use it.
- A family behind one home connection shares the sign-in limits.

## Evidence

On isolated PostgreSQL 16, 16 cases passed, including simultaneous first sign-ins and simultaneous requests at the limit.
