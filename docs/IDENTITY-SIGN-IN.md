# Sign in with Identity

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Test-only development candidate |
| Internal revision | rev.5 |
| External version | 0.1.0 |
| Last edited | 2027-01-02T12:35:22+00:00 |
| Location | GoreeCloud/work/docs/IDENTITY-SIGN-IN.md |
| Format | UTF-8 Markdown |

Work signs people in through GoreeCloud Identity and never sees a password. It follows the [Identity contract](https://github.com/GoreeCloud/identity/blob/main/docs/SIGN-IN-WITH-IDENTITY.md). It runs in the tests and in a [private trial](PRIVATE-TRIAL.md); production settings still refuse to start, and no real issuer or client is in this repository.

## How it works

| Route | What it does |
| --- | --- |
| `GET /sign-in/` | The page a person sees: sign in, sign out, or why sign-in failed |
| `GET /session/` | Says whether someone is signed in and whether sign-in is available, and returns a CSRF token |
| `POST …/sign-in/` | Sends the browser to Identity. With `fresh=1`, Identity must ask for credentials again |
| `GET …/callback/` | Checks Identity's answer and opens a Work session |
| `POST …/sign-out/` | Ends this Work session. The Identity session stays, so signing in again may not ask for a password |
| `POST …/identity-sign-out/` | Identity calls this when it ends a session, and Work ends the sessions that came from it |

- **Protocol:** authorization code with PKCE, through Authlib. Only RS256 signatures from the configured issuer are accepted, addressed to Work alone, with a matching nonce and an authentication time.
- **One attempt per browser:** kept in the server-side session, used once, and valid for ten minutes. A new attempt replaces the old one.
- **No tokens kept:** Work keeps only which account link was used and Identity's name for its own session. Tokens are dropped after the check, and the one-time code is hidden from request logging. A reverse proxy in front of Work must also leave the callback's query out of its logs.
- **Sessions:** twelve hours at most, with a new session key at sign-in. Every request checks that the link, the account and the issuer are still valid, so access ends on the next request after any of them changes. Sessions started any other way are ended.

## Sign-out started from Identity

When Identity ends someone's session, it tells Work at once, server to server ([OpenID Connect Back-Channel Logout 1.0](https://openid.net/specs/openid-connect-backchannel-1_0.html)). Work then ends the sessions that came from that one. If the notice names no session, all of that person's Work sessions end.

- **Only Identity can do this.** The notice must be a logout token signed with RS256 by the configured issuer, for Work alone, current, and without a nonce. An ID token is refused. There is no cookie and no CSRF token, because no browser is involved.
- **Harmless to repeat.** A notice can only end sessions. A notice about an unknown person or an ended session is accepted and changes nothing.
- **Limited.** Each network address may send 600 notices a minute. Unknown signing keys make Work ask Identity for new keys at most six times a minute.
- **Work needs a subject in the notice.** The standard also allows a session name alone. Identity's engine always sends both.
- **When registering Work,** set `backchannel.logout.url` to this route, `backchannel.logout.session.required` to `true`, and leave front-channel logout off. Identity must be able to reach the route.

**Disabling an account in Identity is not enough by itself.** The engine sends no notice for that. New sign-ins stop at once, but an open Work session goes on until someone also chooses "sign out everywhere" for that person, or it expires after twelve hours. To end it from Work's side, use `revoke` below. If Work cannot be reached when Identity sends the notice, the session also lasts until it expires.

## The page

Work's own page, built to the drawing the founder approved on December 26, 2026: its icon, a planner as artwork, and its own colors, in light and dark, on phone and computer. It stands on [GoreeCloud UI](https://github.com/GoreeCloud/gc-ui). It has no scripts, loads nothing from other sites, and has nowhere to type a password.

- **Failures:** a person's browser returns to the page with an explanation, which also takes the one-time code out of the address bar. Programs still get JSON. The address can pick one of a few fixed messages but cannot supply words.
- **Use a different account** appears after signing out or being refused, and makes Identity ask again.
- **Email and password** is not offered. The Identity contract allows that second button only once that route is qualified.
- **Content policy:** browsers also apply the page's `form-action` rule to the redirect after the button, so the policy lists Identity's address. With `'self'` alone, Chromium stops the sign-in.
- **Icons:** `/favicon.ico` answers without signing in, so browsers and password managers find it. The page also names an SVG icon, a home-screen icon and a web manifest. The installed name is "Work".
- **Files:** styles, icons and the Inter font are in `work_web/assets`, with their sources in [IMPORTS](../IMPORTS.md). Styles and icons are checked by hash. Replace them; never edit them.

## Who can sign in

Signing in never creates an account and never matches by email. Whoever runs the server lets each person in, by the ID that Identity gives them:

```sh
python manage.py work_identity_admission welcome --name NAME --issuer ISSUER --subject SUBJECT --workspace NAME
python manage.py work_identity_admission people
python manage.py work_identity_admission admit --user ACCOUNT_UUID --issuer ISSUER --subject SUBJECT
python manage.py work_identity_admission revoke --user ACCOUNT_UUID
```

`welcome` makes an account without a password or an email address, and `admit` links one that exists already. Revoking also ends the account's sessions. A linked person gets their own [personal space](PERSONAL-SPACES.md) and still needs membership to see anything shared. Administrator, service and disabled accounts cannot use this route. Two people with the same email in separate Identity Spaces stay separate people.

## Configuration

`WORK_IDENTITY` needs `issuer`, `client_id`, `redirect_uri` and one of `client_key` or `client_secret`, with HTTPS addresses, and may name a `ca_bundle`. If anything is missing or unsafe, sign-in is off. There is no default issuer.

**Use a key.** `client_key` is a file with Work's own P-256 key that only its owner can read. Work signs a new proof for each sign-in, good once, for less than a minute, and only at this issuer. Identity holds the public half, so there is no shared secret to leak. `work_identity/client_key.py` makes the key in the form Identity registers.

## Dependency choice

Identity requires a maintained OpenID Connect library. Authlib had serious signature flaws in 2026, fixed by 1.9.1. Work pins 1.9.11, which has no known advisories and had been public for 20 days; 1.10.0 was one day old. Newer versions should be reviewed when they have settled. joserfc 1.8.0 comes with it. Both are BSD-3-Clause.

## Evidence

- 71 cases against a synthetic provider whose tokens are signed by a different library: altered claims, forged and unsigned tokens, replay, stolen callbacks, outages, unsafe settings, revocation.
- 10 cases for the page: content policy, fixed messages, failures, limits, and what programs get.
- 1 browser case: a person is refused, admitted, signs in, signs out, returns without a password, and switches account, with Work and Identity on different sites. It also checks keyboard use, control size, the font, the icon, the artwork and the width from 320 to 1920 pixels, in light and dark. CI uses Chrome; Chromium, Firefox and WebKit passed locally.
- 47 cases for sign-out started from Identity: altered and forged notices, replay, limits, outages, and who keeps their session.
- 7 cases against Keycloak 26.8.4, three of them for sign-out started from Identity, the upstream version Identity is built from, in a disposable container. This is not GoreeCloud's own Identity build, which has no published package.

## Not covered

The secondary email and password button, native apps, phones and other real devices, screen readers, and any live registration. In the engine tests, the notice reaches Work through the test itself, not over HTTPS.
