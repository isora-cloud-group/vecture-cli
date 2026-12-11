# Vecture CLI — Operator User Manual

> *"Isolation by design, not by discipline."*

## 1. Operational Philosophy

Vecture splits responsibilities cleanly between declarative Compose stacks (`vecture-core`, `vecture-apm-*`) and the Python Control Plane (`vecture`):

* Compose projects never create bridge networks directly; every network is declared `external: true`.
* `vecture` creates every network with deterministic IPAM `/24` allocation, strict `internal` / `enable_icc` flags, and continuous SQLite change logging (`~/.local/share/vecture/catalog.db` with `0600` permissions).

---

## 2. Standard Bootstrap Runbook

### Step 1: Host Bootstrap (`global-uob-net`)

1. Launch `vecture`.
2. Navigate to **2. Networks & Isolation** -> **Initialize global-uob-net (ICC=false)**.
3. Confirm `global-uob-net` (`172.21.0.0/16` by default) is created with `enable_icc=False`.

### Step 2: Register Organization & Create Base Networks

1. Go to **1. Organizations** -> **Register a new organization** (e.g., `acme`, `"Acme Corp"`, `/opt/vecture/orgs/acme`).
2. Go to **2. Networks & Isolation** -> **Initialize organization base networks** (optionally configure the full base CIDR & increment octet, default `172.18.0.0`, octet `2`):
   * `<org>-dtz-net` (`172.19.0.0/24`, `internal=False`, `enable_icc=True`)
   * `<org>-egb-net` (`172.20.0.0/29`, `internal=False`, `enable_icc=True`)
   * `<org>-cdv-net` (`172.18.0.0/28`, `internal=True`, `enable_icc=True`)
3. Deploy `edge-gateway/` and `datavault/` stacks from `vecture-core` with `docker compose up -d`.

### Step 3: Deploy Application Packaged Modules (APM)

* **`Isolated` (`iso`) mode:**
  1. Open **3. Databases & Dynamic TCP Streams** -> **Provision PostgreSQL role** targeting `<org>-cdv-pgs`.
  2. Copy the displayed `.env` contract (`DB_HOST=<org>-cdv-amb`, `DB_PORT=5432`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`). Passwords are never persisted by `vecture`.
  3. Optionally run **Enable DDL serialization event trigger** on the target database before launching concurrent migrations.
* **`Standalone` (`std`) mode:**
  1. Open **2. Networks & Isolation** -> **Create Standalone APM internal network** (`<org>-<pkg>-net`, `internal=True`).
  2. Deploy the `Standalone` stack against the pre-created internal network.

### Step 4: Dynamic TCP Stream Debugging & SSH Tunnels

When database troubleshooting is needed without exposing container ports on the Docker host:

1. In **3. Databases & Dynamic TCP Streams**, toggle a stream `ON` inside `<org>-cdv-amb` (or `<org>-<pkg>-std-amb`), targeting `<org>-cdv-pgs`, `<org>-cdv-mng`, or `<org>-cdv-vlk`.
2. In **5. Live Topology & SSH Inspection**, generate a loopback SSH command (`ssh -N -L 127.0.0.1:<local_port>:<container_ip>:<db_port> <user>@<host>`).
3. Toggle the stream `OFF` as soon as inspection completes.

### Step 5: Rclone VFS & S3 Storage Management

1. Open **4. Rclone VFS & S3 Storage** -> **Configure S3 / S3-compatible remote credentials (`rclone.conf`)** to add a remote (AWS, Cloudflare R2, MinIO, Wasabi, etc.) cleanly without exposing secrets in logs.
2. Open **Configure VFS cache mode, limits & target remote (`datavault/.env`)** to set `RCLONE_REMOTE_TARGET`, `RCLONE_VFS_CACHE_MODE` (`full`, `writes`, `minimal`, `off`), `RCLONE_VFS_CACHE_MAX_SIZE`, and `RCLONE_UID`/`RCLONE_GID`.
3. Use **Test remote connectivity (`rclone lsd`)** and **Restart or recreate `<org>-cdv-rcl` to apply changes**.

---

## 3. Headless CLI Reference

| Command | Description |
| :--- | :--- |
| `vecture` / `vecture tui` | Launch interactive TUI menu. |
| `vecture --version` | Print installed `vecture-cli` version. |
| `vecture --db PATH <cmd>` | Override default SQLite catalog location. |
| `vecture --lang CODE <cmd>` | Override active UI language (`en`, `es`, or custom drop-in locale). |
| `vecture status` | Print Docker host summary and registered DTZ table. |
| `vecture audit` | Run live network isolation audit (exit code `2` on `CRITICAL` findings). |
| `vecture logs [--org ORG] [--module MOD] [--status ST] [--limit N]` | Print filtered audit log entries. |

---

## 4. Audit Export

From **6. Audit & Change Logs** -> **Export filtered logs**, export filtered records to `.json` or `.md` for compliance reviews and handover packages.

---

## 5. Upgrades, Backups & Rollback

Both `install.sh` (Linux/macOS) and `install.ps1` (Windows) maintain versioned releases and automatic backups:

* **Linux/macOS (`~/.local/share/vecture/cli`):**
  * Releases live under `releases/<version>/venv`.
  * Before upgrading to a new version (including major version upgrades), the active release and `~/.local/share/vecture/catalog.db` are copied into `backups/<previous_version>/`.
  * Run `./install.sh --list-backups` to inspect available snapshots and `./install.sh --rollback [<version>]` to restore.
* **Windows (`%LOCALAPPDATA%\Vecture\cli`):**
  * Releases live under `releases\<version>\venv` with `vecture.cmd` / `vecture.ps1` shims in `%LOCALAPPDATA%\Vecture\bin`.
  * Before upgrading, the active release and `catalog.db` are copied into `backups\<previous_version>\`.
  * Run `.\install.ps1 -ListBackups` to inspect available snapshots and `.\install.ps1 -Rollback [-TargetVersion <version>]` to restore.

---

## 6. Multi-Language Support & Custom Locales

`vecture` resolves the interface language in the following order: `--lang <code>` -> `VECTURE_LANG` environment variable -> persisted `catalog.db` preference (via **7. Language / Idioma** in the TUI) -> `en`.

To add a new language without touching core Python files:

1. Create `~/.local/share/vecture/locales/<code>.json` (for example, `fr.json` or `pt.json`).
2. Add `"_meta": {"code": "fr", "name": "Français"}` and translate any subset of keys from `vecture_tui/locales/en.json`. Any omitted key automatically falls back to English.
3. Open **7. Language / Idioma** in `vecture` or pass `--lang fr`.
