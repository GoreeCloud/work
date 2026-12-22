# GoreeCloud Work

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Active engineering record |
| Internal revision | rev.4 |
| External version | 0.1.0 |
| Last edited | 2026-12-14T15:45:11+00:00 |
| Location | GoreeCloud/work/README.md |
| Format | UTF-8 Markdown |


**Your entire life and work, organized.**

Independent clean-slate Rebranded Import for personal tasks, family planning and project management. Self-hosted, local-first target; no ads, subscriptions or feature paywalls. This is an engineering foundation, not a deployable platform or replacement for any live service.

## Source and current state
Plane Community Edition is the selected primary project engine candidate; Tududi supplies narrowly scoped recurrence and habit calculations. See [IMPORTS](IMPORTS.md), [architecture](ARCHITECTURE.md), [features](docs/FEATURES.md), [objectives](docs/OBJECTIVES.md) and [roadmap](docs/ROADMAP.md).

Run the isolated productivity-engine checks: `cd engines/productivity && npm ci && npm test`. Node 24 recommended. No production credentials or services are needed. No API server, UI, sync, migration or production deployment is implemented by this baseline.

License: AGPL-3.0-only for GoreeCloud source; imported Tududi files retain MIT notices. See LICENSE and engines/productivity/LICENSE.

## Identity association development
A first-party, test-only association component is proposed in the separate identity-association draft. See [scope and acceptance](docs/IDENTITY-ASSOCIATION.md). No login, enrollment or production runtime is admitted.

## Project-engine candidate
The Plane-derived backend candidate is now included on the development branch under `engines/project/`. It is test-only: production startup is intentionally blocked. Selected synthetic checks passed (250 Python, 95 JavaScript); no runtime or user-facing integration is qualified.
