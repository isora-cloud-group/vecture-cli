# Changelog

All notable changes to **Vecture CLI (`vecture-cli`)** are documented in this file following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
