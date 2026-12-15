"""Golden dataset files and the holdout rules (REQ-070-2·3, DT-070-19).

The holdout questions live outside the repository and only their SHA-256 is committed. The
hash is checked on the raw bytes *before* anything is parsed, so a changed or unregistered
file never gets as far as a case in memory.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from pathlib import Path

from app.schemas.eval import EvalCase

__all__ = [
    "REPO_ROOT",
    "EVAL_DIR",
    "DEV_PATH",
    "HOLDOUT_HASH_PATH",
    "HOLDOUT_PREFIX",
    "GOLDEN_VERSION",
    "DatasetError",
    "load_cases",
    "load_dev",
    "registered_hash",
    "verify_holdout",
    "load_holdout",
]

REPO_ROOT = Path(__file__).resolve().parents[3]
EVAL_DIR = REPO_ROOT / "eval"
DEV_PATH = EVAL_DIR / "golden" / "dev.jsonl"
HOLDOUT_HASH_PATH = EVAL_DIR / "golden" / "holdout.sha256"

GOLDEN_VERSION = "golden-v1"
"""``dataset_version`` of ``dev`` and ``holdout``. Bump it when a case or the world changes."""

HOLDOUT_PREFIX = "holdout-"
"""Every holdout ``case_id`` starts with this, so holdout text can be recognised in a run
file and kept out of the repository (``promote-failure`` refuses it)."""


class DatasetError(Exception):
    """A dataset that must not be used. ``code`` is a stable machine code."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def _parse(text: str, name: str) -> list[EvalCase]:
    cases: list[EvalCase] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            cases.append(EvalCase.model_validate_json(line))
        except ValueError as exc:
            # The line itself is not repeated: it may be a holdout question.
            kind = type(exc).__name__
            raise DatasetError("bad_case", f"{name} line {number} ({kind})") from None
    check_unique(cases)
    return cases


def check_unique(cases: Iterable[EvalCase]) -> None:
    seen: set[str] = set()
    for case in cases:
        if case.case_id in seen:
            raise DatasetError("duplicate_case_id", case.case_id)
        seen.add(case.case_id)


def load_cases(path: Path) -> list[EvalCase]:
    return _parse(path.read_text(encoding="utf-8"), path.name)


def load_dev() -> list[EvalCase]:
    return load_cases(DEV_PATH)


def registered_hash(hash_path: Path = HOLDOUT_HASH_PATH) -> str | None:
    """The committed SHA-256, or ``None`` while the file holds only ``#`` comments."""
    for line in hash_path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            digest = line.split()[0].lower()
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise DatasetError("holdout_hash_invalid", hash_path.name)
            return digest
    return None


def _checked_bytes(path: Path, hash_path: Path) -> tuple[bytes, str]:
    if path.resolve().is_relative_to(REPO_ROOT):
        raise DatasetError("holdout_in_repository", "keep the holdout outside the repository")
    expected = registered_hash(hash_path)
    if expected is None:
        raise DatasetError("holdout_not_registered", f"add the SHA-256 to {hash_path.name} first")
    raw = path.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        raise DatasetError("holdout_hash_mismatch", f"expected {expected}, got {actual}")
    return raw, actual


def verify_holdout(path: Path, hash_path: Path = HOLDOUT_HASH_PATH) -> str:
    """The SHA-256 of ``path`` if it is the registered one (DT-070-19)."""
    return _checked_bytes(path, hash_path)[1]


def load_holdout(path: Path, hash_path: Path = HOLDOUT_HASH_PATH) -> list[EvalCase]:
    raw, _ = _checked_bytes(path, hash_path)
    cases = _parse(raw.decode("utf-8"), path.name)
    if any(not c.case_id.startswith(HOLDOUT_PREFIX) for c in cases):
        raise DatasetError("bad_holdout_id", f"every case_id must start with {HOLDOUT_PREFIX}")
    return cases
