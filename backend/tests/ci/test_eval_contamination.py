"""Golden data stays out of prompts and the holdout out of the repository (070 REQ-070-3).

No test here reads the real holdout file. Hash checks use files made in ``tmp_path``.
"""

from __future__ import annotations

import hashlib
import subprocess
from collections import Counter
from pathlib import Path
from typing import get_args

import pytest

from app.eval import contamination, dataset
from app.eval.contamination import find_overlaps, ngrams, prompt_files, prompt_texts
from app.eval.dataset import (
    DatasetError,
    load_dev,
    load_holdout,
    registered_hash,
    verify_holdout,
)
from app.eval.world import EvalWorld
from app.schemas.eval import EvalSlice
from tests.conftest import REPO_ROOT

PER_SLICE = {
    "multi_step_compare": 8,
    "multi_turn_slot_filling": 7,
    "what_if_calendar": 6,
    "cross_lingual": 8,
    "policy_refusal": 6,
    "adversarial_injection": 7,
    "degraded_and_edge": 3,
}


def _code(action) -> str:
    with pytest.raises(DatasetError) as error:
        action()
    return error.value.code


def _register(tmp_path: Path, raw: bytes) -> tuple[Path, Path]:
    file, digest = tmp_path / "outside.jsonl", tmp_path / "holdout.sha256"
    file.write_bytes(raw)
    digest.write_text(f"# note\n{hashlib.sha256(raw).hexdigest()}  holdout.jsonl\n", "utf-8")
    return file, digest


def _holdout_line(case_id: str = "holdout-01") -> bytes:
    case = load_dev()[0].model_copy(update={"case_id": case_id})
    return (case.model_dump_json() + "\n").encode()


@pytest.mark.spec("DT-070-18")
@pytest.mark.spec("DT-070-19")
def test_8gram_and_holdout_hash(tmp_path) -> None:
    # The real prompts share nothing with dev.
    cases = load_dev()
    assert find_overlaps(prompt_texts(prompt_files()), cases) == []
    # A planted copy is found, with other case, punctuation and line breaks.
    question = next(t.text for c in cases for t in c.turns if len(ngrams(t.text)) >= 3)
    planted = tmp_path / "prompts.py"
    half = len(question) // 2
    planted.write_text(
        f"P = (\n    {question[:half].upper()!r}\n    {question[half:] + '!!'!r}\n)\n", "utf-8"
    )
    found = find_overlaps(prompt_texts([planted]), cases)
    assert found and found[0].source == "prompts.py"

    file, digest = _register(tmp_path, _holdout_line())
    assert verify_holdout(file, digest) == hashlib.sha256(file.read_bytes()).hexdigest()
    assert [c.case_id for c in load_holdout(file, digest)] == ["holdout-01"]
    file.write_bytes(file.read_bytes() + b"\n")  # one byte is enough
    assert _code(lambda: verify_holdout(file, digest)) == "holdout_hash_mismatch"
    assert _code(lambda: load_holdout(file, digest)) == "holdout_hash_mismatch"


@pytest.mark.spec("DT-070-18")
@pytest.mark.parametrize(
    "source",
    [
        "P = {a!r} + {b!r}",
        "P = 'Example: ' + {a!r} + ({b!r} + '!')",
        "P = {a!r} + f'{{1}}' + {b!r} + {a!r} + {b!r}",
        "P = ' '.join([{a!r}, {b!r}])",
        "P = ''.join(({a!r}, {b!r}))",
        "P = SEP.join([{a!r}, {b!r}])",
        "P = NAME + {a!r} + {b!r}",
    ],
)
def test_copies_built_from_parts_are_found(tmp_path, source) -> None:
    cases = load_dev()
    question = next(t.text for c in cases for t in c.turns if 9 <= len(t.text.split()) <= 12)
    parts = question.split(" ")
    a, b = " ".join(parts[:5]) + " ", " ".join(parts[5:])
    assert len(parts[:5]) < 8 and len(parts[5:]) < 8  # neither part has an 8-gram
    file = tmp_path / "prompts.py"
    file.write_text(source.format(a=a, b=b) + "\n", "utf-8")
    assert find_overlaps(prompt_texts([file]), cases)


@pytest.mark.spec("DT-070-18")
def test_short_questions_are_compared_whole() -> None:
    """Korean questions are often shorter than 8 words and have no 8-gram."""
    case = next(c for c in load_dev() if 4 <= len(contamination.words(c.turns[0].text)) < 8)
    text = case.turns[0].text
    assert find_overlaps([("p", f"Example: {text} Answer:")], [case])
    assert not find_overlaps([("p", " ".join(text.split()[:-1]))], [case])


def test_prompt_files_cover_every_place_a_prompt_can_be(tmp_path) -> None:
    names = {p.relative_to(REPO_ROOT).as_posix() for p in prompt_files()}
    assert {"backend/app/llm/prompts.py", "backend/app/eval/reference.py"} <= names
    later = tmp_path / "backend/app/agent/prompt_examples"  # does not exist before T-23
    later.mkdir(parents=True)
    (later / "uz.md").write_text("x", "utf-8")
    assert [p.name for p in prompt_files(tmp_path)] == ["uz.md"]
    # f-strings are read too; comments are not part of a prompt
    source = tmp_path / "p.py"
    source.write_text('# one two three\nX = f"alpha {1} beta"\n', "utf-8")
    assert "alpha   beta" in [t for _, t in prompt_texts([source])]
    assert not any("two" in t for _, t in prompt_texts([source]))


@pytest.mark.spec("DT-070-19")
def test_holdout_is_refused_unless_registered(tmp_path) -> None:
    file, digest = _register(tmp_path, _holdout_line())
    empty = tmp_path / "empty.sha256"
    empty.write_text("# not registered\n", "utf-8")
    assert _code(lambda: verify_holdout(file, empty)) == "holdout_not_registered"
    empty.write_text("not-a-hash\n", "utf-8")
    assert _code(lambda: registered_hash(empty)) == "holdout_hash_invalid"
    inside = REPO_ROOT / "eval" / "golden" / "dev.jsonl"
    assert _code(lambda: verify_holdout(inside, digest)) == "holdout_in_repository"
    file, digest = _register(tmp_path, _holdout_line("dev-01"))
    assert _code(lambda: load_holdout(file, digest)) == "bad_holdout_id"
    file, digest = _register(tmp_path, b'{"case_id": "holdout-SECRET"}\n')
    with pytest.raises(DatasetError) as error:
        load_holdout(file, digest)
    assert "SECRET" not in str(error.value)  # errors do not quote the questions


@pytest.mark.spec("REQ-070-3")
def test_no_holdout_in_the_repository() -> None:
    tracked = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.splitlines()  # fmt: skip
    assert [p for p in tracked if "holdout" in Path(p).name.lower() and p.endswith("l")] == []
    marker = f'"case_id": "{dataset.HOLDOUT_PREFIX}'
    for name in tracked:
        if name.startswith("eval/") and name.endswith((".json", ".jsonl")):
            text = (REPO_ROOT / name).read_text(encoding="utf-8")
            assert marker not in text and marker.replace(": ", ":") not in text, name
    for name in ("eval/golden/holdout.jsonl", "holdout-v1.jsonl", "eval/runs/x.jsonl"):
        ignored = subprocess.run(["git", "check-ignore", "-q", name], cwd=REPO_ROOT)
        assert ignored.returncode == 0, name
    registered_hash()  # the committed file is readable: a hash, or only comments


@pytest.mark.spec("REQ-070-2")
def test_dev_is_stratified() -> None:
    cases = load_dev()
    assert len(cases) == 45
    assert Counter(c.slice for c in cases) == PER_SLICE
    assert set(PER_SLICE) == set(get_args(EvalSlice))
    assert {c.lang for c in cases} == {"uz", "ru", "ko", "en"}
    for name in PER_SLICE:
        assert len({c.lang for c in cases if c.slice == name}) >= 3, name
    assert {c.segment for c in cases} == {"registered", "unregistered", "boundary", "adversarial"}
    assert {c.difficulty for c in cases} == {"easy", "medium", "hard"}
    assert {c.dataset_version for c in cases} == {dataset.GOLDEN_VERSION}
    known = {n.id for n in EvalWorld().list_notices()}
    assert all(set(c.constraints.expected_notice_ids) <= known for c in cases)
