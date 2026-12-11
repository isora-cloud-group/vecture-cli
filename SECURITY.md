# Security Policy

## Reporting a Vulnerability

**Isora Cloud Group** treats security isolation and credential hygiene in Vecture as foundational priorities.

If you discover a security vulnerability in `vecture-cli`, please report it privately to:

* **Email:** `security@isora.com.co`
* **Subject prefix:** `[VECTURE-CLI SECURITY]`

Please include reproduction steps, affected versions, and potential impact. Do not open public GitHub issues for undisclosed vulnerabilities.

> **Disclaimer:** Security response timelines are best-effort and non-binding; Isora Cloud Group aims to acknowledge reports promptly and coordinate disclosure responsibly once a verified mitigation is ready.

## Security Design Controls in `vecture-cli`

* Credentials read from active Docker containers (`POSTGRES_PASSWORD`) and generated passwords are passed solely via `exec_run` environment variables (`PGPASSWORD`, `VECTURE_SQL`), preventing secret exposure in host/container process lists.
* Generated passwords are displayed once to the operator and never stored in SQLite (`catalog.db`) or `change_logs`.
* Local SQLite catalog permissions are restricted (`0600` on POSIX hosts).
* Dynamic PostgreSQL identifiers are validated strictly against `^[a-z_][a-z0-9_]{1,62}$` prior to execution.
* SSH inspection tunnel commands bind exclusively to `127.0.0.1` (never `0.0.0.0`).
