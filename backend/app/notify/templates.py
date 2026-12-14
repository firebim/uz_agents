"""Bot message templates (spec 030 REQ-030-14·18, §3.4).

Templates live in ``backend/app/notify/messages/{uz,ru,ko,en}.json`` as nested objects whose
leaf keys are the dotted names of §3.4 (``alert.new_notice`` = ``{"alert": {"new_notice":
...}}``). ``ko`` is complete, ``uz`` (Latin) is a draft for local review, ``ru``/``en`` hold
the keys with empty values (030 Q4). A missing or empty key falls back ``uz`` -> ``ko`` ->
the key name (REQ-030-14, same order as REQ-000-22).

These keys are bot strings, not mini app UI keys, so they do not count toward the 50-key
limit of REQ-000-23 (REQ-000-20).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from app.schemas.common import LANGUAGES, Lang

__all__ = [
    "MESSAGES_DIR",
    "MESSAGE_KEYS",
    "FALLBACK_ORDER",
    "CYRILLIC",
    "load_messages",
    "translate",
    "resolve_lang",
    "MessageCheck",
    "check_messages",
]

MESSAGES_DIR = Path(__file__).resolve().parent / "messages"

MESSAGE_KEYS: tuple[str, ...] = (
    "start.welcome",
    "help.only_alerts",
    "alert.new_notice",
    "alert.deadline_d7",
    "alert.deadline_d2",
    "alert.deadline_changed",
    "alert.expiry_90d",
    "status.eligible",
    "status.needs_check",
    "line.opens_on",
    "line.deadline",
    "line.deadline_unknown",
    "line.deadline_changed",
    "word.none",
    "line.expiry",
    "line.source",
    "footer.no_brokerage",
    "footer.demo_clock",
    "channel.intro",
    "channel.expiry_intro",
    "button.open_notice",
    "button.open_app",
    "calendar.caption",
)
"""Every template key of 030 §3.4."""

FALLBACK_ORDER: tuple[Lang, ...] = ("uz", "ko")
"""REQ-030-14: chosen language, then ``uz``, then ``ko``."""

CYRILLIC = re.compile("[Ѐ-ӿ]")
"""REQ-030-18: ``uz`` values must be Latin script."""


def _flatten(data: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in data.items():
        name = f"{prefix}{key}"
        if isinstance(value, Mapping):
            flat.update(_flatten(value, f"{name}."))
        else:
            flat[name] = value
    return flat


def load_messages(lang: str, directory: Path | None = None) -> dict[str, Any]:
    """Leaf keys of ``{lang}.json`` as ``{"alert.new_notice": "..."}``. Missing file = ``{}``."""
    if directory is None:
        return dict(_cached(lang))
    path = directory / f"{lang}.json"
    if not path.exists():
        return {}
    return _flatten(json.loads(path.read_text(encoding="utf-8")))


@cache
def _cached(lang: str) -> dict[str, Any]:
    return load_messages(lang, MESSAGES_DIR)


def _lookup(lang: Lang, key: str) -> str:
    for candidate in (lang, *FALLBACK_ORDER):
        value = _cached(candidate).get(key)
        if isinstance(value, str) and value.strip():
            return value
    return key


def translate(lang: Lang, key: str, **params: object) -> str:
    """Plain text for ``key`` in ``lang`` with ``{name}`` placeholders filled (not escaped)."""
    text = _lookup(lang, key)
    if params:
        text = text.format_map({k: str(v) for k, v in params.items()})
    return text


def resolve_lang(profile_lang: Lang | None, lang_hint: Lang | None) -> Lang:
    """REQ-030-14: profile ``lang`` -> ``bot_contacts.lang_hint`` -> ``uz``."""
    for lang in (profile_lang, lang_hint):
        if lang in LANGUAGES:
            return lang
    return "uz"


@dataclass(frozen=True)
class MessageCheck:
    """Result of the REQ-030-18 template check."""

    errors: list[str]
    """Fails CI: ``uz``/``ko`` keys missing or empty, Cyrillic in ``uz``."""
    report: list[str]
    """Report only: ``ru``/``en`` keys missing or empty."""


def check_messages(directory: Path = MESSAGES_DIR) -> MessageCheck:
    """REQ-030-18 check of every language file against :data:`MESSAGE_KEYS`."""
    errors: list[str] = []
    report: list[str] = []
    for lang in LANGUAGES:
        messages = load_messages(lang, directory)
        strict = lang in ("uz", "ko")
        sink = errors if strict else report
        for key in MESSAGE_KEYS:
            value = messages.get(key)
            if not isinstance(value, str):
                sink.append(f"{lang}: missing {key}")
            elif not value.strip():
                sink.append(f"{lang}: empty {key}")
            elif lang == "uz" and CYRILLIC.search(value):
                errors.append(f"uz: cyrillic in {key}")
    return MessageCheck(errors=errors, report=report)
