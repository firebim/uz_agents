"""Quote normalization and verification against the notice body (010 REQ-010-13·15, DT-010-1~6).

The same normalization is applied to the body and to every quote before comparing:
NFKC -> drop zero-width characters -> dashes to ``-``, double quotes to ``"``, single quotes
to ``'`` -> collapse whitespace -> strip -> casefold. Emoji are kept.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

__all__ = [
    "MIN_QUOTE_CHARS",
    "MIN_DOCUMENT_QUOTE_CHARS",
    "normalize",
    "number_tokens",
    "QuoteCheck",
    "verify_quote",
]

MIN_QUOTE_CHARS = 10
"""DT-010-2: shortest accepted quote after normalization."""

MIN_DOCUMENT_QUOTE_CHARS = 3
"""DT-010-2: document quotes may be short (``Passport``)."""

_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"))
_DASHES = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
_DOUBLE_QUOTES = "\u201c\u201d\u201e\u00ab\u00bb"
_SINGLE_QUOTES = "\u2018\u2019\u201a"
_PUNCT_MAP = str.maketrans(
    dict.fromkeys(_DASHES, "-")
    | dict.fromkeys(_DOUBLE_QUOTES, '"')
    | dict.fromkeys(_SINGLE_QUOTES, "'")
)
_WHITESPACE = re.compile(r"\s+")
_NUMBER_TOKEN = re.compile(r"(?<![0-9])[0-9]+(?![0-9])")


def normalize(text: str) -> str:
    """Normalize ``text`` for quote comparison (010 §2.2)."""
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_ZERO_WIDTH)
    text = text.translate(_PUNCT_MAP)
    text = _WHITESPACE.sub(" ", text).strip()
    return text.casefold()


def number_tokens(normalized: str) -> list[int]:
    """Arabic digit runs not touching other digits (``6`` inside ``2026`` is not a token)."""
    return [int(m.group(0)) for m in _NUMBER_TOKEN.finditer(normalized)]


@dataclass(frozen=True)
class QuoteCheck:
    """Result of checking one quote. ``code`` is ``None`` when it passed (DT-010-6)."""

    code: str | None
    normalized: str = ""

    @property
    def ok(self) -> bool:
        return self.code is None


def verify_quote(
    quote: str | None,
    normalized_body: str,
    *,
    numbers: Iterable[int] = (),
    min_chars: int = MIN_QUOTE_CHARS,
) -> QuoteCheck:
    """Check ``quote`` against the already-normalized body (DT-010-1~6, in row order).

    ``numbers`` are the condition's numeric params (``months``, ``min_score``); each must be
    a number token of the quote (DT-010-5).
    """
    if quote is None or not quote.strip():
        return QuoteCheck("quote_missing")  # DT-010-1
    normalized = normalize(quote)
    if len(normalized) < min_chars:
        return QuoteCheck("quote_too_short", normalized)  # DT-010-2
    if "..." in normalized or "…" in normalized:
        return QuoteCheck("quote_elided", normalized)  # DT-010-3
    if normalized not in normalized_body:
        return QuoteCheck("quote_not_found", normalized)  # DT-010-4
    tokens = set(number_tokens(normalized))
    if any(n not in tokens for n in numbers):
        return QuoteCheck("number_not_in_quote", normalized)  # DT-010-5
    return QuoteCheck(None, normalized)  # DT-010-6
