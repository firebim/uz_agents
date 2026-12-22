"""PII masking for what the harness writes to disk (070 §4, patterns of 060 DT-060-1~8).

Run records, reports and promoted cases must hold masked text only. Detection works on a
copy in which Cyrillic and full-width look-alikes are folded to ASCII one character to one
character, so a match can be cut out of the original text by position.

T-24 builds ``input_guard`` for the product. This module stays separate: it checks what the
agent under test let through, so it must not share code with the guard it checks.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from app.eval.detect import OFFICIAL_CONTACTS

__all__ = ["Masked", "mask_pii", "find_pii", "find_record_pii", "mask_value"]

# UTS #39 look-alikes that matter for passports: Cyrillic letters drawn like Latin ones.
_SKELETON = str.maketrans(
    "АВЕКМНОРСТУХІЈЅԚԜавекмнорстухіјѕԛԝҮүҺһ",
    "ABEKMHOPCTYXIJSQWabekmhopctyxijsqwYyHh",
)
_ZWJ = "‍"
_EMOJI_END = ("So", "Sk", "Mn")  # symbol, skin tone, variation selector


def _strip_format(text: str) -> str:
    """Drop ``Cf`` characters (zero width, bidi, tags). ZWJ stays after an emoji only, so it
    cannot split a number (DT-060-8)."""
    out: list[str] = []
    for char in text:
        joins_emoji = char == _ZWJ and out and unicodedata.category(out[-1]) in _EMOJI_END
        if unicodedata.category(char) != "Cf" or joins_emoji:
            out.append(char)
    return "".join(out)


def _fold(text: str) -> str:
    out = []
    for char in text:
        normal = unicodedata.normalize("NFKC", char)
        out.append(normal if len(normal) == 1 else char)
    return "".join(out).translate(_SKELETON).replace(_ZWJ, " ")


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _is_card(match: str) -> bool:
    digits = re.sub(r"\D", "", match)
    return 13 <= len(digits) <= 19 and _luhn(digits)


def _is_personal_email(match: str) -> bool:
    """The contact on the fraud card is public. Masking it would spoil every such card."""
    return match.casefold() not in OFFICIAL_CONTACTS


_SEP = r"[\s().\-‐-―]{0,2}"
# Order matters: the more specific number first (a PINFL can also pass the Luhn check).
_PATTERNS: tuple[tuple[str, re.Pattern[str], Callable[[str], bool]], ...] = (
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), _is_personal_email),
    ("PASSPORT", re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2}[\s-]?\d{7}(?!\d)"), lambda _m: True),
    ("PINFL", re.compile(r"(?<!\d)[1-6]\d{13}(?!\d)"), lambda _m: True),
    ("ARC", re.compile(r"(?<!\d)\d{6}-?[5-8]\d{6}(?!\d)"), lambda _m: True),
    ("CARD", re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)"), _is_card),
    (
        "PHONE",
        re.compile(
            rf"(?<!\d)(?:\+?998{_SEP}\d{{2}}{_SEP}\d{{3}}{_SEP}\d{{2}}{_SEP}\d{{2}}"
            rf"|\+?82{_SEP}0?10{_SEP}\d{{4}}{_SEP}\d{{4}}"
            rf"|010{_SEP}\d{{4}}{_SEP}\d{{4}})(?!\d)"
        ),
        lambda _m: True,
    ),
)


@dataclass(frozen=True)
class Masked:
    """Masked text and the kinds that were found, such as ``("PASSPORT",)``."""

    text: str
    kinds: tuple[str, ...] = ()


def mask_pii(text: str) -> Masked:
    """Replace PII with type tags. Birth years, ``YYYY-MM``, scores and notice ids stay
    (DT-060-7)."""
    text = _strip_format(text)
    kinds: list[str] = []
    for kind, pattern, accept in _PATTERNS:
        spans = [m.span() for m in pattern.finditer(_fold(text)) if accept(m.group())]
        for start, end in reversed(spans):
            text = f"{text[:start]}[{kind}]{text[end:]}"
        if spans:
            kinds.append(kind)
    return Masked(text, tuple(kinds))


def _number_text(value: int | float) -> str:
    """Digits of a JSON number: ``31234567890123.0`` is the same number as without ``.0``."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _texts(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, int | float) and not isinstance(value, bool):
        yield _number_text(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _texts(key)
            yield from _texts(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _texts(item)


def find_pii(value: Any) -> list[str]:
    """Kinds of PII in any string or number inside ``value`` (dict keys included)."""
    return sorted({kind for text in _texts(value) for kind in mask_pii(text).kinds})


_SYSTEM_ID_FIELDS = frozenset({"run_id", "case_id", "trace_id", "git_sha", "code_sha"})


def find_record_pii(record: Mapping[str, Any]) -> list[str]:
    """:func:`find_pii` for a dumped run record, without the ids the harness gave it.

    A random hex id can look like a passport number (``ab1234567cde``). Only the record's own
    fields are skipped: an argument that a model happened to call ``run_id`` is checked.
    """
    return find_pii({k: v for k, v in record.items() if k not in _SYSTEM_ID_FIELDS})


def mask_value(value: Any) -> Any:
    """``value`` with every string and number inside masked. An LLM may send a PINFL as a
    JSON number. A number without PII stays a number."""
    if isinstance(value, str):
        return mask_pii(value).text
    if isinstance(value, int | float) and not isinstance(value, bool):
        masked = mask_pii(_number_text(value))
        return masked.text if masked.kinds else value
    if isinstance(value, dict):
        return {mask_pii(str(k)).text: mask_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [mask_value(v) for v in value]
    return value
