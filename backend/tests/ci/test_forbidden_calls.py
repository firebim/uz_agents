"""Forbidden-call checks over the source tree (000 §3.6, constitution 1·3·6·8·11).

Backend (``backend/app/``) is checked on the AST, so aliases such as
``import datetime as dt`` / ``from time import time`` and relative imports are resolved
instead of being matched as text. The mini app (``web/src/``, tests and test helpers
excluded) is checked on the source text with comments stripped.

Each checker is a pure function over ``(relative path, source)`` so the tests can prove
that a planted violation is caught (a check that never fails proves nothing).
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND = REPO_ROOT / "backend"
APP_DIR = BACKEND / "app"
WEB_SRC = REPO_ROOT / "web" / "src"


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    what: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.what}"


# ---------------------------------------------------------------------------
# backend/app (AST)
# ---------------------------------------------------------------------------

CLOCK_MODULE = "app/core/clock.py"
# REQ-000-7: reading the system clock outside the Clock module.
FORBIDDEN_NOW = frozenset(
    {
        "datetime.date.today",
        "datetime.datetime.today",
        "datetime.datetime.now",
        "datetime.datetime.utcnow",
        "time.time",
    }
)
# REQ-000-28: the LLM SDK lives in app/llm/ only.
LLM_PACKAGE = "app/llm/"
LLM_SDK = ("openai", "langchain_openai", "langchain_core.language_models")
# REQ-000-28·060-2: LangChain model wrappers are not allowed in app/llm/ either.
LLM_BANNED = ("langchain_openai", "langchain_core.language_models")
# REQ-060-5, constitution 11: no agent tool parameter or schema field names a user.
AGENT_TOOLS_MODULE = "app/agent/tools.py"
IDENTITY_NAMES = frozenset({"userid", "telegramid", "telegramuserid", "chatid", "tgid", "uid"})
# REQ-020-1: rules/ is pure; no Clock, DB, network or LLM.
RULES_PACKAGE = "app/rules/"
RULES_FORBIDDEN_IMPORTS = (
    "app.llm",
    "app.core.clock",
    "app.core.db",
    "sqlalchemy",
    "sqlmodel",
    "httpx",
    "requests",
    "urllib.request",
    "socket",
    "openai",
)
# REQ-000-29: only app/notify/ talks to the Telegram Bot API.
NOTIFY_PACKAGE = "app/notify/"
TELEGRAM_API_HOST = "api.telegram.org"


def _module_name(rel_path: str) -> str:
    """``app/core/clock.py`` → ``app.core.clock``; ``app/x/__init__.py`` → ``app.x``."""
    parts = rel_path.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _resolve_from(rel_path: str, node: ast.ImportFrom) -> str:
    """Absolute module of a ``from … import`` (handles ``from ..llm import x``)."""
    if not node.level:
        return node.module or ""
    package = _module_name(rel_path).split(".")
    if not rel_path.endswith("__init__.py"):
        package = package[:-1]
    base = package[: len(package) - (node.level - 1)] if node.level > 1 else package
    return ".".join([*base, node.module] if node.module else base)


def _imported_names(rel_path: str, tree: ast.AST) -> Iterator[tuple[int, str]]:
    """Every module (or ``module.name``) a file imports, with its line."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = _resolve_from(rel_path, node)
            yield node.lineno, module
            for alias in node.names:
                yield node.lineno, f"{module}.{alias.name}"
        elif (
            isinstance(node, ast.Call)
            and _dotted(node.func) in ("importlib.import_module", "__import__", "import_module")
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            yield node.lineno, node.args[0].value


def _matches(name: str, prefixes: Iterable[str]) -> str | None:
    for prefix in prefixes:
        if name == prefix or name.startswith(prefix + "."):
            return prefix
    return None


def _dotted(node: ast.AST) -> str | None:
    """``a.b.c`` for a Name/Attribute chain, else ``None``."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _aliases(tree: ast.AST) -> dict[str, set[str]]:
    """Local name → every fully qualified name it is bound to by an import.

    A name can be bound more than once (``import datetime`` at module level and
    ``from datetime import datetime`` in a function), so all bindings are kept.
    """
    out: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                out.setdefault(local, set()).add(alias.name if alias.asname else local)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            for alias in node.names:
                out.setdefault(alias.asname or alias.name, set()).add(f"{node.module}.{alias.name}")
    return out


def _names_identity(name: object) -> bool:
    """``user_id``, ``telegramId``, ``TELEGRAM_USER_ID``, … in any spelling."""
    return isinstance(name, str) and name.replace("_", "").replace("-", "").lower() in (
        IDENTITY_NAMES
    )


def _is_stdlib_dataclass(node: ast.ClassDef, aliases: dict[str, set[str]]) -> bool:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        head, _, rest = (_dotted(target) or "").partition(".")
        for base in aliases.get(head, ()):
            if base + (f".{rest}" if rest else "") == "dataclasses.dataclass":
                return True
    return False


def _identity_in_tools(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """Places where an agent tool could take a user id from the LLM.

    - any function or lambda parameter (a helper's parameter is one call away from a tool);
    - any field of a class that is not a stdlib ``@dataclass``: pydantic models, TypedDicts.
      Plain dataclasses hold the server's own context and never become a JSON Schema;
    - dict literal keys (hand-written schemas), ``alias=`` values, ``create_model`` fields.

    Reading ``identity.user_id`` is fine: the value came from the server.
    """
    aliases = _aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.arg) and _names_identity(node.arg):
            yield node.lineno, f"parameter {node.arg}"
        elif isinstance(node, ast.ClassDef) and not _is_stdlib_dataclass(node, aliases):
            for item in node.body:
                targets = (
                    [item.target]
                    if isinstance(item, ast.AnnAssign)
                    else item.targets
                    if isinstance(item, ast.Assign)
                    else []
                )
                for target in targets:
                    if isinstance(target, ast.Name) and _names_identity(target.id):
                        yield item.lineno, f"schema field {target.id}"
        elif isinstance(node, ast.Dict):
            for key in node.keys:
                if isinstance(key, ast.Constant) and _names_identity(key.value):
                    yield key.lineno, f"schema key {key.value}"
        elif isinstance(node, ast.Call):
            creates = (_dotted(node.func) or "").rsplit(".", 1)[-1] == "create_model"
            for kw in node.keywords:
                if creates and _names_identity(kw.arg):
                    yield kw.value.lineno, f"schema field {kw.arg}"
                if (
                    kw.arg in ("alias", "validation_alias")
                    and isinstance(kw.value, ast.Constant)
                    and _names_identity(kw.value.value)
                ):
                    yield kw.value.lineno, f"schema alias {kw.value.value}"


def check_python_source(rel_path: str, source: str) -> list[Violation]:
    """All backend violations in one file. ``rel_path`` is relative to ``backend/``."""
    tree = ast.parse(source, filename=rel_path)
    found: list[Violation] = []

    # REQ-000-7: clock reads, resolved through import aliases. A bare reference
    # (``default_factory=datetime.now``) counts as much as a call.
    if rel_path != CLOCK_MODULE:
        aliases = _aliases(tree)
        seen: set[tuple[int, str]] = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute | ast.Name):
                continue
            dotted = _dotted(node)
            if dotted is None:
                continue
            head, _, rest = dotted.partition(".")
            if head not in aliases:
                continue
            for base in sorted(aliases[head]):
                qualified = base + (f".{rest}" if rest else "")
                if qualified in FORBIDDEN_NOW and (node.lineno, qualified) not in seen:
                    seen.add((node.lineno, qualified))
                    found.append(Violation(rel_path, node.lineno, f"{qualified} outside Clock"))

    imports = list(_imported_names(rel_path, tree))

    # REQ-000-28: LLM SDKs outside app/llm/, LangChain model wrappers anywhere.
    for line, name in imports:
        if not rel_path.startswith(LLM_PACKAGE):
            if _matches(name, LLM_SDK):
                found.append(Violation(rel_path, line, f"import {name} outside app/llm/"))
        elif _matches(name, LLM_BANNED):
            found.append(Violation(rel_path, line, f"banned LLM wrapper {name}"))

    # REQ-060-5: user identity in an agent tool's parameters or schema.
    if rel_path == AGENT_TOOLS_MODULE:
        for line, what in _identity_in_tools(tree):
            found.append(Violation(rel_path, line, f"agent tool identity: {what}"))

    # REQ-020-1: rules/ imports.
    if rel_path.startswith(RULES_PACKAGE):
        for line, name in imports:
            hit = _matches(name, RULES_FORBIDDEN_IMPORTS)
            if hit:
                found.append(Violation(rel_path, line, f"rules/ imports {hit}"))

    # REQ-000-29: Telegram Bot API URL outside app/notify/ (f-strings included).
    if not rel_path.startswith(NOTIFY_PACKAGE):
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and TELEGRAM_API_HOST in node.value
            ):
                found.append(Violation(rel_path, node.lineno, "Telegram Bot API URL"))

    # Duplicate import entries (module and module.name) collapse to one line each.
    return sorted(set(found), key=lambda v: (v.path, v.line, v.what))


def backend_violations() -> list[Violation]:
    found: list[Violation] = []
    for path in sorted(APP_DIR.rglob("*.py")):
        rel = path.relative_to(BACKEND).as_posix()
        found += check_python_source(rel, path.read_text(encoding="utf-8"))
    return found


# ---------------------------------------------------------------------------
# web/src (text, comments stripped)
# ---------------------------------------------------------------------------

WEB_CLOCK_MODULE = "lib/clock.ts"
TELEGRAM_DIR = "telegram/"
WEB_SUFFIXES = (".ts", ".tsx")

# REQ-000-7: ``Date.now()``, argument-less ``new Date()`` / ``new Date`` and ``Date()``.
WEB_NOW = (
    (re.compile(r"\bDate\s*\.\s*now\b"), "Date.now"),
    (re.compile(r"\bnew\s+Date\s*\(\s*\)"), "new Date()"),
    (re.compile(r"\bnew\s+Date\b(?!\s*\()"), "new Date"),
    (re.compile(r"(?<![\w$.])(?<!new )Date\s*\(\s*\)"), "Date()"),
)
# REQ-040-1: the Telegram global is read inside web/src/telegram/ only.
WEB_TELEGRAM = (
    re.compile(r"\b(?:window|globalThis|self)\s*(?:\?\.|\.)\s*Telegram\b"),
    re.compile(r"\bTelegram\s*(?:\?\.|\.)\s*WebApp\b"),
    re.compile(r"\[\s*[\"'`]Telegram[\"'`]\s*\]"),
)
# REQ-040-25: nothing is persisted in the browser or Telegram storage.
WEB_STORAGE = re.compile(r"\b(localStorage|sessionStorage|CloudStorage)\b")
# REQ-060-19: the trace viewer and every other screen render text only.
WEB_RAW_HTML = re.compile(r"\bdangerouslySetInnerHTML\b")


# A ``/`` after one of these (or at the start) opens a regex literal, not a division.
REGEX_AFTER_CHARS = set("(,=:[!&|?{};+-*%~^")
REGEX_AFTER_WORDS = frozenset(
    {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw"}
    | {"yield", "await"}
)


def _regex_allowed(code_so_far: str) -> bool:
    """Whether a ``/`` here starts a regex literal (by the previous token)."""
    before = code_so_far.rstrip()
    if not before:
        return True
    if before[-1] in REGEX_AFTER_CHARS:
        return True
    word = re.search(r"[A-Za-z_$][\w$]*$", before)
    return bool(word) and word.group(0) in REGEX_AFTER_WORDS


def _regex_end(source: str, i: int) -> int | None:
    """End of the regex literal starting at ``source[i] == "/"``, or ``None`` if none on
    this line (then the ``/`` is treated as a plain character)."""
    j, in_class = i + 1, False
    while j < len(source) and source[j] != "\n":
        c = source[j]
        if c == "\\":
            j += 2
            continue
        if c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "/" and not in_class:
            m = re.compile(r"[a-z]*").match(source, j + 1)
            return m.end() if m else j + 1
        j += 1
    return None


def strip_ts_comments(source: str) -> str:
    """Blank out ``//`` and ``/* */`` comments, keeping strings and line numbers.

    Heuristic tokenizer, not a parser:
    - ``'`` and ``"`` strings cannot span lines in JS/TS, so an unmatched quote (an
      apostrophe in JSX text such as ``Don't``) only affects the rest of its own line.
    - Regex literals (``/["']/``, ``/\\/\\//``) are recognised from the previous token
      and copied as they are.
    - Only an unterminated template literal makes the file unscannable (``ValueError``).
    """
    out: list[str] = []
    i, n = 0, len(source)
    quote: str | None = None
    template_start = 0
    while i < n:
        c = source[i]
        if quote:
            if c == "\n" and quote != "`":
                quote = None  # unmatched ' or ": ends with the line
                out.append(c)
                i += 1
                continue
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(source[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
        elif c in "\"'`":
            quote = c
            template_start = i
            out.append(c)
            i += 1
        elif source.startswith("//", i):
            end = source.find("\n", i)
            end = n if end == -1 else end
            i = end
        elif source.startswith("/*", i):
            end = source.find("*/", i + 2)
            end = n if end == -1 else end + 2
            out.append("".join(ch if ch == "\n" else " " for ch in source[i:end]))
            i = end
        elif c == "/" and _regex_allowed("".join(out[-200:])):
            end = _regex_end(source, i)
            if end is None:
                out.append(c)
                i += 1
            else:
                out.append(source[i:end])
                i = end
        else:
            out.append(c)
            i += 1
    if quote == "`":
        line = source.count("\n", 0, template_start) + 1
        raise ValueError(f"unterminated template literal from line {line}: cannot scan reliably")
    return "".join(out)


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def check_web_source(rel_path: str, source: str) -> list[Violation]:
    """All mini app violations in one file. ``rel_path`` is relative to ``web/src/``."""
    code = strip_ts_comments(source)
    found: list[Violation] = []
    if rel_path != WEB_CLOCK_MODULE:
        for pattern, label in WEB_NOW:
            for m in pattern.finditer(code):
                found.append(
                    Violation(rel_path, _line_of(code, m.start()), f"{label} outside Clock")
                )
    if not rel_path.startswith(TELEGRAM_DIR):
        for pattern in WEB_TELEGRAM:
            for m in pattern.finditer(code):
                found.append(
                    Violation(
                        rel_path, _line_of(code, m.start()), "Telegram global outside telegram/"
                    )
                )
    for m in WEB_STORAGE.finditer(code):
        found.append(Violation(rel_path, _line_of(code, m.start()), f"{m.group(1)} used"))
    for m in WEB_RAW_HTML.finditer(code):
        found.append(Violation(rel_path, _line_of(code, m.start()), "raw HTML rendering"))
    return found


def is_web_test_file(rel_path: str) -> bool:
    """Tests and test-only helpers (``web/src/test/``) may fake clocks and globals."""
    name = rel_path.rsplit("/", 1)[-1]
    return rel_path.startswith("test/") or ".test." in name or ".spec." in name


def web_violations() -> list[Violation]:
    found: list[Violation] = []
    for path in sorted(WEB_SRC.rglob("*")):
        if not path.is_file() or path.suffix not in WEB_SUFFIXES:
            continue
        rel = path.relative_to(WEB_SRC).as_posix()
        if is_web_test_file(rel) or rel.endswith(".d.ts"):
            continue
        found += check_web_source(rel, path.read_text(encoding="utf-8"))
    return found


def _report(violations: list[Violation]) -> str:
    return "\n".join(str(v) for v in violations)


def _of(violations: list[Violation], fragment: str) -> list[Violation]:
    return [v for v in violations if fragment in v.what]


# ---------------------------------------------------------------------------
# tests on the real tree
# ---------------------------------------------------------------------------


@pytest.mark.spec("REQ-000-7")
def test_no_direct_now() -> None:
    assert (APP_DIR / "core" / "clock.py").is_file()
    assert (WEB_SRC / "lib" / "clock.ts").is_file()
    hits = _of(backend_violations(), "outside Clock") + _of(web_violations(), "outside Clock")
    assert hits == [], "read the time through Clock only:\n" + _report(hits)


@pytest.mark.spec("REQ-000-28")
def test_llm_sdk_only_in_llm_package() -> None:
    found = backend_violations()
    hits = _of(found, "outside app/llm/") + _of(found, "banned LLM wrapper")
    assert hits == [], _report(hits)


@pytest.mark.spec("REQ-060-5")
def test_agent_tools_take_no_user_identity() -> None:
    """Constitution 11: the user comes from the server context, never from an argument."""
    assert (BACKEND / AGENT_TOOLS_MODULE).is_file()
    hits = _of(backend_violations(), "agent tool identity")
    assert hits == [], _report(hits)


@pytest.mark.spec("REQ-020-1")
def test_rules_pure() -> None:
    """020 §6 mapping name (REQ-020-1)."""
    hits = _of(backend_violations(), "rules/ imports")
    assert hits == [], _report(hits)


@pytest.mark.spec("REQ-000-29")
def test_bot_api_only_in_notify() -> None:
    hits = _of(backend_violations(), "Telegram Bot API URL")
    assert hits == [], _report(hits)


@pytest.mark.spec("REQ-040-1")
def test_window_telegram_only_in_wrapper() -> None:
    assert (WEB_SRC / "telegram").is_dir()
    hits = _of(web_violations(), "Telegram global")
    assert hits == [], _report(hits)


@pytest.mark.spec("REQ-040-25")
def test_no_web_storage() -> None:
    hits = _of(web_violations(), " used")
    assert hits == [], _report(hits)


@pytest.mark.spec("REQ-060-19")
def test_no_raw_html_in_web() -> None:
    hits = _of(web_violations(), "raw HTML")
    assert hits == [], _report(hits)


# ---------------------------------------------------------------------------
# the checkers catch planted violations
# ---------------------------------------------------------------------------

PY_NOW_CASES = [
    ("import datetime\nx = datetime.date.today()\n", "datetime.date.today"),
    ("import datetime as dt\nx = dt.datetime.now(dt.UTC)\n", "datetime.datetime.now"),
    ("from datetime import datetime\nx = datetime.utcnow()\n", "datetime.datetime.utcnow"),
    ("from datetime import datetime as D\nx = D.today()\n", "datetime.datetime.today"),
    ("from datetime import date\nx = date.today()\n", "datetime.date.today"),
    ("import time\nx = time.time()\n", "time.time"),
    ("from time import time as now\nx = now()\n", "time.time"),
    (
        "from dataclasses import field\nfrom datetime import datetime\n"
        "f = field(default_factory=datetime.now)\n",
        "datetime.datetime.now",
    ),
]


@pytest.mark.spec("REQ-000-7")
@pytest.mark.parametrize(("source", "qualified"), PY_NOW_CASES)
def test_python_clock_reads_are_caught(source: str, qualified: str) -> None:
    hits = check_python_source("app/api/x.py", source)
    assert [v.what for v in hits] == [f"{qualified} outside Clock"]
    assert check_python_source(CLOCK_MODULE, source) == []


@pytest.mark.spec("REQ-000-7")
def test_python_clock_lookalikes_pass() -> None:
    source = (
        "import datetime as dt\n"
        "from app.core.clock import BusinessClock\n"
        "def f(clock: BusinessClock, d: dt.date) -> dt.date:\n"
        "    return clock.today() + dt.timedelta(days=1)\n"
        "x = dt.date(2027, 7, 4)\n"
        "y = dt.datetime.fromisoformat('2027-07-04T00:00:00')\n"
        "time = 3\n"
        "z = {'now': 1}['now']\n"
    )
    assert check_python_source("app/api/x.py", source) == []


@pytest.mark.spec("REQ-000-28")
@pytest.mark.parametrize(
    "source",
    [
        "import openai\n",
        "from openai import OpenAI\n",
        "from openai.types import Model\n",
        "import importlib\nm = importlib.import_module('openai')\n",
    ],
)
def test_openai_outside_llm_is_caught(source: str) -> None:
    assert _of(check_python_source("app/ingest/x.py", source), "outside app/llm/")
    assert check_python_source("app/llm/client.py", source) == []


@pytest.mark.spec("REQ-000-28")
@pytest.mark.spec("REQ-060-2")
@pytest.mark.parametrize(
    "source",
    [
        "from langchain_openai import ChatOpenAI\n",
        "import langchain_openai\n",
        "from langchain_core.language_models import BaseChatModel\n",
        "from langchain_core.language_models.chat_models import BaseChatModel\n",
        "from langchain_core import language_models\n",
        "def f():\n    import langchain_core.language_models as lm\n",
    ],
)
def test_langchain_models_are_caught_everywhere(source: str) -> None:
    assert _of(check_python_source("app/agent/graph.py", source), "outside app/llm/")
    assert _of(check_python_source("app/llm/client.py", source), "banned LLM wrapper")


@pytest.mark.spec("REQ-000-28")
def test_other_langchain_imports_pass() -> None:
    source = "from langgraph.graph import StateGraph\nfrom langchain_core import messages\n"
    assert check_python_source("app/agent/graph.py", source) == []


TOOL_IDENTITY_CASES = [
    ("def get_my_profile(user_id: int) -> dict: ...\n", "parameter user_id"),
    ("def f(ctx, *, telegram_id=None): ...\n", "parameter telegram_id"),
    ("async def f(ctx, telegram_user_id): ...\n", "parameter telegram_user_id"),
    ("f = lambda userId: userId\n", "parameter userId"),
    ("class A(ToolArgs):\n    user_id: int\n", "schema field user_id"),
    ("class A(ToolArgs):\n    telegram_id: int | None = None\n", "schema field telegram_id"),
    ("class A(BaseModel):\n    u: int = Field(alias='user_id')\n", "schema alias user_id"),
    ("A = create_model('A', user_id=(int, ...))\n", "schema field user_id"),
    ("S = {'type': 'object', 'properties': {'user_id': {}}}\n", "schema key user_id"),
    (
        "from pydantic.dataclasses import dataclass\n@dataclass\nclass A:\n    user_id: int\n",
        "schema field user_id",
    ),
]


@pytest.mark.spec("REQ-060-5")
@pytest.mark.parametrize(("source", "what"), TOOL_IDENTITY_CASES)
def test_tool_identity_arguments_are_caught(source: str, what: str) -> None:
    hits = [v.what for v in check_python_source(AGENT_TOOLS_MODULE, source)]
    assert hits == [f"agent tool identity: {what}"]
    # Elsewhere a user id parameter is normal (stores, the calendar service).
    assert check_python_source("app/notify/calendar_service.py", source) == []


@pytest.mark.spec("REQ-060-5")
def test_server_side_identity_in_tools_passes() -> None:
    source = (
        "from dataclasses import dataclass\n"
        "@dataclass(frozen=True)\n"
        "class ServerIdentity:\n"
        "    user_id: int\n"
        "def f(presser: ServerIdentity, service) -> None:\n"
        "    service.send(presser.user_id, 'govuz:1')\n"
    )
    assert check_python_source(AGENT_TOOLS_MODULE, source) == []


@pytest.mark.spec("REQ-020-1")
@pytest.mark.parametrize(
    ("rel_path", "source", "hit"),
    [
        ("app/rules/x.py", "from app.llm.client import LlmClient\n", "app.llm"),
        ("app/rules/x.py", "from ..llm import client\n", "app.llm"),
        ("app/rules/sub/x.py", "from ...core import clock\n", "app.core.clock"),
        ("app/rules/x.py", "from app.core.clock import BusinessClock\n", "app.core.clock"),
        ("app/rules/x.py", "from app.core import db\n", "app.core.db"),
        ("app/rules/x.py", "import sqlalchemy as sa\n", "sqlalchemy"),
        ("app/rules/x.py", "from sqlmodel import Session\n", "sqlmodel"),
        ("app/rules/x.py", "import httpx\n", "httpx"),
        ("app/rules/__init__.py", "from ..core.db import make_engine\n", "app.core.db"),
    ],
)
def test_impure_rules_imports_are_caught(rel_path: str, source: str, hit: str) -> None:
    assert [v.what for v in check_python_source(rel_path, source)] == [f"rules/ imports {hit}"]
    assert not _of(check_python_source("app/jobs/x.py", source), "rules/ imports")


@pytest.mark.spec("REQ-020-1")
def test_pure_rules_imports_pass() -> None:
    source = (
        "import datetime as dt\n"
        "from app.schemas.eligibility import ProfileInput\n"
        "from app.rules.expiry import expiry_window\n"
        "from .phase import notice_phase\n"
        "from app.core.source_label import source_label\n"
    )
    assert check_python_source("app/rules/x.py", source) == []


@pytest.mark.spec("REQ-000-29")
@pytest.mark.parametrize(
    "source",
    [
        "URL = 'https://api.telegram.org'\n",
        "def u(t: str) -> str:\n    return f'https://api.telegram.org/bot{t}/sendMessage'\n",
    ],
)
def test_bot_api_outside_notify_is_caught(source: str) -> None:
    assert _of(check_python_source("app/jobs/x.py", source), "Telegram Bot API URL")
    assert check_python_source("app/notify/notifier.py", source) == []


WEB_CASES = [
    ("const t = Date.now();", "Date.now outside Clock"),
    ("const t = new Date();", "new Date() outside Clock"),
    ("const t = new Date ( );", "new Date() outside Clock"),
    ("const t = new Date;", "new Date outside Clock"),
    ("const s = Date();", "Date() outside Clock"),
    ("const w = window.Telegram?.WebApp;", "Telegram global outside telegram/"),
    ("const w = (globalThis as Win).Telegram?.WebApp;", "Telegram global outside telegram/"),
    ("const w = globalThis.Telegram;", "Telegram global outside telegram/"),
    ('const w = window["Telegram"];', "Telegram global outside telegram/"),
    ("localStorage.setItem('p', '1');", "localStorage used"),
    ("sessionStorage.clear();", "sessionStorage used"),
    ("tg.CloudStorage.setItem('p', '1');", "CloudStorage used"),
    ("<div dangerouslySetInnerHTML={{ __html: text }} />", "raw HTML rendering"),
    ("createElement('p', { dangerouslySetInnerHTML: html });", "raw HTML rendering"),
    ('const props = { ["dangerouslySetInnerHTML"]: html };', "raw HTML rendering"),
]


@pytest.mark.spec("REQ-000-7")
@pytest.mark.spec("REQ-040-1")
@pytest.mark.spec("REQ-040-25")
@pytest.mark.spec("REQ-060-19")
@pytest.mark.parametrize(("source", "expected"), WEB_CASES)
def test_web_violations_are_caught(source: str, expected: str) -> None:
    assert expected in [v.what for v in check_web_source("pages/X.tsx", source)]


@pytest.mark.spec("REQ-000-7")
@pytest.mark.spec("REQ-040-1")
def test_web_allowed_places_and_lookalikes_pass() -> None:
    clock_src = "export const now = () => Date.now();\nconst t = new Date(ms);"
    assert check_web_source(WEB_CLOCK_MODULE, clock_src) == []
    assert check_web_source("telegram/select.ts", "const w = window.Telegram?.WebApp;") == []
    lookalikes = (
        "// Date.now() and window.Telegram live elsewhere; localStorage is never used.\n"
        "/* new Date() */\n"
        "// dangerouslySetInnerHTML is never used (060).\n"
        "const d = new Date(Date.UTC(2027, 6, 4));\n"
        "const e = new Date(today);\n"
        "const label = 'Telegram BackButton';\n"
        "const url = 'https://example.com//path';\n"
        "const x = obj.Date();\n"
        "const updatedDate = toDate();\n"
    )
    assert check_web_source("pages/X.tsx", lookalikes) == []


@pytest.mark.spec("REQ-000-7")
def test_web_comment_stripping_keeps_line_numbers() -> None:
    source = "/* a\n b */\n// c\nconst t = Date.now();\n"
    assert [v.line for v in check_web_source("pages/X.tsx", source)] == [4]
    assert is_web_test_file("lib/clock.test.ts")
    assert is_web_test_file("test/harness.tsx")
    assert not is_web_test_file("lib/clock.ts")


@pytest.mark.spec("REQ-000-7")
@pytest.mark.parametrize(
    ("source", "expected_lines"),
    [
        # Quotes and slashes inside regex literals do not open strings or comments.
        ("const r = /['x]/; const t = Date.now();", [1]),
        ('const r = s.replace(/["\\/]/g, ""); // Date.now() in a comment\nDate.now();', [2]),
        ("if (/\\/\\//.test(u)) { Date.now(); }", [1]),
        ("const q = x / 2 / y; Date.now();", [1]),  # division, not a regex
        ("return /a'b/.test(s) && Date.now();", [1]),
        # An apostrophe in JSX text spoils at most its own line.
        ("<p>Don't</p>\nconst t = Date.now();", [2]),
        ('<p>say "hi</p>\n// Date.now()\nnew Date();', [3]),
    ],
)
def test_web_tokenizer_regex_and_jsx(source: str, expected_lines: list[int]) -> None:
    hits = check_web_source("pages/X.tsx", source)
    assert [v.line for v in hits] == expected_lines, hits


@pytest.mark.spec("REQ-000-7")
def test_web_tokenizer_unterminated_template_fails_loudly() -> None:
    with pytest.raises(ValueError, match="line 2"):
        strip_ts_comments("const a = 1;\nconst s = `open\nDate.now();")


@pytest.mark.spec("REQ-000-7")
def test_python_name_bound_twice_is_resolved_both_ways() -> None:
    """``import datetime`` and a later ``from datetime import datetime`` (r1 S1)."""
    source = (
        "import datetime\n"
        "def f():\n"
        "    from datetime import datetime\n"
        "    return datetime.now()\n"
        "x = datetime.date.today()\n"
    )
    hits = [(v.line, v.what) for v in check_python_source("app/api/x.py", source)]
    assert hits == [
        (4, "datetime.datetime.now outside Clock"),
        (5, "datetime.date.today outside Clock"),
    ]
