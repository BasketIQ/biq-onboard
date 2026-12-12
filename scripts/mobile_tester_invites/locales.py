"""Enabled UI languages; content provenance may also carry other BCP-47 tags."""

import re

LOCALES = {"es-ES": {"speech_locale": "es-ES"}, "en": {"speech_locale": "en-GB"}}
DEFAULT_LOCALE = "es-ES"


def normalize_locale(value: str) -> str:
    requested = value.strip().replace("_", "-").lower()
    if not re.fullmatch(r"[a-z]{2,8}(?:-[a-z0-9]{1,8})*", requested):
        raise ValueError("unsupported_locale")
    for key in LOCALES:
        if key.lower() == requested:
            return key
    for key in LOCALES:
        if key.split("-")[0] == requested.split("-")[0]:
            return key
    raise ValueError("unsupported_locale")
