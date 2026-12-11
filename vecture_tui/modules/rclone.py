"""Rclone VFS storage tiering, S3 remote credentials, and live FUSE management."""

from __future__ import annotations

import configparser
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import questionary
from questionary import Choice
from rich.console import Console
from rich.panel import Panel

from vecture_tui.catalog import VectureCatalog
from vecture_tui.docker_engine import DockerEngine, DockerEngineError
from vecture_tui.i18n import t
from vecture_tui.theme import (
    VECTURE_PROMPT_STYLE,
    clear_screen,
    new_table,
    select_with_footer,
    wait_back,
)
from vecture_tui.validators import (
    VFS_CACHE_MODES,
    validate_numeric_id,
    validate_org_acronym,
    validate_rclone_duration,
    validate_rclone_remote_name,
    validate_rclone_size,
    validate_vfs_cache_mode,
)

S3_PROVIDERS: tuple[str, ...] = (
    "AWS",
    "Cloudflare",
    "Minio",
    "Wasabi",
    "DigitalOcean",
    "Ceph",
    "Other",
)

_S3_PROVIDER_ALIASES: dict[str, str] = {
    "backblaze": "Other",
    "backblaze b2": "Other",
    "b2": "Other",
}

S3_ACL_OPTIONS: tuple[str, ...] = (
    "private",
    "public-read",
    "authenticated-read",
    "bucket-owner-full-control",
)

_SAFE_REMOTE_TARGET_RE = re.compile(r"^[a-zA-Z0-9_./:@-]+$")

VFS_ENV_KEYS: tuple[str, ...] = (
    "RCLONE_REMOTE_TARGET",
    "RCLONE_VFS_CACHE_MODE",
    "RCLONE_VFS_CACHE_MAX_SIZE",
    "RCLONE_VFS_CACHE_MAX_AGE",
    "RCLONE_VFS_WRITE_BACK",
    "RCLONE_VFS_CACHE_POLL_INTERVAL",
    "RCLONE_DIR_CACHE_TIME",
    "RCLONE_UID",
    "RCLONE_GID",
)

_VFS_DEFAULTS: dict[str, str] = {
    "RCLONE_REMOTE_TARGET": "/remote",
    "RCLONE_VFS_CACHE_MODE": "full",
    "RCLONE_VFS_CACHE_MAX_SIZE": "20G",
    "RCLONE_VFS_CACHE_MAX_AGE": "24h",
    "RCLONE_VFS_WRITE_BACK": "5s",
    "RCLONE_VFS_CACHE_POLL_INTERVAL": "15s",
    "RCLONE_DIR_CACHE_TIME": "30s",
    "RCLONE_UID": "33",
    "RCLONE_GID": "33",
}


def mask_secret(value: str) -> str:
    """Mask a credential string so only leading/trailing context remains."""
    cleaned = value.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 6:
        return "****"
    return f"{cleaned[:4]}****{cleaned[-2:]}"


def _chmod_600_safe(path: Path) -> None:
    """Best-effort chmod 0600 on secret-bearing files."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def discover_rclone_paths(engine: DockerEngine, org_acronym: str) -> dict[str, Any]:
    """Discover host config_dir, working_dir, and .env path from <org>-cdv-rcl."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    cname = f"{acr}-cdv-rcl"
    container = engine.get_container(cname)
    if container is None:
        return {
            "container": cname,
            "container_found": False,
            "config_dir": None,
            "working_dir": None,
            "env_file": None,
        }

    config_dir: str | None = None
    for mount in engine.get_container_mounts(container):
        if mount.get("Destination") == "/config/rclone" and mount.get("Source"):
            config_dir = str(mount["Source"])
            break

    labels = engine.get_container_labels(container)
    working_dir_raw = labels.get("com.docker.compose.project.working_dir")
    working_dir = str(working_dir_raw) if working_dir_raw else None
    env_file = str(Path(working_dir) / ".env") if working_dir else None

    if config_dir is None and working_dir is not None:
        config_dir = str(Path(working_dir) / "rclone")

    return {
        "container": cname,
        "container_found": True,
        "config_dir": config_dir,
        "working_dir": working_dir,
        "env_file": env_file,
    }


def inspect_rclone_status(engine: DockerEngine, org_acronym: str) -> dict[str, Any]:
    """Inspect <org>-cdv-rcl status, FUSE mount state, cache size, and VFS settings."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    cname = f"{acr}-cdv-rcl"
    paths = discover_rclone_paths(engine, acr)
    container = engine.get_container(cname)
    if container is None:
        return {
            "container": cname,
            "status": "missing",
            "health": "unknown",
            "fuse_mount": "UNKNOWN",
            "cache_usage": "-",
            "version": "-",
            "vfs_env": dict(_VFS_DEFAULTS),
            "config_dir": paths["config_dir"],
            "working_dir": paths["working_dir"],
            "env_file": paths["env_file"],
        }

    attrs = container.attrs or {}
    state = attrs.get("State") or {}
    health = (state.get("Health") or {}).get("Status", "none")
    status = getattr(container, "status", state.get("Status", "unknown"))

    env = engine.get_container_env(container)
    vfs_env = {key: env.get(key, default) for key, default in _VFS_DEFAULTS.items()}

    fuse_mount = "NOT_RUNNING"
    cache_usage = "-"
    version = "-"

    if status == "running":
        rc_mount, out_mount = engine.exec_in_container(
            cname,
            ["sh", "-c", "grep -q 'fuse.rclone' /proc/mounts && echo MOUNTED || echo NOT_MOUNTED"],
        )
        fuse_mount = out_mount.strip() if rc_mount == 0 and out_mount.strip() else "UNKNOWN"

        rc_du, out_du = engine.exec_in_container(
            cname,
            ["sh", "-c", "du -sh /cache 2>/dev/null | awk '{print $1}'"],
        )
        if rc_du == 0 and out_du.strip():
            cache_usage = out_du.strip().splitlines()[0]

        rc_ver, out_ver = engine.exec_in_container(cname, ["rclone", "version"])
        if rc_ver == 0 and out_ver.strip():
            version = out_ver.strip().splitlines()[0]

    return {
        "container": cname,
        "status": str(status),
        "health": str(health),
        "fuse_mount": fuse_mount,
        "cache_usage": cache_usage,
        "version": version,
        "vfs_env": vfs_env,
        "config_dir": paths["config_dir"],
        "working_dir": paths["working_dir"],
        "env_file": paths["env_file"],
    }


def list_rclone_remotes(config_path: Path) -> list[dict[str, str]]:
    """Parse rclone.conf and return remotes with masked access keys (never secrets)."""
    if not config_path.exists():
        return []

    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # preserve exact key case
    parser.read(config_path, encoding="utf-8")

    remotes: list[dict[str, str]] = []
    for section in parser.sections():
        data = dict(parser.items(section))
        remotes.append(
            {
                "name": section,
                "type": data.get("type", "-"),
                "provider": data.get("provider", "-"),
                "region": data.get("region", "-"),
                "endpoint": data.get("endpoint", "-"),
                "access_key_masked": mask_secret(data.get("access_key_id", "")),
            }
        )
    return remotes


def configure_s3_remote(
    catalog: VectureCatalog,
    org_acronym: str,
    config_dir: Path,
    remote_name: str,
    provider: str,
    access_key_id: str,
    secret_access_key: str,
    region: str = "",
    endpoint: str = "",
    acl: str = "private",
    force_path_style: bool = False,
) -> dict[str, Any]:
    """Create or update an S3-compatible remote in rclone.conf with zero secret logging."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    ok, msg = validate_rclone_remote_name(remote_name)
    if not ok:
        raise ValueError(msg)
    clean_name = msg

    clean_provider = provider.strip() or "Other"
    clean_provider = _S3_PROVIDER_ALIASES.get(clean_provider.lower(), clean_provider)
    clean_ak = access_key_id.strip()
    clean_sk = secret_access_key.strip()
    if not clean_ak or not clean_sk:
        raise ValueError("Both access_key_id and secret_access_key are required.")

    clean_region = region.strip()
    clean_endpoint = endpoint.strip()
    clean_acl = acl.strip()

    config_dir.mkdir(parents=True, exist_ok=True)
    conf_path = config_dir / "rclone.conf"

    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    if conf_path.exists():
        parser.read(conf_path, encoding="utf-8")

    if parser.has_section(clean_name):
        parser.remove_section(clean_name)
    parser.add_section(clean_name)

    parser.set(clean_name, "type", "s3")
    parser.set(clean_name, "provider", clean_provider)
    parser.set(clean_name, "env_auth", "false")
    parser.set(clean_name, "access_key_id", clean_ak)
    parser.set(clean_name, "secret_access_key", clean_sk)
    if clean_region:
        parser.set(clean_name, "region", clean_region)
    if clean_endpoint:
        parser.set(clean_name, "endpoint", clean_endpoint)
    if clean_acl:
        parser.set(clean_name, "acl", clean_acl)
    if force_path_style:
        parser.set(clean_name, "force_path_style", "true")

    with conf_path.open("w", encoding="utf-8", newline="\n") as fh:
        parser.write(fh)
    _chmod_600_safe(conf_path)

    masked_ak = mask_secret(clean_ak)
    catalog.log_change(
        org_acronym=acr,
        module="RCLONE",
        action="CONFIGURE_RCLONE_S3",
        target=f"{acr}-cdv-rcl/{clean_name}",
        details={
            "provider": clean_provider,
            "region": clean_region,
            "endpoint": clean_endpoint,
            "acl": clean_acl,
            "force_path_style": force_path_style,
            "access_key_masked": masked_ak,
            "config_path": str(conf_path),
        },
        status="SUCCESS",
    )

    return {
        "remote_name": clean_name,
        "provider": clean_provider,
        "region": clean_region,
        "endpoint": clean_endpoint,
        "access_key_masked": masked_ak,
        "config_path": str(conf_path),
    }


def delete_rclone_remote(
    catalog: VectureCatalog,
    org_acronym: str,
    config_dir: Path,
    remote_name: str,
) -> bool:
    """Remove a remote section from rclone.conf and record audit log."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    ok, msg = validate_rclone_remote_name(remote_name)
    if not ok:
        raise ValueError(msg)
    clean_name = msg

    conf_path = config_dir / "rclone.conf"
    if not conf_path.exists():
        return False

    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read(conf_path, encoding="utf-8")

    if not parser.has_section(clean_name):
        return False

    parser.remove_section(clean_name)
    with conf_path.open("w", encoding="utf-8", newline="\n") as fh:
        parser.write(fh)
    _chmod_600_safe(conf_path)

    catalog.log_change(
        org_acronym=acr,
        module="RCLONE",
        action="DELETE_RCLONE_REMOTE",
        target=f"{acr}-cdv-rcl/{clean_name}",
        details={"config_path": str(conf_path)},
        status="SUCCESS",
    )
    return True


def update_env_file_vars(env_path: Path, updates: dict[str, str]) -> Path:
    """Update or append KEY=VALUE entries in a .env file while preserving comments and order."""
    env_path.parent.mkdir(parents=True, exist_ok=True)
    existing_lines: list[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    remaining = dict(updates)
    new_lines: list[str] = []

    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key, _ = line.split("=", 1)
        clean_key = key.strip()
        if clean_key in remaining:
            new_lines.append(f"{clean_key}={remaining.pop(clean_key)}")
        else:
            new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")

    content = "\n".join(new_lines) + ("\n" if new_lines else "")
    env_path.write_text(content, encoding="utf-8")
    _chmod_600_safe(env_path)
    return env_path


def _validate_vfs_env_value(key: str, value: str) -> str:
    """Validate an individual Rclone VFS environment variable value."""
    cleaned = value.strip()
    if key == "RCLONE_VFS_CACHE_MODE":
        ok, res = validate_vfs_cache_mode(cleaned)
    elif key == "RCLONE_VFS_CACHE_MAX_SIZE":
        ok, res = validate_rclone_size(cleaned)
    elif key in (
        "RCLONE_VFS_CACHE_MAX_AGE",
        "RCLONE_VFS_WRITE_BACK",
        "RCLONE_VFS_CACHE_POLL_INTERVAL",
        "RCLONE_DIR_CACHE_TIME",
    ):
        ok, res = validate_rclone_duration(cleaned)
    elif key in ("RCLONE_UID", "RCLONE_GID"):
        ok, res = validate_numeric_id(cleaned)
    elif key == "RCLONE_REMOTE_TARGET":
        if not cleaned or not _SAFE_REMOTE_TARGET_RE.match(cleaned):
            raise ValueError(
                "RCLONE_REMOTE_TARGET must be non-empty and match ^[a-zA-Z0-9_./:@-]+$ (e.g. /remote or s3prod:bucket)."
            )
        return cleaned
    else:
        raise ValueError(f"Unsupported Rclone environment variable: '{key}'.")

    if not ok:
        raise ValueError(f"{key}: {res}")
    return res


def configure_rclone_vfs(
    catalog: VectureCatalog,
    org_acronym: str,
    env_path: Path,
    updates: dict[str, str],
) -> dict[str, str]:
    """Validate and persist Rclone VFS parameters into datavault/.env."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    if not updates:
        raise ValueError("No Rclone VFS updates provided.")

    validated: dict[str, str] = {}
    for key, val in updates.items():
        if key not in VFS_ENV_KEYS:
            raise ValueError(f"Unsupported Rclone environment variable: '{key}'.")
        validated[key] = _validate_vfs_env_value(key, val)

    update_env_file_vars(env_path, validated)
    catalog.log_change(
        org_acronym=acr,
        module="RCLONE",
        action="CONFIGURE_RCLONE_VFS",
        target=f"{acr}-cdv-rcl",
        details={"env_path": str(env_path), "updated": validated},
        status="SUCCESS",
    )
    return validated


def test_rclone_remote(
    catalog: VectureCatalog,
    engine: DockerEngine,
    org_acronym: str,
    target: str,
) -> tuple[bool, str]:
    """Run `rclone lsd <target> --max-depth 1` inside <org>-cdv-rcl without shell interpolation."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    clean_target = target.strip()
    if not clean_target or not _SAFE_REMOTE_TARGET_RE.match(clean_target):
        raise ValueError("Target must match ^[a-zA-Z0-9_./:@-]+$ (e.g. s3prod: or s3prod:my-bucket).")

    cname = f"{acr}-cdv-rcl"
    exit_code, output = engine.exec_in_container(
        cname,
        ["rclone", "lsd", clean_target, "--max-depth", "1"],
    )
    status = "SUCCESS" if exit_code == 0 else "ERROR"
    catalog.log_change(
        org_acronym=acr,
        module="RCLONE",
        action="TEST_RCLONE_REMOTE",
        target=f"{cname}/{clean_target}",
        details={"exit_code": exit_code, "output": output[:300]},
        status=status,
    )
    return exit_code == 0, output


def apply_rclone_changes(
    catalog: VectureCatalog,
    engine: DockerEngine,
    org_acronym: str,
    working_dir: Path | None = None,
    recreate_compose: bool = False,
) -> tuple[bool, str]:
    """Restart <org>-cdv-rcl or force-recreate via docker compose so .env changes take effect."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    cname = f"{acr}-cdv-rcl"
    if recreate_compose:
        if working_dir is None or not working_dir.exists():
            raise ValueError("Valid datavault working directory is required for docker compose recreate.")
        proc = subprocess.run(
            ["docker", "compose", "up", "-d", "--force-recreate", "cdv-rcl"],
            cwd=str(working_dir),
            capture_output=True,
            text=True,
            timeout=120,
        )
        combined = "\n".join(part for part in (proc.stdout.strip(), proc.stderr.strip()) if part)
        success = proc.returncode == 0
        catalog.log_change(
            org_acronym=acr,
            module="RCLONE",
            action="APPLY_RCLONE_CHANGES",
            target=cname,
            details={"method": "compose_recreate", "working_dir": str(working_dir), "exit_code": proc.returncode},
            status="SUCCESS" if success else "ERROR",
        )
        return success, combined or f"docker compose exited with code {proc.returncode}"

    engine.restart_container(cname, timeout=60)
    catalog.log_change(
        org_acronym=acr,
        module="RCLONE",
        action="APPLY_RCLONE_CHANGES",
        target=cname,
        details={"method": "container_restart"},
        status="SUCCESS",
    )
    return True, f"Restarted {cname}."


def _prompt_org(catalog: VectureCatalog) -> str | None:
    """Prompt operator for an organization acronym."""
    orgs = [o["acronym"] for o in catalog.list_organizations()]
    if orgs:
        return questionary.select(t("rcl.prompt.org"), choices=orgs, style=VECTURE_PROMPT_STYLE).ask()
    return questionary.text(t("rcl.prompt.org_acronym"), style=VECTURE_PROMPT_STYLE).ask()


def _resolve_config_dir(
    engine: DockerEngine,
    org: str,
    discovered: dict[str, Any],
) -> Path | None:
    """Resolve host Rclone config directory, prompting if not discoverable."""
    default_dir = discovered.get("config_dir") or ""
    if not default_dir and discovered.get("working_dir"):
        default_dir = str(Path(discovered["working_dir"]) / "rclone")
    raw = questionary.text(
        t("rcl.prompt.config_dir"),
        default=default_dir,
        style=VECTURE_PROMPT_STYLE,
    ).ask()
    if not raw:
        return None
    return Path(raw.strip()).expanduser()


def _resolve_env_file(discovered: dict[str, Any]) -> tuple[Path | None, Path | None]:
    """Resolve datavault/.env file and working directory, prompting if needed."""
    default_env = discovered.get("env_file") or ""
    raw = questionary.text(
        t("rcl.prompt.env_file"),
        default=default_env,
        style=VECTURE_PROMPT_STYLE,
    ).ask()
    if not raw:
        return None, None
    env_path = Path(raw.strip()).expanduser()
    return env_path, env_path.parent


def _read_existing_env(env_path: Path) -> dict[str, str]:
    """Read key=value entries from a .env file into a dict."""
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip()
    return values


def _render_status_view(console: Console, info: dict[str, Any]) -> None:
    """Render live Rclone status, FUSE mount state, and VFS environment tables."""
    summary = new_table(t("rcl.table.status_title", container=info["container"]))
    summary.add_column(t("rcl.col.property"), style="bold cyan")
    summary.add_column(t("rcl.col.value"), style="white")
    summary.add_row(t("rcl.prop.container"), info["container"])
    summary.add_row(t("rcl.prop.status"), info["status"])
    summary.add_row(t("rcl.prop.health"), info["health"])
    summary.add_row(t("rcl.prop.fuse"), info["fuse_mount"])
    summary.add_row(t("rcl.prop.cache_usage"), info["cache_usage"])
    summary.add_row(t("rcl.prop.version"), info["version"])
    summary.add_row(t("rcl.prop.config_dir"), info.get("config_dir") or t("common.none"))
    summary.add_row(t("rcl.prop.env_file"), info.get("env_file") or t("common.none"))
    console.print(summary)
    console.print()

    vfs_table = new_table(t("rcl.table.vfs_title"))
    vfs_table.add_column(t("rcl.col.variable"), style="bold cyan")
    vfs_table.add_column(t("rcl.col.value"), style="green")
    for k, v in info["vfs_env"].items():
        vfs_table.add_row(k, v)
    console.print(vfs_table)


def _render_remotes_table(console: Console, conf_path: Path, remotes: list[dict[str, str]]) -> None:
    """Render table of parsed rclone.conf remotes with masked credentials."""
    table = new_table(t("rcl.table.remotes_title", path=str(conf_path)))
    table.add_column(t("rcl.col.remote"), style="bold cyan")
    table.add_column(t("rcl.col.type"), style="magenta")
    table.add_column(t("rcl.col.provider"), style="yellow")
    table.add_column(t("rcl.col.region"), style="white")
    table.add_column(t("rcl.col.endpoint"), style="dim")
    table.add_column(t("rcl.col.access_key"), style="green")
    if not remotes:
        table.add_row(t("common.none"), "-", "-", "-", "-", "-")
    else:
        for rem in remotes:
            table.add_row(
                rem["name"],
                rem["type"],
                rem["provider"],
                rem["region"] or "-",
                rem["endpoint"] or "-",
                rem["access_key_masked"] or "-",
            )
    console.print(table)


def run_rclone_menu(
    console: Console,
    catalog: VectureCatalog,
    engine: DockerEngine,
) -> None:
    """Interactive submenu for Rclone S3 credentials, VFS tuning, and FUSE lifecycle."""
    while True:
        rcl_acronyms = [
            ("CDV", t("acr_desc.CDV")),
            ("rcl", t("acr_desc.rcl")),
            ("S3", t("acr_desc.S3")),
            ("VFS", t("acr_desc.VFS")),
            ("FUSE", t("acr_desc.FUSE")),
        ]
        clear_screen(console, t("rcl.section"))
        menu_items = [
            ("status", t("rcl.menu.status")),
            ("s3", t("rcl.menu.s3")),
            ("vfs", t("rcl.menu.vfs")),
            ("remotes", t("rcl.menu.remotes")),
            ("test", t("rcl.menu.test")),
            ("apply", t("rcl.menu.apply")),
        ]
        labels = dict(menu_items)
        choices = [Choice(title=lbl, value=val) for val, lbl in menu_items]
        choices.append(Choice(title=t("common.back_to_main"), value="back"))

        action = select_with_footer(
            t("rcl.section"),
            choices=choices,
            acronyms=rcl_acronyms,
        )
        if not action or action == "back":
            return

        clear_screen(console, t("rcl.section_action", action=labels[action]))

        try:
            org = _prompt_org(catalog)
            if not org:
                continue

            discovered = discover_rclone_paths(engine, org)

            if action == "status":
                info = inspect_rclone_status(engine, org)
                _render_status_view(console, info)
                if info.get("config_dir"):
                    conf_path = Path(info["config_dir"]) / "rclone.conf"
                    console.print()
                    _render_remotes_table(console, conf_path, list_rclone_remotes(conf_path))

            elif action == "s3":
                config_dir = _resolve_config_dir(engine, org, discovered)
                if config_dir is None:
                    continue
                remote_name = questionary.text(
                    t("rcl.prompt.remote_name"),
                    default="s3prod",
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not remote_name:
                    continue
                provider_choices = [Choice(title=p, value=p) for p in S3_PROVIDERS]
                provider_choices.insert(
                    5,
                    Choice(title="Backblaze B2 (S3-compatible -> Other)", value="Other"),
                )
                provider = questionary.select(
                    t("rcl.prompt.provider"),
                    choices=provider_choices,
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not provider:
                    continue
                endpoint = questionary.text(
                    t("rcl.prompt.endpoint"),
                    default="",
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if endpoint is None:
                    continue
                region = questionary.text(
                    t("rcl.prompt.region"),
                    default="us-east-1" if provider == "AWS" else "auto" if provider == "Cloudflare" else "",
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if region is None:
                    continue
                access_key = questionary.text(
                    t("rcl.prompt.access_key"),
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not access_key:
                    continue
                secret_key = questionary.password(
                    t("rcl.prompt.secret_key"),
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not secret_key:
                    continue
                acl = questionary.select(
                    t("rcl.prompt.acl"),
                    choices=list(S3_ACL_OPTIONS),
                    default="private",
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not acl:
                    continue
                force_path = questionary.confirm(
                    t("rcl.prompt.force_path_style"),
                    default=(provider in ("Minio", "Ceph", "Other")),
                    style=VECTURE_PROMPT_STYLE,
                ).ask()

                res = configure_s3_remote(
                    catalog=catalog,
                    org_acronym=org,
                    config_dir=config_dir,
                    remote_name=remote_name,
                    provider=provider,
                    access_key_id=access_key,
                    secret_access_key=secret_key,
                    region=region,
                    endpoint=endpoint,
                    acl=acl,
                    force_path_style=bool(force_path),
                )
                console.print(
                    Panel(
                        f"{t('rcl.msg.s3_saved', remote=res['remote_name'], path=res['config_path'])}\n"
                        f"{t('rcl.col.provider')}: {res['provider']}  |  "
                        f"{t('rcl.col.access_key')}: {res['access_key_masked']}",
                        border_style="green",
                    )
                )

                if discovered.get("env_file") and questionary.confirm(
                    t("rcl.prompt.set_target_now"),
                    default=True,
                    style=VECTURE_PROMPT_STYLE,
                ).ask():
                    bucket_path = questionary.text(
                        t("rcl.prompt.target_bucket"),
                        default=f"{res['remote_name']}:vecture-{org}",
                        style=VECTURE_PROMPT_STYLE,
                    ).ask()
                    if bucket_path:
                        env_path = Path(discovered["env_file"])
                        configure_rclone_vfs(
                            catalog,
                            org,
                            env_path,
                            {"RCLONE_REMOTE_TARGET": bucket_path},
                        )
                        console.print(
                            f"[green]{t('rcl.msg.target_updated', target=bucket_path, path=str(env_path))}[/green]"
                        )
                        if questionary.confirm(
                            t("rcl.prompt.apply_recreate_now"),
                            default=True,
                            style=VECTURE_PROMPT_STYLE,
                        ).ask():
                            ok_apply, out_apply = apply_rclone_changes(
                                catalog,
                                engine,
                                org,
                                working_dir=env_path.parent,
                                recreate_compose=True,
                            )
                            style = "green" if ok_apply else "red"
                            console.print(f"[{style}]{out_apply}[/{style}]")

            elif action == "vfs":
                env_path, work_dir = _resolve_env_file(discovered)
                if env_path is None:
                    continue
                current = dict(_VFS_DEFAULTS)
                current.update(_read_existing_env(env_path))

                target = questionary.text(
                    t("rcl.prompt.remote_target"),
                    default=current["RCLONE_REMOTE_TARGET"],
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if target is None:
                    continue
                mode = questionary.select(
                    t("rcl.prompt.cache_mode"),
                    choices=list(VFS_CACHE_MODES),
                    default=current.get("RCLONE_VFS_CACHE_MODE", "full")
                    if current.get("RCLONE_VFS_CACHE_MODE") in VFS_CACHE_MODES
                    else "full",
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not mode:
                    continue
                max_size = questionary.text(
                    t("rcl.prompt.max_size"),
                    default=current["RCLONE_VFS_CACHE_MAX_SIZE"],
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not max_size:
                    continue
                max_age = questionary.text(
                    t("rcl.prompt.max_age"),
                    default=current["RCLONE_VFS_CACHE_MAX_AGE"],
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not max_age:
                    continue
                write_back = questionary.text(
                    t("rcl.prompt.write_back"),
                    default=current["RCLONE_VFS_WRITE_BACK"],
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not write_back:
                    continue
                poll_interval = questionary.text(
                    t("rcl.prompt.poll_interval"),
                    default=current["RCLONE_VFS_CACHE_POLL_INTERVAL"],
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not poll_interval:
                    continue
                dir_cache = questionary.text(
                    t("rcl.prompt.dir_cache_time"),
                    default=current["RCLONE_DIR_CACHE_TIME"],
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not dir_cache:
                    continue
                uid = questionary.text(
                    t("rcl.prompt.uid"),
                    default=current["RCLONE_UID"],
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if uid is None:
                    continue
                gid = questionary.text(
                    t("rcl.prompt.gid"),
                    default=current["RCLONE_GID"],
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if gid is None:
                    continue

                saved = configure_rclone_vfs(
                    catalog,
                    org,
                    env_path,
                    {
                        "RCLONE_REMOTE_TARGET": target,
                        "RCLONE_VFS_CACHE_MODE": mode,
                        "RCLONE_VFS_CACHE_MAX_SIZE": max_size,
                        "RCLONE_VFS_CACHE_MAX_AGE": max_age,
                        "RCLONE_VFS_WRITE_BACK": write_back,
                        "RCLONE_VFS_CACHE_POLL_INTERVAL": poll_interval,
                        "RCLONE_DIR_CACHE_TIME": dir_cache,
                        "RCLONE_UID": uid,
                        "RCLONE_GID": gid,
                    },
                )
                tbl = new_table(t("rcl.table.vfs_updated_title", path=str(env_path)))
                tbl.add_column(t("rcl.col.variable"), style="bold cyan")
                tbl.add_column(t("rcl.col.value"), style="green")
                for k, v in saved.items():
                    tbl.add_row(k, v)
                console.print(tbl)

                if questionary.confirm(
                    t("rcl.prompt.apply_recreate_now"),
                    default=True,
                    style=VECTURE_PROMPT_STYLE,
                ).ask():
                    ok_apply, out_apply = apply_rclone_changes(
                        catalog,
                        engine,
                        org,
                        working_dir=work_dir,
                        recreate_compose=True,
                    )
                    style = "green" if ok_apply else "red"
                    console.print(f"[{style}]{out_apply}[/{style}]")

            elif action == "remotes":
                config_dir = _resolve_config_dir(engine, org, discovered)
                if config_dir is None:
                    continue
                conf_path = config_dir / "rclone.conf"
                remotes = list_rclone_remotes(conf_path)
                _render_remotes_table(console, conf_path, remotes)
                if remotes and questionary.confirm(
                    t("rcl.prompt.delete_remote_confirm"),
                    default=False,
                    style=VECTURE_PROMPT_STYLE,
                ).ask():
                    target_rem = questionary.select(
                        t("rcl.prompt.select_remote"),
                        choices=[r["name"] for r in remotes],
                        style=VECTURE_PROMPT_STYLE,
                    ).ask()
                    if target_rem and delete_rclone_remote(catalog, org, config_dir, target_rem):
                        console.print(f"[green]{t('rcl.msg.remote_deleted', remote=target_rem)}[/green]")

            elif action == "test":
                default_target = ""
                if discovered.get("config_dir"):
                    remotes = list_rclone_remotes(Path(discovered["config_dir"]) / "rclone.conf")
                    if remotes:
                        default_target = f"{remotes[0]['name']}:"
                target = questionary.text(
                    t("rcl.prompt.test_target"),
                    default=default_target or "/remote",
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not target:
                    continue
                ok_test, out_test = test_rclone_remote(catalog, engine, org, target)
                if ok_test:
                    console.print(
                        Panel(
                            out_test or t("rcl.msg.test_empty_ok"),
                            title=t("rcl.panel.test_ok", target=target),
                            border_style="green",
                        )
                    )
                else:
                    console.print(
                        Panel(
                            out_test,
                            title=t("rcl.panel.test_fail", target=target),
                            border_style="red",
                        )
                    )

            elif action == "apply":
                method = questionary.select(
                    t("rcl.prompt.apply_method"),
                    choices=[
                        Choice(title=t("rcl.apply.recreate"), value="recreate"),
                        Choice(title=t("rcl.apply.restart"), value="restart"),
                    ],
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not method:
                    continue
                if method == "recreate":
                    _, work_dir = _resolve_env_file(discovered)
                    if work_dir is None:
                        continue
                    ok_apply, out_apply = apply_rclone_changes(
                        catalog,
                        engine,
                        org,
                        working_dir=work_dir,
                        recreate_compose=True,
                    )
                else:
                    ok_apply, out_apply = apply_rclone_changes(
                        catalog,
                        engine,
                        org,
                        recreate_compose=False,
                    )
                style = "green" if ok_apply else "red"
                console.print(f"[{style}]{out_apply}[/{style}]")

        except PermissionError as exc:
            target_path = getattr(exc, "filename", None) or "/opt/vecture"
            console.print(f"[red]{t('rcl.msg.permission_error', path=target_path, err=exc)}[/red]")
        except (ValueError, DockerEngineError, subprocess.SubprocessError, OSError) as exc:
            console.print(f"[red]{t('rcl.msg.error', err=exc)}[/red]")

        wait_back(console)
