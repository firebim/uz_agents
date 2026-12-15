"""Spec ID traceability (ADR-0004, constitution 9, 000 §3.6).

- Defined IDs come from ``docs/specs/000~070``: ``**REQ-NNN-k**`` / ``**AC-NNN-k**``
  bullets and ``| DT-NNN-k |`` decision-table rows.
- Referenced IDs come from every ``pytest.mark.spec(...)`` under ``backend/tests/`` and
  from vitest titles (``describe``/``it``/``test``) in ``web/src/**/*.test.{ts,tsx}``.
- A reference to an ID that no spec defines fails.
- Every DT and AC of the core specs (010~030, 070) must be referenced, unless the spec marks it
  ``[manual]``. Unreferenced REQs are reported only.

pytest marks are read from a ``--collect-only`` run in a subprocess, because many tests
build them at runtime (``pytest.param(..., marks=pytest.mark.spec(id_))``). An AST scan
of string literals passed to ``mark.spec(...)`` is added so a module skipped at import
still counts; f-strings, variables, comments and docstrings are not read as IDs.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import textwrap
from collections.abc import Iterable
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND = REPO_ROOT / "backend"
TESTS_DIR = BACKEND / "tests"
SPECS_DIR = REPO_ROOT / "docs" / "specs"
WEB_SRC = REPO_ROOT / "web" / "src"

SPEC_NUMBERS = ("000", "010", "020", "030", "040", "050", "060", "070")
CORE_SPECS = ("010", "020", "030", "070")
"""060 is core too (constitution 9) and joins once Phase 2 is implemented: its DTs and ACs
get tests task by task (T-21~T-26). 070 is complete since T-22."""

ID = r"(?:REQ|DT|AC)-\d{3}-\d+"
ID_RE = re.compile(rf"^{ID}$")
REQ_AC_DEF = re.compile(r"\*\*((?:REQ|AC)-\d{3}-\d+)\*\*")
DT_DEF = re.compile(r"^\|\s*(DT-\d{3}-\d+)\s*\|", re.MULTILINE)
# ``DT-040-5``, ``REQ-000-7·24``, ``DT-000-1~7·16``, ``DT-040-5..8`` (titles and spec text).
ID_GROUP = re.compile(r"\b((?:REQ|DT|AC)-\d{3})-(\d+)((?:\s*(?:·|~|\.\.)\s*\d+)*)")
MANUAL_MARK = "[manual]"
TITLE_STRING = r"""(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`)"""
VITEST_MODIFIERS = (
    r"(?:\.(?:only|skip|todo|concurrent|sequential|fails|skipIf\([^)]*\)|runIf\([^)]*\)))*"
)
VITEST_TITLE = re.compile(rf"\b(?:describe|it|test){VITEST_MODIFIERS}\s*\(\s*{TITLE_STRING}")
VITEST_EACH = re.compile(rf"\b(?:describe|it|test){VITEST_MODIFIERS}\.each\b")
LEADING_TITLE = re.compile(rf"\s*\(\s*{TITLE_STRING}")


def expand_ids(text: str) -> list[str]:
    """Every ID in ``text``, with ``·k`` lists and ``~k`` / ``..k`` ranges expanded.

    Numbers are kept as written, so a zero-padded ``DT-040-01`` stays unknown (the same
    rule as pytest marks). Only the IDs inside a range are generated.
    """
    out: list[str] = []
    for m in ID_GROUP.finditer(text):
        prefix, first, tail = m.group(1), m.group(2), m.group(3)
        out.append(f"{prefix}-{first}")
        prev = int(first)
        for sep, num in re.findall(r"(·|~|\.\.)\s*(\d+)", tail):
            if sep != "·":
                out += [f"{prefix}-{k}" for k in range(prev + 1, int(num))]
            out.append(f"{prefix}-{num}")
            prev = int(num)
    return out


def spec_files() -> dict[str, Path]:
    files = {}
    for number in SPEC_NUMBERS:
        matches = sorted(SPECS_DIR.glob(f"{number}-*.md"))
        assert len(matches) == 1, f"expected one docs/specs/{number}-*.md, found {matches}"
        files[number] = matches[0]
    return files


def defined_ids(text: str) -> set[str]:
    return set(REQ_AC_DEF.findall(text)) | set(DT_DEF.findall(text))


def manual_ids(text: str) -> set[str]:
    """IDs whose definition line or test-mapping row is marked ``[manual]``."""
    out: set[str] = set()
    for line in text.splitlines():
        if MANUAL_MARK not in line:
            continue
        stripped = line.strip()
        if stripped.startswith("|"):  # mapping/table row: the IDs in its first cell
            out.update(expand_ids(stripped.split("|")[1]))
        else:
            out.update(REQ_AC_DEF.findall(stripped))
    return out


def load_specs() -> tuple[dict[str, set[str]], set[str]]:
    """``{spec number: defined IDs}`` and all ``[manual]`` IDs."""
    defined: dict[str, set[str]] = {}
    manual: set[str] = set()
    for number, path in spec_files().items():
        text = path.read_text(encoding="utf-8")
        ids = defined_ids(text)
        foreign = sorted(i for i in ids if i.split("-")[1] != number)
        assert not foreign, f"{path.name} defines IDs of another spec: {foreign}"
        defined[number] = ids
        manual |= manual_ids(text) & ids
    return defined, manual


# ---------------------------------------------------------------------------
# pytest references
# ---------------------------------------------------------------------------

COLLECTOR_PLUGIN = textwrap.dedent(
    """
    import json, os

    def pytest_collection_finish(session):
        out = {}
        for item in session.items:
            ids = [str(a) for m in item.iter_markers("spec") for a in m.args]
            if ids:
                out[item.nodeid] = ids
        with open(os.environ["SPEC_TRACE_OUT"], "w", encoding="utf-8") as f:
            json.dump(out, f)
    """
)


def collected_pytest_refs(workdir: Path) -> dict[str, list[str]]:
    """``{nodeid: [spec ids]}`` from ``pytest --collect-only`` over ``backend/tests``."""
    (workdir / "spec_trace_plugin.py").write_text(COLLECTOR_PLUGIN, encoding="utf-8")
    out = workdir / "refs.json"
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(workdir), env.get("PYTHONPATH")]))
    env["SPEC_TRACE_OUT"] = str(out)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "spec_trace_plugin",
            "-p",
            "no:cacheprovider",
            str(TESTS_DIR),
        ],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert proc.returncode == 0, "test collection failed:\n" + proc.stdout[-4000:] + proc.stderr
    return json.loads(out.read_text(encoding="utf-8"))


def _is_spec_mark(func: ast.expr) -> bool:
    """``pytest.mark.spec`` / ``mark.spec`` (any object ending in ``.mark.spec``)."""
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "spec"
        and (
            (isinstance(func.value, ast.Attribute) and func.value.attr == "mark")
            or (isinstance(func.value, ast.Name) and func.value.id == "mark")
        )
    )


def static_marks_in_source(source: str) -> list[str]:
    """String literals passed straight to ``mark.spec(...)`` calls, found on the AST.

    f-strings, variables, ``case["id"]`` and text in comments or docstrings are not
    literals, so they are left to the collection run (r1 R4).
    """
    return [
        arg.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and _is_spec_mark(node.func)
        for arg in node.args
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
    ]


def static_pytest_refs() -> dict[str, list[str]]:
    """Literal ``mark.spec("...")`` IDs, per file."""
    out: dict[str, list[str]] = {}
    for path in sorted(TESTS_DIR.rglob("*.py")):
        ids = static_marks_in_source(path.read_text(encoding="utf-8"))
        if ids:
            out[path.relative_to(BACKEND).as_posix()] = ids
    return out


# ---------------------------------------------------------------------------
# vitest references
# ---------------------------------------------------------------------------


def _skip_balanced(source: str, i: int) -> int | None:
    """Index after the ``(…)`` or template literal starting at ``source[i]``, or ``None``."""
    if i >= len(source):
        return None
    if source[i] == "`":
        m = re.compile(r"`(?:[^`\\]|\\.)*`").match(source, i)
        return m.end() if m else None
    if source[i] != "(":
        return None
    depth, quote = 0, None
    while i < len(source):
        c = source[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = None
        elif c in "\"'`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _title(m: re.Match[str]) -> str:
    return next(g for g in m.groups() if g is not None)


def vitest_titles(source: str) -> list[str]:
    """Titles of ``describe``/``it``/``test`` calls, ``.each(table)("title")`` included."""
    titles = [_title(m) for m in VITEST_TITLE.finditer(source)]
    for m in VITEST_EACH.finditer(source):
        start = m.end()
        while start < len(source) and source[start].isspace():
            start += 1
        end = _skip_balanced(source, start)  # the table: (…) or a tagged template
        if end is not None and (t := LEADING_TITLE.match(source, end)):
            titles.append(_title(t))
    return titles


def vitest_refs() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for path in sorted(WEB_SRC.rglob("*.test.*")):
        if path.suffix not in (".ts", ".tsx"):
            continue
        ids = [
            i
            for title in vitest_titles(path.read_text(encoding="utf-8"))
            for i in expand_ids(title)
        ]
        if ids:
            out[path.relative_to(REPO_ROOT).as_posix()] = ids
    return out


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------


def unknown_refs(refs: dict[str, list[str]], defined: set[str]) -> list[str]:
    """``where: id`` for every reference that is not a single defined ID."""
    return [
        f"{where}: {ref!r}"
        for where, ids in sorted(refs.items())
        for ref in ids
        if not ID_RE.match(ref) or ref not in defined
    ]


def uncovered_core(
    defined: dict[str, set[str]], manual: set[str], referenced: Iterable[str]
) -> list[str]:
    seen = set(referenced)
    return sorted(
        (
            i
            for number in CORE_SPECS
            for i in defined[number]
            if i.split("-")[0] in ("DT", "AC") and i not in manual and i not in seen
        ),
        key=_id_order,
    )


def _id_order(spec_id: str) -> tuple[str, str, int]:
    kind, number, k = spec_id.split("-")
    return number, kind, int(k)


@pytest.fixture(scope="module")
def trace(tmp_path_factory: pytest.TempPathFactory) -> dict[str, object]:
    defined, manual = load_specs()
    pytest_refs = collected_pytest_refs(tmp_path_factory.mktemp("spec_trace"))
    static = static_pytest_refs()
    web = vitest_refs()
    return {
        "defined": defined,
        "all_defined": set().union(*defined.values()),
        "manual": manual,
        "pytest": pytest_refs,
        "static": static,
        "vitest": web,
    }


def _referenced(trace: dict[str, object]) -> set[str]:
    out: set[str] = set()
    for key in ("pytest", "static", "vitest"):
        refs: dict[str, list[str]] = trace[key]  # type: ignore[assignment]
        out.update(i for ids in refs.values() for i in ids)
    return out


def test_no_unknown_spec_ids(trace: dict[str, object]) -> None:
    defined: set[str] = trace["all_defined"]  # type: ignore[assignment]
    assert trace["pytest"], "no pytest.mark.spec found: collection plugin did not run?"
    assert trace["vitest"], "no spec IDs found in vitest titles"
    bad = (
        unknown_refs(trace["pytest"], defined)  # type: ignore[arg-type]
        + unknown_refs(trace["static"], defined)  # type: ignore[arg-type]
        + unknown_refs(trace["vitest"], defined)  # type: ignore[arg-type]
    )
    assert bad == [], "tests reference spec IDs that no spec defines:\n" + "\n".join(bad)


def test_core_dt_ac_all_linked(trace: dict[str, object]) -> None:
    missing = uncovered_core(
        trace["defined"],  # type: ignore[arg-type]
        trace["manual"],  # type: ignore[arg-type]
        _referenced(trace),
    )
    assert missing == [], "core DT/AC without a test (constitution 9):\n" + "\n".join(missing)


def test_req_coverage_report(trace: dict[str, object], capsys: pytest.CaptureFixture[str]) -> None:
    """REQs are reported only (ADR-0004)."""
    defined: dict[str, set[str]] = trace["defined"]  # type: ignore[assignment]
    seen = _referenced(trace)
    manual: set[str] = trace["manual"]  # type: ignore[assignment]
    missing = sorted(
        (
            i
            for ids in defined.values()
            for i in ids
            if i.startswith("REQ-") and i not in seen and i not in manual
        ),
        key=_id_order,
    )
    if missing:
        print(f"REQs without a tagged test ({len(missing)}):", " ".join(missing))


# ---------------------------------------------------------------------------
# parser self-checks
# ---------------------------------------------------------------------------

SAMPLE_SPEC = """\
- **REQ-020-1** THE SYSTEM SHALL ... (REQ-000-1·28)
- **REQ-020-2** text `[manual]`.
| ID | a |
|---|---|
| DT-020-1 | x |
| DT-020-2 | y |
see DT-000-12~15 and DT-010-9
- **AC-020-1** title
## 6
| AC-020-1 | `[manual]` deploy check |
| DT-020-2 | test_x |
"""


def test_spec_parsers() -> None:
    assert defined_ids(SAMPLE_SPEC) == {
        "REQ-020-1",
        "REQ-020-2",
        "DT-020-1",
        "DT-020-2",
        "AC-020-1",
    }
    assert manual_ids(SAMPLE_SPEC) == {"REQ-020-2", "AC-020-1"}
    assert expand_ids("DT-000-1~4·16, REQ-000-7·24 and DT-040-5..8") == [
        "DT-000-1", "DT-000-2", "DT-000-3", "DT-000-4", "DT-000-16",
        "REQ-000-7", "REQ-000-24",
        "DT-040-5", "DT-040-6", "DT-040-7", "DT-040-8",
    ]  # fmt: skip
    defined = {"020": defined_ids(SAMPLE_SPEC), "010": set(), "030": set(), "070": set()}
    assert uncovered_core(defined, {"AC-020-1"}, ["DT-020-1"]) == ["DT-020-2"]
    assert unknown_refs({"t.py": ["DT-020-1", "DT-020-01", "DT-020-9", "DT-020-1..2"]},
                        defined["020"]) == [
        "t.py: 'DT-020-01'", "t.py: 'DT-020-9'", "t.py: 'DT-020-1..2'",
    ]  # fmt: skip


def test_vitest_title_parser() -> None:
    source = """
    describe("DT-040-5..6 start route", () => {
      it("DT-040-7 profile + target", () => {});
      it.skip('AC-040-1 first user', () => {});
      test(`REQ-040-24 fraud page`, () => {});
      // it("DT-040-99 in a comment is not a title")
      expect(x).toBe("DT-040-98"); // not a title either
    });
    """
    titles = vitest_titles(source)
    assert titles == [
        "DT-040-5..6 start route", "DT-040-7 profile + target",
        "AC-040-1 first user", "REQ-040-24 fraud page", "DT-040-99 in a comment is not a title",
    ]  # fmt: skip
    # Titles inside comments are harmless false positives only if the ID exists;
    # an unknown one would fail the check, which is the safe direction.
    ids = [i for t in titles for i in expand_ids(t)]
    assert ids[:4] == ["DT-040-5", "DT-040-6", "DT-040-7", "AC-040-1"]


def test_vitest_each_titles_and_zero_padding() -> None:
    source = """
    it.each([[1, "a"], [2, ")"]])("DT-040-10 each with a table %s", (n) => {});
    test.each`
      a    | b
      ${1} | ${2}
    `("AC-040-2 tagged template table $a", () => {});
    describe.skip.each([1])('REQ-040-3 nested modifier %s', () => {});
    it("DT-040-01 padded", () => {});
    """
    titles = vitest_titles(source)
    assert "DT-040-10 each with a table %s" in titles
    assert "AC-040-2 tagged template table $a" in titles
    assert "REQ-040-3 nested modifier %s" in titles
    # A zero-padded ID is kept as written, so it is flagged like a padded pytest mark.
    ids = [i for t in titles for i in expand_ids(t)]
    assert "DT-040-01" in ids and "DT-040-1" not in ids
    assert unknown_refs({"x.test.ts": ["DT-040-01"]}, {"DT-040-1"}) == ["x.test.ts: 'DT-040-01'"]
    assert expand_ids("DT-040-08..10") == ["DT-040-08", "DT-040-9", "DT-040-10"]


STATIC_SAMPLE = '''
"""Docstring mentioning pytest.mark.spec("DT-050-...") is not a mark."""
import pytest
from pytest import mark

CASES = [{"id": "DT-050-1"}]
n = 3

# pytest.mark.spec("DT-050-77") in a comment is not a mark either


@pytest.mark.spec("DT-020-1")
@mark.spec("AC-020-2")
@pytest.mark.spec(f"DT-050-{n}")
@pytest.mark.spec(CASES[0]["id"])
def test_a():
    pytest.param(1, marks=pytest.mark.spec("DT-020-999"))
    other.spec("REQ-020-5")  # not pytest.mark
'''


def test_static_marks_use_the_ast() -> None:
    """Only string literals passed to ``mark.spec`` count (r1 R4)."""
    found = static_marks_in_source(STATIC_SAMPLE)
    assert sorted(found) == ["AC-020-2", "DT-020-1", "DT-020-999"]
    # A literal typo is still caught by the unknown-ID check.
    assert unknown_refs({"t.py": found}, {"DT-020-1", "AC-020-2"}) == ["t.py: 'DT-020-999'"]
    # This file's own docstrings and samples produce no marks.
    assert static_marks_in_source(Path(__file__).read_text(encoding="utf-8")) == []
