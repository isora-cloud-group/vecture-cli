"""Immutable change log viewer, filter, and JSON/Markdown exporter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import questionary
from questionary import Choice
from rich.console import Console
from rich.table import Table

from vecture_tui.catalog import VectureCatalog
from vecture_tui.i18n import t
from vecture_tui.theme import VECTURE_PROMPT_STYLE, clear_screen, new_table, select_with_footer, wait_back

_STATUS_STYLE = {
    "SUCCESS": "green",
    "WARNING": "bold yellow",
    "ERROR": "bold red",
}


def query_change_logs(
    catalog: VectureCatalog,
    org_acronym: str | None = None,
    module: str | None = None,
    status: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Retrieve change log entries using optional filters."""
    return catalog.list_change_logs(
        org_acronym=org_acronym,
        module=module,
        status=status,
        limit=limit,
    )


def export_audit_report(
    catalog: VectureCatalog,
    output_path: Path,
    fmt: str = "json",
    org_acronym: str | None = None,
    module: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> Path:
    """Export filtered change logs to JSON or Markdown and record the export action."""
    exported = catalog.export_change_logs(
        output_path=output_path,
        fmt=fmt,
        org_acronym=org_acronym,
        module=module,
        status=status,
        limit=limit,
    )
    catalog.log_change(
        org_acronym=org_acronym,
        module="AUDIT",
        action="EXPORT_LOGS",
        target=str(exported),
        details={"format": fmt, "module_filter": module, "status_filter": status},
        status="SUCCESS",
    )
    return exported


def render_change_logs_table(
    console: Console,
    rows: list[dict[str, Any]],
    title: str | None = None,
) -> None:
    """Render change log entries as a color-coded Rich table."""
    if not rows:
        console.print(f"[yellow]{t('audit.empty')}[/yellow]")
        return

    table = new_table(title or t("audit.table.title"))
    table.add_column(t("audit.col.id"), justify="right", style="dim")
    table.add_column(t("audit.col.timestamp"), style="cyan")
    table.add_column(t("audit.col.org"), style="magenta")
    table.add_column(t("audit.col.module"), style="blue")
    table.add_column(t("audit.col.action"))
    table.add_column(t("audit.col.target"), style="white")
    table.add_column(t("common.col_status"))

    for row in rows:
        st = row["status"]
        style = _STATUS_STYLE.get(st, "white")
        table.add_row(
            str(row["id"]),
            str(row["timestamp"]),
            row["org_acronym"] or "global",
            row["module"],
            row["action"],
            row["target"],
            f"[{style}]{st}[/{style}]",
        )
    console.print(table)


def run_audit_logs_menu(console: Console, catalog: VectureCatalog) -> None:
    """Interactive submenu for viewing, filtering, and exporting audit logs."""
    org_filter: str | None = None
    module_filter: str | None = None
    status_filter: str | None = None

    while True:
        clear_screen(console, t("audit.section"))
        menu_items = [
            ("view", t("audit.menu.view")),
            ("filter", t("audit.menu.filter")),
            ("clear", t("audit.menu.clear")),
            ("export", t("audit.menu.export")),
        ]
        labels = dict(menu_items)
        choices = [Choice(title=lbl, value=val) for val, lbl in menu_items]
        choices.append(Choice(title=t("common.back_to_main"), value="back"))

        action = select_with_footer(t("audit.section"), choices=choices)
        if not action or action == "back":
            return

        clear_screen(console, t("audit.section_action", action=labels.get(action, action)))

        if action == "view":
            rows = query_change_logs(
                catalog,
                org_acronym=org_filter,
                module=module_filter,
                status=status_filter,
                limit=50,
            )
            render_change_logs_table(console, rows)
        elif action == "filter":
            all_lbl = t("common.all")
            orgs = [all_lbl] + [o["acronym"] for o in catalog.list_organizations()]
            chosen_org = questionary.select(t("audit.prompt.org"), choices=orgs, style=VECTURE_PROMPT_STYLE).ask()
            org_filter = None if not chosen_org or chosen_org == all_lbl else chosen_org

            chosen_mod = questionary.select(
                t("audit.prompt.module"),
                choices=[all_lbl, "ORG", "NET", "DB", "STREAM", "ACRONYM", "AUDIT", "I18N"],
                style=VECTURE_PROMPT_STYLE,
            ).ask()
            module_filter = None if not chosen_mod or chosen_mod == all_lbl else chosen_mod

            chosen_status = questionary.select(
                t("audit.prompt.status"),
                choices=[all_lbl, "SUCCESS", "WARNING", "ERROR"],
                style=VECTURE_PROMPT_STYLE,
            ).ask()
            status_filter = None if not chosen_status or chosen_status == all_lbl else chosen_status

            rows = query_change_logs(
                catalog,
                org_acronym=org_filter,
                module=module_filter,
                status=status_filter,
                limit=50,
            )
            render_change_logs_table(console, rows)
        elif action == "clear":
            org_filter = None
            module_filter = None
            status_filter = None
            console.print(f"[green]{t('audit.filters_cleared')}[/green]")
        elif action == "export":
            fmt = questionary.select(t("audit.prompt.format"), choices=["json", "md"], style=VECTURE_PROMPT_STYLE).ask()
            if not fmt:
                continue
            default_name = f"vecture_audit_report.{fmt}"
            out_raw = questionary.text(t("audit.prompt.output"), default=default_name, style=VECTURE_PROMPT_STYLE).ask()
            if not out_raw:
                continue
            try:
                exported = export_audit_report(
                    catalog,
                    output_path=Path(out_raw),
                    fmt=fmt,
                    org_acronym=org_filter,
                    module=module_filter,
                    status=status_filter,
                )
                console.print(f"[green]{t('audit.exported', path=exported)}[/green]")
            except Exception as exc:
                console.print(f"[red]{t('audit.export_error', err=exc)}[/red]")
        wait_back(console)
