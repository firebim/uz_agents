"""Bot message templates (030 REQ-030-18): ``uz``/``ko`` complete, ``uz`` Latin only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.notify.templates import MESSAGES_DIR, check_messages


@pytest.mark.spec("REQ-030-18")
def test_uz_ko_complete_latin(capsys: pytest.CaptureFixture[str]) -> None:
    result = check_messages()
    assert result.errors == []
    if result.report:  # ru/en empty keys are reported, not failed
        print("bot message keys to translate:", *result.report, sep="\n  ")


@pytest.mark.spec("REQ-030-18")
def test_check_catches_missing_empty_and_cyrillic(tmp_path: Path) -> None:
    for lang in ("ru", "en"):
        (tmp_path / f"{lang}.json").write_text("{}", encoding="utf-8")
    ko = json.loads((MESSAGES_DIR / "ko.json").read_text(encoding="utf-8"))
    uz = json.loads((MESSAGES_DIR / "uz.json").read_text(encoding="utf-8"))
    del ko["calendar"]
    uz["help"]["only_alerts"] = ""
    uz["button"]["open_app"] = "Мини илова"
    (tmp_path / "ko.json").write_text(json.dumps(ko, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "uz.json").write_text(json.dumps(uz, ensure_ascii=False), encoding="utf-8")
    result = check_messages(tmp_path)
    assert "ko: missing calendar.caption" in result.errors
    assert "uz: empty help.only_alerts" in result.errors
    assert "uz: cyrillic in button.open_app" in result.errors
    assert any(r.startswith("ru: missing") for r in result.report)
