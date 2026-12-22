"""Forbidden-call checks over the source tree (000 §3.6, constitution 1·3·6·8·11).

Backend (``backend/app/``) is checked on the AST, so aliases such as
``import datetime as dt`` / ``from time import time`` and relative imports are resolved
instead of being matched as text. The mini app (``web/src/``, tests and test helpers
excluded) is checked on the source text with comments stripped, except for raw HTML, which
is searched in the untouched text of every file.

Each checker is a pure function over ``(relative path, source)`` so the tests can prove
that a planted violation is caught (a check that never fails proves nothing).
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest

from app.agent.tools import names_user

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
# REQ-000-28·060-2: LangChain model wrappers are not allowed in app/llm/ either.
LLM_BANNED = (
    "langchain_openai",
    "langchain_core.language_models",
    "langchain.chat_models",
    "langchain_community.chat_models",
    "langchain_community.llms",
)
LLM_SDK = ("openai", *LLM_BANNED)
# REQ-060-1: the graph is built by hand.
AGENT_PREBUILT = (
    "langgraph.prebuilt.create_react_agent",
    "langgraph.prebuilt.chat_agent_executor",
    "langchain.agents",
)
# REQ-060-5, constitution 11: no agent tool parameter or schema field names a user. The
# names are ``names_user`` of the registry, so CI and runtime cannot drift apart.
AGENT_PACKAGE = "app/agent/"
AGENT_TOOLS_MODULE = "app/agent/tools.py"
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
    aliases = _aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = _resolve_from(rel_path, node)
            yield node.lineno, module
            for alias in node.names:
                yield node.lineno, f"{module}.{alias.name}"
        elif isinstance(node, ast.Call):
            target = _dynamic_import(node, aliases)
            if target:
                yield node.lineno, target


DYNAMIC_IMPORTS = frozenset(
    {"importlib.import_module", "importlib.__import__", "builtins.__import__", "__import__"}
)


def _dynamic_import(node: ast.Call, aliases: dict[str, set[str]]) -> str | None:
    """Module of ``import_module("x")`` in any spelling, if it is written as a literal."""
    if not DYNAMIC_IMPORTS & _qualified(node.func, aliases):
        return None
    given = [*node.args[:1], *(kw.value for kw in node.keywords if kw.arg == "name")]
    package = [
        *node.args[1:2],
        *(kw.value for kw in node.keywords if kw.arg == "package"),
    ]
    names = [a.value for a in (*given, *package) if isinstance(a, ast.Constant)]
    if not names or not isinstance(names[0], str):
        return None
    if names[0].startswith(".") and len(names) > 1:  # import_module(".types", "openai")
        return f"{names[1]}.{names[0].lstrip('.')}"
    return names[0]


def _matches(name: str, prefixes: Iterable[str]) -> str | None:
    for prefix in prefixes:
        if name == prefix or name.startswith(prefix + "."):
            return prefix
        if name.endswith(".*") and prefix.startswith(name[:-1]):  # from package import *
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


def _qualified(node: ast.AST, aliases: dict[str, set[str]]) -> set[str]:
    """Full names a Name/Attribute chain can mean, through the file's imports."""
    dotted = _dotted(node)
    if dotted is None:
        return set()
    head, _, rest = dotted.partition(".")
    return {base + (f".{rest}" if rest else "") for base in aliases.get(head, {head})}


def _is_stdlib_dataclass(node: ast.ClassDef, aliases: dict[str, set[str]]) -> bool:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        head, _, rest = (_dotted(target) or "").partition(".")
        for base in aliases.get(head, ()):
            if base + (f".{rest}" if rest else "") == "dataclasses.dataclass":
                return True
    return False


def _literal_strings(node: ast.AST) -> Iterator[ast.Constant]:
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            yield child


def _alias_identity(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """``alias=``, ``validation_alias=``, ``AliasChoices(...)`` and ``AliasPath(...)``."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        values = [kw.value for kw in node.keywords if kw.arg in ("alias", "validation_alias")]
        if (_dotted(node.func) or "").rsplit(".", 1)[-1] in ("AliasChoices", "AliasPath"):
            values += node.args
        for value in values:
            for text in _literal_strings(value):
                if names_user(text.value):
                    yield text.lineno, f"schema alias {text.value}"


def _identity_in_tool_module(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """Places in a file that defines tools where one could take a user id from the LLM.

    - any function or lambda parameter (a helper's parameter is one call away from a tool);
    - any field of a class that is not a stdlib ``@dataclass``: pydantic models, TypedDicts.
      Plain dataclasses hold the server's own context. Pydantic does make a schema of one
      that an argument model uses; ``_identity_in_arguments`` follows those;
    - dict literal keys (hand-written schemas), aliases, ``create_model`` fields.

    Reading ``identity.user_id`` is fine: the value came from the server.
    """
    aliases = _aliases(tree)
    yield from _alias_identity(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.arg) and names_user(node.arg):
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
                    if isinstance(target, ast.Name) and names_user(target.id):
                        yield item.lineno, f"schema field {target.id}"
        elif isinstance(node, ast.Dict):
            for key in node.keys:
                if isinstance(key, ast.Constant) and names_user(key.value):
                    yield key.lineno, f"schema key {key.value}"
        elif isinstance(node, ast.Call):
            if (_dotted(node.func) or "").rsplit(".", 1)[-1] == "create_model":
                for kw in node.keywords:
                    if names_user(kw.arg):
                        yield kw.value.lineno, f"schema field {kw.arg}"


class _Definitions:
    """Classes and type aliases of a set of files, looked up through their imports."""

    def __init__(self, sources: Mapping[str, str]) -> None:
        self.trees = {rel: ast.parse(text, filename=rel) for rel, text in sources.items()}
        self._rel_of = {_module_name(rel): rel for rel in sources}
        self._local: dict[str, dict[str, ast.AST]] = {}
        self._imported: dict[str, dict[str, str]] = {}
        for rel, tree in self.trees.items():
            local: dict[str, ast.AST] = {}
            imported: dict[str, str] = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    local[node.name] = node
                elif isinstance(node, ast.TypeAlias):
                    local[node.name.id] = node.value
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        name = alias.name if alias.asname else alias.name.split(".")[0]
                        imported[alias.asname or name] = name
                elif isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        module = _resolve_from(rel, node)
                        imported[alias.asname or alias.name] = f"{module}.{alias.name}"
            for node in tree.body:  # module-level ``Who = Annotated[...]``
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            local.setdefault(target.id, node.value)
                elif isinstance(node, ast.AnnAssign) and node.value is not None:
                    if isinstance(node.target, ast.Name):
                        local.setdefault(node.target.id, node.value)
            self._local[rel], self._imported[rel] = local, imported

    def qualified(self, rel: str, dotted: str) -> str:
        head, _, rest = dotted.partition(".")
        base = self._imported[rel].get(head, f"{_module_name(rel)}.{head}")
        return base + (f".{rest}" if rest else "")

    def find(self, rel: str, dotted: str) -> tuple[str, ast.AST] | None:
        """The file and node that define ``dotted`` as written in ``rel``."""
        seen: set[tuple[str, str]] = set()
        while (rel, dotted) not in seen:
            seen.add((rel, dotted))
            if dotted in self._local[rel]:
                return rel, self._local[rel][dotted]
            module, _, name = self.qualified(rel, dotted).rpartition(".")
            if module not in self._rel_of:
                return None
            rel, dotted = self._rel_of[module], name  # may be a re-export, so look again
        return None

    def is_tool_args(
        self, rel: str, node: ast.ClassDef, seen: frozenset[int] = frozenset()
    ) -> bool:
        if id(node) in seen:
            return False
        for base in node.bases:
            dotted = _dotted(base)
            if dotted is None:
                continue
            if self.qualified(rel, dotted).rsplit(".", 1)[-1] == "ToolArgs":
                return True
            found = self.find(rel, dotted)
            if found and isinstance(found[1], ast.ClassDef):
                if self.is_tool_args(found[0], found[1], seen | {id(node)}):
                    return True
        return False

    def identity_in_type(
        self, rel: str, node: ast.AST, seen: set[int], owner: str = ""
    ) -> Iterator[str]:
        """Names of a user in a class or type expression and in every type it uses."""
        if id(node) in seen:
            return
        seen.add(id(node))
        inside = f" in {owner}" if owner else ""
        if isinstance(node, ast.ClassDef):
            inside = f" in {node.name}"
            for item in node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    if names_user(item.target.id):
                        yield f"schema field {item.target.id}{inside}"
                    yield from self.identity_in_type(rel, item, seen, node.name)
            for base in node.bases:
                yield from self.identity_in_type(rel, base, seen, node.name)
            return
        for _, what in _alias_identity(node):
            yield what + inside
        for child in ast.walk(node):
            if isinstance(child, ast.Constant) and isinstance(child.value, str):
                try:  # a quoted annotation
                    parsed = ast.parse(child.value, mode="eval").body
                except (SyntaxError, ValueError):
                    continue
                if not isinstance(parsed, ast.Constant):
                    yield from self.identity_in_type(rel, parsed, seen, owner)
                continue
            dotted = _dotted(child)
            found = self.find(rel, dotted) if dotted else None
            if found:
                yield from self.identity_in_type(found[0], found[1], seen, owner)


def _defines_tools(tree: ast.AST) -> bool:
    return any(
        (isinstance(node, ast.Name | ast.Attribute) and (_dotted(node) or "").endswith("ToolArgs"))
        or (isinstance(node, ast.Call) and (_dotted(node.func) or "").endswith("ToolSpec"))
        for node in ast.walk(tree)
    )


def check_agent_tools(sources: Mapping[str, str]) -> list[Violation]:
    """REQ-060-5 over ``app/agent/**``. Other files are only used to look types up.

    Every ``ToolArgs`` subclass is followed through its bases and nested types, in whatever
    file they are. A file that defines tools is also checked as a whole.
    """
    definitions = _Definitions(sources)
    found: set[Violation] = set()
    for rel, tree in definitions.trees.items():
        if not rel.startswith(AGENT_PACKAGE):
            continue
        whole: set[tuple[int, str]] = set()
        if rel == AGENT_TOOLS_MODULE or _defines_tools(tree):
            whole = set(_identity_in_tool_module(tree))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or not definitions.is_tool_args(rel, node):
                continue
            fields = [
                item
                for item in node.body
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
            ]
            for part in (*fields, *node.bases):
                for what in definitions.identity_in_type(rel, part, {id(node)}):
                    if " in " in what:
                        whole.add((part.lineno, what))
        found |= {Violation(rel, line, f"agent tool identity: {what}") for line, what in whole}
    return sorted(found, key=lambda v: (v.path, v.line, v.what))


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

    # ``import langchain_core`` and then ``langchain_core.language_models.X``.
    aliases = _aliases(tree)
    attributes = [
        (node.lineno, name)
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        for name in _qualified(node, aliases)
        if (_dotted(node) or "").partition(".")[0] in aliases
    ]

    # REQ-000-28: LLM SDKs outside app/llm/, LangChain model wrappers anywhere.
    # REQ-060-1: no prebuilt agent anywhere.
    for line, name in imports + attributes:
        if not rel_path.startswith(LLM_PACKAGE):
            if _matches(name, LLM_SDK):
                found.append(Violation(rel_path, line, f"import {name} outside app/llm/"))
        elif _matches(name, LLM_BANNED):
            found.append(Violation(rel_path, line, f"banned LLM wrapper {name}"))

        if _matches(name, AGENT_PREBUILT):
            found.append(Violation(rel_path, line, f"prebuilt agent {name}"))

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
    sources: dict[str, str] = {}
    for path in sorted(APP_DIR.rglob("*.py")):
        rel = path.relative_to(BACKEND).as_posix()
        sources[rel] = path.read_text(encoding="utf-8")
        found += check_python_source(rel, sources[rel])
    return found + check_agent_tools(sources)


# ---------------------------------------------------------------------------
# web/src (text, comments stripped except for raw HTML)
# ---------------------------------------------------------------------------

WEB_CLOCK_MODULE = "lib/clock.ts"
TELEGRAM_DIR = "telegram/"
WEB_SUFFIXES = (".ts", ".tsx", ".js", ".jsx")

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
# REQ-060-19: the trace viewer and every other screen render text only. Searched in the raw
# source: the comment stripper takes ``//`` and ``/*`` in JSX text for comments, and no file
# has a reason to contain this name, not even a comment or a test.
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


def check_raw_html(rel_path: str, source: str) -> list[Violation]:
    return [
        Violation(rel_path, _line_of(source, m.start()), "raw HTML rendering")
        for m in WEB_RAW_HTML.finditer(source)
    ]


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
    return found + check_raw_html(rel_path, source)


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
        source = path.read_text(encoding="utf-8")
        if is_web_test_file(rel) or rel.endswith(".d.ts"):
            found += check_raw_html(rel, source)
        else:
            found += check_web_source(rel, source)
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


@pytest.mark.spec("REQ-060-1")
def test_no_prebuilt_agent() -> None:
    hits = _of(backend_violations(), "prebuilt agent")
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
        "import importlib as il\nm = il.import_module(name='openai')\n",
        "from importlib import import_module\nm = import_module(name='openai')\n",
        "from importlib import import_module as im\nm = im('openai')\n",
        "from importlib import import_module as im\nm = im('.types', package='openai')\n",
        "m = __import__('openai')\n",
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
        "import langchain_core\nM = langchain_core.language_models.BaseChatModel\n",
        "import langchain_core as lc\ndef f(m: lc.language_models.BaseChatModel): ...\n",
        "from langchain_core import *\n",
        "from langchain.chat_models import init_chat_model\n",
        "import langchain\nm = langchain.chat_models.init_chat_model('x')\n",
        "from langchain_community.chat_models import ChatOpenAI\n",
        "import langchain_community.chat_models\n",
        "from langchain_community.llms import OpenAI\n",
        "from langchain_community import llms\n",
        "import langchain_community\nm = langchain_community.llms.VLLMOpenAI()\n",
        "from importlib import import_module as im\nm = im(name='langchain_openai')\n",
    ],
)
def test_langchain_models_are_caught_everywhere(source: str) -> None:
    assert _of(check_python_source("app/agent/graph.py", source), "outside app/llm/")
    assert _of(check_python_source("app/llm/client.py", source), "banned LLM wrapper")


@pytest.mark.spec("REQ-060-1")
@pytest.mark.parametrize(
    "source",
    [
        "from langgraph.prebuilt import create_react_agent\n",
        "from langgraph.prebuilt import create_react_agent as make\n",
        "from langgraph.prebuilt import *\n",
        "import langgraph.prebuilt\na = langgraph.prebuilt.create_react_agent(m, [])\n",
        "from langgraph import prebuilt\na = prebuilt.create_react_agent(m, [])\n",
        "from langgraph.prebuilt.chat_agent_executor import create_react_agent\n",
        "from langgraph.prebuilt import chat_agent_executor as c\n",
        "import langgraph.prebuilt.chat_agent_executor\n",
        "from langchain.agents import create_agent\n",
        "from langchain.agents import create_react_agent\n",
        "from langchain import agents\n",
        "import langchain\na = langchain.agents.create_agent(m, [])\n",
    ],
)
def test_prebuilt_agent_is_caught_everywhere(source: str) -> None:
    for rel_path in ("app/agent/graph.py", "app/llm/client.py", "app/api/x.py"):
        assert _of(check_python_source(rel_path, source), "prebuilt agent"), rel_path


@pytest.mark.spec("REQ-000-28")
def test_other_langchain_imports_pass() -> None:
    source = (
        "import langchain_core\n"
        "from langgraph.graph import StateGraph\n"
        "from langgraph.prebuilt import ToolNode\n"
        "from langchain_core import messages\n"
        "from importlib import import_module\n"
        "m = langchain_core.messages.HumanMessage\n"
        "n = import_module(name='json')\n"
    )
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
    hits = [v.what for v in check_agent_tools({AGENT_TOOLS_MODULE: source})]
    assert hits == [f"agent tool identity: {what}"]
    # Elsewhere a user id parameter is normal (stores, the calendar service).
    assert check_agent_tools({"app/notify/calendar_service.py": source}) == []


@pytest.mark.spec("REQ-060-5")
@pytest.mark.parametrize(
    ("name", "expected"),
    [(n, True) for n in ("uid", "UID", "chat_id", "user_id", "USER_ID", "userId", "user-id")]
    + [(n, True) for n in ("from_user_id", "tg_user_id", "telegram_id", "my_telegram_id")]
    + [(n, True) for n in ("Telegram_User_ID", "tg_id", "from_tg_id", "fromTgId")]
    + [(n, True) for n in ("user_ids", "chat_ids", "uids", "tg_ids", "telegram_user_ids")]
    + [(n, False) for n in ("notice_id", "liquid", "user", "guid", "id", "telegram", "", None)]
    + [(n, False) for n in ("notice_ids", "ids", "status", "users", "fluids", "msg_id")],
)
def test_one_list_of_identity_names(name: str | None, expected: bool) -> None:
    """The list lives in the registry; this pins what it has to contain."""
    assert names_user(name) is expected


USER_TOOLS_MODULE = "app/agent/user_tools.py"
TOOL_ARGS = "from app.agent.tools import ServerIdentity, ToolArgs\n"

NESTED_IDENTITY_CASES = [
    ("class A(ToolArgs):\n    who: ServerIdentity\n", "schema field user_id in ServerIdentity"),
    (
        "class A(ToolArgs):\n    who: 'list[ServerIdentity] | None' = None\n",
        "schema field user_id in ServerIdentity",
    ),
    (
        "Who = Annotated[ServerIdentity, Field()]\nclass A(ToolArgs):\n    who: Who\n",
        "schema field user_id in ServerIdentity",
    ),
    (
        "@dataclass\nclass Outer:\n    inner: ServerIdentity\n"
        "class A(ToolArgs):\n    who: dict[str, Outer]\n",
        "schema field user_id in ServerIdentity",
    ),
    (
        "from app.schemas.who import Sender as S\nclass A(ToolArgs):\n    who: S\n",
        "schema field from_user_id in Sender",
    ),
    (
        "import app.schemas.who as w\nclass A(ToolArgs):\n    who: w.Alias\n",
        "schema alias telegram_id in Alias",
    ),
    ("class A(ToolArgs):\n    from_user_id: int\n", "schema field from_user_id"),
    (
        "class A(ToolArgs):\n"
        "    n: int = Field(validation_alias=AliasChoices('note', 'user_id'))\n",
        "schema alias user_id",
    ),
    (
        "class A(ToolArgs):\n"
        "    n: Annotated[int, Field(validation_alias=AliasPath('m', 'uid'))]\n",
        "schema alias uid",
    ),
    ("class B(ToolArgs): ...\nclass A(B):\n    chat_id: int\n", "schema field chat_id"),
    (
        "import app.agent.tools as t\nclass A(t.ToolArgs):\n    who: t.ServerIdentity\n",
        "schema field user_id in ServerIdentity",
    ),
    ("def get_my_profile(ctx, user_id): ...\n", "parameter user_id"),
]


@pytest.mark.spec("REQ-060-5")
@pytest.mark.parametrize("rel_path", [USER_TOOLS_MODULE, "app/agent/extra/more_tools.py"])
@pytest.mark.parametrize(("source", "what"), NESTED_IDENTITY_CASES)
def test_nested_identity_in_any_agent_file_is_caught(rel_path: str, source: str, what: str) -> None:
    others = {
        AGENT_TOOLS_MODULE: (
            "from dataclasses import dataclass\n"
            "class ToolArgs(BaseModel): ...\n"
            "@dataclass\nclass ServerIdentity:\n    user_id: int\n"
        ),
        "app/schemas/who.py": (
            "class Sender(BaseModel):\n    from_user_id: int\n"
            "class Alias(BaseModel):\n    n: int = Field(alias='telegram_id')\n"
        ),
    }
    assert check_agent_tools(others) == []
    source = TOOL_ARGS + "class Base(ToolArgs): ...\n" + source
    hits = check_agent_tools({**others, rel_path: source})
    assert [(v.path, v.what) for v in hits] == [(rel_path, f"agent tool identity: {what}")]


@pytest.mark.spec("REQ-060-5")
def test_agent_files_without_tools_may_handle_user_ids() -> None:
    source = (
        "from app.agent.tools import ServerIdentity\n"
        "def session_ref(user_id: int) -> str: ...\n"
        "class Row(SQLModel):\n    telegram_user_id: int\n"
    )
    assert check_agent_tools({"app/agent/trace.py": source}) == []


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
    assert check_agent_tools({AGENT_TOOLS_MODULE: source}) == []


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
    # ``//`` and ``/*`` in JSX text are not comments (r1 R3).
    (
        "<p>https://x</p><i dangerouslySetInnerHTML={{ __html: t }} />",
        "raw HTML rendering",
    ),
    (
        "<p>a/*b</p>\n<i dangerouslySetInnerHTML={{ __html: t }} />",
        "raw HTML rendering",
    ),
    ("// dangerouslySetInnerHTML is never used (060).", "raw HTML rendering"),
]


@pytest.mark.spec("REQ-000-7")
@pytest.mark.spec("REQ-040-1")
@pytest.mark.spec("REQ-040-25")
@pytest.mark.spec("REQ-060-19")
@pytest.mark.parametrize(("source", "expected"), WEB_CASES)
def test_web_violations_are_caught(source: str, expected: str) -> None:
    assert expected in [v.what for v in check_web_source("pages/X.tsx", source)]


@pytest.mark.spec("REQ-060-19")
@pytest.mark.parametrize("name", ["A.ts", "A.tsx", "A.js", "A.jsx", "A.test.tsx", "test/a.ts"])
def test_raw_html_is_searched_in_every_web_file(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / name
    file.parent.mkdir(exist_ok=True)
    file.write_text("<p>a/*b</p>\n<i dangerouslySetInnerHTML={h} />\n", encoding="utf-8")
    monkeypatch.setattr(f"{__name__}.WEB_SRC", tmp_path)
    assert web_violations() == [Violation(name, 2, "raw HTML rendering")]


@pytest.mark.spec("REQ-000-7")
@pytest.mark.spec("REQ-040-1")
def test_web_allowed_places_and_lookalikes_pass() -> None:
    clock_src = "export const now = () => Date.now();\nconst t = new Date(ms);"
    assert check_web_source(WEB_CLOCK_MODULE, clock_src) == []
    assert check_web_source("telegram/select.ts", "const w = window.Telegram?.WebApp;") == []
    lookalikes = (
        "// Date.now() and window.Telegram live elsewhere; localStorage is never used.\n"
        "/* new Date() */\n"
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
