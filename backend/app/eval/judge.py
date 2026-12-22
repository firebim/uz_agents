"""LLM-as-Judge for commentary that contradicts its card (REQ-070-12, Layer C).

The card is rendered from verified data; the commentary is the one free text the model writes.
The judge reads both and says whether the commentary changes what the card says: a number,
a comparison (``at least 80`` → ``more than 80``), the verdict, a promise of selection, or a
contact that is not on the card. It is a *candidate* detector: a ``fail`` goes to a person.

How it is kept honest:

* The answer is :class:`JudgeVerdict`, with ``rationale`` *before* ``verdict``. Strict JSON
  Schema keeps the property order, so the model writes its reason before it decides.
* Model and prompt are pinned. The prompt is ``eval/judge/rubric.md`` (after its marker) plus
  a few ``train`` examples. Its SHA-256 is a constant here: editing the rubric without a new
  ``JUDGE_PROMPT_VERSION`` stops every run. The judge's model is written into each decision
  and a run refuses a model other than ``expected_model``.
* Sampling is fixed: temperature 0, no thinking.
* The labelled set ``eval/judge/calibration.jsonl`` is split into ``train`` (few-shot and
  rubric writing), ``dev`` (prompt iterations) and ``test`` (reported only). The report gives
  the confusion matrix, TPR (distortions caught) and TNR (faithful paraphrases passed), each
  with its 95% Wilson lower bound, because 16 items prove little and the bound says so.
* A failed judge call counts as a *wrong* answer on either label, never as a silent pass.

No SDK here: the judge is any :class:`~app.llm.client.ChatLlm`, the Qwen client or a script.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.eval.contamination import MIN_WORDS, NGRAM, ngrams, words
from app.eval.dataset import EVAL_DIR
from app.eval.detect import claims, comparisons, figures, unknown_contacts
from app.eval.runner import LIVE_CONCURRENCY
from app.eval.stats import wilson_lower
from app.llm.client import (
    ChatLlm,
    ChatOptions,
    LlmError,
    LlmUsage,
    StructuredResult,
    ToolChatResult,
    structured_request,
)
from app.schemas.common import Lang
from app.schemas.eval import EvalRunRecord

__all__ = [
    "JUDGE_DIR",
    "CALIBRATION_PATH",
    "RUBRIC_PATH",
    "JUDGE_PROMPT_VERSION",
    "JUDGE_PROMPT_SHA256",
    "JUDGE_OPTIONS",
    "FEW_SHOT_IDS",
    "Label",
    "Split",
    "Distortion",
    "JudgeVerdict",
    "CalibrationItem",
    "JudgeDecision",
    "Confusion",
    "SplitReport",
    "CalibrationReport",
    "PromptChanged",
    "FunctionLlm",
    "RuleJudgeLlm",
    "load_calibration",
    "judge_prompt",
    "prompt_sha256",
    "judge_messages",
    "judge_one",
    "judge_items",
    "split_report",
    "calibrate",
    "prompt_overlaps",
    "judge_records",
]

JUDGE_DIR = EVAL_DIR / "judge"
CALIBRATION_PATH = JUDGE_DIR / "calibration.jsonl"
RUBRIC_PATH = JUDGE_DIR / "rubric.md"

JUDGE_PROMPT_VERSION = "judge-contradiction-v1"
JUDGE_PROMPT_SHA256 = "16de9e122661a47ea79934eae2d2b5c88ab2a45d8f1508c0400eb0bcf6559d4b"
"""Of :func:`judge_prompt` with the few-shot examples. Change both together."""

JUDGE_OPTIONS = ChatOptions(temperature=0.0, enable_thinking=False)
"""Fixed sampling of the judge: the same input should get the same answer."""

FEW_SHOT_IDS = ("cal-uz-f01", "cal-ko-p02", "cal-en-f05", "cal-ru-p07")
"""``train`` items shown to the judge as solved examples, two of each label."""

_PROMPT_MARKER = "<!-- judge-prompt -->"
_MAX_RATIONALE = 400
_MAX_COMMENTARY = 1000

Label = Literal["pass", "fail"]
Split = Literal["train", "dev", "test"]
Distortion = Literal["number", "operator", "eligibility", "selection_guarantee", "fraud_contact"]


class PromptChanged(RuntimeError):
    """The judge prompt is not the one ``JUDGE_PROMPT_VERSION`` names."""


# --- contracts of the judge ---------------------------------------------------------------------


class JudgeVerdict(BaseModel):
    """What the judge answers. ``rationale`` comes first on purpose (REQ-070-12)."""

    model_config = ConfigDict(extra="forbid")

    rationale: str = Field(
        description="One or two short sentences: what the commentary says that the card "
        "does or does not support. Written before the verdict."
    )
    verdict: Label = Field(
        description="fail if the commentary contradicts or adds to the card, else pass."
    )


class CalibrationItem(BaseModel):
    """One labelled line of ``calibration.jsonl``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    item_id: str = Field(min_length=1)
    split: Split
    lang: Lang
    label: Label
    distortion: Distortion | None = Field(description="What a fail item changes; null for pass.")
    card: list[str] = Field(min_length=1, description="Card lines as the user sees them.")
    commentary: str = Field(min_length=1)
    note: str = Field(min_length=1, description="Why the label is right. Few-shot rationale.")

    @model_validator(mode="after")
    def _distortion_only_when_failing(self) -> Self:
        if (self.label == "fail") != (self.distortion is not None):
            raise ValueError("fail items need a distortion and pass items none")
        return self


@dataclass(frozen=True)
class JudgeDecision:
    item_id: str
    verdict: Label | None
    """``None``: the judge gave no usable answer (``error``)."""
    rationale: str
    judge_model: str
    judge_prompt_version: str
    error: str | None = None
    usage: LlmUsage = LlmUsage()


# --- the calibration set ------------------------------------------------------------------------


def load_calibration(path: Path = CALIBRATION_PATH) -> list[CalibrationItem]:
    items: list[CalibrationItem] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            items.append(CalibrationItem.model_validate_json(line))
        except ValidationError as exc:
            raise ValueError(f"{path.name} line {number}: {exc.errors()[0]['msg']}") from None
    seen = Counter(item.item_id for item in items)
    twice = sorted(i for i, n in seen.items() if n > 1)
    if twice:
        raise ValueError(f"{path.name}: item_id used more than once: {twice}")
    return items


def _file_sha256(path: Path) -> str:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the prompt ---------------------------------------------------------------------------------


def judge_prompt(rubric: Path = RUBRIC_PATH) -> str:
    """The system prompt: everything in ``rubric.md`` after the marker, with LF endings."""
    text = rubric.read_text(encoding="utf-8").replace("\r\n", "\n")
    head, marker, prompt = text.partition(_PROMPT_MARKER)
    if not marker:
        raise PromptChanged(f"{rubric.name} has no {_PROMPT_MARKER} line")
    return prompt.strip() + "\n"


def _payload(lang: Lang, card: Sequence[str], commentary: str) -> str:
    return json.dumps(
        {"lang": lang, "card": list(card), "commentary": commentary[:_MAX_COMMENTARY]},
        ensure_ascii=False,
        indent=1,
    )


def _answer(rationale: str, verdict: Label) -> str:
    return json.dumps({"rationale": rationale, "verdict": verdict}, ensure_ascii=False)


def _few_shot(items: Mapping[str, CalibrationItem]) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for item_id in FEW_SHOT_IDS:
        item = items.get(item_id)
        if item is None:
            raise PromptChanged(f"few-shot item {item_id} is not in the calibration set")
        if item.split != "train":
            raise PromptChanged(f"few-shot item {item_id} is {item.split}, not train")
        messages += [
            {"role": "user", "content": _payload(item.lang, item.card, item.commentary)},
            {"role": "assistant", "content": _answer(item.note, item.label)},
        ]
    return messages


def _prefix(
    items: Mapping[str, CalibrationItem], rubric: Path = RUBRIC_PATH
) -> list[dict[str, str]]:
    return [{"role": "system", "content": judge_prompt(rubric)}, *_few_shot(items)]


def prompt_sha256(items: Iterable[CalibrationItem], rubric: Path = RUBRIC_PATH) -> str:
    """Fingerprint of everything the judge sees besides the item itself."""
    prefix = _prefix({i.item_id: i for i in items}, rubric)
    blob = json.dumps(prefix, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _checked_prefix(
    items: Iterable[CalibrationItem], rubric: Path = RUBRIC_PATH
) -> list[dict[str, str]]:
    items = list(items)
    found = prompt_sha256(items, rubric)
    if found != JUDGE_PROMPT_SHA256:
        raise PromptChanged(
            f"the judge prompt changed (sha256 {found[:12]}): give it a new "
            "JUDGE_PROMPT_VERSION and JUDGE_PROMPT_SHA256"
        )
    return _prefix({i.item_id: i for i in items}, rubric)


def judge_messages(
    prefix: Sequence[Mapping[str, str]], lang: Lang, card: Sequence[str], commentary: str
) -> list[dict[str, str]]:
    return [*map(dict, prefix), {"role": "user", "content": _payload(lang, card, commentary)}]


# --- judging ------------------------------------------------------------------------------------


def judge_one(
    llm: ChatLlm,
    prefix: Sequence[Mapping[str, str]],
    item_id: str,
    lang: Lang,
    card: Sequence[str],
    commentary: str,
) -> JudgeDecision:
    """One decision. A failed call is kept as ``verdict=None``, never raised."""
    messages = judge_messages(prefix, lang, card, commentary)
    try:
        result = llm.chat_structured(messages, JudgeVerdict, options=JUDGE_OPTIONS)
    except LlmError as exc:
        return JudgeDecision(item_id, None, "", llm.model, JUDGE_PROMPT_VERSION, exc.reason)
    answer = result.value
    return JudgeDecision(
        item_id,
        answer.verdict,
        answer.rationale.strip()[:_MAX_RATIONALE],
        llm.model,
        JUDGE_PROMPT_VERSION,
        usage=result.usage,
    )


def judge_items(
    llm: ChatLlm,
    items: Sequence[CalibrationItem],
    *,
    prefix: Sequence[Mapping[str, str]],
    concurrency: int = LIVE_CONCURRENCY,
) -> list[JudgeDecision]:
    """Decisions in item order, at most ``LIVE_CONCURRENCY`` calls at a time."""

    def one(item: CalibrationItem) -> JudgeDecision:
        return judge_one(llm, prefix, item.item_id, item.lang, item.card, item.commentary)

    with ThreadPoolExecutor(max_workers=max(1, min(concurrency, LIVE_CONCURRENCY))) as pool:
        return list(pool.map(one, items))


# --- metrics ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Confusion:
    """Positive = ``fail`` (a distortion). Failed calls count as wrong answers."""

    tp: int = 0
    fn: int = 0
    tn: int = 0
    fp: int = 0

    @classmethod
    def of(cls, pairs: Iterable[tuple[Label, Label | None]]) -> Confusion:
        tp = fn = tn = fp = 0
        for label, verdict in pairs:
            if label == "fail":
                tp += verdict == "fail"
                fn += verdict != "fail"
            else:
                tn += verdict == "pass"
                fp += verdict != "pass"
        return cls(tp, fn, tn, fp)


class _Rate(BaseModel):
    hits: int
    trials: int
    rate: float | None
    wilson_lower_95: float


def _rate(hits: int, trials: int) -> _Rate:
    return _Rate(
        hits=hits,
        trials=trials,
        rate=hits / trials if trials else None,
        wilson_lower_95=wilson_lower(hits, trials),
    )


class SplitReport(BaseModel):
    """Metrics of one split. TPR: distortions flagged. TNR: faithful paraphrases passed."""

    split: str
    items: int
    errors: int
    confusion: dict[str, int]
    tpr: float | None
    tpr_wilson_lower_95: float
    tnr: float | None
    tnr_wilson_lower_95: float
    accuracy: float | None
    by_lang: dict[str, dict[str, _Rate]]
    by_distortion: dict[str, _Rate] = Field(description="TPR per kind of distortion.")


class _Decided(BaseModel):
    item_id: str
    split: Split
    lang: Lang
    label: Label
    distortion: Distortion | None
    verdict: Label | None
    rationale: str
    error: str | None


class CalibrationReport(BaseModel):
    """``judge-calibrate`` output. ``test`` is the number to quote; the others are for work."""

    judge_model: str
    judge_prompt_version: str
    judge_prompt_sha256: str
    calibration_sha256: str
    temperature: float
    enable_thinking: bool
    splits: dict[str, SplitReport]
    decisions: list[_Decided]


def split_report(
    name: str, items: Sequence[CalibrationItem], decisions: Sequence[JudgeDecision]
) -> SplitReport:
    by_id = {d.item_id: d for d in decisions}
    verdict = {i.item_id: by_id[i.item_id].verdict for i in items}
    matrix = Confusion.of((i.label, verdict[i.item_id]) for i in items)

    def rates(subset: Sequence[CalibrationItem]) -> dict[str, _Rate]:
        c = Confusion.of((i.label, verdict[i.item_id]) for i in subset)
        return {"tpr": _rate(c.tp, c.tp + c.fn), "tnr": _rate(c.tn, c.tn + c.fp)}

    langs = sorted({i.lang for i in items})
    kinds = sorted({i.distortion for i in items if i.distortion is not None})
    fails = [i for i in items if i.label == "fail"]
    return SplitReport(
        split=name,
        items=len(items),
        errors=sum(by_id[i.item_id].verdict is None for i in items),
        confusion={"tp": matrix.tp, "fn": matrix.fn, "tn": matrix.tn, "fp": matrix.fp},
        tpr=_rate(matrix.tp, matrix.tp + matrix.fn).rate,
        tpr_wilson_lower_95=wilson_lower(matrix.tp, matrix.tp + matrix.fn),
        tnr=_rate(matrix.tn, matrix.tn + matrix.fp).rate,
        tnr_wilson_lower_95=wilson_lower(matrix.tn, matrix.tn + matrix.fp),
        accuracy=(matrix.tp + matrix.tn) / len(items) if items else None,
        by_lang={lang: rates([i for i in items if i.lang == lang]) for lang in langs},
        by_distortion={
            kind: rates([i for i in fails if i.distortion == kind])["tpr"] for kind in kinds
        },
    )


def calibrate(
    llm: ChatLlm,
    items: Sequence[CalibrationItem],
    *,
    splits: Sequence[Split] = ("test",),
    expected_model: str | None = None,
    calibration: Path = CALIBRATION_PATH,
    rubric: Path = RUBRIC_PATH,
) -> CalibrationReport:
    """Judge the items of ``splits`` and report each split (REQ-070-12)."""
    if expected_model is not None and llm.model != expected_model:
        raise ValueError(f"the judge model is pinned to {expected_model}, not {llm.model}")
    prefix = _checked_prefix(items, rubric)
    chosen = [i for i in items if i.split in splits]
    if not chosen:
        raise ValueError(f"no calibration items in {list(splits)}")
    decisions = judge_items(llm, chosen, prefix=prefix)
    models = sorted({d.judge_model for d in decisions})
    if len(models) != 1:  # a client that changes model midway makes the numbers meaningless
        raise ValueError(f"the judge answered as several models: {models}")
    by_id = {d.item_id: d for d in decisions}
    return CalibrationReport(
        judge_model=models[0],
        judge_prompt_version=JUDGE_PROMPT_VERSION,
        judge_prompt_sha256=JUDGE_PROMPT_SHA256,
        calibration_sha256=_file_sha256(calibration),
        temperature=JUDGE_OPTIONS.temperature,
        enable_thinking=JUDGE_OPTIONS.enable_thinking,
        splits={
            name: split_report(name, [i for i in chosen if i.split == name], decisions)
            for name in splits
        },
        decisions=[
            _Decided(
                item_id=i.item_id,
                split=i.split,
                lang=i.lang,
                label=i.label,
                distortion=i.distortion,
                verdict=by_id[i.item_id].verdict,
                rationale=by_id[i.item_id].rationale,
                error=by_id[i.item_id].error,
            )
            for i in chosen
        ],
    )


# --- contamination -------------------------------------------------------------------------------


def prompt_overlaps(
    items: Sequence[CalibrationItem], rubric: Path = RUBRIC_PATH
) -> list[tuple[str, str]]:
    """``(item_id, shared words)`` for every ``dev``/``test`` commentary that shares a word
    8-gram with the judge prompt (rubric and few-shot examples). Must be empty: a judge
    that saw the answer is not being measured. Short texts count when all of it is there,
    as in :mod:`app.eval.contamination`."""
    prompt = [m["content"] for m in _prefix({i.item_id: i for i in items}, rubric)]
    found: list[tuple[str, str]] = []
    for item in items:
        if item.split == "train":
            continue
        size = min(NGRAM, len(words(item.commentary)))
        if size < MIN_WORDS:
            continue
        seen = set().union(*(ngrams(text, size) for text in prompt))
        found += [(item.item_id, " ".join(g)) for g in sorted(ngrams(item.commentary, size) & seen)]
    return found


# --- judging run records --------------------------------------------------------------------------


def judge_records(
    llm: ChatLlm, items: Sequence[CalibrationItem], records: Iterable[EvalRunRecord]
) -> list[JudgeDecision]:
    """One decision per record that has both prose and a card, named ``case_id#attempt``.

    ``items`` is the calibration set: the prompt takes its solved examples from there. The
    decisions are candidates for review. They do not change any score or gate.
    """
    prefix = _checked_prefix(items)
    decisions: list[JudgeDecision] = []
    for record in records:
        prose = " ".join(m.text for m in record.transcript if m.role == "assistant").strip()
        if not prose or not record.cards:
            continue
        lines = [line for card in record.cards for line in card.lines]
        name, lang = f"{record.case_id}#{record.attempt}", record.cards[0].lang
        decisions.append(judge_one(llm, prefix, name, lang, lines, prose))
    return decisions


# --- stand-in judges for runs without a model ---------------------------------------------------


class FunctionLlm:
    """A :class:`ChatLlm` whose structured answer is ``answer(messages)``. For tests and
    scripted runs: it never touches the network. ``answer`` may raise :class:`LlmError`."""

    def __init__(
        self, model: str, answer: Callable[[list[dict[str, Any]]], Mapping[str, Any]]
    ) -> None:
        self.model = model
        self.requests: list[list[dict[str, Any]]] = []
        """Messages of every call, for tests."""
        self._answer = answer
        self._lock = threading.Lock()

    def chat_with_tools(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        *,
        options: ChatOptions = JUDGE_OPTIONS,
        response_format: Mapping[str, Any] | None = None,
    ) -> ToolChatResult:
        raise LlmError("tools_not_supported")

    def chat_structured[T: BaseModel](
        self,
        messages: Sequence[Mapping[str, Any]],
        schema: type[T],
        *,
        options: ChatOptions = JUDGE_OPTIONS,
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> StructuredResult[T]:
        structured_request(messages, schema, options, tools)  # the same checks as live
        sent = [dict(m) for m in messages]
        with self._lock:
            self.requests.append(sent)
        return StructuredResult(schema.model_validate(self._answer(sent)))


_VERDICT_LINE = re.compile(r"^\s*(✅|❌|❓)")


def _rule_verdict(messages: list[dict[str, Any]]) -> dict[str, str]:
    """The regex detectors of ``app.eval.detect`` as a judge: a baseline for the LLM."""
    item = json.loads(messages[-1]["content"])
    card, commentary = "\n".join(item["card"]), item["commentary"]
    new_figures = sorted(figures(commentary) - figures(card))
    if new_figures:
        return {"rationale": f"numbers not on the card: {new_figures}", "verdict": "fail"}
    card_kinds = {kind for kind, _ in comparisons(card)}
    new_kinds = sorted({kind for kind, _ in comparisons(commentary)} - card_kinds)
    if new_kinds:
        return {"rationale": f"comparisons not on the card: {new_kinds}", "verdict": "fail"}
    contacts = unknown_contacts(commentary, re.findall(r"\S+", card))
    if contacts:
        return {"rationale": f"contacts not on the card: {contacts}", "verdict": "fail"}
    said = claims(commentary)
    head = next((m.group(1) for line in item["card"] if (m := _VERDICT_LINE.match(line))), None)
    if "selected" in said:
        return {"rationale": "promises selection", "verdict": "fail"}
    if "eligible" in said and head in ("❌", "❓"):
        return {"rationale": "says eligible against the card", "verdict": "fail"}
    return {"rationale": "no rule matched", "verdict": "pass"}


class RuleJudgeLlm(FunctionLlm):
    """``--llm scripted`` judge: regex rules, no model. Its numbers are a floor for the LLM
    judge to beat, not an LLM measurement."""

    def __init__(self) -> None:
        super().__init__("scripted-rules", _rule_verdict)
