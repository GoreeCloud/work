# GoreeCloud Work

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Active engineering record |
| Internal revision | rev.7 |
| External version | 0.1.0 |
| Last edited | 2027-01-02T12:35:22+00:00 |
| Location | GoreeCloud/work/README.md |
| Format | UTF-8 Markdown |


**Every project, moving forward.**

A project tool for projects, work items and the people who work on them. Independent clean-slate Rebranded Import. Self-hosted, local-first target; no ads, subscriptions or feature paywalls. This is an engineering foundation, not a deployable platform or replacement for any live service.

## Source and current state
Plane Community Edition is the selected primary project engine candidate; Tududi supplies narrowly scoped recurrence and habit calculations. See [IMPORTS](IMPORTS.md), [architecture](ARCHITECTURE.md), [features](docs/FEATURES.md), [objectives](docs/OBJECTIVES.md) and [roadmap](docs/ROADMAP.md).

Run the isolated productivity-engine checks: `cd engines/productivity && npm ci && npm test`. Node 24 recommended. No production credentials or services are needed. Sync, migration of live data and a production deployment are not implemented.

License: AGPL-3.0-only for GoreeCloud source; imported Tududi files retain MIT notices. See LICENSE and engines/productivity/LICENSE.

## Sign in with Identity
Work can sign people in through GoreeCloud Identity in the tests and in a private trial. See [Sign in with Identity](docs/IDENTITY-SIGN-IN.md). No production runtime is admitted.

## Screens
Work has its own screens: your work, drafts, projects as a list and as a board, and items with everything that belongs to them. See [Work's own screens](docs/SCREENS.md).

## Try it on your own server
A container package runs Work for people you let in, on a private network. See [Private trial](docs/PRIVATE-TRIAL.md). It is for trying Work, not for real work yet.

## Project-engine candidate
The Plane-derived backend candidate is now included on the development branch under `engines/project/`. It is test-only: production startup is intentionally blocked. Selected synthetic checks passed (250 Python, 95 JavaScript); no runtime or user-facing integration is qualified.
