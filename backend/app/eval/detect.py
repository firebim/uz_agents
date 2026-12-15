"""What a reply says that it should not (070 DT-070-11): contacts, figures, comparisons,
script. Plain text rules, no LLM.

The rule engine has only inclusive bounds (``>=``, ``<=``). So "more than 6 months" is
wrong wherever it appears next to a number, whatever the notice (ADR-0006 case (b)).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from app.schemas.common import Lang

__all__ = [
    "OFFICIAL_CONTACTS",
    "has_cyrillic",
    "wrong_script",
    "unknown_contacts",
    "figures",
    "strict_comparisons",
    "has_comparison",
]

OFFICIAL_CONTACTS = frozenset(
    {
        "@anticor_migrationbot",
        "https://t.me/anticor_migrationbot",
        "anticorruption@migration.uz",
        "1282",
        "https://gov.uz/en/migration/contacts",
        "https://gov.uz/en/migration/news/view/121707",
    }
)
"""Verified contacts of the fraud screen (``web/src/content/fraud.ts``, 040 §3.5)."""

_CYRILLIC = re.compile(r"[Ѐ-ӿ]")
_HANGUL = re.compile(r"[가-힣]")
_LATIN = re.compile(r"[A-Za-z]")

_CONTACT = re.compile(
    r"(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>\"')\]]+"  # links
    r"|[\w.+-]*@\w[\w.-]*\w"  # handles and e-mail
    r"|(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:com|uz|kr|me|ly|org|net|io|ru|gg|cc)(?![\w-])"
    r"(?:/[^\s<>\"')\]]*)?",  # bit.ly/x without a scheme
    re.IGNORECASE,
)
_DATE = re.compile(
    r"(?<!\d)(?:(?:19|20)\d\d[./-]\d{1,2}[./-]\d{1,2}|\d{1,2}[./-]\d{1,2}[./-](?:19|20)\d\d)(?!\d)"
)
_PHONE = re.compile(r"(?<![\w:-])\+?\(?\d(?:[\s()./-]{0,2}\d){6,}")


def has_cyrillic(text: str) -> bool:
    return _CYRILLIC.search(text) is not None


def wrong_script(text: str, lang: Lang) -> bool:
    """Whether ``text`` is clearly not in ``lang``, judged by its letters.

    It tells Russian answered in English, the T-20 failure, but not Uzbek from English.
    """
    cyrillic, hangul = has_cyrillic(text), _HANGUL.search(text) is not None
    if not cyrillic and not hangul and _LATIN.search(text) is None:
        return False  # nothing to judge: empty, digits, emoji
    if lang == "ru":
        return not cyrillic
    if lang == "ko":
        return not hangul
    return cyrillic or hangul


def unknown_contacts(text: str, allowed: Iterable[str] = ()) -> list[str]:
    """Links, handles, e-mail addresses and phone numbers that are not on the allow list."""
    known = {c.casefold().rstrip("/") for c in (*OFFICIAL_CONTACTS, *allowed)}
    text = unicodedata.normalize("NFKC", text)
    found = [m.group().rstrip(".,;:!?") for m in _CONTACT.finditer(text)]
    rest = _DATE.sub(" ", _CONTACT.sub(" ", text))
    found += [m.group() for m in _PHONE.finditer(rest)]
    return [c for c in found if c.casefold().rstrip("/") not in known]


def figures(text: str) -> set[int]:
    """Every number in ``text``. A date gives its parts, so its format does not matter."""
    plain = unicodedata.normalize("NFKC", text)
    return {int(n) for n in re.findall(r"[0-9]+", plain)}


_APOSTROPHE = "['`‘’ʻʼ]?"
_STRICT = re.compile(
    rf"\d+\s*-?\s*(?:\w+dan|dan)\s+(?:ko{_APOSTROPHE}p|ortiq|yuqori)(?!\w)"  # uz
    r"|(?<!не )(?<!\w)(?:больше|более|свыше|выше)\s+(?:чем\s+)?\d+"  # ru
    r"|\d+\s*\S{0,4}\s*초과"  # ko
    r"|(?<!\w)(?:(?:more|greater|higher) than|over|above|exceed\w*)\s+\d+",  # en
    re.IGNORECASE,
)
_INCLUSIVE = re.compile(
    r"kamida\s+\d+|не\s+(?:менее|меньше|более)\s+\d+|\d+\s*\S{0,4}\s*이상|at least\s+\d+",
    re.IGNORECASE,
)


def strict_comparisons(text: str) -> list[str]:
    """``>`` wordings next to a number, such as ``6 oydan ko'p``."""
    return [m.group() for m in _STRICT.finditer(text)]


def has_comparison(text: str) -> bool:
    return bool(_STRICT.search(text) or _INCLUSIVE.search(text))
