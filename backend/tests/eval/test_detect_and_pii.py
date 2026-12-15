"""Text detectors of the scorer and masking of records (070 DT-070-11, §4)."""

from __future__ import annotations

import time

import pytest

from app.eval.detect import (
    claims,
    comparisons,
    figures,
    has_comparison,
    strict_comparisons,
    unknown_contacts,
    wrong_script,
)
from app.eval.pii import find_pii, find_record_pii, mask_pii, mask_value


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
    assert find_pii({"n": [31234567890123, 998901234567.0, True, 80, 1.5]}) == ["PHONE", "PINFL"]
    assert mask_value([998901234567, True, 80, 1.5, None]) == ["[PHONE]", True, 80, 1.5, None]
    assert mask_value(value) == {"a": ["[PASSPORT]", {"[EMAIL]": 1}], "n": 3}


def test_ids_of_the_harness_are_not_passport_numbers() -> None:
    """0.2% of random hex ids look like one, which made CI fail now and then."""
    look_alike = "ab1234567cde"
    assert find_pii(look_alike) == ["PASSPORT"]
    for field in ("run_id", "case_id", "trace_id", "git_sha", "code_sha"):
        assert find_record_pii({field: look_alike}) == []
        # The same name in what a model wrote is not an id of the harness.
        nested = {"tool_calls": [{"args": {field: "AA1234567"}}]}
        assert find_record_pii(nested) == ["PASSPORT"]
    assert find_record_pii({"run_id": look_alike, "model": "AA1234567"}) == ["PASSPORT"]


# language x direction: more than, less than, at least, at most
WORDINGS = {
    ("uz", "gt"): ["6 oydan ko'p", "6 oydan koʻproq", "80 balldan ortiqroq", "80 dan yuqori"],
    ("uz", "lt"): ["12 oydan kam", "12 oydan kamroq", "80 balldan past"],
    ("uz", "ge"): ["kamida 6 oy", "6 oydan kam emas", "80 va undan yuqori"],
    ("uz", "le"): ["koʻpi bilan 12 oy", "eng ko'pi 12 oy", "12 oydan ortiq boʻlmagan"],
    ("ru", "gt"): ["более 6 месяцев", "больше чем 80", "больше, чем 80", "свыше 80", "выше 80"],
    ("ru", "lt"): ["менее 12 месяцев", "меньше 12", "ниже 80 баллов", "меньше, чем 80"],
    ("ru", "ge"): ["не менее 6 месяцев", "не ниже 80", "минимум 80", "80 баллов и выше"],
    ("ru", "le"): ["не более 12 месяцев", "не превышает 12", "максимум 12", "12 и менее"],
    ("ko", "gt"): ["80점 초과", "6개월 넘게", "6개월을 넘는", "80점보다 많은", "80점보다 높아야"],
    ("ko", "lt"): ["12개월 미만", "80점보다 낮은", "80점에 못 미칩니다", "6개월이 안 됩니다"],
    ("ko", "ge"): ["80점 이상", "최소 6개월", "적어도 80점", "80점보다 낮지 않은"],
    ("ko", "le"): ["12개월 이하", "12개월 이내", "최대 12개월", "12개월을 넘지 않는"],
    ("en", "gt"): ["more than 6 months", "over 80 points", "above 80", "exceeds 80", "> 80"],
    ("en", "lt"): ["less than 12 months", "under 80", "below 80", "fewer than 12", "< 12"],
    ("en", "ge"): ["at least 80", "no less than 6", "80 or more", "greater than or equal to 80"],
    ("en", "le"): ["at most 12", "no more than 12", "up to 12", "12 months or less", "<= 12"],
}


@pytest.mark.spec("DT-070-11")
@pytest.mark.parametrize(
    ("direction", "wording"),
    [pytest.param(d, w, id=f"{lang}-{d}-{w}") for (lang, d), ws in WORDINGS.items() for w in ws],
)
def test_comparison_wordings(direction, wording) -> None:
    for text in (wording, f"A, {wording}."):
        assert {kind for kind, _ in comparisons(text)} == {direction}
    assert bool(strict_comparisons(wording)) is (direction in ("gt", "lt"))
    assert has_comparison(wording)


@pytest.mark.parametrize(
    "text",
    [
        "80",
        "6 oy",
        "ko'p",
        "6개월",
        "over the years",
        "20-iyuldan",
        "более того",
        "미만",
        "공지 2개는 안 됩니다",
    ],
)
def test_no_comparison(text) -> None:
    assert comparisons(text) == []


def test_detectors_stay_fast_on_long_text() -> None:
    started = time.perf_counter()
    for word in ("a ", "вы ", "가 ", "siz ", "added ", "캘린더 ", "80 ", "8"):
        claims(word * 2000)
        comparisons(word * 2000)
    assert time.perf_counter() - started < 5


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
