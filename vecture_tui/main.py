"""Vecture Control Plane TUI and CLI entrypoint."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Sequence

from questionary import Choice
from rich.align import Align
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from vecture_tui import __version__
from vecture_tui.catalog import DEFAULT_DB_PATH, VectureCatalog
from vecture_tui.docker_engine import DockerEngine, DockerEngineError
from vecture_tui.i18n import (
    USER_LOCALES_DIR,
    available_locales,
    get_language,
    reload_locales,
    set_language,
    t,
)
from vecture_tui.modules import (
    acronyms,
    audit_logs,
    databases,
    networks,
    organizations,
    rclone,
    topology,
)
from vecture_tui.theme import (
    clear_screen,
    new_table,
    render_footer,
    select_with_footer,
    wait_back,
)

def _build_armadillo_mascot() -> Text:
    """Build the low-poly Geometric Armadillo ('Vec') in Petrol Blue, Electric Cyan, and Graphite."""
    petrol = "#0E7490"
    deep_petrol = "#0F4C5C"
    cyan = "bold #00E5FF"
    graphite = "#4B5563"
    dark_graphite = "#374151"

    t = Text()
    t.append("      ", style="")
    t.append("/\\", style=petrol)
    t.append("__/\\", style=cyan)
    t.append("__/\\", style=petrol)
    t.append("\n")

    t.append("   __/  ", style=dark_graphite)
    t.append("/", style=deep_petrol)
    t.append("  ", style="")
    t.append("/", style=cyan)
    t.append("  ", style="")
    t.append("/", style=petrol)
    t.append(" \\__\n", style=dark_graphite)

    t.append("  /__", style=dark_graphite)
    t.append("|__", style=deep_petrol)
    t.append("|__", style=cyan)
    t.append("|__", style=petrol)
    t.append("|__", style=cyan)
    t.append("  \\__\n", style=cyan)

    t.append(" /_/  ", style=dark_graphite)
    t.append("//  //  \\\\", style=graphite)
    t.append("  \\_o_)\n", style=cyan)

    t.append("    /_/  /_/   \\_\\", style=dark_graphite)
    return t

VECTURE_ASCII_ART = r"""
 __      __        _
 \ \    / /__  ___| |_ _   _ _ __ ___
  \ \  / / _ \/ __| __| | | | '__/ _ \
   \ \/ /  __/ (__| |_| |_| | | |  __/
    \__/ \___|\___|\__|\__,_|_|  \___|
""".strip("\n")


def _render_header(console: Console, catalog: VectureCatalog, engine: DockerEngine) -> None:
    """Render the Geometric Armadillo ('Vec') ASCII header and live Docker summary."""
    summary = engine.host_summary()
    orgs_count = len(catalog.list_organizations())
    subnets_count = len(catalog.list_subnets())
    base_ip, inc_octet = networks.get_ipam_config(catalog)
    active_lang = get_language()
    base_info = t("header.base_label", base_ip=base_ip, inc_octet=inc_octet, lang=active_lang)

    if summary["connected"]:
        host_line = (
            f"[bold #00E5FF]● Docker {summary['version']}[/]   "
            f"[#9CA3AF]{t('header.containers')}[/] [bold #E5E7EB]{summary['containers_running']}/{summary['containers_total']}[/] {t('header.running')}   "
            f"[#9CA3AF]{t('header.networks')}[/] [bold #E5E7EB]{summary['networks_total']}[/]   "
            f"[#9CA3AF]{t('header.orgs')}[/] [bold #E5E7EB]{orgs_count}[/]   "
            f"[#9CA3AF]{t('header.ipam_subnets')}[/] [bold #E5E7EB]{subnets_count}[/] [#6B7280]({base_info})[/]"
        )
    else:
        host_line = (
            f"[bold yellow]● {t('header.docker_offline')}[/bold yellow] [#6B7280]({summary['error']})[/]   "
            f"[#9CA3AF]{t('header.orgs')}[/] [bold #E5E7EB]{orgs_count}[/]   "
            f"[#9CA3AF]{t('header.ipam_subnets')}[/] [bold #E5E7EB]{subnets_count}[/] [#6B7280]({base_info})[/]"
        )

    hero_grid = Table.grid(padding=(0, 3))
    hero_grid.add_column(no_wrap=True)
    hero_grid.add_column()
    hero_grid.add_row(
        _build_armadillo_mascot(),
        f"[bold #00E5FF]{VECTURE_ASCII_ART}[/]\n\n"
        f"[italic #D1D5DB]{t('header.motto')}[/]\n"
        f"[#9CA3AF]{t('header.control_plane', version=__version__)}[/]\n"
        f"[#6B7280]{t('header.lead_architect')}[/]",
    )

    body = Table.grid(padding=(1, 0), expand=True)
    body.add_row(Align.center(hero_grid))
    body.add_row(Align.center(Text.from_markup(host_line)))

    console.print()
    console.print(Panel(Align.center(body), border_style="#0E7490", padding=(1, 2)))
    console.print()


def _render_footer(console: Console) -> None:
    """Render the operational footer bar after content."""
    render_footer(console)


def _run_language_menu(console: Console, catalog: VectureCatalog) -> None:
    """Interactive switcher for built-in and user drop-in locales."""
    reload_locales()
    clear_screen(console, t("lang.section"))
    locales = available_locales()
    active = get_language()
    choices = [
        Choice(
            title=f"{loc['name']} ({loc['code']}) [{loc['source']}]"
            + (f" — {t('lang.active')}" if loc["code"] == active else ""),
            value=loc["code"],
        )
        for loc in locales
    ]
    choices.append(Choice(title=t("common.back_to_main"), value="__back__"))

    selected = select_with_footer(t("lang.prompt"), choices=choices)
    if not selected or selected == "__back__":
        return

    clear_screen(console, t("lang.section"))
    try:
        lang_code = set_language(selected)
        catalog.set_setting("language", lang_code)
        catalog.log_change(
            org_acronym=None,
            module="I18N",
            action="SET_LANGUAGE",
            target=lang_code,
            details={"language": lang_code},
            status="SUCCESS",
        )
        table = new_table(t("lang.updated_title"))
        table.add_column(t("lang.col_code"), style="bold cyan")
        table.add_column(t("lang.col_name"))
        table.add_column(t("lang.col_source"), style="magenta")
        table.add_column(t("common.col_status"), style="green")
        for loc in available_locales():
            status_txt = t("lang.active") if loc["code"] == lang_code else "-"
            table.add_row(loc["code"], loc["name"], loc["source"], status_txt)
        console.print(table)
        console.print(f"\n[dim]{t('lang.dropin_hint', user_dir=USER_LOCALES_DIR)}[/dim]")
    except ValueError as exc:
        console.print(f"[red]{t('lang.error', err=exc)}[/red]")
    wait_back(console)


def _run_interactive_tui(
    console: Console,
    catalog: VectureCatalog,
    engine: DockerEngine,
) -> int:
    """Run the interactive questionary/Rich control plane menu."""
    while True:
        main_acronyms = [
            ("DTZ", t("acr_desc.DTZ")),
            ("IPAM", t("acr_desc.IPAM")),
            ("TCP", t("acr_desc.TCP")),
            ("SSH", t("acr_desc.SSH")),
        ]
        clear_screen(console)
        _render_header(console, catalog, engine)
        choice = select_with_footer(
            t("menu.main.prompt"),
            choices=[
                Choice(title=t("menu.main.orgs"), value="orgs"),
                Choice(title=t("menu.main.networks"), value="networks"),
                Choice(title=t("menu.main.databases"), value="databases"),
                Choice(title=t("menu.main.rclone"), value="rclone"),
                Choice(title=t("menu.main.topology"), value="topology"),
                Choice(title=t("menu.main.acronyms"), value="acronyms"),
                Choice(title=t("menu.main.audit"), value="audit"),
                Choice(title=t("menu.main.language", lang=get_language().upper()), value="language"),
                Choice(title=t("menu.main.exit"), value="exit"),
            ],
            acronyms=main_acronyms,
        )

        if not choice or choice == "exit":
            _render_footer(console)
            console.print(f"[dim]{t('common.exiting')}[/dim]\n")
            return 0

        console.print()
        if choice == "orgs":
            organizations.run_organizations_menu(console, catalog, engine)
        elif choice == "networks":
            networks.run_networks_menu(console, catalog, engine)
        elif choice == "databases":
            databases.run_databases_menu(console, catalog, engine)
        elif choice == "rclone":
            rclone.run_rclone_menu(console, catalog, engine)
        elif choice == "topology":
            topology.run_topology_menu(console, catalog, engine)
        elif choice == "acronyms":
            acronyms.run_acronyms_menu(console, catalog)
        elif choice == "audit":
            audit_logs.run_audit_logs_menu(console, catalog)
        elif choice == "language":
            _run_language_menu(console, catalog)
        _render_footer(console)


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser supporting TUI and headless subcommands."""
    parser = argparse.ArgumentParser(
        prog="vecture",
        description="Vecture CLI/TUI Control Plane — Isolation by design, not by discipline.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"vecture-cli {__version__}",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"Path to the local SQLite catalog database (default: {DEFAULT_DB_PATH}).",
    )
    parser.add_argument(
        "--lang",
        default=None,
        help="Interface language code (e.g. en, es, or custom JSON locale).",
    )

    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("tui", help="Launch the interactive Control Plane TUI (default).")
    subparsers.add_parser("status", help="Display live Docker host and registered catalog status.")
    subparsers.add_parser("audit", help="Run a live Docker network isolation audit.")

    logs_parser = subparsers.add_parser("logs", help="Query recorded change logs.")
    logs_parser.add_argument("--org", default=None, help="Filter by organization acronym.")
    logs_parser.add_argument("--module", default=None, help="Filter by module (ORG, NET, DB, RCLONE, STREAM, ACRONYM, AUDIT).")
    logs_parser.add_argument("--status", default=None, help="Filter by status (SUCCESS, WARNING, ERROR).")
    logs_parser.add_argument("--limit", type=int, default=50, help="Maximum number of rows to display.")
    return parser


def run(argv: Sequence[str] | None = None) -> int:
    """Entrypoint registered by pyproject.toml (`vecture`)."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    console = Console()
    catalog = VectureCatalog(db_path=args.db)
    engine = DockerEngine()

    requested_lang = args.lang or os.environ.get("VECTURE_LANG") or catalog.get_setting("language") or "en"
    try:
        set_language(requested_lang)
    except ValueError as exc:
        if args.lang:
            console.print(f"[red]{exc}[/red]")
            return 2
        set_language("en")

    if args.command in (None, "tui"):
        return _run_interactive_tui(console, catalog, engine)

    if args.command == "status":
        _render_header(console, catalog, engine)
        organizations.render_organizations_table(console, catalog, engine)
        _render_footer(console)
        return 0

    if args.command == "audit":
        try:
            findings = networks.audit_isolation(catalog, engine)
        except DockerEngineError as exc:
            console.print(f"[red]{t('net.docker_offline', err=exc)}[/red]")
            return 1
        if not findings:
            console.print(f"[bold green]{t('net.table.audit_pass_result')}[/bold green]")
            return 0
        table = new_table(t("net.table.audit_fail_title"))
        table.add_column(t("net.col.severity"), style="bold red")
        table.add_column(t("net.col.rule"))
        table.add_column(t("net.col.network"))
        table.add_column(t("net.col.container"))
        table.add_column(t("net.col.details"))
        for f in findings:
            table.add_row(f["severity"], f["rule"], f["network"], f["container"], f["message"])
        console.print(table)
        return 2 if any(f["severity"] == "CRITICAL" for f in findings) else 0

    if args.command == "logs":
        rows = audit_logs.query_change_logs(
            catalog,
            org_acronym=args.org,
            module=args.module,
            status=args.status,
            limit=args.limit,
        )
        audit_logs.render_change_logs_table(console, rows)
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(run())
