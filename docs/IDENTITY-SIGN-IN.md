# Sign in with Identity

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Test-only development candidate |
| Internal revision | rev.2 |
| External version | 0.1.0 |
| Last edited | 2026-12-22T11:41:51+00:00 |
| Location | GoreeCloud/work/docs/IDENTITY-SIGN-IN.md |
| Format | UTF-8 Markdown |

Work signs people in through GoreeCloud Identity and never sees a password. It follows the [Identity contract](https://github.com/GoreeCloud/identity/blob/main/docs/SIGN-IN-WITH-IDENTITY.md). Everything here runs only with the fixture settings; production settings still refuse to start, and no real issuer or client is configured.

## How it works

| Route | What it does |
| --- | --- |
| `GET /fixture/v1/session/` | Says whether someone is signed in and whether sign-in is available, and returns a CSRF token |
| `POST …/sign-in/` | Sends the browser to Identity. With `fresh=1`, Identity must ask for credentials again |
| `GET …/callback/` | Checks Identity's answer and opens a Work session |
| `POST …/sign-out/` | Ends this Work session. The Identity session stays, so signing in again may not ask for a password |

- **Protocol:** authorization code with PKCE, through Authlib. Only RS256 signatures from the configured issuer are accepted, addressed to Work alone, with a matching nonce and an authentication time.
- **One attempt per browser:** kept in the server-side session, used once, and valid for ten minutes. A new attempt replaces the old one.
- **No tokens kept:** Work keeps only which account link was used. Tokens are dropped after the check, and the one-time code is hidden from request logging. A reverse proxy in front of Work must also leave the callback's query out of its logs.
- **Sessions:** twelve hours at most, with a new session key at sign-in. Every request checks that the link, the account and the issuer are still valid, so access ends on the next request after any of them changes. Sessions started any other way are ended.

## Who can sign in

Signing in never creates an account and never matches by email. An operator links an existing ordinary account to an Identity subject:

```sh
python manage.py work_identity_admission admit --user ACCOUNT_UUID --issuer ISSUER --subject SUBJECT
python manage.py work_identity_admission revoke --user ACCOUNT_UUID
```

Revoking also ends the account's sessions. A linked person gets their own [personal space](PERSONAL-SPACES.md) and still needs membership to see anything shared. Administrator, service and disabled accounts cannot use this route. Two people with the same email in separate Identity Spaces stay separate people.

## Configuration

`WORK_IDENTITY` needs `issuer`, `client_id`, `client_secret` and `redirect_uri`, all HTTPS, and may name a `ca_bundle`. If anything is missing or unsafe, sign-in is off. There is no default issuer. Keep the secret out of the repository.

## Dependency choice

Identity requires a maintained OpenID Connect library. Authlib had serious signature flaws in 2026, fixed by 1.9.1. Work pins 1.9.11, which has no known advisories and had been public for 20 days; 1.10.0 was one day old. Newer versions should be reviewed when they have settled. joserfc 1.8.0 comes with it. Both are BSD-3-Clause.

## Evidence

- 71 cases against a synthetic provider whose tokens are signed by a different library: altered claims, forged and unsigned tokens, replay, stolen callbacks, outages, unsafe settings, revocation.
- 4 cases against Keycloak 26.8.4, the upstream version Identity is built from, in a disposable container. This is not GoreeCloud's own Identity build, which has no published package.

## Not covered

A sign-in page and the secondary email and password button, logout started from Identity, native apps, real browsers, and any live registration. If Identity disables someone, they cannot sign in to Work again, but a Work session already open lasts until it expires or is revoked here.
