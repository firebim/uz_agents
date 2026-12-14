"""GitHub Actions workflows and the Render blueprint (000 §3.1·3.5·3.6, REQ-000-14·17·25).

PyYAML is not a project dependency, so the files are checked as text, line by line. The
variable names, components and secret flags are read from the 000 §3.5 table, so a spec
change shows up here instead of in a second hand-kept list.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND = REPO_ROOT / "backend"
WEB_VITE_CONFIG = REPO_ROOT / "web" / "vite.config.ts"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
RENDER_YAML = REPO_ROOT / "render.yaml"
SPEC_000 = REPO_ROOT / "docs" / "specs" / "000-overview.md"

WORKFLOW_FILES = ("ci", "health", "pipeline", "remind")
CRONS = {
    "health": ["*/14 * * * *"],
    "pipeline": ["0 3,7,11,15 * * *"],
    "remind": ["0 4 * * *"],
}
SECRET_REF = re.compile(r"\$\{\{\s*secrets\.([A-Za-z0-9_]+)\s*\}\}")
# Things that look like a real credential, whatever the key name.
CREDENTIAL_SHAPES = (
    re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^\s\"'$]*@", re.IGNORECASE),  # DSN with userinfo
    re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b"),  # Telegram bot token
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),  # OpenAI-style API key
    re.compile(r"\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}"),
)


# ---------------------------------------------------------------------------
# 000 §3.5
# ---------------------------------------------------------------------------


def env_table() -> dict[str, dict[str, str]]:
    """``{name: {"api", "cli", "cron", "web", "secret"}}`` from the 000 §3.5 table."""
    text = SPEC_000.read_text(encoding="utf-8")
    section = text.split("### 3.5", 1)[1].split("\n### ", 1)[0]
    rows: dict[str, dict[str, str]] = {}
    for line in section.splitlines():
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]  # `\|` in cells
        if len(cells) != 7 or not cells[0].startswith("`"):
            continue
        for name in re.findall(r"`([A-Z][A-Z0-9_]*)`", cells[0]):
            rows[name] = dict(zip(("api", "cli", "cron", "web", "secret"), cells[1:6], strict=True))
    assert len(rows) >= 20, f"could not read 000 §3.5 ({len(rows)} rows)"
    return rows


def names_where(column: str, marks: tuple[str, ...] = ("●", "○")) -> set[str]:
    return {n for n, row in env_table().items() if row[column] in marks}


def secret_names() -> set[str]:
    return {n for n, row in env_table().items() if row["secret"] == "예"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def read(path: Path) -> str:
    assert path.is_file(), f"{path.relative_to(REPO_ROOT)} is missing"
    return path.read_text(encoding="utf-8")


def workflow(name: str) -> str:
    return read(WORKFLOWS / f"{name}.yml")


def code_lines(text: str) -> list[str]:
    """Lines without YAML comments (a ``#`` after whitespace or at line start)."""
    return [re.sub(r"(^|\s)#.*$", "", line).rstrip() for line in text.splitlines()]


def cli_modules(text: str) -> list[str]:
    """The module of every ``python -m <module>`` in a workflow."""
    return [m.group(1) for ln in code_lines(text) if (m := re.search(r"\bpython -m ([\w.]+)", ln))]


def crons(text: str) -> list[str]:
    return re.findall(r"^\s*-\s*cron:\s*[\"']([^\"']+)[\"']\s*$", text, re.MULTILINE)


def env_block(text: str, indent: int) -> dict[str, str]:
    """``KEY: value`` pairs of every ``env:`` mapping at ``indent`` spaces."""
    out: dict[str, str] = {}
    lines = code_lines(text)
    for i, line in enumerate(lines):
        if line != " " * indent + "env:":
            continue
        for item in lines[i + 1 :]:
            m = re.match(rf"^ {{{indent + 2}}}([A-Z][A-Z0-9_]*):\s*(.*)$", item)
            if not m:
                if item.strip():
                    break
                continue
            out[m.group(1)] = m.group(2).strip()
    return out


def check_no_secret_values(text: str, secrets: set[str]) -> list[str]:
    """Problems: a secret-named key with a literal value, or a credential-shaped string."""
    problems: list[str] = []
    for no, line in enumerate(code_lines(text), start=1):
        m = re.match(r"^\s*-?\s*([A-Z][A-Z0-9_]*):\s*(.+)$", line)
        if m and m.group(1) in secrets:
            value = m.group(2).strip()
            if value != f"${{{{ secrets.{m.group(1)} }}}}":
                problems.append(f"line {no}: {m.group(1)} is not read from secrets")
        for shape in CREDENTIAL_SHAPES:
            if shape.search(line):
                problems.append(f"line {no}: credential-like value")
    return problems


def check_yaml_shape(text: str) -> list[str]:
    problems = []
    for no, line in enumerate(text.splitlines(), start=1):
        if "\t" in line:
            problems.append(f"line {no}: tab")
        indent = len(line) - len(line.lstrip(" "))
        if line.strip() and indent % 2:
            problems.append(f"line {no}: odd indentation")
    return problems


# ---------------------------------------------------------------------------
# workflows
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", WORKFLOW_FILES)
def test_workflow_files_exist_and_are_plain_yaml(name: str) -> None:
    text = workflow(name)
    assert check_yaml_shape(text) == []
    assert re.search(rf"^name: {name}$", text, re.MULTILINE)
    assert re.search(r"^on:$", text, re.MULTILINE) and re.search(r"^jobs:$", text, re.MULTILINE)
    assert re.search(r"^permissions:\n  contents: read$", text, re.MULTILINE)


@pytest.mark.spec("REQ-000-25")
@pytest.mark.parametrize("name", WORKFLOW_FILES)
def test_workflows_hold_no_secret_values(name: str) -> None:
    text = workflow(name)
    known = set(env_table())
    assert check_no_secret_values(text, secret_names()) == []
    unknown = sorted(set(SECRET_REF.findall(text)) - known)
    assert unknown == [], f"secrets not in 000 §3.5: {unknown}"


def test_ci_runs_every_common_check() -> None:
    text = workflow("ci")
    assert re.search(r"^  push:", text, re.MULTILINE)
    assert re.search(r"^  pull_request:", text, re.MULTILINE)
    assert "schedule:" not in text
    for step in (
        "uv sync --directory backend --frozen",
        "ruff check .",
        "--frozen pytest",
        "python scripts/contracts.py --check",
        "npm ci",
        "npm test",
        "npm run build",
    ):
        assert step in text, step
    # REQ-000-27: the build gets a (public, non-secret) VITE_API_BASE_URL.
    build_env = env_block(text, 8)
    assert build_env.get("VITE_API_BASE_URL", "").startswith("https://")
    assert "VITE_API_BASE_URL" not in secret_names()
    assert SECRET_REF.findall(text) == []


@pytest.mark.spec("REQ-000-14")
def test_health_cron_calls_health() -> None:
    text = workflow("health")
    assert crons(text) == CRONS["health"]
    assert re.search(r"^  workflow_dispatch:", text, re.MULTILINE)
    assert "API_BASE_URL: ${{ secrets.API_BASE_URL }}" in text
    assert re.search(r"curl [^\n]*--fail", text) and '"${API_BASE_URL%/}/health"' in text
    assert names_where("cron") == {"API_BASE_URL"}


@pytest.mark.spec("REQ-000-17")
@pytest.mark.parametrize("job", ["pipeline", "remind"])
def test_job_workflows_run_the_cli(job: str) -> None:
    text = workflow(job)
    assert crons(text) == CRONS[job]
    assert re.search(r"^  workflow_dispatch:", text, re.MULTILINE)
    # The CLI on the runner (the job's own module), not an HTTP call to the API.
    assert cli_modules(text) == [f"app.jobs.{job}", f"app.jobs.{job}"]
    assert "curl" not in text and "/admin/jobs" not in text
    # --allow-demo only on a manual run that opts in; a scheduled run never passes it.
    allow = env_block(text, 8).get("ALLOW_DEMO", "")
    assert "github.event_name == 'workflow_dispatch'" in allow and "inputs.allow_demo" in allow
    run = f"uv run --directory backend --frozen --no-dev python -m app.jobs.{job}"
    block = [ln.strip() for ln in code_lines(text)]
    start = block.index('if [ "$ALLOW_DEMO" = "true" ]; then')
    assert block[start : start + 5] == [
        'if [ "$ALLOW_DEMO" = "true" ]; then',
        f"{run} --allow-demo",
        "else",
        run,
        "fi",
    ]
    demo = [ln for ln in block if "--allow-demo" in ln and "description" not in ln]
    assert demo == [f"{run} --allow-demo"]
    assert re.search(r"allow_demo:\n(?:\s+.+\n)*?\s+default: false", text)
    assert re.search(
        rf"^concurrency:\n  group: job-{job}\n  cancel-in-progress: false$", text, re.MULTILINE
    )


@pytest.mark.spec("REQ-000-17")
@pytest.mark.parametrize("job", ["pipeline", "remind"])
def test_job_modules_are_runnable(job: str) -> None:
    """The module each workflow runs exists and accepts ``--allow-demo`` (r1 R1)."""
    modules = set(cli_modules(workflow(job)))
    assert modules == {f"app.jobs.{job}"}
    proc = subprocess.run(
        [sys.executable, "-m", f"app.jobs.{job}", "--help"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "--allow-demo" in proc.stdout


@pytest.mark.spec("REQ-000-27")
def test_vite_build_guard_is_the_web_column() -> None:
    """``REQUIRED_BUILD_ENV`` in web/vite.config.ts == the ● names of the §3.5 web column."""
    m = re.search(
        r"export const REQUIRED_BUILD_ENV = \[([^\]]*)\] as const;", read(WEB_VITE_CONFIG)
    )
    assert m, "REQUIRED_BUILD_ENV not found in web/vite.config.ts"
    guarded = re.findall(r"[\"']([A-Z][A-Z0-9_]*)[\"']", m.group(1))
    assert len(guarded) == len(set(guarded))
    assert set(guarded) == names_where("web", ("●",))


@pytest.mark.spec("REQ-000-25")
@pytest.mark.parametrize("job", ["pipeline", "remind"])
def test_job_env_is_the_cli_column(job: str) -> None:
    env = env_block(workflow(job), 4)
    cli_all = names_where("cli")
    assert set(env) - {"GIT_COMMIT"} <= cli_all
    assert names_where("cli", ("●",)) <= set(env), "a required CLI variable is not passed"
    for name, value in env.items():
        if name in cli_all:
            assert value == f"${{{{ secrets.{name} }}}}", name


# ---------------------------------------------------------------------------
# render.yaml
# ---------------------------------------------------------------------------


def render_env_entries(text: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    in_env = False
    for line in code_lines(text):
        if line.strip() == "envVars:":
            in_env = True
            continue
        if not in_env or not line.strip():
            continue
        m = re.match(r"^\s*-\s*(\w+):\s*(.*)$", line)
        if m:
            entries.append({m.group(1): m.group(2).strip()})
            continue
        m = re.match(r"^\s+(\w+):\s*(.*)$", line)
        if m and entries:
            entries[-1][m.group(1)] = m.group(2).strip()
        else:
            break
    return entries


def render_field(text: str, key: str) -> str | None:
    m = re.search(rf"^\s+(?:- )?{key}:\s*(.+)$", text, re.MULTILINE)
    return m.group(1).strip() if m else None


@pytest.mark.spec("REQ-000-25")
def test_render_blueprint() -> None:
    text = read(RENDER_YAML)
    assert check_yaml_shape(text) == []
    assert re.search(r"^services:$", text, re.MULTILINE)
    assert len(re.findall(r"^  - type: ", text, re.MULTILINE)) == 1  # one service (000 §3.1)
    assert render_field(text, "type") == "web"
    assert render_field(text, "runtime") == "python"
    assert render_field(text, "region") == "frankfurt"
    assert render_field(text, "plan") == "free"
    assert render_field(text, "rootDir") == "backend"
    assert render_field(text, "healthCheckPath") == "/health"
    start = render_field(text, "startCommand") or ""
    assert "uvicorn app.main:create_app --factory" in start
    assert "--host 0.0.0.0" in start and "--port $PORT" in start
    assert "uv sync --frozen --no-dev" in (render_field(text, "buildCommand") or "")

    entries = render_env_entries(text)
    keys = [e.get("key") for e in entries]
    assert len(keys) == len(set(keys)), "duplicate envVars key"
    assert set(keys) == names_where("api"), "envVars must be exactly the 000 §3.5 API column"
    for entry in entries:
        assert entry == {"key": entry["key"], "sync": "false"}, f"names only: {entry}"
    assert check_no_secret_values(text, secret_names()) == []


# ---------------------------------------------------------------------------
# the checkers catch planted problems
# ---------------------------------------------------------------------------


@pytest.mark.spec("REQ-000-25")
def test_secret_checker_catches_literals() -> None:
    secrets = secret_names()
    assert {"DATABASE_URL", "TELEGRAM_BOT_TOKEN", "LLM_API_KEY", "ADMIN_TOKEN"} <= secrets
    ok = "    env:\n      DATABASE_URL: ${{ secrets.DATABASE_URL }}\n"
    assert check_no_secret_values(ok, secrets) == []
    for bad in (
        "      DATABASE_URL: postgres://u:p@db.example:5432/x\n",
        "      LLM_API_KEY: abc\n",
        "      ADMIN_TOKEN: x\n",
        "      OTHER: 123456789:AAEhBP0av18RgAAbCdEfGhIjKlMnOpQrStU\n",
        "      run: echo postgresql://user:pw@host/db\n",
    ):
        assert check_no_secret_values(bad, secrets), bad
    # Comments are ignored; names alone are fine.
    assert check_no_secret_values("# DATABASE_URL: postgres://u:p@h/x\n", secrets) == []
    assert check_yaml_shape("a:\n   b: 1\n") == ["line 2: odd indentation"]
    assert check_yaml_shape("a:\n\tb: 1\n") == ["line 2: tab"]


def test_env_table_matches_env_example() -> None:
    """Every 000 §3.5 name is in .env.example (names only there too)."""
    example = read(REPO_ROOT / ".env.example")
    listed = set(re.findall(r"^([A-Z][A-Z0-9_]*)=", example, re.MULTILINE))
    assert set(env_table()) <= listed
