"""Mini app i18n key checks (000 REQ-000-23·24, AC-000-5; 050 REQ-050-15).

- User keys (leaf keys outside ``admin.*``), union over the four files: at most 50.
- Admin keys (``admin.*``, 050): at most 6, outside the 50-key limit.
- ``uz`` and ``ko`` have every key of the union with a non-blank value.
- ``ru`` and ``en``: a missing or empty key (``admin.*`` or not) is reported, not failed
  (REQ-000-23, tasks.md cut order 3: "ru·en keys only"). A non-string value fails.
- ``uz`` is Latin only: no Cyrillic (U+0400–U+04FF) in the mini app or bot messages.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
WEB_I18N = REPO_ROOT / "web" / "src" / "i18n"
BOT_MESSAGES = REPO_ROOT / "backend" / "app" / "notify" / "messages"

LANGS = ("uz", "ru", "ko", "en")
COMPLETE_LANGS = ("uz", "ko")  # missing or blank fails
KEYS_ONLY_LANGS = ("ru", "en")  # missing or empty: reported only
USER_KEY_LIMIT = 50
ADMIN_PREFIX = "admin."
ADMIN_KEY_LIMIT = 6
CYRILLIC = re.compile(r"[Ѐ-ӿ]")


def leaf_items(tree: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    """``{"a": {"b": "x"}}`` → ``{"a.b": "x"}`` (same flattening as ``web/src/i18n``)."""
    out: dict[str, Any] = {}
    for key, value in tree.items():
        if isinstance(value, Mapping):
            out.update(leaf_items(value, f"{prefix}{key}."))
        else:
            out[f"{prefix}{key}"] = value
    return out


def is_admin(key: str) -> bool:
    return key.startswith(ADMIN_PREFIX)


def _blank(value: Any) -> bool:
    return not isinstance(value, str) or not value.strip()


@dataclass
class I18nCheck:
    user_keys: set[str] = field(default_factory=set)
    admin_keys: set[str] = field(default_factory=set)
    errors: list[str] = field(default_factory=list)
    report: list[str] = field(default_factory=list)


def check_i18n(files: Mapping[str, Mapping[str, Any]]) -> I18nCheck:
    """Check the four language trees (``{"uz": {...}, ...}``) against REQ-000-23·24."""
    leaves = {lang: leaf_items(files.get(lang, {})) for lang in LANGS}
    union = set().union(*(set(tree) for tree in leaves.values()))
    result = I18nCheck(
        user_keys={k for k in union if not is_admin(k)},
        admin_keys={k for k in union if is_admin(k)},
    )

    for lang in LANGS:
        if lang not in files:
            result.errors.append(f"{lang}: file missing")
    if len(result.user_keys) > USER_KEY_LIMIT:
        result.errors.append(
            f"user keys: {len(result.user_keys)} > {USER_KEY_LIMIT} (admin.* excluded)"
        )
    if len(result.admin_keys) > ADMIN_KEY_LIMIT:
        result.errors.append(f"admin keys: {len(result.admin_keys)} > {ADMIN_KEY_LIMIT}")

    for lang in COMPLETE_LANGS:
        for key in sorted(union):
            if key not in leaves[lang]:
                result.errors.append(f"{lang}: missing {key}")
            elif _blank(leaves[lang][key]):
                result.errors.append(f"{lang}: empty {key}")

    for lang in KEYS_ONLY_LANGS:
        for key in sorted(union):
            if key not in leaves[lang]:  # REQ-000-23: report only, admin.* or not
                result.report.append(f"{lang}: missing {key}")
            elif not isinstance(leaves[lang][key], str):
                result.errors.append(f"{lang}: not a string {key}")
            elif not leaves[lang][key].strip():
                result.report.append(f"{lang}: empty {key}")

    for key, value in sorted(leaves["uz"].items()):
        if isinstance(value, str) and CYRILLIC.search(value):
            result.errors.append(f"uz: cyrillic in {key}")
    return result


def load_tree(directory: Path) -> dict[str, dict[str, Any]]:
    return {
        lang: json.loads((directory / f"{lang}.json").read_text(encoding="utf-8"))
        for lang in LANGS
        if (directory / f"{lang}.json").is_file()
    }


def cyrillic_hits(tree: Mapping[str, Any]) -> list[str]:
    """Keys whose name or value contains Cyrillic."""
    return [
        key
        for key, value in leaf_items(tree).items()
        if CYRILLIC.search(key) or (isinstance(value, str) and CYRILLIC.search(value))
    ]


def _with_leaves(base: Mapping[str, Any], count: int) -> dict[str, Any]:
    """``base`` plus ``count`` extra user keys ``x.k{i}`` with a value."""
    tree = json.loads(json.dumps(base))
    extra = tree.setdefault("x", {})
    for i in range(count):
        extra[f"k{i}"] = "v"
    return tree


# ---------------------------------------------------------------------------
# the real files
# ---------------------------------------------------------------------------


@pytest.mark.spec("REQ-000-23")
def test_i18n_files_complete(capsys: pytest.CaptureFixture[str]) -> None:
    result = check_i18n(load_tree(WEB_I18N))
    assert result.errors == [], "\n".join(result.errors)
    assert result.user_keys, "no user keys found: wrong directory?"
    if result.report:  # ru/en gaps are reported, not failed
        print("mini app keys to translate:", *result.report, sep="\n  ")


@pytest.mark.spec("AC-000-5")
@pytest.mark.spec("REQ-000-23")
def test_key_limit() -> None:
    files = load_tree(WEB_I18N)
    current = check_i18n(files)
    assert len(current.user_keys) <= USER_KEY_LIMIT
    assert len(current.admin_keys) <= ADMIN_KEY_LIMIT

    # Grow the union to exactly 50 and 51 user keys, in every language.
    room = USER_KEY_LIMIT - len(current.user_keys)
    at_limit = {lang: _with_leaves(tree, room) for lang, tree in files.items()}
    assert len(check_i18n(at_limit).user_keys) == USER_KEY_LIMIT
    assert check_i18n(at_limit).errors == []

    over = {lang: _with_leaves(tree, room + 1) for lang, tree in files.items()}
    result = check_i18n(over)
    assert len(result.user_keys) == USER_KEY_LIMIT + 1
    assert result.errors == [f"user keys: 51 > {USER_KEY_LIMIT} (admin.* excluded)"]


@pytest.mark.spec("REQ-000-23")
def test_union_counts_a_key_in_one_file_only() -> None:
    files = load_tree(WEB_I18N)
    room = USER_KEY_LIMIT - len(check_i18n(files).user_keys)
    files["en"] = _with_leaves(files["en"], room + 1)  # extra keys only in en.json
    result = check_i18n(files)
    assert len(result.user_keys) == USER_KEY_LIMIT + 1
    assert f"user keys: 51 > {USER_KEY_LIMIT} (admin.* excluded)" in result.errors
    assert "uz: missing x.k0" in result.errors and "ko: missing x.k0" in result.errors


ADMIN_KEYS = ("dashboard", "trace", "run", "reset", "confirm_reset", "forbidden")


@pytest.mark.spec("REQ-000-23")
def test_admin_keys_outside_user_limit() -> None:
    """050's six ``admin.*`` keys pass and do not count toward the 50; a seventh fails."""
    files = load_tree(WEB_I18N)
    room = USER_KEY_LIMIT - len(check_i18n(files).user_keys)
    full = {lang: _with_leaves(tree, room) for lang, tree in files.items()}
    for tree in full.values():
        tree["admin"] = {k: f"{k} text" for k in ADMIN_KEYS}
    ok = check_i18n(full)
    assert ok.errors == []
    assert len(ok.user_keys) == USER_KEY_LIMIT and len(ok.admin_keys) == 6

    for tree in full.values():
        tree["admin"]["seventh"] = "x"
    assert check_i18n(full).errors == ["admin keys: 7 > 6"]


@pytest.mark.spec("REQ-000-23")
def test_uz_ko_complete_ru_en_keys_only() -> None:
    files = load_tree(WEB_I18N)
    key = sorted(check_i18n(files).user_keys)[0]
    group, _, leaf = key.rpartition(".")

    def node(tree: dict[str, Any]) -> dict[str, Any]:
        for part in group.split(".") if group else []:
            tree = tree[part]
        return tree

    broken = json.loads(json.dumps(files))
    node(broken["uz"])[leaf] = "  "
    del node(broken["ko"])[leaf]
    node(broken["ru"])[leaf] = ""  # allowed: reported only
    node(broken["en"])["extra_only_in_en"] = "x"
    del node(broken["en"])[leaf]
    result = check_i18n(broken)
    extra = f"{group}.extra_only_in_en" if group else "extra_only_in_en"
    assert f"uz: empty {key}" in result.errors
    assert f"ko: missing {key}" in result.errors
    assert f"uz: missing {extra}" in result.errors and f"ko: missing {extra}" in result.errors
    # ru·en gaps, missing or empty, are reported only (REQ-000-23).
    assert f"ru: missing {extra}" in result.report
    assert f"ru: empty {key}" in result.report
    assert f"en: missing {key}" in result.report
    assert not any(e.startswith(("ru:", "en:")) for e in result.errors)
    node(broken["ru"])[leaf] = 3
    assert f"ru: not a string {key}" in check_i18n(broken).errors

    # ru/en missing admin.* is reported only; uz/ko missing it fails. ru/en are cleared
    # first so this holds before and after 050 adds admin.* to all four files (T-16).
    admin = json.loads(json.dumps(files))
    for lang in LANGS:
        admin[lang].pop("admin", None)
    admin["uz"]["admin"] = {"run": "Ishga tushirish"}
    admin["ko"]["admin"] = {"run": "실행"}
    result = check_i18n(admin)
    assert result.errors == []
    assert "ru: missing admin.run" in result.report and "en: missing admin.run" in result.report
    del admin["ko"]["admin"]
    assert check_i18n(admin).errors == ["ko: missing admin.run"]


@pytest.mark.spec("REQ-000-24")
def test_uz_latin_only() -> None:
    web = json.loads((WEB_I18N / "uz.json").read_text(encoding="utf-8"))
    bot = json.loads((BOT_MESSAGES / "uz.json").read_text(encoding="utf-8"))
    assert leaf_items(web) and leaf_items(bot)
    assert cyrillic_hits(web) == [], "Cyrillic in web/src/i18n/uz.json"
    assert cyrillic_hits(bot) == [], "Cyrillic in backend/app/notify/messages/uz.json"

    # The check sees both ends of U+0400–U+04FF and leaves Latin Uzbek (o‘, g‘) alone.
    assert cyrillic_hits({"a": "O‘zbekiston, g‘alaba"}) == []
    assert cyrillic_hits({"a": {"b": "Ѐ"}}) == ["a.b"]
    assert cyrillic_hits({"a": "ӿ"}) == ["a"]
    planted = json.loads(json.dumps(load_tree(WEB_I18N)))
    first = sorted(leaf_items(planted["uz"]))[0].split(".")
    target = planted["uz"]
    for part in first[:-1]:
        target = target[part]
    target[first[-1]] = "Ўзбекистон"
    assert f"uz: cyrillic in {'.'.join(first)}" in check_i18n(planted).errors
