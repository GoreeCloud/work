# Security

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Active engineering record |
| Internal revision | rev.2 |
| External version | 0.1.0 |
| Last edited | 2026-12-13T14:18:26+00:00 |
| Location | GoreeCloud/work/SECURITY.md |
| Format | UTF-8 Markdown |


Development-only foundation. No deployment or public runtime endpoints. Report vulnerabilities privately through GitHub's private vulnerability reporting when enabled. Never include secrets or real task content in tests. Deny by default, enforce tenant and item authorization server-side, validate recurrence bounds and timezone, avoid unsafe URL fetches and arbitrary automation execution. Review upstream advisories and SBOM; test permission escalation, cross-workspace access, race conditions, backup/restore. MIPS operational contracts unverified. No external services or production data in test fixtures.
