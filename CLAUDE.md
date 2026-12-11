# CLAUDE.md — Vecture CLI Architecture & Invariants

## Overview

`vecture-cli` (`vecture_tui`) is the Python Control Plane for the Vecture modular Docker architecture by **Isora Cloud Group**.

```text
vecture-cli/
├── pyproject.toml                 # Package config, entrypoint: vecture = "vecture_tui.main:run"
├── vecture_tui/
│   ├── __init__.py                # Package version
│   ├── validators.py              # Org acronym, pkg code, SQL identifier, port, password helpers
│   ├── catalog.py                 # 5-table SQLite catalog (~/.local/share/vecture/catalog.db) + IPAM
│   ├── docker_engine.py           # docker-py facade with environment-based exec_run
│   ├── main.py                    # TUI menu & argparse headless subcommands (status, audit, logs)
│   └── modules/
│       ├── organizations.py       # Tenant registration & live EGB/CDV/APM block correlation
│       ├── networks.py            # UOB/DTZ/EGB/CDV/APM network creation + live isolation audit
│       ├── databases.py           # PG role provisioning, DDL serializer, Nginx streams.d, CDV status
│       ├── rclone.py              # Rclone S3 credentials (rclone.conf), VFS .env tuning & FUSE lifecycle
│       ├── topology.py            # Live Rich DTZ topology tree + 127.0.0.1 SSH tunnel assistant
│       ├── acronyms.py            # Official 3-to-4-letter abbreviation catalog
│       └── audit_logs.py          # Change log filtering and JSON/Markdown export
└── tests/
    └── test_vecture_cli.py        # Unit tests with mocked DockerEngine and temporary SQLite DBs
```

## Non-Negotiable Engineering Invariants

1. **100% English Code & Documentation:** All code, identifiers, UI labels, comments, and Markdown documentation must remain strictly in English.
2. **Terminology Rule:** Always use **Isolated** (`iso`) and **Standalone** (`std`) to describe APM modes; never use legacy alternative names.
3. **Zero Secrets in CLI Args or Audit Logs:**
   * Pass database credentials and SQL payloads exclusively through `environment=` inside `DockerEngine.exec_in_container`, never via CLI flags or command-line arguments.
   * Never persist generated or root passwords in SQLite (`change_logs.details` or any other table).
4. **SQLite Security:** Enforce `0600` POSIX permissions on `catalog.db` where supported and validate all dynamic SQL role/database identifiers with `validate_sql_identifier`.
5. **Network Isolation Rules:**
   * `global-uob-net` must use `enable_icc=False`.
   * `<org>-cdv-net` and `<org>-<pkg>-net` must use `internal=True`.
   * Database engines (`-pgs`, `-mng`, `-vlk`) must never attach directly to `*-dtz-net` or `global-uob-net`.
   * `<org>-gtw-cfd` must never attach directly to `*-dtz-net`.
   * Generated SSH tunnels must bind strictly to `127.0.0.1`, never `0.0.0.0`.
6. **Testing Command:** Run `python -m unittest discover -s tests -v` before finalizing any change.
