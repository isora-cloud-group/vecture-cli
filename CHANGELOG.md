# Changelog

All notable changes to **Vecture CLI (`vecture-cli`)** are documented in this file following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.2] - 2026-12-11

### Fixed
* **Rclone S3 Provider Mapping for Backblaze B2:** Mapped Backblaze B2 S3-compatible selection to Rclone's valid `provider = Other` (eliminating `s3 provider "Backblaze" not known`) and normalized `"Backblaze"`/`"B2"` aliases in `configure_s3_remote`.

## [1.1.1] - 2026-12-11

### Fixed
* **Graceful `PermissionError` / `OSError` Handling in Rclone TUI:** Catch `PermissionError` and `OSError` in `run_rclone_menu` when writing `rclone.conf` or `.env` on root-owned bind mounts, displaying an actionable `sudo chown -R $USER:$USER` remediation hint instead of an unhandled traceback.

## [1.1.0] - 2026-12-11

### Added
* **Rclone VFS & S3 Storage Module (`vecture_tui/modules/rclone.py`):**
  * Inspect `<org>-cdv-rcl` live container status, health, FUSE mount (`/proc/mounts`), `/cache` usage, and active VFS configuration.
  * Configure S3 / S3-compatible remotes (`AWS`, `Cloudflare`, `Minio`, `Wasabi`, `DigitalOcean`, `Backblaze`, `Ceph`, `Other`) in `rclone.conf` with masked secret input, `0600` permissions, and zero-secret audit logging.
  * Tune `RCLONE_REMOTE_TARGET`, `RCLONE_VFS_CACHE_MODE` (`full`, `writes`, `minimal`, `off`), `RCLONE_VFS_CACHE_MAX_SIZE`, `RCLONE_VFS_CACHE_MAX_AGE`, `RCLONE_VFS_WRITE_BACK`, `RCLONE_VFS_CACHE_POLL_INTERVAL`, `RCLONE_DIR_CACHE_TIME`, `RCLONE_UID`, and `RCLONE_GID` inside `datavault/.env` while preserving comments and unrelated keys.
  * List/delete remotes, run `rclone lsd` connectivity tests inside `<org>-cdv-rcl`, and apply changes via container restart or `docker compose up -d --force-recreate cdv-rcl`.
* Full English and Spanish (`en.json` / `es.json`) translations and unit tests (`TestRcloneModule`, locale key parity).

## [1.0.1] - 2026-12-11

### Removed
* Removed MariaDB (`cdv-mdb`) from Core Data Vault engine status inspection, user provisioning (`provision_mariadb_user`), `_DB_ENGINE_SUFFIXES`, locales, and documentation to stay aligned with `vecture-core/datavault` `1.0.1`.

## [1.0.0] - 2026-12-11

### Added
* Initial release of `vecture-cli` (`vecture` TUI and headless CLI Control Plane).
* Strict input validators (`validate_org_acronym`, `validate_pkg_code`, `validate_sql_identifier`, `validate_port`, `generate_safe_password`).
* Five-table SQLite catalog (`organizations`, `acronyms`, `subnets`, `tcp_exposures`, `change_logs`) with collision-free `/24` IPAM allocator and JSON/Markdown audit exporter.
* `DockerEngine` facade wrapping `docker-py` with environment-only secret delivery for container execution.
* Interactive TUI modules for Organizations, Networks & Isolation Audit, Databases & Dynamic `streams.d` TCP Toggles (including `vecture-core/datavault` `mng` and `rcl` inspection), Live Topology & SSH Tunnel Builder, Acronym Catalog, and Audit Logs.
* Headless CLI subcommands (`--version`, `status`, `audit`, `logs`).
* Comprehensive unit test suite and ICG English documentation suite.
