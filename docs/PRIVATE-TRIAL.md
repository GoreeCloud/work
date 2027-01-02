# Private trial

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Development candidate; for a private trial only |
| Internal revision | rev.1 |
| External version | 0.1.0 |
| Last edited | 2027-01-02T12:35:22+00:00 |
| Location | GoreeCloud/work/docs/PRIVATE-TRIAL.md |
| Format | UTF-8 Markdown |

Runs Work on your own server, for people you let in, so that it can be tried on a real phone and computer. It is not a release: production settings still refuse to start. Keep real work somewhere else until there is one.

## What you need

- Linux with Docker Compose and Python 3.11 or newer
- a web server in front that speaks HTTPS and admits only your private network
- [GoreeCloud Identity](https://github.com/GoreeCloud/identity), with Work registered as below

## Setting it up

Run these as an ordinary account, in `deploy/trial`. Everything is kept in `~/.local/share/goreecloud/work-trial`; `--state` names another folder.

```sh
python3 work.py prepare --host work.example.org --issuer https://identity.example.org/realms/personal \
    --account-page https://identity.example.org/account
python3 work.py build
python3 work.py key        # prints the public half of Work's key, for Identity
```

1. **Register Work in Identity** as a website with a key: client `work-web`, callback `https://work.example.org/session/callback/`, and the public key above. GoreeCloud Identity has Work in its list of approved apps, as `work`. Nobody gives Work a secret, and Work never shows its own.
2. **Start it:** `python3 work.py start`. The first start makes the database, which takes a few minutes.
3. **Let the web server in.** It joins the network `goreecloud-work-trial-ingress` and passes requests to `http://goreecloud-work-trial-web:8000`, with the real address of each visitor in `X-Forwarded-For` and `X-Forwarded-Proto: https`. It must answer only your private network, and keep no log of the addresses that people open: the callback's holds a one-time code and search's holds what was searched for.
4. **Let a person in.** Identity knows them by an ID, not by their email address:

```sh
python3 work.py manage work_identity_admission welcome --name "Sam" --workspace "Example Studio" \
    --issuer https://identity.example.org/realms/personal --subject ID --time-zone America/Chicago
python3 work.py manage work_identity_admission people
python3 work.py manage work_identity_admission revoke --user ACCOUNT
```

The first person in a workspace looks after it. Signing in never makes an account.

## Looking after it

| Command | What it does |
| --- | --- |
| `check` | Says whether both parts run, hold no extra rights, and keep their secrets to themselves |
| `backup` | Saves everything in a new folder and checks it. The folder is not encrypted, so put it into your encrypted backups |
| `rehearse NAME` | Loads a backup into a throwaway database and compares it, without touching the running one |
| `restore NAME --confirm HOST` | Replaces everything with that backup, and keeps the earlier database beside it. Afterwards, let people in again |
| `remove --confirm HOST` | Takes everything away, backups included. `--keep-backups` keeps those |

To update, get the new source, then run `backup`, `build` and `start`. To go back, build the earlier source and restore the backup.

## How it is closed

- **No way out.** Work can reach only Identity. The database has no network at all: Work talks to it through a file socket.
- **No way in** except through the web server. No port is published, and Work listens only on the network that the web server joins.
- **Few rights.** Both parts run without root, without extra rights, on a read-only system, with limits on memory and processes. Work does not administer its own database.
- **It refuses to start half-made.** Missing or readable secrets, an address without HTTPS, or a host name that is not exact stop it, and it says why.
- **Pages only.** The internal JSON contract and the imported engine's own addresses do not exist here.
- **No request log.** Work writes only problems.
- **Exact parts.** The base images are pinned, and every Python package is checked against the locked hash. Alpine's own packages are the newest of their branch at the time of the build.

## Known limits

- **Signing out of Identity does not end Work at once** unless you also register the [sign-out address](IDENTITY-SIGN-IN.md#sign-out-started-from-identity), and Identity can reach it. Otherwise an open session ends after twelve hours, or with `revoke`.
- Attached files, email and background jobs are off.
- One server only. Backups are made when you ask for them, not by themselves.

## Evidence

On January 2, 2027, on a server with Docker 28, with made-up people: first start, sign-in page, letting a person in, backup, rehearsal, restore and complete removal all worked. From the web server's network only the pages answered; the services network was refused; the internet could not be reached; and nothing in the image or its secrets could be changed from inside. In use, both parts together took about 190 MB of memory.

The sign-in with a key passed against the engine that GoreeCloud Identity is built from, with a new proof each time and a refusal for an unknown key. Settings, addresses and the command that lets people in have tests that run on every change.

**Not covered:** a real phone, a slow or broken connection to Identity, more than a few people at once, and moving to another server.
