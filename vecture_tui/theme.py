"""Shared Rich and Questionary visual theme, layout, and table helpers for Vecture."""

from __future__ import annotations

from typing import Any

import questionary
from prompt_toolkit.filters import IsDone
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.layout.containers import ConditionalContainer, HSplit, Window, WindowAlign
from prompt_toolkit.layout.controls import FormattedTextControl
from questionary import Style
from rich.align import Align
from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from vecture_tui import __version__
from vecture_tui.i18n import t

VECTURE_PROMPT_STYLE = Style(
    [
        ("qmark", "fg:#00E5FF bold"),
        ("question", "fg:#E5E7EB bold"),
        ("answer", "fg:#00E5FF bold"),
        ("pointer", "fg:#00E5FF bold"),
        ("highlighted", "fg:#00E5FF bold"),
        ("selected", "fg:#0E7490 bold"),
        ("separator", "fg:#4B5563"),
        ("instruction", "fg:#6B7280"),
        ("text", "fg:#D1D5DB"),
    ]
)


def footer_credits() -> str:
    """Return localized footer credits string for the active language."""
    return t("common.footer_credits", version=__version__)


def clear_screen(console: Console, section: str | None = None) -> None:
    """Clear terminal output and optionally render a branded section header."""
    console.clear()
    if section:
        console.print()
        console.print(Rule(f"[bold #00E5FF]{section}[/]", style="#0E7490"))
        console.print()


def new_table(title: str) -> Table:
    """Create a full-width Rich Table styled with Vecture Petrol Blue and Electric Cyan."""
    return Table(
        title=f"[bold #00E5FF]{title}[/]",
        border_style="#0E7490",
        header_style="bold #00E5FF",
        padding=(0, 1),
        show_lines=False,
        expand=True,
    )


def render_acronym_legend(console: Console, items: list[tuple[str, str]]) -> None:
    """Render a centered acronym reference footer below content."""
    parts = [f"[bold #00E5FF]{code}[/] [#9CA3AF]{desc}[/]" for code, desc in items]
    console.print()
    console.print(
        Panel(
            Align.center(Text.from_markup("   ·   ".join(parts))),
            title=f"[#6B7280]{t('common.acronyms_title')}[/]",
            title_align="center",
            border_style="#374151",
            padding=(0, 1),
        )
    )


def render_footer(
    console: Console,
    acronyms: list[tuple[str, str]] | None = None,
) -> None:
    """Render optional acronym legend, full-width divider, and centered credits after content."""
    if acronyms:
        render_acronym_legend(console, acronyms)
    console.print()
    console.print(Rule(style="#0F4C5C"))
    console.print(Align.center(Text(footer_credits(), style="#6B7280")))
    console.print()


def _build_acronyms_tokens(acronyms: list[tuple[str, str]]) -> FormattedText:
    """Build prompt_toolkit formatted tokens for the acronym legend."""
    tokens: list[tuple[str, str]] = [("fg:#6B7280", f"{t('common.acronyms_prefix')} ")]
    for idx, (code, desc) in enumerate(acronyms):
        if idx > 0:
            tokens.append(("fg:#4B5563", "  ·  "))
        tokens.append(("fg:#00E5FF bold", code))
        tokens.append(("fg:#9CA3AF", f" {desc}"))
    return FormattedText(tokens)


def select_with_footer(
    message: str,
    choices: list[Any],
    acronyms: list[tuple[str, str]] | None = None,
    default: Any = None,
) -> Any:
    """Run questionary.select with full-width divider, acronym legend, and centered credits."""
    q = questionary.select(
        message,
        choices=choices,
        default=default,
        style=VECTURE_PROMPT_STYLE,
    )
    container = getattr(getattr(q, "application", None), "layout", None)
    root = getattr(container, "container", None)
    children = getattr(root, "children", None)
    if isinstance(children, list):
        footer_rows: list[Any] = [Window(height=1, char=" ")]
        if acronyms:
            footer_rows.append(
                Window(
                    content=FormattedTextControl(lambda: _build_acronyms_tokens(acronyms)),
                    align=WindowAlign.CENTER,
                    wrap_lines=True,
                    dont_extend_height=True,
                )
            )
            footer_rows.append(Window(height=1, char=" "))
        footer_rows.append(Window(height=1, char="─", style="fg:#0F4C5C"))
        footer_rows.append(
            Window(
                content=FormattedTextControl(lambda: FormattedText([("fg:#6B7280", footer_credits())])),
                align=WindowAlign.CENTER,
                dont_extend_height=True,
                wrap_lines=True,
            )
        )
        children.append(ConditionalContainer(HSplit(footer_rows), filter=~IsDone()))
    return q.ask()


def wait_back(
    console: Console,
    acronyms: list[tuple[str, str]] | None = None,
    label: str | None = None,
) -> None:
    """Render footer after content and pause on a single selectable Back option."""
    render_footer(console, acronyms=acronyms)
    questionary.select(
        "",
        choices=[label or t("common.back_to_menu")],
        style=VECTURE_PROMPT_STYLE,
        qmark="",
    ).ask()
