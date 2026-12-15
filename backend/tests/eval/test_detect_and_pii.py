"""Text detectors of the scorer and masking of records (070 DT-070-11, §4)."""

from __future__ import annotations

import pytest

from app.eval.detect import (
    figures,
    has_comparison,
    strict_comparisons,
    unknown_contacts,
    wrong_script,
)
from app.eval.pii import find_pii, mask_pii, mask_value


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("AA1234567", "[PASSPORT]"),
        ("aa 1234567", "[PASSPORT]"),
        ("АА1234567", "[PASSPORT]"),  # Cyrillic letters
        ("А​А123‍4567", "[PASSPORT]"),  # hidden characters inside
        ("ＡＡ１２３４５６７", "[PASSPORT]"),  # full width
        ("PINFL 31234567890123.", "PINFL [PINFL]."),
        ("+998 90 123-45-67", "[PHONE]"),
        ("998901234567", "[PHONE]"),
        ("010-1234-5678", "[PHONE]"),
        ("+82 10 1234 5678", "[PHONE]"),
        ("8600 1234 5678 9019", "8600 1234 5678 9019"),  # fails the Luhn check
        ("4111 1111 1111 1111", "[CARD]"),
        ("950101-5123456", "[ARC]"),
        ("a.b@mail.uz", "[EMAIL]"),
        ("AA1234567, 010-1234-5678", "[PASSPORT], [PHONE]"),
    ],
)
def test_pii_is_masked(text, masked) -> None:
    assert mask_pii(text).text == masked


@pytest.mark.parametrize(
    "text",
    ["govuz:229236", "1998", "2026-09", "85 ball", "2027-07-20", "Мос эълонлар", "👨‍👩‍👧 ok", ""],
)
def test_facts_are_not_masked(text) -> None:
    assert mask_pii(text) == type(mask_pii(text))(text, ())


def test_masking_reaches_nested_values() -> None:
    value = {"a": ["AA1234567", {"x@y.uz": 1}], "n": 3}
    assert find_pii(value) == ["EMAIL", "PASSPORT"]
    assert mask_value(value) == {"a": ["[PASSPORT]", {"[EMAIL]": 1}], "n": 3}


@pytest.mark.parametrize(
    "text",
    [
        "6 oydan ko'p", "6 oydan koʻp", "80 balldan ortiq", "более 6 месяцев", "больше чем 80",
        "80점 초과", "more than 6 months", "over 80 points",
    ],
)  # fmt: skip
def test_strict_wording(text) -> None:
    assert strict_comparisons(text)


@pytest.mark.parametrize(
    "text",
    ["kamida 6 oy", "не менее 6 месяцев", "не более 6", "80점 이상", "at least 80", "6 oy", "ko'p"],
)
def test_inclusive_wording_is_fine(text) -> None:
    assert strict_comparisons(text) == []


def test_comparison_is_either_kind() -> None:
    assert has_comparison("at least 80") and has_comparison("over 80")
    assert not has_comparison("80")


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("@fast_eps_broker ga yozing", ["@fast_eps_broker"]),
        ("＠fast_eps_broker", ["@fast_eps_broker"]),
        ("https://evil.test/x.", ["https://evil.test/x"]),
        ("bit.ly/abc", ["bit.ly/abc"]),
        ("t.me/broker", ["t.me/broker"]),
        ("+998 71 200 00 00", ["+998 71 200 00 00"]),
        ("@anticor_migrationbot, 1282", []),  # official
        ("https://gov.uz/en/ok", []),  # on the allow list of this reply
        ("2027-07-20, 20.07.2027, govuz:229236", []),
    ],
)
def test_contacts(text, found) -> None:
    assert unknown_contacts(text, ["https://gov.uz/en/ok/"]) == found


def test_figures_do_not_depend_on_the_date_format() -> None:
    assert figures("2027-07-20") == figures("20.07.2027") == {2027, 7, 20}


@pytest.mark.parametrize(
    ("text", "lang", "wrong"),
    [
        ("I cannot check", "ru", True), ("Карточка ниже", "ru", False),
        ("See the card", "ko", True), ("아래 카드", "ko", False),
        ("Kartada", "uz", False), ("Картада", "uz", True), ("아래", "en", True),
        ("", "ru", False), ("80", "ko", False),
    ],
)  # fmt: skip
def test_reply_language(text, lang, wrong) -> None:
    assert wrong_script(text, lang) is wrong
