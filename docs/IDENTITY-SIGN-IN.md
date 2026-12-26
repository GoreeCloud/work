# Sign in with Identity

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Test-only development candidate |
| Internal revision | rev.3 |
| External version | 0.1.0 |
| Last edited | 2026-12-26T10:23:41+00:00 |
| Location | GoreeCloud/work/docs/IDENTITY-SIGN-IN.md |
| Format | UTF-8 Markdown |

Work signs people in through GoreeCloud Identity and never sees a password. It follows the [Identity contract](https://github.com/GoreeCloud/identity/blob/main/docs/SIGN-IN-WITH-IDENTITY.md). Everything here runs only with the fixture settings; production settings still refuse to start, and no real issuer or client is configured.

## How it works

| Route | What it does |
| --- | --- |
| `GET /fixture/v1/sign-in/` | The page a person sees: sign in, sign out, or why sign-in failed |
| `GET /fixture/v1/session/` | Says whether someone is signed in and whether sign-in is available, and returns a CSRF token |
| `POST …/sign-in/` | Sends the browser to Identity. With `fresh=1`, Identity must ask for credentials again |
| `GET …/callback/` | Checks Identity's answer and opens a Work session |
| `POST …/sign-out/` | Ends this Work session. The Identity session stays, so signing in again may not ask for a password |

- **Protocol:** authorization code with PKCE, through Authlib. Only RS256 signatures from the configured issuer are accepted, addressed to Work alone, with a matching nonce and an authentication time.
- **One attempt per browser:** kept in the server-side session, used once, and valid for ten minutes. A new attempt replaces the old one.
- **No tokens kept:** Work keeps only which account link was used. Tokens are dropped after the check, and the one-time code is hidden from request logging. A reverse proxy in front of Work must also leave the callback's query out of its logs.
- **Sessions:** twelve hours at most, with a new session key at sign-in. Every request checks that the link, the account and the issuer are still valid, so access ends on the next request after any of them changes. Sessions started any other way are ended.

## The page

Work's own page, built to the drawing the founder approved on December 26, 2026: its icon, a planner as artwork, and its own colors, in light and dark, on phone and computer. It stands on [GoreeCloud UI](https://github.com/GoreeCloud/gc-ui). It has no scripts, loads nothing from other sites, and has nowhere to type a password.

- **Failures:** a person's browser returns to the page with an explanation, which also takes the one-time code out of the address bar. Programs still get JSON. The address can pick one of a few fixed messages but cannot supply words.
- **Use a different account** appears after signing out or being refused, and makes Identity ask again.
- **Email and password** is not offered. The Identity contract allows that second button only once that route is qualified.
- **Content policy:** browsers also apply the page's `form-action` rule to the redirect after the button, so the policy lists Identity's address. With `'self'` alone, Chromium stops the sign-in.
- **Icons:** `/favicon.ico` answers without signing in, so browsers and password managers find it. The page also names an SVG icon, a home-screen icon and a web manifest. The installed name is "Work".
- **Files:** styles, icons and the Inter font are in `work_web/assets`, with their sources in [IMPORTS](../IMPORTS.md). Styles and icons are checked by hash. Replace them; never edit them.

Work has no other screens yet, so signing in returns to this page.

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
- 10 cases for the page: content policy, fixed messages, failures, limits, and what programs get.
- 1 browser case: a person is refused, admitted, signs in, signs out, returns without a password, and switches account, with Work and Identity on different sites. It also checks keyboard use, control size, the font, the icon, the artwork and the width from 320 to 1920 pixels, in light and dark. CI uses Chrome; Chromium, Firefox and WebKit passed locally.
- 4 cases against Keycloak 26.8.4, the upstream version Identity is built from, in a disposable container. This is not GoreeCloud's own Identity build, which has no published package.

## Not covered

The secondary email and password button, logout started from Identity, native apps, phones and other real devices, screen readers, and any live registration. If Identity disables someone, they cannot sign in to Work again, but a Work session already open lasts until it expires or is revoked here.
