"""Quote verification (010 REQ-010-13·15, DT-010-1~6) and normalization (010 §2.2)."""

from __future__ import annotations

import pytest

from app.ingest.quote_verify import (
    MIN_DOCUMENT_QUOTE_CHARS,
    normalize,
    number_tokens,
    verify_quote,
)

BODY = normalize(
    "▪️ Those whose documents in the SPAS database remain valid for at least 6 months after "
    "February 5, 2027, meaning they are valid until August 2027;\n\n"
    "▪️ Those who scored 80 points or higher on the EPS-TOPIK examination;\n"
    "✅ Document submission — October 6–23\n"
    "▪️ copy of passport (color);\n"
    "Documents are accepted at the 👉 territorial branches 👈 of the Migration Agency."
)


def case(id_: str, quote, expected, *, numbers=(), min_chars=None, variant=""):
    return pytest.param(
        quote,
        tuple(numbers),
        min_chars,
        expected,
        id=f"{id_}{variant}",
        marks=pytest.mark.spec(id_),
    )


CASES = [
    case("DT-010-1", None, "quote_missing"),
    case("DT-010-1", "   ", "quote_missing", variant="-blank"),
    case("DT-010-2", "valid for", "quote_too_short"),
    case(
        "DT-010-2",
        "passport",
        None,
        min_chars=MIN_DOCUMENT_QUOTE_CHARS,
        variant="-document-short-ok",
    ),
    case("DT-010-2", "ok", "quote_too_short", min_chars=3, variant="-document-too-short"),
    case("DT-010-3", "Those whose documents ... valid until August 2027", "quote_elided"),
    case("DT-010-3", "Those whose documents… valid until", "quote_elided", variant="-ellipsis"),
    case("DT-010-4", "Those born after January 1, 1992", "quote_not_found"),
    case(
        "DT-010-5",
        "remain valid for at least 6 months after February 5, 2027",
        "number_not_in_quote",
        numbers=[12],
    ),
    case(
        "DT-010-5",
        "valid until August 2027;",
        "number_not_in_quote",
        numbers=[6],
        variant="-digit-inside-year-is-not-token",
    ),
    case(
        "DT-010-6",
        "remain valid for at least 6 months after February 5, 2027",
        None,
        numbers=[6],
    ),
    case(
        "DT-010-6",
        "Document  submission - October 6-23",
        None,
        variant="-dash-and-space-normalized",
    ),
    case(
        "DT-010-6",
        "DOCUMENTS ARE ACCEPTED AT THE 👉 TERRITORIAL BRANCHES 👈",
        None,
        variant="-casefold-emoji-kept",
    ),
    case("DT-010-6", "Those who scored 80 points", None, numbers=[80], variant="-min-score"),
]


@pytest.mark.parametrize(("quote", "numbers", "min_chars", "expected"), CASES)
def test_quote_verify(quote, numbers, min_chars, expected):
    kwargs = {} if min_chars is None else {"min_chars": min_chars}
    check = verify_quote(quote, BODY, numbers=numbers, **kwargs)
    assert check.code == expected
    assert check.ok is (expected is None)


@pytest.mark.spec("DT-010-6")
def test_normalize_rules():
    raw = "﻿A​–B “C” «D» ‘E’\n\t F⁠  "
    assert normalize(raw) == 'a-b "c" "d" \'e\' f'
    assert normalize("ＡＢＣ") == "abc"  # NFKC
    assert normalize("Straße") == "strasse"  # casefold


@pytest.mark.spec("DT-010-5")
def test_number_tokens():
    assert number_tokens("at least 6 months after february 5, 2027") == [6, 5, 2027]
    assert 6 not in number_tokens("valid until august 2026")
