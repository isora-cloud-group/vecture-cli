"""Official 3-letter Vecture acronym catalog management."""

from __future__ import annotations

from typing import Any

import questionary
from questionary import Choice
from rich.console import Console
from rich.table import Table

from vecture_tui.catalog import VectureCatalog
from vecture_tui.i18n import t
from vecture_tui.theme import VECTURE_PROMPT_STYLE, clear_screen, new_table, select_with_footer, wait_back
from vecture_tui.validators import validate_pkg_code

VALID_ACRONYM_CATEGORIES = ("block", "mode", "role", "engine", "app")


def list_acronyms_filtered(
    catalog: VectureCatalog,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """Return official acronyms optionally filtered by category."""
    if category and category not in VALID_ACRONYM_CATEGORIES:
        raise ValueError(
            f"Invalid category '{category}'. Expected one of {', '.join(VALID_ACRONYM_CATEGORIES)}."
        )
    return catalog.list_acronyms(category=category)


def register_acronym(
    catalog: VectureCatalog,
    code: str,
    category: str,
    description: str,
) -> dict[str, str]:
    """Validate and register a new official Vecture acronym."""
    cleaned_code = code.strip().lower()
    ok, msg = validate_pkg_code(cleaned_code)
    if not ok:
        raise ValueError(msg)

    cleaned_cat = category.strip().lower()
    if cleaned_cat not in VALID_ACRONYM_CATEGORIES:
        raise ValueError(
            f"Invalid category '{cleaned_cat}'. Expected one of {', '.join(VALID_ACRONYM_CATEGORIES)}."
        )

    cleaned_desc = description.strip()
    if not cleaned_desc:
        raise ValueError("Acronym description cannot be empty.")

    existing = {row["code"] for row in catalog.list_acronyms()}
    if cleaned_code in existing:
        raise ValueError(f"Acronym '{cleaned_code}' already exists.")

    catalog.add_acronym(cleaned_code, cleaned_cat, cleaned_desc)
    return {"code": cleaned_code, "category": cleaned_cat, "description": cleaned_desc}


def render_acronyms_table(
    console: Console,
    catalog: VectureCatalog,
    category: str | None = None,
) -> None:
    """Display official Vecture abbreviations in a Rich table."""
    rows = list_acronyms_filtered(catalog, category=category)
    title = t("acr.table.title_cat", category=category) if category else t("acr.table.title")
    table = new_table(title)
    table.add_column(t("acr.col.code"), style="bold cyan")
    table.add_column(t("acr.col.category"), style="magenta")
    table.add_column(t("acr.col.description"))

    for row in rows:
        table.add_row(row["code"], row["category"], row["description"])
    console.print(table)


def run_acronyms_menu(console: Console, catalog: VectureCatalog) -> None:
    """Interactive submenu for browsing and adding standard 3-letter acronyms."""
    while True:
        clear_screen(console, t("acr.section"))
        menu_items = [
            ("list", t("acr.menu.list")),
            ("filter", t("acr.menu.filter")),
            ("add", t("acr.menu.add")),
        ]
        labels = dict(menu_items)
        choices = [Choice(title=lbl, value=val) for val, lbl in menu_items]
        choices.append(Choice(title=t("common.back_to_main"), value="back"))

        action = select_with_footer(t("acr.section"), choices=choices)
        if not action or action == "back":
            return

        clear_screen(console, t("acr.section_action", action=labels.get(action, action)))

        try:
            if action == "list":
                render_acronyms_table(console, catalog)
            elif action == "filter":
                cat = questionary.select(
                    t("acr.prompt.category"),
                    choices=list(VALID_ACRONYM_CATEGORIES),
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if cat:
                    render_acronyms_table(console, catalog, category=cat)
            elif action == "add":
                code = questionary.text(t("acr.prompt.new_code"), style=VECTURE_PROMPT_STYLE).ask()
                if not code:
                    continue
                cat = questionary.select(
                    t("acr.prompt.category"),
                    choices=["app", "engine", "role", "mode", "block"],
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if not cat:
                    continue
                desc = questionary.text(t("acr.prompt.desc"), style=VECTURE_PROMPT_STYLE).ask()
                if not desc:
                    continue
                created = register_acronym(catalog, code, cat, desc)
                console.print(
                    f"[green]{t('acr.added', code=created['code'], category=created['category'], description=created['description'])}[/green]"
                )
        except ValueError as exc:
            console.print(f"[red]{t('acr.error', err=exc)}[/red]")
        wait_back(console)
