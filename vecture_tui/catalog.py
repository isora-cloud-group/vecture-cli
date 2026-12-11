"""SQLite state catalog, IPAM allocator, and immutable change-log manager."""

from __future__ import annotations

import ipaddress
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path.home() / ".local" / "share" / "vecture" / "catalog.db"

DEFAULT_ACRONYMS: list[tuple[str, str, str]] = [
    # Blocks
    ("dtz", "block", "Domain Trust Zone"),
    ("egb", "block", "Edge Gateway Block"),
    ("uob", "block", "Universal Outbound Bridge"),
    ("cdv", "block", "Core Data Vault"),
    ("apm", "block", "Application Package Module"),
    # Modes
    ("std", "mode", "Standalone Edition (self-contained database)"),
    ("iso", "mode", "Isolated Edition (delegated to Core Data Vault)"),
    # Roles
    ("amb", "role", "Ambassador (L4/L7 Nginx proxy)"),
    ("app", "role", "Application main service"),
    ("gtw", "role", "Gateway container (EGB)"),
    ("wrk", "role", "Background worker / cron job"),
    ("ini", "role", "One-shot initialization container"),
    ("dbs", "role", "Database layer"),
    # Engines & Infrastructure
    ("cfd", "engine", "Cloudflared Zero Trust Tunnel"),
    ("npm", "engine", "Nginx Proxy Manager"),
    ("ngx", "engine", "Nginx reverse proxy / stream"),
    ("pgs", "engine", "PostgreSQL relational database"),
    ("mdb", "engine", "MariaDB relational database"),
    ("mng", "engine", "MongoDB document database (Replica Set)"),
    ("vlk", "engine", "Valkey in-memory cache & locks"),
    ("rcl", "engine", "Rclone VFS full-cache storage layer"),
    # Catalog Applications
    ("nxc", "app", "Nextcloud"),
    ("ovl", "app", "Overleaf"),
    ("n8n", "app", "n8n workflow automation"),
    ("wpr", "app", "WordPress"),
    ("erp", "app", "Custom ERP / Business Application"),
]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS organizations (
    acronym TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    base_path TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS acronyms (
    code TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subnets (
    network_name TEXT PRIMARY KEY,
    org_acronym TEXT,
    cidr TEXT UNIQUE NOT NULL,
    net_type TEXT NOT NULL,
    is_internal INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS tcp_exposures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ambassador_container TEXT NOT NULL,
    target_service TEXT NOT NULL,
    port INTEGER NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(ambassador_container, port)
);

CREATE TABLE IF NOT EXISTS change_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    org_acronym TEXT,
    module TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    details TEXT,
    status TEXT NOT NULL DEFAULT 'SUCCESS'
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class VectureCatalog:
    """Manages ~/.local/share/vecture/catalog.db (5 tables + IPAM + audit logs)."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            conn.executemany(
                "INSERT OR IGNORE INTO acronyms (code, category, description) VALUES (?, ?, ?)",
                DEFAULT_ACRONYMS,
            )
            conn.commit()
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    # --- Change Logs (Audit Trail) ------------------------------------------
    def log_change(
        self,
        org_acronym: str | None,
        module: str,
        action: str,
        target: str,
        details: dict[str, Any] | str | None = None,
        status: str = "SUCCESS",
    ) -> int:
        """Append an immutable change-log entry (never store secrets in details)."""
        serialized = json.dumps(details, sort_keys=True) if isinstance(details, dict) else details
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO change_logs (org_acronym, module, action, target, details, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (org_acronym, module, action, target, serialized, status),
            )
            conn.commit()
            return int(cur.lastrowid or 0)

    def list_change_logs(
        self,
        org_acronym: str | None = None,
        module: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Query change logs with optional filters."""
        clauses: list[str] = []
        params: list[Any] = []
        if org_acronym:
            clauses.append("org_acronym = ?")
            params.append(org_acronym)
        if module:
            clauses.append("module = ?")
            params.append(module)
        if status:
            clauses.append("status = ?")
            params.append(status)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM change_logs {where} ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def export_change_logs(
        self,
        output_path: Path,
        fmt: str = "json",
        org_acronym: str | None = None,
        module: str | None = None,
        status: str | None = None,
        limit: int = 500,
    ) -> Path:
        """Export filtered change logs to .json or .md."""
        rows = self.list_change_logs(
            org_acronym=org_acronym, module=module, status=status, limit=limit
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if fmt == "json":
            output_path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
        elif fmt == "md":
            lines = [
                "# Vecture Change Log Export",
                "",
                "| ID | Timestamp | Org | Module | Action | Target | Status | Details |",
                "|---:|---|---|---|---|---|---|---|",
            ]
            for r in rows:
                details = (r["details"] or "").replace("|", "\\|")
                lines.append(
                    f"| {r['id']} | {r['timestamp']} | {r['org_acronym'] or '-'} | "
                    f"{r['module']} | {r['action']} | `{r['target']}` | {r['status']} | `{details}` |"
                )
            output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        else:
            raise ValueError(f"Unsupported export format: {fmt}")
        return output_path

    # --- Organizations ------------------------------------------------------
    def register_organization(self, acronym: str, full_name: str, base_path: str) -> None:
        """Register a new tenant organization."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO organizations (acronym, full_name, base_path) VALUES (?, ?, ?)",
                (acronym, full_name, base_path),
            )
            conn.commit()
        self.log_change(
            org_acronym=acronym,
            module="ORG",
            action="REGISTER_ORG",
            target=acronym,
            details={"full_name": full_name, "base_path": base_path},
        )

    def list_organizations(self) -> list[dict[str, Any]]:
        """Return all registered organizations ordered by acronym."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM organizations ORDER BY acronym ASC").fetchall()
            return [dict(r) for r in rows]

    def get_organization(self, acronym: str) -> dict[str, Any] | None:
        """Return a single organization by acronym or None."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM organizations WHERE acronym = ?", (acronym,)
            ).fetchone()
            return dict(row) if row else None

    def delete_organization(self, acronym: str) -> bool:
        """Delete an organization from catalog.db and record the removal."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM organizations WHERE acronym = ?", (acronym,))
            conn.commit()
            deleted = cur.rowcount > 0
        if deleted:
            self.log_change(
                org_acronym=acronym,
                module="ORG",
                action="DELETE_ORG",
                target=acronym,
                status="SUCCESS",
            )
        return deleted

    # --- Acronyms -----------------------------------------------------------
    def list_acronyms(self, category: str | None = None) -> list[dict[str, Any]]:
        """List official acronyms, optionally filtered by category."""
        with self._connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT * FROM acronyms WHERE category = ? ORDER BY code ASC", (category,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM acronyms ORDER BY category ASC, code ASC"
                ).fetchall()
            return [dict(r) for r in rows]

    def add_acronym(self, code: str, category: str, description: str) -> None:
        """Add a new acronym to the catalog and log it."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO acronyms (code, category, description) VALUES (?, ?, ?)",
                (code, category, description),
            )
            conn.commit()
        self.log_change(
            org_acronym=None,
            module="ACRONYM",
            action="ADD_ACRONYM",
            target=code,
            details={"category": category, "description": description},
        )

    # --- Settings -----------------------------------------------------------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        """Read a persistent key-value setting from catalog.db."""
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        """Persist a key-value setting in catalog.db."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )
            conn.commit()

    # --- Subnets / IPAM -----------------------------------------------------
    def list_subnets(self, org_acronym: str | None = None) -> list[dict[str, Any]]:
        """Return allocated subnets from SQLite."""
        with self._connect() as conn:
            if org_acronym:
                rows = conn.execute(
                    "SELECT * FROM subnets WHERE org_acronym = ? ORDER BY cidr ASC",
                    (org_acronym,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM subnets ORDER BY cidr ASC").fetchall()
            return [dict(r) for r in rows]

    def record_subnet(
        self,
        network_name: str,
        org_acronym: str | None,
        cidr: str,
        net_type: str,
        is_internal: bool,
    ) -> None:
        """Persist an allocated CIDR block in the IPAM table."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO subnets (network_name, org_acronym, cidr, net_type, is_internal)
                VALUES (?, ?, ?, ?, ?)
                """,
                (network_name, org_acronym, cidr, net_type, 1 if is_internal else 0),
            )
            conn.commit()

    def delete_subnet(self, network_name: str) -> bool:
        """Remove a subnet record from the IPAM table."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM subnets WHERE network_name = ?", (network_name,))
            conn.commit()
            return cur.rowcount > 0

    def allocate_next_cidr(
        self,
        live_cidrs: set[str],
        pool: str = "10.201.0.0/16",
        prefixlen: int = 24,
    ) -> str:
        """Allocate the next unused /24 subnet inside pool avoiding SQLite + Docker collisions."""
        used_networks: list[ipaddress.IPv4Network] = []
        for row in self.list_subnets():
            try:
                used_networks.append(ipaddress.IPv4Network(row["cidr"], strict=False))
            except ValueError:
                continue
        for raw in live_cidrs:
            try:
                used_networks.append(ipaddress.IPv4Network(raw, strict=False))
            except ValueError:
                continue

        supernet = ipaddress.IPv4Network(pool, strict=True)
        for candidate in supernet.subnets(new_prefix=prefixlen):
            if not any(candidate.overlaps(existing) for existing in used_networks):
                return str(candidate)
        raise RuntimeError(f"No free /{prefixlen} subnets remaining in pool {pool}.")

    # --- TCP Exposures (streams.d) ------------------------------------------
    def set_tcp_exposure(
        self,
        ambassador_container: str,
        target_service: str,
        port: int,
        enabled: bool,
    ) -> None:
        """Record the enabled/disabled state of a dynamic TCP stream."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tcp_exposures (ambassador_container, target_service, port, enabled, updated_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(ambassador_container, port)
                DO UPDATE SET
                    target_service = excluded.target_service,
                    enabled = excluded.enabled,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (ambassador_container, target_service, port, 1 if enabled else 0),
            )
            conn.commit()

    def list_tcp_exposures(self, ambassador_container: str | None = None) -> list[dict[str, Any]]:
        """List dynamic TCP exposures."""
        with self._connect() as conn:
            if ambassador_container:
                rows = conn.execute(
                    "SELECT * FROM tcp_exposures WHERE ambassador_container = ? ORDER BY port ASC",
                    (ambassador_container,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tcp_exposures ORDER BY ambassador_container ASC, port ASC"
                ).fetchall()
            return [dict(r) for r in rows]
