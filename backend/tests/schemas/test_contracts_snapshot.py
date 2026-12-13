"""``docs/contracts/`` and ``web/src/types/contracts.ts`` are generated from
``backend/app/schemas/`` and must be up to date (constitution 7, 000 §3.6)."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

from app.schemas.extraction import LlmExtraction
from tests.conftest import REPO_ROOT

SCRIPT = REPO_ROOT / "backend" / "scripts" / "contracts.py"

# 000 §3.5 secrets (REQ-000-25).
SECRET_ENV_NAMES = [
    "DATABASE_URL",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_WEBHOOK_SECRET",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "ADMIN_TOKEN",
    "ADMIN_TELEGRAM_IDS",
    "DEMO_TELEGRAM_IDS",
]


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("contracts_script", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


def test_generated_contracts_are_up_to_date(script: ModuleType) -> None:
    outputs = script.build_outputs()
    assert set(outputs) == {script.SCHEMAS_JSON, script.LLM_SCHEMA_JSON, script.CONTRACTS_TS}
    stale = [p.relative_to(REPO_ROOT).as_posix() for p in script.stale_files(outputs)]
    assert not stale, f"stale contracts {stale}: cd backend && uv run python scripts/contracts.py"
    assert script.main(["--check"]) == 0


def test_generation_is_deterministic(script: ModuleType) -> None:
    assert script.build_outputs() == script.build_outputs()


@pytest.mark.spec("REQ-010-7")
def test_llm_schema_snapshot_is_the_model_schema(script: ModuleType) -> None:
    on_disk = json.loads(Path(script.LLM_SCHEMA_JSON).read_text(encoding="utf-8"))
    assert on_disk == LlmExtraction.model_json_schema()


def test_every_contract_model_is_in_schemas_json(script: ModuleType) -> None:
    schemas = json.loads(Path(script.SCHEMAS_JSON).read_text(encoding="utf-8"))
    names = [n for names in schemas["x-modules"].values() for n in names]
    assert len(names) == len(set(names))
    assert set(names) <= set(schemas["$defs"])
    for required in (
        "ConfigResponse",
        "HealthResponse",
        "LlmExtraction",
        "NoticeForRules",
        "NoticeDetail",
        "Opportunity",
        "AlertIntent",
        "NotifyStatus",
        "SentAlert",
        "NoticeTrace",
        "DashboardResponse",
    ):
        assert required in names
    ts = Path(script.CONTRACTS_TS).read_text(encoding="utf-8")
    for name in names:
        assert re.search(rf"^export (interface|type) {name}\b", ts, re.M), name


@pytest.mark.spec("REQ-000-25")
def test_contracts_carry_no_secrets(script: ModuleType) -> None:
    for path, text in script.build_outputs().items():
        for name in SECRET_ENV_NAMES:
            assert name not in text, f"{name} in {path.name}"
        lowered = text.lower()
        for word in ("api_key", "bot_token", "password", "webhook_secret", "admin_token"):
            assert word not in lowered, f"{word} in {path.name}"
