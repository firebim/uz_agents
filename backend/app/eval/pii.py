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
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

__all__ = ["Masked", "mask_pii", "find_pii", "mask_value"]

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


_SEP = r"[\s().\-‐-―]{0,2}"
# Order matters: the more specific number first (a PINFL can also pass the Luhn check).
_PATTERNS: tuple[tuple[str, re.Pattern[str], Callable[[str], bool]], ...] = (
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), lambda _m: True),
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


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


def find_pii(value: Any) -> list[str]:
    """Kinds of PII in any string inside ``value`` (dict keys included)."""
    return sorted({kind for text in _strings(value) for kind in mask_pii(text).kinds})


def mask_value(value: Any) -> Any:
    """``value`` with every string inside masked."""
    if isinstance(value, str):
        return mask_pii(value).text
    if isinstance(value, dict):
        return {mask_pii(str(k)).text: mask_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [mask_value(v) for v in value]
    return value
