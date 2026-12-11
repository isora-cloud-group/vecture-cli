<p align="center">
  <img src="docs/assets/vecture-armadillo.svg" alt="Vecture Geometric Armadillo Logo" width="380" />
</p>

# Vecture CLI (`vecture-cli`)

> *"Isolation by design, not by discipline."*

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg?style=for-the-badge)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](pyproject.toml)
[![Docker](https://img.shields.io/badge/Docker-Control_Plane-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com/)
[![Organization](https://img.shields.io/badge/Isora_Cloud_Group-Vecture-0F172A?style=for-the-badge)](https://isora.com.co)

**Vecture CLI** (`vecture`) is the single operational Control Plane (TUI + headless CLI) for the **Vecture** multi-tenant Docker architecture by **Isora Cloud Group**.

While declarative repositories (`vecture-core` and `vecture-apm-*`) define compute containers and volumes using `external: true` networks, `vecture` owns the live network plane (IPAM `/24` allocation and Docker isolation flags), Core Data Vault (`CDV`) database governance, on-demand Nginx TCP stream switches (`streams.d`), live topology inspection, and immutable change auditing.

---

## Core Capabilities

| Module | Purpose |
| :--- | :--- |
| **Organizations (DTZ)** | Validate and register tenant acronyms (`^[a-z0-9]{3,5}$`), blocking reserved infrastructure tokens, and correlate live `EGB`, `CDV`, and `APM` (`Standalone` / `Isolated`) containers. |
| **Networks & Isolation** | Provision `global-uob-net` (`172.21.0.0/16`, `enable_icc=false`), allocate collision-free consecutive CIDR blocks (`172.18.0.0/28` apps/CDV, `172.19.0.0/24` org DTZ, `172.20.0.0/29` gateway EGB) with customizable base CIDR and increment octet, and audit live containers for boundary leaks. |
| **Databases & TCP Streams** | Read superuser credentials from active container environments via `docker-py`, provision PostgreSQL roles (`CREATEDB`, `lock_timeout='0'`) without passing secrets on CLI argv, inject DDL serialization triggers, inspect `pgs` / `mng` / `vlk` / `rcl`, and toggle Nginx `streams.d` routes live with `nginx -s reload`. |
| **Rclone VFS & S3 Storage** | Inspect live `<org>-cdv-rcl` FUSE mounts and `/cache` usage, configure S3 / S3-compatible credentials in `rclone.conf` (zero secret logging), tune VFS cache mode/size/age/write-back in `datavault/.env`, test remotes with `rclone lsd`, and apply changes via restart or Compose recreate. |
| **Topology & SSH Assistant** | Render a live `rich.tree` grouped by Domain Trust Zone (`DTZ`) with `[TCP EXPOSED]` badges and generate loopback-bound (`127.0.0.1`) SSH inspection tunnels. |
| **Acronym Catalog** | Browse and register official 3-to-4-letter Vecture infrastructure, engine, and application codes. |
| **Audit & Change Logs** | Record every mutation into `~/.local/share/vecture/catalog.db` (`0600`) with interactive filtering and `.json` / `.md` export. |

---

## Architecture Overview

```text
  Internet / Cloudflare Edge
             |
     [ <org>-egb-net ]   (<org>-gtw-cfd  <->  <org>-gtw-npm)
             |
     [ <org>-dtz-net ]   (Isolated APM apps, <org>-cdv-amb, <org>-<pkg>-std-amb)
             |
     [ <org>-cdv-net ]   (internal: true -> pgs, mng, vlk, rcl)
```

* **`Standalone` (`std`):** Self-contained APM package encapsulating its own ambassador and private engines inside `<org>-<pkg>-net` (`internal: true`).
* **`Isolated` (`iso`):** Lightweight APM package connected to `<org>-dtz-net` that delegates persistence and caching to `<org>-cdv-amb`.

---

## Quickstart

### Prerequisites

* Python `3.11+`
* Docker Engine / Docker Desktop accessible by the current user

### Installation (with Automatic Upgrade Backup & Rollback)

Both installers deploy `vecture-cli` into an isolated versioned virtual environment, automatically archive the previous version (including `catalog.db`) before upgrading—especially across major version transitions—and support one-command rollback:

**Linux / macOS (`install.sh`):**

```bash
git clone https://github.com/isora-cloud-group/vecture-cli.git
cd vecture-cli
chmod +x install.sh
./install.sh

# List backups or roll back to the previous (or specific) version
./install.sh --list-backups
./install.sh --rollback
./install.sh --rollback 1.0.0
```

**Windows (`install.ps1`):**

```powershell
git clone https://github.com/isora-cloud-group/vecture-cli.git
cd vecture-cli
.\install.ps1

# List backups or roll back to the previous (or specific) version
.\install.ps1 -ListBackups
.\install.ps1 -Rollback
.\install.ps1 -Rollback -TargetVersion 1.0.0
```

For local development, you can also install editable directly with `pip install -e .`.

### Usage

```bash
# Launch the interactive Control Plane TUI
vecture

# Override interface language (en, es, or custom drop-in JSON locale)
vecture --lang es
VECTURE_LANG=es vecture status

# Headless operational commands
vecture --version
vecture status
vecture audit
vecture logs --org acme --module NET --limit 25
```

### Multi-Language Support (Extensible JSON i18n)

`vecture` ships with English (`en`) and Spanish (`es`) built in, and discovers additional languages automatically without modifying core Python code. Drop a `<lang>.json` file into `~/.local/share/vecture/locales/` (or switch active language from **7. Language / Idioma** in the TUI) and missing keys fall back safely to English.

For step-by-step runbooks, IPAM layout details, and troubleshooting, read the [User Manual](docs/USER_MANUAL.md).

---

## Documentation & Governance

* [User Manual](docs/USER_MANUAL.md)
* [AI & Developer Architecture Guide (CLAUDE.md)](CLAUDE.md)
* [Changelog](CHANGELOG.md)
* [Contributing Guidelines](CONTRIBUTING.md)
* [Code of Conduct](CODE_OF_CONDUCT.md)
* [Security Policy](SECURITY.md)
* [License (Apache-2.0)](LICENSE)

---

## Author & Maintainer

* **Organization:** [Isora Cloud Group](https://isora.com.co) (`contact@isora.com.co`)
* **Lead Architect & Author:** **Sandra Gabriela Puerto Torres (SGPT)** — [Website](https://sandrapuerto.com) · [GitHub](https://github.com/sandra-puerto) · [LinkedIn](https://www.linkedin.com/in/sandra-puerto/)
* **AI Engineering Assistant:** Google Antigravity AI
