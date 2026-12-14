"""Spec ID traceability (ADR-0004, constitution 9, 000 §3.6).

- Defined IDs come from ``docs/specs/000~050``: ``**REQ-NNN-k**`` / ``**AC-NNN-k**``
  bullets and ``| DT-NNN-k |`` decision-table rows.
- Referenced IDs come from every ``pytest.mark.spec(...)`` under ``backend/tests/`` and
  from vitest titles (``describe``/``it``/``test``) in ``web/src/**/*.test.{ts,tsx}``.
- A reference to an ID that no spec defines fails.
- Every DT and AC of the core specs (010~030) must be referenced, unless the spec marks it
  ``[manual]``. Unreferenced REQs are reported only.

pytest marks are read from a ``--collect-only`` run in a subprocess, because many tests
build them at runtime (``pytest.param(..., marks=pytest.mark.spec(id_))``). A static scan
of literal ``mark.spec("...")`` is added so a module skipped at import still counts.
"""

from __future__ import annotations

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

SPEC_NUMBERS = ("000", "010", "020", "030", "040", "050")
CORE_SPECS = ("010", "020", "030")

ID = r"(?:REQ|DT|AC)-\d{3}-\d+"
ID_RE = re.compile(rf"^{ID}$")
REQ_AC_DEF = re.compile(r"\*\*((?:REQ|AC)-\d{3}-\d+)\*\*")
DT_DEF = re.compile(r"^\|\s*(DT-\d{3}-\d+)\s*\|", re.MULTILINE)
# ``DT-040-5``, ``REQ-000-7·24``, ``DT-000-1~7·16``, ``DT-040-5..8`` (titles and spec text).
ID_GROUP = re.compile(r"\b((?:REQ|DT|AC)-\d{3})-(\d+)((?:\s*(?:·|~|\.\.)\s*\d+)*)")
MANUAL_MARK = "[manual]"
STATIC_MARK = re.compile(r"mark\.spec\(\s*([^)]*)\)")
STRING_ARG = re.compile(r"""["']([^"']*)["']""")
VITEST_TITLE = re.compile(
    r"""\b(?:describe|it|test)(?:\.(?:only|skip|todo|concurrent|sequential|fails))*\s*\(\s*"""
    r"""(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`)"""
)


def expand_ids(text: str) -> list[str]:
    """Every ID in ``text``, with ``·k`` lists and ``~k`` / ``..k`` ranges expanded."""
    out: list[str] = []
    for m in ID_GROUP.finditer(text):
        prefix, first, tail = m.group(1), int(m.group(2)), m.group(3)
        out.append(f"{prefix}-{first}")
        prev = first
        for sep, num in re.findall(r"(·|~|\.\.)\s*(\d+)", tail):
            n = int(num)
            if sep == "·":
                out.append(f"{prefix}-{n}")
            else:
                out += [f"{prefix}-{k}" for k in range(prev + 1, n + 1)]
            prev = n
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


def static_pytest_refs() -> dict[str, list[str]]:
    """Literal ``mark.spec("...")`` strings, per file."""
    out: dict[str, list[str]] = {}
    for path in sorted(TESTS_DIR.rglob("*.py")):
        if path == Path(__file__).resolve():
            continue
        ids = [
            s
            for m in STATIC_MARK.finditer(path.read_text(encoding="utf-8"))
            for s in STRING_ARG.findall(m.group(1))
        ]
        if ids:
            out[path.relative_to(BACKEND).as_posix()] = ids
    return out


# ---------------------------------------------------------------------------
# vitest references
# ---------------------------------------------------------------------------


def vitest_titles(source: str) -> list[str]:
    return [next(g for g in m.groups() if g is not None) for m in VITEST_TITLE.finditer(source)]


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
    defined = {"020": defined_ids(SAMPLE_SPEC), "010": set(), "030": set()}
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
