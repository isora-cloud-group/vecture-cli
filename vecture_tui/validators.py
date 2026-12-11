"""Input validation and secret generation utilities for vecture-cli."""

from __future__ import annotations

import re
import secrets
import string

RESERVED_WORDS: frozenset[str] = frozenset(
    {
        "gtw",
        "cdv",
        "uob",
        "dtz",
        "egb",
        "apm",
        "std",
        "iso",
        "amb",
        "app",
        "wrk",
        "dbs",
        "global",
        "core",
    }
)

ORG_ACRONYM_RE = re.compile(r"^[a-z0-9]{3,5}$")
PKG_CODE_RE = re.compile(r"^[a-z0-9]{3,4}$")
SQL_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{2,31}$")
CONTAINER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,63}$")

# Safe password alphabet excluding +, /, =, quotes, and URI-breaking characters
SAFE_PASSWORD_ALPHABET = string.ascii_letters + string.digits


def validate_org_acronym(acronym: str) -> tuple[bool, str]:
    """Validate organization acronym (3-5 lowercase alphanumeric, non-reserved)."""
    value = acronym.strip()
    if not ORG_ACRONYM_RE.match(value):
        return False, "Acronym must match ^[a-z0-9]{3,5}$ (3 to 5 lowercase alphanumeric chars)."
    if value in RESERVED_WORDS:
        return False, f"'{value}' is a reserved Vecture keyword."
    return True, value


def validate_pkg_code(code: str) -> tuple[bool, str]:
    """Validate package or acronym code (3-4 lowercase alphanumeric chars, non-reserved)."""
    value = code.strip()
    if not PKG_CODE_RE.match(value):
        return False, "Code must match ^[a-z0-9]{3,4}$ (3 to 4 lowercase alphanumeric chars)."
    if value in RESERVED_WORDS:
        return False, f"'{value}' is a reserved Vecture keyword."
    return True, value


def validate_sql_identifier(name: str) -> tuple[bool, str]:
    """Validate SQL role or database identifier strictly to prevent injection."""
    value = name.strip()
    if not SQL_IDENT_RE.match(value):
        return (
            False,
            "SQL identifier must match ^[a-z][a-z0-9_]{2,31}$ (lowercase letters, digits, underscore).",
        )
    return True, value


def validate_port(port: int) -> tuple[bool, str]:
    """Validate TCP port range."""
    if not (1 <= port <= 65535):
        return False, "Port must be between 1 and 65535."
    return True, str(port)


def generate_safe_password(length: int = 24) -> str:
    """Generate a cryptographically secure password safe for URIs and SQL."""
    return "".join(secrets.choice(SAFE_PASSWORD_ALPHABET) for _ in range(length))
