"""Live topology tree visualization and SSH inspection tunnel builder."""

from __future__ import annotations

import re
from typing import Any

import questionary
from questionary import Choice
from rich.console import Console
from rich.panel import Panel
from rich.tree import Tree

from vecture_tui.catalog import VectureCatalog
from vecture_tui.docker_engine import DockerEngine, DockerEngineError
from vecture_tui.i18n import t
from vecture_tui.theme import VECTURE_PROMPT_STYLE, clear_screen, select_with_footer, wait_back
from vecture_tui.validators import validate_port

_SSH_HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def build_topology_data(
    catalog: VectureCatalog,
    engine: DockerEngine,
) -> dict[str, list[dict[str, Any]]]:
    """Group live Docker containers by organization with network IPs and open TCP streams."""
    exposures = catalog.list_tcp_exposures()
    open_ports_by_amb: dict[str, list[int]] = {}
    for exp in exposures:
        if exp["enabled"]:
            open_ports_by_amb.setdefault(exp["ambassador_container"], []).append(int(exp["port"]))

    registered_orgs = {org["acronym"] for org in catalog.list_organizations()}
    grouped: dict[str, list[dict[str, Any]]] = {acr: [] for acr in sorted(registered_orgs)}

    for container in engine.list_containers(all_containers=True):
        name = (container.name or "").lstrip("/")
        attrs = getattr(container, "attrs", {}) or {}
        nets = (attrs.get("NetworkSettings", {}) or {}).get("Networks", {}) or {}
        net_ips = {
            net_name: (net_info.get("IPAddress") or "unassigned")
            for net_name, net_info in sorted(nets.items())
        }
        prefix = name.split("-")[0] if "-" in name else "unassigned"
        org_key = prefix if prefix in registered_orgs or "-" in name else "unassigned"
        grouped.setdefault(org_key, []).append(
            {
                "name": name,
                "status": getattr(container, "status", "unknown"),
                "networks": net_ips,
                "exposed_ports": sorted(open_ports_by_amb.get(name, [])),
            }
        )
    return grouped


def build_ssh_tunnel_command(
    local_port: int,
    container_ip: str,
    db_port: int,
    ssh_user: str,
    ssh_host: str,
) -> str:
    """Construct a loopback-bound SSH tunnel command without opening Docker host ports."""
    ok, msg = validate_port(local_port)
    if not ok:
        raise ValueError(f"Local port invalid: {msg}")
    ok, msg = validate_port(db_port)
    if not ok:
        raise ValueError(f"Target service port invalid: {msg}")

    ip_clean = container_ip.strip()
    user_clean = ssh_user.strip()
    host_clean = ssh_host.strip()
    if not _SSH_HOST_RE.match(ip_clean):
        raise ValueError("Invalid container IP/host.")
    if not _SSH_HOST_RE.match(user_clean):
        raise ValueError("Invalid SSH username.")
    if not _SSH_HOST_RE.match(host_clean):
        raise ValueError("Invalid SSH host.")

    return f"ssh -N -L 127.0.0.1:{local_port}:{ip_clean}:{db_port} {user_clean}@{host_clean}"


def render_topology_tree(
    console: Console,
    catalog: VectureCatalog,
    engine: DockerEngine,
) -> None:
    """Render the live Rich tree of organizations, containers, internal IPs, and TCP streams."""
    grouped = build_topology_data(catalog, engine)
    root = Tree(f"[bold cyan]{t('topo.root_title')}[/bold cyan]")

    if not grouped:
        console.print(f"[yellow]{t('topo.empty')}[/yellow]")
        return

    for org_key in sorted(grouped):
        items = grouped[org_key]
        org_branch = root.add(
            f"[bold magenta]DTZ: {org_key}[/bold magenta] {t('topo.containers_count', count=len(items))}"
        )
        if not items:
            org_branch.add(f"[dim]{t('topo.no_containers')}[/dim]")
            continue
        for item in sorted(items, key=lambda x: x["name"]):
            status_color = "green" if item["status"] == "running" else "red"
            badge = ""
            if item["exposed_ports"]:
                ports_str = ",".join(str(p) for p in item["exposed_ports"])
                badge = f" [bold yellow][TCP EXPOSED :{ports_str}][/bold yellow]"
            c_node = org_branch.add(
                f"[bold]{item['name']}[/bold] ([{status_color}]{item['status']}[/{status_color}]){badge}"
            )
            for net_name, ip_addr in item["networks"].items():
                c_node.add(f"[cyan]{net_name}[/cyan]: {ip_addr}")

    console.print(root)


def run_topology_menu(
    console: Console,
    catalog: VectureCatalog,
    engine: DockerEngine,
) -> None:
    """Interactive submenu for live topology inspection and SSH tunnel generation."""
    while True:
        topo_acronyms = [
            ("DTZ", t("acr_desc.DTZ")),
            ("TCP", t("acr_desc.TCP")),
            ("SSH", t("acr_desc.SSH")),
        ]
        clear_screen(console, t("topo.section"))
        menu_items = [
            ("tree", t("topo.menu.tree")),
            ("ssh", t("topo.menu.ssh")),
        ]
        labels = dict(menu_items)
        choices = [Choice(title=lbl, value=val) for val, lbl in menu_items]
        choices.append(Choice(title=t("common.back_to_main"), value="back"))

        action = select_with_footer(
            t("topo.prompt"),
            choices=choices,
            acronyms=topo_acronyms,
        )
        if not action or action == "back":
            return

        clear_screen(console, t("topo.section_action", action=labels.get(action, action)))

        try:
            if action == "tree":
                render_topology_tree(console, catalog, engine)
            elif action == "ssh":
                containers = engine.list_containers(all_containers=True)
                target_choices: list[str] = []
                ip_lookup: dict[str, str] = {}
                for c in containers:
                    name = (c.name or "").lstrip("/")
                    nets = ((getattr(c, "attrs", {}) or {}).get("NetworkSettings", {}) or {}).get(
                        "Networks", {}
                    ) or {}
                    ips = [n.get("IPAddress") for n in nets.values() if n.get("IPAddress")]
                    if ips:
                        target_choices.append(name)
                        ip_lookup[name] = ips[0]

                if target_choices:
                    chosen = questionary.select(
                        t("topo.prompt.target_container"),
                        choices=sorted(target_choices),
                        style=VECTURE_PROMPT_STYLE,
                    ).ask()
                    if not chosen:
                        continue
                    default_ip = ip_lookup[chosen]
                else:
                    default_ip = ""

                ip_addr = questionary.text(t("topo.prompt.ip"), default=default_ip, style=VECTURE_PROMPT_STYLE).ask()
                db_port_raw = questionary.text(t("topo.prompt.db_port"), default="5432", style=VECTURE_PROMPT_STYLE).ask()
                local_port_raw = questionary.text(t("topo.prompt.local_port"), default="15432", style=VECTURE_PROMPT_STYLE).ask()
                ssh_user = questionary.text(t("topo.prompt.ssh_user"), default="root", style=VECTURE_PROMPT_STYLE).ask()
                ssh_host = questionary.text(t("topo.prompt.ssh_host"), style=VECTURE_PROMPT_STYLE).ask()
                if not all([ip_addr, db_port_raw, local_port_raw, ssh_user, ssh_host]):
                    continue

                cmd = build_ssh_tunnel_command(
                    local_port=int(local_port_raw),
                    container_ip=ip_addr,
                    db_port=int(db_port_raw),
                    ssh_user=ssh_user,
                    ssh_host=ssh_host,
                )
                console.print(Panel(cmd, title=t("topo.panel.ssh_title"), border_style="cyan"))
        except (DockerEngineError, ValueError) as exc:
            console.print(f"[red]{t('topo.error', err=exc)}[/red]")
        wait_back(console, acronyms=topo_acronyms)
