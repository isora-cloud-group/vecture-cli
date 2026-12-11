"""Organization (tenant / DTZ) management module for Vecture."""

from __future__ import annotations

from typing import Any

import questionary
from questionary import Choice
from rich.console import Console
from rich.table import Table

from vecture_tui.catalog import VectureCatalog
from vecture_tui.docker_engine import DockerEngine, DockerEngineError
from vecture_tui.i18n import t
from vecture_tui.theme import VECTURE_PROMPT_STYLE, clear_screen, new_table, select_with_footer, wait_back
from vecture_tui.validators import validate_org_acronym


def register_organization(
    catalog: VectureCatalog,
    acronym: str,
    full_name: str,
    base_path: str,
) -> dict[str, Any]:
    """Validate and register a new tenant organization in the catalog."""
    cleaned_acronym = acronym.strip().lower()
    ok, msg = validate_org_acronym(cleaned_acronym)
    if not ok:
        raise ValueError(msg)

    cleaned_name = full_name.strip()
    if not cleaned_name:
        raise ValueError("Organization full name cannot be empty.")

    cleaned_path = base_path.strip()
    if not cleaned_path:
        raise ValueError("Organization base path cannot be empty.")

    if catalog.get_organization(cleaned_acronym) is not None:
        raise ValueError(f"Organization '{cleaned_acronym}' is already registered.")

    catalog.register_organization(cleaned_acronym, cleaned_name, cleaned_path)
    return catalog.get_organization(cleaned_acronym) or {
        "acronym": cleaned_acronym,
        "full_name": cleaned_name,
        "base_path": cleaned_path,
    }


def unregister_organization(
    catalog: VectureCatalog,
    engine: DockerEngine,
    acronym: str,
) -> bool:
    """Remove an organization from the catalog only if it has no live containers."""
    acr = acronym.strip().lower()
    if catalog.get_organization(acr) is None:
        raise ValueError(f"Organization '{acr}' is not registered.")

    try:
        containers = engine.list_containers(all_containers=True)
    except DockerEngineError:
        containers = []

    active = [
        (c.name or "").lstrip("/")
        for c in containers
        if isinstance(getattr(c, "name", None), str) and c.name.lstrip("/").startswith(f"{acr}-")
    ]
    if active:
        raise ValueError(
            f"Cannot unregister '{acr}' while Docker containers exist: {', '.join(sorted(active)[:5])}."
        )
    return catalog.delete_organization(acr)


def list_organizations_status(
    catalog: VectureCatalog,
    engine: DockerEngine,
) -> list[dict[str, Any]]:
    """Return registered organizations enriched with live Docker EGB, CDV, and APM counts."""
    orgs = catalog.list_organizations()
    try:
        containers = engine.list_containers(all_containers=True)
        docker_available = True
    except DockerEngineError:
        containers = []
        docker_available = False

    enriched: list[dict[str, Any]] = []
    for org in orgs:
        acr = org["acronym"]
        prefix = f"{acr}-"
        egb_running = 0
        egb_total = 0
        cdv_running = 0
        cdv_total = 0
        apm_packages: set[str] = set()
        apm_running = 0

        for container in containers:
            name = (container.name or "").lstrip("/")
            if not name.startswith(prefix):
                continue
            parts = name.split("-")
            if len(parts) < 3:
                continue
            status = getattr(container, "status", "unknown")
            block = parts[1]
            if block == "gtw":
                egb_total += 1
                if status == "running":
                    egb_running += 1
            elif block == "cdv":
                cdv_total += 1
                if status == "running":
                    cdv_running += 1
            elif parts[2] in ("std", "iso"):
                apm_packages.add(f"{block} ({parts[2]})")
                if status == "running":
                    apm_running += 1

        enriched.append(
            {
                "acronym": acr,
                "full_name": org["full_name"],
                "base_path": org["base_path"],
                "created_at": org["created_at"],
                "docker_available": docker_available,
                "egb_status": (
                    f"{egb_running}/{egb_total} up" if docker_available else "Docker offline"
                ),
                "cdv_status": (
                    f"{cdv_running}/{cdv_total} up" if docker_available else "Docker offline"
                ),
                "apm_count": len(apm_packages),
                "apm_running": apm_running,
                "apm_packages": sorted(apm_packages),
            }
        )
    return enriched


def render_organizations_table(
    console: Console,
    catalog: VectureCatalog,
    engine: DockerEngine,
) -> None:
    """Render registered organizations and their live container summary."""
    rows = list_organizations_status(catalog, engine)
    table = new_table(t("org.table.title"))
    table.add_column(t("org.col.acronym"), style="bold cyan")
    table.add_column(t("org.col.full_name"))
    table.add_column(t("org.col.base_path"), style="dim")
    table.add_column(t("org.col.egb"), style="green")
    table.add_column(t("org.col.cdv"), style="magenta")
    table.add_column(t("org.col.apms"), justify="right", style="yellow")

    if not rows:
        console.print(f"[yellow]{t('org.empty')}[/yellow]")
        return

    for row in rows:
        apm_label = (
            f"{row['apm_count']} ({row['apm_running']} {t('header.running')})"
            if row["docker_available"]
            else "-"
        )
        table.add_row(
            row["acronym"],
            row["full_name"],
            row["base_path"],
            row["egb_status"],
            row["cdv_status"],
            apm_label,
        )
    console.print(table)


def run_organizations_menu(
    console: Console,
    catalog: VectureCatalog,
    engine: DockerEngine,
) -> None:
    """Interactive submenu for managing tenant organizations."""
    while True:
        org_acronyms = [
            ("DTZ", t("acr_desc.DTZ")),
            ("EGB", t("acr_desc.EGB")),
            ("CDV", t("acr_desc.CDV")),
            ("APM", t("acr_desc.APM")),
        ]
        clear_screen(console, t("org.section"))
        action = select_with_footer(
            t("org.section"),
            choices=[
                Choice(title=t("org.menu.list"), value="list"),
                Choice(title=t("org.menu.register"), value="register"),
                Choice(title=t("org.menu.unregister"), value="unregister"),
                Choice(title=t("common.back_to_main"), value="back"),
            ],
            acronyms=org_acronyms,
        )
        if not action or action == "back":
            return

        action_labels = {
            "list": t("org.menu.list"),
            "register": t("org.menu.register"),
            "unregister": t("org.menu.unregister"),
        }
        clear_screen(console, t("org.section_action", action=action_labels.get(action, action)))

        if action == "list":
            render_organizations_table(console, catalog, engine)
            wait_back(console, acronyms=org_acronyms)
        elif action == "register":
            acronym = questionary.text(t("org.prompt.acronym"), style=VECTURE_PROMPT_STYLE).ask()
            if acronym is None:
                continue
            full_name = questionary.text(t("org.prompt.full_name"), style=VECTURE_PROMPT_STYLE).ask()
            if full_name is None:
                continue
            default_path = f"/opt/vecture/orgs/{acronym.strip().lower()}"
            base_path = questionary.text(t("org.prompt.base_path"), default=default_path, style=VECTURE_PROMPT_STYLE).ask()
            if base_path is None:
                continue
            try:
                org = register_organization(catalog, acronym, full_name, base_path)
                table = new_table(t("org.registered_title"))
                table.add_column(t("org.col.acronym"), style="bold cyan")
                table.add_column(t("org.col.full_name"))
                table.add_column(t("org.col.base_path"), style="dim")
                table.add_column(t("common.col_status"), style="green")
                table.add_row(org["acronym"], org["full_name"], org["base_path"], t("org.registered_status"))
                console.print(table)
            except Exception as exc:
                console.print(f"[red]{t('org.register_error', err=exc)}[/red]")
            wait_back(console, acronyms=org_acronyms)
        elif action == "unregister":
            orgs = [o["acronym"] for o in catalog.list_organizations()]
            if not orgs:
                console.print(f"[yellow]{t('org.empty')}[/yellow]")
                wait_back(console, acronyms=org_acronyms)
                continue
            target_org = questionary.select(
                t("org.prompt.select_unregister"),
                choices=orgs,
                style=VECTURE_PROMPT_STYLE,
            ).ask()
            if not target_org:
                continue
            confirm = questionary.confirm(
                t("org.prompt.confirm_unregister", org=target_org),
                default=False,
                style=VECTURE_PROMPT_STYLE,
            ).ask()
            if not confirm:
                continue
            try:
                unregister_organization(catalog, engine, target_org)
                table = new_table(t("org.unregistered_title"))
                table.add_column(t("org.col.acronym"), style="bold cyan")
                table.add_column(t("common.col_status"), style="yellow")
                table.add_row(target_org, t("org.unregistered_status"))
                console.print(table)
            except Exception as exc:
                console.print(f"[red]{t('org.unregister_error', err=exc)}[/red]")
            wait_back(console, acronyms=org_acronyms)
