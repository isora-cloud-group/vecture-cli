"""Network IPAM, Docker isolation provisioning, and compliance auditing."""

from __future__ import annotations

import ipaddress
from typing import Any

import questionary
from questionary import Choice
from rich.console import Console
from rich.table import Table

from vecture_tui.catalog import VectureCatalog
from vecture_tui.docker_engine import DockerEngine, DockerEngineError
from vecture_tui.i18n import t
from vecture_tui.theme import VECTURE_PROMPT_STYLE, clear_screen, new_table, select_with_footer, wait_back
from vecture_tui.validators import validate_org_acronym, validate_pkg_code

UOB_NETWORK_NAME = "global-uob-net"
DEFAULT_BASE_IP = "172.18.0.0"
DEFAULT_INCREMENT_OCTET = 2
DEFAULT_BASE_OCTET = 18
MIN_BASE_OCTET = 16
MAX_BASE_OCTET = 28

_DB_ENGINE_SUFFIXES = ("-pgs", "-mdb", "-mng", "-vlk")


def _parse_base_ipv4(raw_base: str) -> list[int]:
    """Parse a full IPv4 base block (e.g. '172.17.0.0' or '10.10.0.0/16') into 4 octets."""
    cleaned = raw_base.strip().split("/")[0]
    try:
        addr = ipaddress.IPv4Address(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid base IPv4 block '{raw_base}': enter a full IPv4 address like 172.17.0.0.") from exc
    return [int(part) for part in str(addr).split(".")]


def _make_pool_cidr(octets: list[int], increment_octet: int, offset: int, pool_prefix: int) -> str:
    """Build a canonical network CIDR by adding offset to the selected octet (1-based: 2 or 3)."""
    updated = list(octets)
    idx = increment_octet - 1
    new_val = updated[idx] + offset
    if new_val > 255:
        raise ValueError(
            f"Incrementing octet {increment_octet} from {octets[idx]} by +{offset} exceeds 255."
        )
    updated[idx] = new_val
    if pool_prefix <= 16:
        updated[2] = 0
        updated[3] = 0
    elif pool_prefix <= 24:
        updated[3] = 0
    return f"{updated[0]}.{updated[1]}.{updated[2]}.{updated[3]}/{pool_prefix}"


def compute_ipam_plan(
    base_octet: int = DEFAULT_BASE_OCTET,
    base_ip: str | None = None,
    increment_octet: int = DEFAULT_INCREMENT_OCTET,
) -> dict[str, Any]:
    """Derive consecutive layer pools from a full base IPv4 block and chosen increment octet.

    Default (base_ip='172.18.0.0', increment_octet=2):
      - app / cdv internal nets (+0): 172.18.0.0/16 -> /28 subnets
      - org dtz nets            (+1): 172.19.0.0/16 -> /24 subnets
      - org gateway (egb) nets  (+2): 172.20.0.0/16 -> /29 subnets
      - global-uob-net base     (+3): 172.21.0.0/16 -> /16 (65,534 hosts)
    """
    if increment_octet not in (2, 3):
        raise ValueError("Increment octet must be 2 (second octet) or 3 (third octet).")

    if base_ip is not None:
        octets = _parse_base_ipv4(base_ip)
    else:
        octets = [172, base_octet, 0, 0]

    if octets[0] == 172 and increment_octet == 2 and not (MIN_BASE_OCTET <= octets[1] <= MAX_BASE_OCTET):
        raise ValueError(
            f"Base second octet must be between {MIN_BASE_OCTET} and {MAX_BASE_OCTET} "
            "to keep all 4 consecutive /16 blocks inside RFC1918 172.16.0.0/12."
        )

    pool_prefix = 16 if increment_octet == 2 else 24
    normalized_base = f"{octets[0]}.{octets[1]}.{octets[2]}.{octets[3]}"
    app_pool = _make_pool_cidr(octets, increment_octet, 0, pool_prefix)
    dtz_pool = _make_pool_cidr(octets, increment_octet, 1, pool_prefix)
    egb_pool = _make_pool_cidr(octets, increment_octet, 2, pool_prefix)
    uob_cidr = _make_pool_cidr(octets, increment_octet, 3, pool_prefix)

    return {
        "base_ip": normalized_base,
        "base_octet": octets[increment_octet - 1],
        "increment_octet": increment_octet,
        "pool_prefix": pool_prefix,
        "app_pool": app_pool,
        "app_prefix": 28,
        "cdv_pool": app_pool,
        "cdv_prefix": 28,
        "dtz_pool": dtz_pool,
        "dtz_prefix": 24,
        "egb_pool": egb_pool,
        "egb_prefix": 29,
        "uob_cidr": uob_cidr,
    }


def get_ipam_config(catalog: VectureCatalog) -> tuple[str, int]:
    """Return (base_ip, increment_octet) persisted in catalog.db."""
    raw_ip = catalog.get_setting("ipam_base_ip")
    raw_inc = catalog.get_setting("ipam_increment_octet")
    inc = int(raw_inc) if raw_inc in ("2", "3") else DEFAULT_INCREMENT_OCTET
    if raw_ip:
        try:
            octets = _parse_base_ipv4(raw_ip)
            return f"{octets[0]}.{octets[1]}.{octets[2]}.{octets[3]}", inc
        except ValueError:
            pass
    legacy_octet = catalog.get_setting("ipam_base_octet")
    if legacy_octet is not None:
        try:
            val = int(legacy_octet)
            if MIN_BASE_OCTET <= val <= MAX_BASE_OCTET:
                return f"172.{val}.0.0", DEFAULT_INCREMENT_OCTET
        except ValueError:
            pass
    return DEFAULT_BASE_IP, DEFAULT_INCREMENT_OCTET


def set_ipam_config(
    catalog: VectureCatalog,
    base_ip: str,
    increment_octet: int = DEFAULT_INCREMENT_OCTET,
) -> dict[str, Any]:
    """Validate and persist the full base CIDR block and incrementing octet."""
    plan = compute_ipam_plan(base_ip=base_ip, increment_octet=increment_octet)
    catalog.set_setting("ipam_base_ip", plan["base_ip"])
    catalog.set_setting("ipam_increment_octet", str(plan["increment_octet"]))
    catalog.set_setting("ipam_base_octet", str(plan["base_octet"]))
    catalog.log_change(
        org_acronym=None,
        module="NET",
        action="SET_IPAM_BASE",
        target=f"{plan['base_ip']} (octet {plan['increment_octet']})",
        details=plan,
        status="SUCCESS",
    )
    return plan


def get_base_octet(catalog: VectureCatalog) -> int:
    """Return the active incrementing octet value (default 17)."""
    base_ip, inc = get_ipam_config(catalog)
    return _parse_base_ipv4(base_ip)[inc - 1]


def set_base_octet(catalog: VectureCatalog, base_octet: int) -> dict[str, Any]:
    """Convenience wrapper persisting 172.<base_octet>.0.0 with second-octet increment."""
    return set_ipam_config(catalog, f"172.{base_octet}.0.0", increment_octet=2)


def _allocate_with_pool_fallback(
    catalog: VectureCatalog,
    used_cidrs: set[str],
    primary_pool: str,
    prefixlen: int,
    base_octet: int,
    base_ip: str = DEFAULT_BASE_IP,
    increment_octet: int = DEFAULT_INCREMENT_OCTET,
) -> tuple[str, str | None]:
    """Allocate a subnet in primary_pool, falling back along increment_octet if blocked."""
    try:
        return catalog.allocate_next_cidr(used_cidrs, pool=primary_pool, prefixlen=prefixlen), None
    except RuntimeError:
        octets = _parse_base_ipv4(base_ip)
        pool_prefix = 16 if increment_octet == 2 else 24
        max_val = 31 if (octets[0] == 172 and increment_octet == 2) else 255
        start_val = octets[increment_octet - 1] + 4
        for candidate_val in range(start_val, max_val + 1):
            offset = candidate_val - octets[increment_octet - 1]
            fallback_pool = _make_pool_cidr(octets, increment_octet, offset, pool_prefix)
            try:
                cidr = catalog.allocate_next_cidr(used_cidrs, pool=fallback_pool, prefixlen=prefixlen)
                note = (
                    f"Pool {primary_pool} is fully occupied (e.g. by Docker default 'bridge'); "
                    f"allocated {cidr} in fallback pool {fallback_pool}."
                )
                return cidr, note
            except RuntimeError:
                continue
        raise


def _resolve_plan(
    catalog: VectureCatalog,
    base_octet: int | None = None,
    base_ip: str | None = None,
    increment_octet: int | None = None,
) -> dict[str, Any]:
    """Resolve active IPAM plan from explicit overrides or catalog settings."""
    cfg_ip, cfg_inc = get_ipam_config(catalog)
    if base_ip is not None:
        return compute_ipam_plan(
            base_ip=base_ip,
            increment_octet=increment_octet if increment_octet is not None else cfg_inc,
        )
    if base_octet is not None:
        return compute_ipam_plan(
            base_octet=base_octet,
            increment_octet=increment_octet if increment_octet is not None else DEFAULT_INCREMENT_OCTET,
        )
    return compute_ipam_plan(
        base_ip=cfg_ip,
        increment_octet=increment_octet if increment_octet is not None else cfg_inc,
    )


def preview_next_cidrs(
    catalog: VectureCatalog,
    engine: DockerEngine,
    base_octet: int | None = None,
    base_ip: str | None = None,
    increment_octet: int | None = None,
) -> dict[str, str]:
    """Calculate the next available CIDR blocks for each Vecture layer without creating networks."""
    plan = _resolve_plan(catalog, base_octet=base_octet, base_ip=base_ip, increment_octet=increment_octet)
    used_cidrs = _combined_used_cidrs(catalog, engine)

    dtz_cidr, _ = _allocate_with_pool_fallback(
        catalog, used_cidrs, plan["dtz_pool"], plan["dtz_prefix"], plan["base_octet"], plan["base_ip"], plan["increment_octet"]
    )
    egb_cidr, _ = _allocate_with_pool_fallback(
        catalog, used_cidrs, plan["egb_pool"], plan["egb_prefix"], plan["base_octet"], plan["base_ip"], plan["increment_octet"]
    )
    cdv_cidr, _ = _allocate_with_pool_fallback(
        catalog, used_cidrs, plan["cdv_pool"], plan["cdv_prefix"], plan["base_octet"], plan["base_ip"], plan["increment_octet"]
    )
    used_with_cdv = set(used_cidrs) | {cdv_cidr}
    apm_cidr, _ = _allocate_with_pool_fallback(
        catalog, used_with_cdv, plan["app_pool"], plan["app_prefix"], plan["base_octet"], plan["base_ip"], plan["increment_octet"]
    )

    return {
        "uob": plan["uob_cidr"],
        "dtz": dtz_cidr,
        "egb": egb_cidr,
        "cdv": cdv_cidr,
        "apm": apm_cidr,
    }


def _combined_used_cidrs(catalog: VectureCatalog, engine: DockerEngine) -> set[str]:
    """Combine live Docker network CIDRs with IPAM subnets recorded in SQLite."""
    live = engine.list_live_cidrs()
    stored = {row["cidr"] for row in catalog.list_subnets()}
    return live | stored


def init_uob_network(
    catalog: VectureCatalog,
    engine: DockerEngine,
    cidr: str | None = None,
    base_octet: int | None = None,
) -> dict[str, Any]:
    """Create the shared global-uob-net bridge with ICC disabled (default 172.20.0.0/16)."""
    plan = _resolve_plan(catalog, base_octet=base_octet)
    resolved_cidr = cidr or plan["uob_cidr"]
    ipaddress.IPv4Network(resolved_cidr, strict=True)

    existing = engine.get_network(UOB_NETWORK_NAME)
    if existing is not None:
        attrs = getattr(existing, "attrs", {}) or {}
        options = attrs.get("Options", {}) or {}
        icc_val = str(options.get("com.docker.network.bridge.enable_icc", "true")).lower()
        ipam_cfg = (attrs.get("IPAM", {}) or {}).get("Config", []) or []
        actual_cidr = (ipam_cfg[0].get("Subnet") if ipam_cfg else None) or resolved_cidr
        return {
            "network_name": UOB_NETWORK_NAME,
            "cidr": actual_cidr,
            "created": False,
            "enable_icc": icc_val == "true",
        }

    engine.create_bridge_network(
        name=UOB_NETWORK_NAME,
        cidr=resolved_cidr,
        internal=False,
        enable_icc=False,
        labels={"vecture.managed": "true", "vecture.layer": "uob"},
    )
    catalog.record_subnet(
        network_name=UOB_NETWORK_NAME,
        org_acronym=None,
        cidr=resolved_cidr,
        net_type="uob",
        is_internal=False,
    )
    catalog.log_change(
        org_acronym=None,
        module="NET",
        action="CREATE_UOB_NETWORK",
        target=UOB_NETWORK_NAME,
        details={"cidr": resolved_cidr, "internal": False, "enable_icc": False},
        status="SUCCESS",
    )
    return {
        "network_name": UOB_NETWORK_NAME,
        "cidr": resolved_cidr,
        "created": True,
        "enable_icc": False,
    }


def init_org_networks(
    catalog: VectureCatalog,
    engine: DockerEngine,
    org_acronym: str,
    base_octet: int | None = None,
) -> list[dict[str, Any]]:
    """Allocate DTZ (/24), EGB (/29), and CDV (/28) subnets and create organization networks."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    plan = _resolve_plan(catalog, base_octet=base_octet)
    specs = [
        (f"{acr}-dtz-net", "dtz", False, True, plan["dtz_pool"], plan["dtz_prefix"]),
        (f"{acr}-egb-net", "egb", False, True, plan["egb_pool"], plan["egb_prefix"]),
        (f"{acr}-cdv-net", "cdv", True, True, plan["cdv_pool"], plan["cdv_prefix"]),
    ]
    used_cidrs = _combined_used_cidrs(catalog, engine)
    results: list[dict[str, Any]] = []

    for net_name, net_type, is_internal, enable_icc, pool, prefixlen in specs:
        existing_net = engine.get_network(net_name)
        if existing_net is not None:
            ex_cfg = ((getattr(existing_net, "attrs", {}) or {}).get("IPAM", {}) or {}).get("Config", []) or []
            ex_cidr = (ex_cfg[0].get("Subnet") if ex_cfg else None) or "existing"
            results.append(
                {
                    "network_name": net_name,
                    "net_type": net_type,
                    "cidr": ex_cidr,
                    "internal": is_internal,
                    "created": False,
                    "note": None,
                }
            )
            continue

        cidr, note = _allocate_with_pool_fallback(
            catalog, used_cidrs, pool, prefixlen, plan["base_octet"], plan["base_ip"], plan["increment_octet"]
        )
        used_cidrs.add(cidr)
        engine.create_bridge_network(
            name=net_name,
            cidr=cidr,
            internal=is_internal,
            enable_icc=enable_icc,
            labels={
                "vecture.managed": "true",
                "vecture.org": acr,
                "vecture.layer": net_type,
            },
        )
        catalog.record_subnet(
            network_name=net_name,
            org_acronym=acr,
            cidr=cidr,
            net_type=net_type,
            is_internal=is_internal,
        )
        results.append(
            {
                "network_name": net_name,
                "net_type": net_type,
                "cidr": cidr,
                "internal": is_internal,
                "created": True,
                "note": note,
            }
        )

    catalog.log_change(
        org_acronym=acr,
        module="NET",
        action="INIT_ORG_NETWORKS",
        target=acr,
        details={"networks": results},
        status="SUCCESS",
    )
    return results


def create_apm_network(
    catalog: VectureCatalog,
    engine: DockerEngine,
    org_acronym: str,
    pkg_code: str,
    base_octet: int | None = None,
) -> dict[str, Any]:
    """Create an internal /28 bridge network for a Standalone APM package."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    pkg = pkg_code.strip().lower()
    ok, msg = validate_pkg_code(pkg)
    if not ok:
        raise ValueError(msg)

    net_name = f"{acr}-{pkg}-net"
    if engine.get_network(net_name) is not None:
        return {
            "network_name": net_name,
            "cidr": "existing",
            "internal": True,
            "created": False,
        }

    plan = _resolve_plan(catalog, base_octet=base_octet)
    used_cidrs = _combined_used_cidrs(catalog, engine)
    cidr, _ = _allocate_with_pool_fallback(
        catalog, used_cidrs, plan["app_pool"], plan["app_prefix"], plan["base_octet"], plan["base_ip"], plan["increment_octet"]
    )
    engine.create_bridge_network(
        name=net_name,
        cidr=cidr,
        internal=True,
        enable_icc=True,
        labels={
            "vecture.managed": "true",
            "vecture.org": acr,
            "vecture.layer": "apm",
            "vecture.pkg": pkg,
        },
    )
    catalog.record_subnet(
        network_name=net_name,
        org_acronym=acr,
        cidr=cidr,
        net_type="apm",
        is_internal=True,
    )
    catalog.log_change(
        org_acronym=acr,
        module="NET",
        action="CREATE_APM_NETWORK",
        target=net_name,
        details={"cidr": cidr, "internal": True, "package": pkg},
        status="SUCCESS",
    )
    return {
        "network_name": net_name,
        "cidr": cidr,
        "internal": True,
        "created": True,
    }


def audit_isolation(
    catalog: VectureCatalog,
    engine: DockerEngine,
) -> list[dict[str, str]]:
    """Inspect live Docker networks and attachments for Vecture isolation violations."""
    findings: list[dict[str, str]] = []
    networks = engine.list_networks()

    for net in networks:
        net_name = getattr(net, "name", "") or ""
        attrs = getattr(net, "attrs", {}) or {}
        options = attrs.get("Options", {}) or {}
        containers_map = attrs.get("Containers", {}) or {}
        is_internal = bool(attrs.get("Internal", False))

        # Rule 1: global-uob-net must have ICC disabled
        if net_name == UOB_NETWORK_NAME:
            icc_raw = str(options.get("com.docker.network.bridge.enable_icc", "true")).lower()
            if icc_raw != "false":
                findings.append(
                    {
                        "severity": "CRITICAL",
                        "rule": "UOB_ICC_ENABLED",
                        "network": net_name,
                        "container": "*",
                        "message": "global-uob-net has enable_icc=true; lateral cross-tenant traffic is exposed.",
                    }
                )

        # Rule 2: *-cdv-net must be internal=True
        if net_name.endswith("-cdv-net") and not is_internal:
            findings.append(
                {
                    "severity": "CRITICAL",
                    "rule": "CDV_NOT_INTERNAL",
                    "network": net_name,
                    "container": "*",
                    "message": f"{net_name} is missing internal=True; data engines may reach external networks.",
                }
            )

        # Inspect attached containers
        for info in containers_map.values():
            cname = str(info.get("Name", "")).lstrip("/")
            if not cname:
                continue

            # Rule 3: Database engines must never attach to DTZ or UOB
            if cname.endswith(_DB_ENGINE_SUFFIXES) and (
                net_name.endswith("-dtz-net") or net_name == UOB_NETWORK_NAME
            ):
                findings.append(
                    {
                        "severity": "CRITICAL",
                        "rule": "ENGINE_IN_DTZ_OR_UOB",
                        "network": net_name,
                        "container": cname,
                        "message": f"Data engine '{cname}' is directly attached to '{net_name}' instead of being fronted by an ambassador.",
                    }
                )

            # Rule 4: Rclone storage proxy must never attach directly to DTZ
            if cname.endswith("-rcl") and net_name.endswith("-dtz-net"):
                findings.append(
                    {
                        "severity": "WARNING",
                        "rule": "RCLONE_IN_DTZ",
                        "network": net_name,
                        "container": cname,
                        "message": f"Rclone container '{cname}' is attached to '{net_name}'.",
                    }
                )

            # Rule 5: Cloudflared (gtw-cfd) must never attach to DTZ
            if cname.endswith("-gtw-cfd") and net_name.endswith("-dtz-net"):
                findings.append(
                    {
                        "severity": "CRITICAL",
                        "rule": "CFD_IN_DTZ",
                        "network": net_name,
                        "container": cname,
                        "message": f"Edge tunnel '{cname}' is attached directly to '{net_name}', bypassing NPM.",
                    }
                )

    # Rule 6: Zero host port bindings on Vecture-managed containers (prevents Docker FORWARD bypass)
    for container in engine.list_containers(all_containers=True):
        attrs = getattr(container, "attrs", None)
        if not isinstance(attrs, dict):
            continue
        cname = str(getattr(container, "name", "") or "").lstrip("/")
        ports_map = ((attrs.get("NetworkSettings") or {}).get("Ports")) or {}
        if not isinstance(ports_map, dict):
            continue
        published: list[str] = []
        for container_port, bindings in ports_map.items():
            if isinstance(bindings, list) and bindings:
                for b in bindings:
                    if isinstance(b, dict) and b.get("HostPort"):
                        host_ip = b.get("HostIp") or "0.0.0.0"
                        published.append(f"{host_ip}:{b['HostPort']}->{container_port}")
        if published:
            findings.append(
                {
                    "severity": "CRITICAL",
                    "rule": "HOST_PORT_PUBLISHED",
                    "network": "host-bridge",
                    "container": cname,
                    "message": f"Container '{cname}' publishes host port(s) ({', '.join(published)}), opening inter-bridge FORWARD bypass.",
                }
            )

    catalog.log_change(
        org_acronym=None,
        module="NET",
        action="ISOLATION_AUDIT",
        target="docker-networks",
        details={"findings_count": len(findings), "findings": findings[:20]},
        status="WARNING" if findings else "SUCCESS",
    )
    return findings


def sync_ipam_with_docker(catalog: VectureCatalog, engine: DockerEngine) -> list[str]:
    """Prune stale IPAM subnet records from SQLite that no longer exist in Docker."""
    live_names = {getattr(net, "name", "") or "" for net in engine.list_networks()}
    pruned: list[str] = []
    for row in catalog.list_subnets():
        net_name = row["network_name"]
        if net_name not in live_names:
            if catalog.delete_subnet(net_name):
                pruned.append(net_name)

    catalog.log_change(
        org_acronym=None,
        module="NET",
        action="SYNC_IPAM",
        target="subnets",
        details={"pruned": pruned, "pruned_count": len(pruned)},
        status="SUCCESS",
    )
    return pruned


def render_subnets_table(
    console: Console,
    catalog: VectureCatalog,
    engine: DockerEngine | None = None,
) -> None:
    """Display recorded IPAM subnets from SQLite with optional live Docker sync state."""
    rows = catalog.list_subnets()
    if not rows:
        console.print(f"[yellow]{t('net.table.subnets_empty')}[/yellow]")
        return

    live_names: set[str] | None = None
    if engine is not None:
        try:
            live_names = {getattr(net, "name", "") or "" for net in engine.list_networks()}
        except DockerEngineError:
            live_names = None

    table = new_table(t("net.table.subnets_title"))
    table.add_column(t("net.col.network"), style="bold cyan")
    table.add_column(t("net.col.org"), style="magenta")
    table.add_column(t("net.col.cidr"), style="green")
    table.add_column(t("net.col.layer"), style="yellow")
    table.add_column(t("net.col.internal"), justify="center")
    if live_names is not None:
        table.add_column(t("net.col.live"), justify="center")

    for row in rows:
        vals: list[str] = [
            row["network_name"],
            row["org_acronym"] or "global",
            row["cidr"],
            row["net_type"].upper(),
            t("common.yes") if row["is_internal"] else t("common.no"),
        ]
        if live_names is not None:
            is_live = row["network_name"] in live_names
            vals.append(f"[green]{t('common.yes')}[/green]" if is_live else f"[red]{t('net.state.stale')}[/red]")
        table.add_row(*vals)
    console.print(table)


def run_networks_menu(
    console: Console,
    catalog: VectureCatalog,
    engine: DockerEngine,
) -> None:
    """Interactive submenu for network provisioning and isolation audit."""
    while True:
        net_acronyms = [
            ("UOB", t("acr_desc.UOB")),
            ("DTZ", t("acr_desc.DTZ")),
            ("EGB", t("acr_desc.EGB")),
            ("CDV", t("acr_desc.CDV")),
            ("APM", t("acr_desc.APM")),
            ("ICC", t("acr_desc.ICC")),
            ("IPAM", t("acr_desc.IPAM")),
        ]
        clear_screen(console, t("net.section"))
        cfg_ip, cfg_inc = get_ipam_config(catalog)
        menu_items = [
            ("uob", t("net.menu.uob")),
            ("org", t("net.menu.org")),
            ("apm", t("net.menu.apm")),
            ("preview", t("net.menu.preview")),
            ("config_ipam", t("net.menu.config_ipam")),
            ("audit", t("net.menu.audit")),
            ("registry", t("net.menu.registry")),
            ("sync_ipam", t("net.menu.sync_ipam")),
        ]
        labels = dict(menu_items)
        choices = [Choice(title=lbl, value=val) for val, lbl in menu_items]
        choices.append(Choice(title=t("common.back_to_main"), value="back"))

        action = select_with_footer(
            t("net.prompt", base_ip=cfg_ip, inc_octet=cfg_inc),
            choices=choices,
            acronyms=net_acronyms,
        )
        if not action or action == "back":
            return

        clear_screen(console, t("net.section_action", action=labels.get(action, action)))

        try:
            if action == "uob":
                res = init_uob_network(catalog, engine)
                table = new_table(t("net.table.uob_title"))
                table.add_column(t("net.col.network"), style="bold cyan")
                table.add_column(t("net.col.cidr"), style="green")
                table.add_column(t("net.col.internal"), justify="center")
                table.add_column(t("net.col.icc"), justify="center")
                table.add_column(t("net.col.state"))
                table.add_row(
                    res["network_name"],
                    res["cidr"],
                    t("common.no"),
                    t("common.yes") if res["enable_icc"] else t("common.no"),
                    f"[green]{t('common.created')}[/green]"
                    if res["created"]
                    else f"[yellow]{t('common.already_exists')}[/yellow]",
                )
                console.print(table)
            elif action == "org":
                orgs = [o["acronym"] for o in catalog.list_organizations()]
                org = (
                    questionary.select(t("net.prompt.select_org"), choices=orgs, style=VECTURE_PROMPT_STYLE).ask()
                    if orgs
                    else questionary.text(t("net.prompt.org_acronym"), style=VECTURE_PROMPT_STYLE).ask()
                )
                if not org:
                    continue
                created = init_org_networks(catalog, engine, org)
                table = new_table(t("net.table.org_title", org=org.strip().lower()))
                table.add_column(t("net.col.network"), style="bold cyan")
                table.add_column(t("net.col.layer"), style="magenta")
                table.add_column(t("net.col.cidr"), style="green")
                table.add_column(t("net.col.internal"), justify="center")
                table.add_column(t("net.col.state"))
                table.add_column(t("net.col.notes"), style="yellow")
                for item in created:
                    table.add_row(
                        item["network_name"],
                        item["net_type"].upper(),
                        item["cidr"],
                        t("common.yes") if item["internal"] else t("common.no"),
                        f"[green]{t('common.created')}[/green]"
                        if item["created"]
                        else f"[yellow]{t('common.exists')}[/yellow]",
                        item.get("note") or "-",
                    )
                console.print(table)
            elif action == "apm":
                orgs = [o["acronym"] for o in catalog.list_organizations()]
                org = (
                    questionary.select(t("net.prompt.select_org"), choices=orgs, style=VECTURE_PROMPT_STYLE).ask()
                    if orgs
                    else questionary.text(t("net.prompt.org_acronym"), style=VECTURE_PROMPT_STYLE).ask()
                )
                if not org:
                    continue
                pkg = questionary.text(t("net.prompt.pkg_code"), style=VECTURE_PROMPT_STYLE).ask()
                if not pkg:
                    continue
                res = create_apm_network(catalog, engine, org, pkg)
                table = new_table(t("net.table.apm_title"))
                table.add_column(t("net.col.network"), style="bold cyan")
                table.add_column(t("net.col.cidr"), style="green")
                table.add_column(t("net.col.internal"), justify="center")
                table.add_column(t("net.col.state"))
                table.add_row(
                    res["network_name"],
                    res["cidr"],
                    t("common.yes") if res["internal"] else t("common.no"),
                    f"[green]{t('common.created')}[/green]"
                    if res["created"]
                    else f"[yellow]{t('common.exists')}[/yellow]",
                )
                console.print(table)
            elif action == "preview":
                cur_ip, cur_inc = get_ipam_config(catalog)
                nxt = preview_next_cidrs(catalog, engine)
                table = new_table(t("net.table.preview_title", base_ip=cur_ip, inc_octet=cur_inc))
                table.add_column(t("net.col.layer"), style="bold cyan")
                table.add_column(t("net.col.next_cidr"), style="green")
                table.add_row(t("net.layer.apm"), nxt["apm"])
                table.add_row(t("net.layer.cdv"), nxt["cdv"])
                table.add_row(t("net.layer.dtz"), nxt["dtz"])
                table.add_row(t("net.layer.egb"), nxt["egb"])
                table.add_row(t("net.layer.uob"), nxt["uob"])
                console.print(table)
            elif action == "config_ipam":
                cur_ip, cur_inc = get_ipam_config(catalog)
                raw_base = questionary.text(
                    t("net.prompt.base_ip"),
                    default=cur_ip,
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if raw_base is None:
                    continue
                inc_choice = questionary.select(
                    t("net.prompt.inc_octet"),
                    choices=[
                        Choice(title=t("net.prompt.inc_2"), value=2),
                        Choice(title=t("net.prompt.inc_3"), value=3),
                    ],
                    default=2 if cur_inc == 2 else 3,
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not inc_choice:
                    continue
                plan = set_ipam_config(catalog, raw_base.strip(), increment_octet=int(inc_choice))
                table = new_table(t("net.table.ipam_updated", base_ip=plan["base_ip"], inc_octet=plan["increment_octet"]))
                table.add_column(t("net.col.layer"), style="bold cyan")
                table.add_column(t("net.col.pool"), style="green")
                table.add_column(t("net.col.prefix"), justify="right")
                table.add_row(t("net.layer.apps_offset"), plan["app_pool"], f"/{plan['app_prefix']}")
                table.add_row(t("net.layer.dtz_offset"), plan["dtz_pool"], f"/{plan['dtz_prefix']}")
                table.add_row(t("net.layer.egb_offset"), plan["egb_pool"], f"/{plan['egb_prefix']}")
                table.add_row(t("net.layer.uob_offset"), plan["uob_cidr"], "-")
                console.print(table)
            elif action == "audit":
                findings = audit_isolation(catalog, engine)
                if not findings:
                    table = new_table(t("net.table.audit_pass_title"))
                    table.add_column(t("net.col.check"), style="bold cyan")
                    table.add_column(t("net.col.result"), style="bold green")
                    table.add_row(t("net.table.audit_pass_check"), t("net.table.audit_pass_result"))
                    console.print(table)
                else:
                    table = new_table(t("net.table.audit_fail_title"))
                    table.add_column(t("net.col.severity"), style="bold red")
                    table.add_column(t("net.col.rule"))
                    table.add_column(t("net.col.network"))
                    table.add_column(t("net.col.container"))
                    table.add_column(t("net.col.details"))
                    for f in findings:
                        table.add_row(f["severity"], f["rule"], f["network"], f["container"], f["message"])
                    console.print(table)
            elif action == "registry":
                render_subnets_table(console, catalog, engine=engine)
            elif action == "sync_ipam":
                pruned = sync_ipam_with_docker(catalog, engine)
                table = new_table(t("net.table.sync_title"))
                table.add_column(t("net.col.network"), style="bold cyan")
                table.add_column(t("net.col.state"), style="yellow")
                if not pruned:
                    table.add_row("-", t("net.sync_clean"))
                else:
                    for name in pruned:
                        table.add_row(name, t("net.state.pruned"))
                console.print(table)
        except (DockerEngineError, ValueError, RuntimeError) as exc:
            console.print(f"\n[red]{t('net.error', err=exc)}[/red]")
        wait_back(console, acronyms=net_acronyms)
