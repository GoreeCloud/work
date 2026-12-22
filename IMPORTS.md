# Import register

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Active engineering record |
| Internal revision | rev.4 |
| External version | 0.1.0 |
| Last edited | 2026-12-22T09:56:04+00:00 |
| Location | GoreeCloud/work/IMPORTS.md |
| Format | UTF-8 Markdown |


Plane: https://github.com/makeplane/plane, stable v1.5.1, cefbcbce836f3b7519d09dd147baa125647d9a86, AGPL-3.0-only as COPYRIGHT.txt. Exact tarball inspected on authorized home server. Candidate apps/api includes Django 5.2.17, Python 3.12, uv lock and migrations, security controls, Celery, Redis, PostgreSQL. Former commercial-license concern for email.py checked: current header AGPL-3.0-only; targeted grep found no commercial/proprietary Python headers. Full file/dependency/asset audit, isolated runtime and exclusion tests outstanding. Do not publish wholesale or remove security checks. Frontends, marketing, unrelated apps and branding excluded from target scope. No Plane runtime admitted yet.

Tududi: https://github.com/chrisvel/tududi, stable v2.1.7, 4edd209e86efc5249c6ff8abcba9e08b40391e0c, MIT. Selected exact files: backend/modules/habits/habitEngine.js; backend/modules/tasks/recurringTaskService.js; backend/utils/timezone-utils.js; three corresponding upstream unit test files. Original paths retained under engines/productivity; original license preserved. Dependencies: moment-timezone (0.6.3 from upstream lock), Jest development-only. No upstream UI, API server, database, account handling, integrations or assets. Adapter and minimal package metadata are independent. Maintain upstream revision and selective security updates; check dependency audit before release. AGPL-3.0-only repository does not relicense MIT files.

## Verification

Node v24.19.0: 4 suites, 78 tests passed; npm audit --omit=dev reported zero known vulnerabilities. Development dependencies require separate review (deprecated glob/inflight warnings). Exact copied source files compared byte-for-byte.

## Second checkpoint
Plane v1.5.1 `cefbcbce836f3b7519d09dd147baa125647d9a86`: 797 upstream files, eight recorded patched files in `engines/project/UPSTREAM.sha256` and `PATCHES.tsv`. Excluded frontend, branding, HTML/email templates and launch scripts. Preserved license and copyright. Removed credential-shaped example, disabled upstream telemetry and registration/version callbacks, blocked production startup. Django 5.2.17 -> 5.2.20 cleared nine pip-audit findings; re-audit reported none. Selected 250 PostgreSQL-backed and unit tests passed after supplying synthetic local URLs and memory broker. 55 static-directory warnings remain; migration execution is separately tracked. Tududi adapter: 95 tests passed; Jest 30.5.2 with pinned glob 14.0.9/minimatch 11.0.13 overrides cleared 18 moderate development findings; full npm audit reported zero. Source candidate remains subject to protected review, complete rights and runtime qualification. Recommendation: maintain explicit patch inventory and separate production gate; no source or service migration.

## Sign-in dependency — December 22, 2026
Added Authlib 1.9.11 and joserfc 1.8.0 (BSD-3-Clause) to `pyproject.toml` and `uv.lock`; both were already recorded patches and their hashes in `PATCHES.tsv` are updated. pip-audit reported no known vulnerabilities. See [dependency choice](docs/IDENTITY-SIGN-IN.md#dependency-choice).
