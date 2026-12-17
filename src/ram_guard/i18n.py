"""gettext setup. English strings in code, translations in ram_guard/locale."""

from __future__ import annotations

import gettext
import os

DOMAIN = "ram-guard"
LOCALE_DIR = os.path.join(os.path.dirname(__file__), "locale")

_translation: gettext.NullTranslations = gettext.NullTranslations()


def setup(language: str = "auto") -> None:
    global _translation
    languages = None if language in ("", "auto") else [language]
    _translation = gettext.translation(
        DOMAIN, LOCALE_DIR, languages=languages, fallback=True
    )


def _(message: str) -> str:
    return _translation.gettext(message)
