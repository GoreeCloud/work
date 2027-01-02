# Security

| Document control | Value |
| --- | --- |
| Authority | GoreeCloud founder |
| Status | Active engineering record |
| Internal revision | rev.4 |
| External version | 0.1.0 |
| Last edited | 2027-01-02T12:35:22+00:00 |
| Location | GoreeCloud/work/SECURITY.md |
| Format | UTF-8 Markdown |


Development-only foundation. There is no release and no public endpoint. A [private trial](docs/PRIVATE-TRIAL.md) can run on a private network; that page says how it is closed. Report security problems to GoreeCloud Support, as described under [Report a problem](#report-a-problem). Never include secrets or real task content in tests. Deny by default, enforce tenant and item authorization server-side, validate recurrence bounds and timezone, avoid unsafe URL fetches and arbitrary automation execution. Review upstream advisories and SBOM; test permission escalation, cross-workspace access, race conditions, backup/restore. MIPS operational contracts unverified. No external services or production data in test fixtures.

## Report a problem

Security problems in Work go to **GoreeCloud Support**, like those of every GoreeCloud product. Please don't open a public issue.

1. Open the [private form](https://github.com/GoreeCloud/support/security/advisories/new). Only GoreeCloud can read what you write there. You need a GitHub account.
2. Write "Work", and the version or the commit.
3. Say what happens and how to make it happen again. Leave out passwords, keys and personal data, yours and those of other people.

Support has no server of its own yet. Until it has, this form on GitHub takes its place.
