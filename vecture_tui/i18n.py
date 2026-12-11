"""Scalable JSON-based internationalization (i18n) engine for Vecture CLI/TUI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

BUILTIN_LOCALES_DIR = Path(__file__).resolve().parent / "locales"
USER_LOCALES_DIR = Path.home() / ".local" / "share" / "vecture" / "locales"
DEFAULT_LANG = "en"


class Translator:
    """Loads built-in and user drop-in JSON locale catalogs with fallback support."""

    def __init__(
        self,
        builtin_dir: Path = BUILTIN_LOCALES_DIR,
        user_dir: Path = USER_LOCALES_DIR,
        default_lang: str = DEFAULT_LANG,
    ) -> None:
        self.builtin_dir = Path(builtin_dir)
        self.user_dir = Path(user_dir)
        self.default_lang = default_lang
        self._active_lang = default_lang
        self._catalogs: dict[str, dict[str, str]] = {}
        self._meta: dict[str, dict[str, str]] = {}
        self.reload()

    def _load_file(self, path: Path, source: str) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return
        meta = raw.get("_meta") if isinstance(raw.get("_meta"), dict) else {}
        code = str(meta.get("code") or path.stem).strip().lower()
        name = str(meta.get("name") or code.upper()).strip()

        existing = self._catalogs.setdefault(code, {})
        for key, value in raw.items():
            if key == "_meta":
                continue
            if isinstance(value, str):
                existing[key] = value
        self._meta[code] = {"code": code, "name": name, "source": source}

    def reload(self) -> None:
        """Scan built-in and user locale directories for *.json translation files."""
        self._catalogs = {}
        self._meta = {}
        for directory, source in ((self.builtin_dir, "builtin"), (self.user_dir, "user")):
            if not directory.is_dir():
                continue
            for file_path in sorted(directory.glob("*.json")):
                try:
                    self._load_file(file_path, source)
                except (OSError, ValueError):
                    continue

        if self._active_lang not in self._catalogs:
            self._active_lang = (
                self.default_lang
                if self.default_lang in self._catalogs
                else next(iter(self._catalogs), self.default_lang)
            )

    def available_locales(self) -> list[dict[str, str]]:
        """Return discovered locales sorted by language code."""
        return [self._meta[code] for code in sorted(self._meta)]

    def get_language(self) -> str:
        """Return the currently active language code."""
        return self._active_lang

    def set_language(self, lang: str) -> str:
        """Activate a discovered locale by code or raise ValueError if unknown."""
        cleaned = lang.strip().lower()
        if cleaned not in self._catalogs:
            supported = ", ".join(sorted(self._catalogs)) or "none"
            raise ValueError(f"Unsupported language '{lang}'. Available locales: {supported}.")
        self._active_lang = cleaned
        return cleaned

    def t(self, key: str, **kwargs: Any) -> str:
        """Resolve key in active locale -> default_lang -> raw key, formatting safely."""
        active_map = self._catalogs.get(self._active_lang, {})
        fallback_map = self._catalogs.get(self.default_lang, {})
        template = active_map.get(key)
        if template is None:
            template = fallback_map.get(key, key)
        if not kwargs:
            return template
        try:
            return template.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return template


_default_translator = Translator()


def t(key: str, **kwargs: Any) -> str:
    """Translate key using the global Vecture Translator instance."""
    return _default_translator.t(key, **kwargs)


def set_language(lang: str) -> str:
    """Switch active language on the global Vecture Translator."""
    return _default_translator.set_language(lang)


def get_language() -> str:
    """Return active language code from the global Vecture Translator."""
    return _default_translator.get_language()


def available_locales() -> list[dict[str, str]]:
    """Return all available built-in and user drop-in locales."""
    return _default_translator.available_locales()


def reload_locales() -> None:
    """Reload JSON locale catalogs from built-in and user directories."""
    _default_translator.reload()
