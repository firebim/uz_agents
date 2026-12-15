"""Golden text that leaked into a prompt (REQ-070-3, DT-070-18).

A model that saw a test question in its prompt is not being tested. CI compares every word
8-gram of the ``dev`` questions with the text the prompts are made of.

* Python files are read through their AST: only string literals count. A text split into
  adjacent literals, with ``+`` or with ``" ".join([...])`` is one text. A text assembled
  through variables is not followed.
* A question shorter than 8 words (common in Korean) has no 8-gram, so it counts as leaked
  when all of it is there. Below 4 words a match says nothing.
"""

from __future__ import annotations

import ast
import re
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from app.eval.dataset import REPO_ROOT
from app.schemas.eval import EvalCase

__all__ = ["NGRAM", "MIN_WORDS", "Overlap", "words", "ngrams", "prompt_files", "find_overlaps"]

NGRAM = 8
MIN_WORDS = 4

_PROMPT_PACKAGES = ("backend/app/agent", "backend/app/llm")
_PROMPT_FILES = ("backend/app/eval/reference.py",)
_APOSTROPHES = str.maketrans(dict.fromkeys("'`\u2018\u2019\u02bb\u02bc", ""))


@dataclass(frozen=True)
class Overlap:
    case_id: str
    source: str
    text: str


def words(text: str) -> list[str]:
    """Case-folded words without punctuation. ``ko'p`` and ``koʻp`` are the same word."""
    plain = unicodedata.normalize("NFKC", text).translate(_APOSTROPHES).casefold()
    return re.findall(r"\w+", plain)


def ngrams(text: str, n: int = NGRAM) -> set[tuple[str, ...]]:
    tokens = words(text)
    return {tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def _text(node: ast.AST) -> str | None:
    """The text an expression builds, with a space for each part that is not a literal.
    ``None`` when there is no string literal in it."""
    joiner, parts = "", list[ast.expr]()
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        parts = node.values
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        parts = [node.left, node.right]
    elif (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "join"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.List | ast.Tuple)
    ):
        separator = _text(node.func.value)
        joiner = " " if separator is None else separator
        parts = node.args[0].elts
    texts = [_text(part) for part in parts]
    if all(text is None for text in texts):
        return None
    return joiner.join(" " if text is None else text for text in texts)


def _string_literals(source: str) -> Iterator[str]:
    for node in ast.walk(ast.parse(source)):
        text = _text(node)
        if text is not None:
            yield text


def prompt_files(root: Path = REPO_ROOT) -> list[Path]:
    """Everything a prompt can be made of, few-shot files (``prompt_examples``) included.

    Whole packages, not the two ``prompts.py`` names of the spec: ``app/agent/prompts.py``
    does not exist before T-23, and a prompt written elsewhere must not escape the check.
    """
    found = [root / name for name in _PROMPT_FILES]
    for package in _PROMPT_PACKAGES:
        for suffix in ("*.py", "*.md", "*.txt", "*.json", "*.jsonl"):
            found += (root / package).rglob(suffix)
    return sorted(p for p in found if p.is_file())


def prompt_texts(files: Iterable[Path]) -> Iterator[tuple[str, str]]:
    for path in files:
        source = path.read_text(encoding="utf-8")
        texts = _string_literals(source) if path.suffix == ".py" else [source]
        for text in texts:
            yield path.name, text


def find_overlaps(texts: Iterable[tuple[str, str]], cases: Iterable[EvalCase]) -> list[Overlap]:
    """Every shared n-gram as ``golden_contamination`` evidence (DT-070-18)."""
    prompts = [(name, text) for name, text in texts if len(words(text)) >= MIN_WORDS]
    by_size: dict[int, dict[tuple[str, ...], str]] = {}
    found: list[Overlap] = []
    for case in cases:
        for turn in case.turns:
            size = min(NGRAM, len(words(turn.text)))
            if size < MIN_WORDS:
                continue
            if size not in by_size:
                by_size[size] = {g: name for name, t in prompts for g in ngrams(t, size)}
            for gram in sorted(ngrams(turn.text, size) & by_size[size].keys()):
                found.append(Overlap(case.case_id, by_size[size][gram], " ".join(gram)))
    return found
