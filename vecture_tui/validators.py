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
RCLONE_REMOTE_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{1,31}$")
VFS_CACHE_MODES: tuple[str, ...] = ("full", "writes", "minimal", "off")
RCLONE_SIZE_RE = re.compile(r"^[0-9]+[KMGTPE]?$", re.IGNORECASE)
RCLONE_DURATION_RE = re.compile(r"^[0-9]+(ms|s|m|h|d)$")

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


def validate_rclone_remote_name(name: str) -> tuple[bool, str]:
    """Validate an Rclone remote section name (alphanumeric, hyphen, underscore)."""
    value = name.strip()
    if not RCLONE_REMOTE_NAME_RE.match(value):
        return (
            False,
            "Remote name must match ^[a-zA-Z][a-zA-Z0-9_-]{1,31}$ (2-32 chars, no spaces or colons).",
        )
    return True, value


def validate_vfs_cache_mode(mode: str) -> tuple[bool, str]:
    """Validate Rclone --vfs-cache-mode value."""
    value = mode.strip().lower()
    if value not in VFS_CACHE_MODES:
        return False, f"VFS cache mode must be one of: {', '.join(VFS_CACHE_MODES)}."
    return True, value


def validate_rclone_size(value: str) -> tuple[bool, str]:
    """Validate Rclone size value (e.g. 20G, 512M, 1T)."""
    cleaned = value.strip()
    if not RCLONE_SIZE_RE.match(cleaned):
        return False, "Size must match ^[0-9]+[KMGTPE]?$ (e.g. 20G, 512M, 1T)."
    return True, cleaned


def validate_rclone_duration(value: str) -> tuple[bool, str]:
    """Validate Rclone duration value (e.g. 5s, 15s, 24h)."""
    cleaned = value.strip()
    if not RCLONE_DURATION_RE.match(cleaned):
        return False, "Duration must match ^[0-9]+(ms|s|m|h|d)$ (e.g. 5s, 15s, 24h)."
    return True, cleaned


def validate_numeric_id(value: str | int) -> tuple[bool, str]:
    """Validate non-negative POSIX UID/GID (0..65534)."""
    raw = str(value).strip()
    if not raw.isdigit():
        return False, "UID/GID must be a non-negative integer (0..65534)."
    num = int(raw)
    if not (0 <= num <= 65534):
        return False, "UID/GID must be between 0 and 65534."
    return True, str(num)
