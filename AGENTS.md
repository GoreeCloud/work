# Work repository engineering scope

Use isolated branches and protected pull requests. Read README, ARCHITECTURE, IMPORTS, SECURITY and the owning feature records before changes. Preserve imported files and exact upstream hashes; record authorized patches in engines/project/PATCHES.tsv. New Work source is AGPL-3.0-only; preserve upstream notices.

Use the pinned dependency locks and existing Verify Work foundation workflow. Run engines/project/verify_import.py, relevant Python checks and existing productivity tests. The identity-association app is development-only and uses the existing hosted disposable PostgreSQL fixture; no live database, credentials, user records or service startup. Do not alter the production startup gate or infer user authorization from an email, identity-space label or verified login alone. Keep changes scoped, test positive and negative cases, and distinguish local syntax from hosted runtime and release qualification.

See docs/IDENTITY-ASSOCIATION.md for the first-party association scope.
