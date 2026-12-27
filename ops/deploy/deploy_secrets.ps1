#requires -Version 5.1
<#
.SYNOPSIS
    Zero-secret local deployment helper for uz_agents (Supabase + Render + Cloudflare Pages + GitHub Actions + Telegram).

.DESCRIPTION
    Manages a gitignored local deployment file (.env.deploy.local) without ever committing
    or printing secret values. Run in your own authenticated PowerShell terminal.

    Typical sequence:
      1. .\ops\deploy\deploy_secrets.ps1 -Step init
      2. Fill external values in .env.deploy.local (DATABASE_URL, TELEGRAM_BOT_TOKEN, LLM_*, URLs)
      3. .\ops\deploy\deploy_secrets.ps1 -Step validate
      4. .\ops\deploy\deploy_secrets.ps1 -Step db-init
         -> Then run ops/deploy/supabase_rls_lockdown.sql in Supabase SQL Editor.
      5. .\ops\deploy\deploy_secrets.ps1 -Step render-env
         -> Paste .env.render.local into Render Blueprint ("Add from .env").
      6. .\ops\deploy\deploy_secrets.ps1 -Step web-deploy -PagesProject uz-agents
      7. .\ops\deploy\deploy_secrets.ps1 -Step github-secrets
      8. .\ops\deploy\deploy_secrets.ps1 -Step bot-setup
      9. .\ops\deploy\deploy_secrets.ps1 -Step smoke

.PARAMETER Step
    One of: init, validate, db-init, render-env, github-secrets, web-deploy, bot-setup, smoke.

.PARAMETER EnvFile
    Path to the gitignored local deployment env file (default: .env.deploy.local).

.PARAMETER PagesProject
    Cloudflare Pages project name for -Step web-deploy (default: uz-agents).

.PARAMETER Repo
    Optional GitHub repository (OWNER/REPO) for gh secret set (defaults to current repo).

.PARAMETER CopyToClipboard
    For -Step render-env, also copy .env.render.local contents to Windows clipboard.

.PARAMETER Force
    For -Step init, overwrite an existing EnvFile.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("init", "validate", "db-init", "render-env", "github-secrets", "web-deploy", "bot-setup", "smoke")]
    [string]$Step,

    [string]$EnvFile = ".env.deploy.local",
    [string]$PagesProject = "uz-agents",
    [string]$Repo = "",
    [switch]$CopyToClipboard,
    [switch]$Force
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if ([System.IO.Path]::IsPathRooted($EnvFile)) {
    $EnvPath = $EnvFile
} else {
    $EnvPath = Join-Path $RepoRoot $EnvFile
}

# Exact 24 API keys in render.yaml (000 §3.5 API column)
$RenderKeys = @(
    "DATABASE_URL",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_WEBHOOK_SECRET",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODEL",
    "ADMIN_TOKEN",
    "ADMIN_TELEGRAM_IDS",
    "DEMO_TELEGRAM_IDS",
    "APP_ENV",
    "CLOCK_TODAY",
    "ALLOW_MOCK_AUTH",
    "CORS_ORIGINS",
    "MINIAPP_URL",
    "API_BASE_URL",
    "NOTIFIER_MODE",
    "TELEGRAM_CHANNEL_MAP",
    "TELEGRAM_MINIAPP_LINK",
    "AGENT_ENABLED",
    "PLAYGROUND_DAILY_LIMIT",
    "TRACE_HMAC_KEY",
    "TRUSTED_PROXY_HOPS",
    "OTLP_ENDPOINT",
    "OTLP_AUTH_HEADER"
)

# Exact GitHub Actions secrets used by health.yml, pipeline.yml, remind.yml (000 §3.5 CLI + cron)
$GithubSecretKeys = @(
    "APP_ENV",
    "DATABASE_URL",
    "TELEGRAM_BOT_TOKEN",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODEL",
    "MINIAPP_URL",
    "API_BASE_URL",
    "NOTIFIER_MODE",
    "CLOCK_TODAY",
    "TELEGRAM_CHANNEL_MAP",
    "TELEGRAM_MINIAPP_LINK"
)

$RequiredKeys = @(
    "DATABASE_URL",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_WEBHOOK_SECRET",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODEL",
    "ADMIN_TOKEN",
    "APP_ENV",
    "CORS_ORIGINS",
    "MINIAPP_URL",
    "API_BASE_URL",
    "VITE_API_BASE_URL"
)

function New-RandomHex {
    param([int]$ByteCount = 32)
    $bytes = New-Object byte[] $ByteCount
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    } finally {
        $rng.Dispose()
    }
    return ([System.BitConverter]::ToString($bytes) -replace "-", "").ToLowerInvariant()
}

function New-TelegramWebhookSecret {
    param([int]$Length = 48)
    # Telegram setWebhook secret_token allows only [A-Za-z0-9_-] (1..256 chars).
    $alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
    $bytes = New-Object byte[] $Length
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    } finally {
        $rng.Dispose()
    }
    $chars = New-Object char[] $Length
    for ($i = 0; $i -lt $Length; $i++) {
        $chars[$i] = $alphabet[$bytes[$i] % $alphabet.Length]
    }
    return (-join $chars)
}

function Read-DotEnv {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "Env file not found: $Path. Run '-Step init' first."
    }
    $map = [ordered]@{}
    foreach ($rawLine in [System.IO.File]::ReadAllLines($Path, [System.Text.Encoding]::UTF8)) {
        $line = $rawLine.Trim()
        if (-not $line -or $line.StartsWith("#")) {
            continue
        }
        $eq = $line.IndexOf("=")
        if ($eq -le 0) {
            continue
        }
        $k = $line.Substring(0, $eq).Trim()
        $v = $line.Substring($eq + 1).Trim()
        if ($v.Length -ge 2 -and (($v.StartsWith('"') -and $v.EndsWith('"')) -or ($v.StartsWith("'") -and $v.EndsWith("'")))) {
            $v = $v.Substring(1, $v.Length - 2)
        }
        $map[$k] = $v
    }
    return $map
}

function Invoke-WithEnv {
    param(
        [System.Collections.IDictionary]$EnvMap,
        [scriptblock]$Action
    )
    $saved = @{}
    foreach ($k in $EnvMap.Keys) {
        $saved[$k] = [System.Environment]::GetEnvironmentVariable($k, "Process")
        $val = [string]$EnvMap[$k]
        if ([string]::IsNullOrWhiteSpace($val)) {
            [System.Environment]::SetEnvironmentVariable($k, $null, "Process")
        } else {
            [System.Environment]::SetEnvironmentVariable($k, $val, "Process")
        }
    }
    try {
        & $Action
    } finally {
        foreach ($k in $saved.Keys) {
            [System.Environment]::SetEnvironmentVariable($k, $saved[$k], "Process")
        }
    }
}

function Invoke-Init {
    if ((Test-Path -LiteralPath $EnvPath) -and -not $Force) {
        throw "Already exists: $EnvPath (pass -Force to regenerate)."
    }

    $adminToken = New-RandomHex -ByteCount 32
    $webhookSecret = New-TelegramWebhookSecret -Length 48
    $traceHmacKey = New-RandomHex -ByteCount 32

    $lines = @(
        "# Local production deployment values for uz_agents (gitignored by .env.*)."
        "# NEVER commit or share this file. Fill REPLACE_ME entries before running -Step validate."
        ""
        "# --- Supabase Postgres (MUST use Session Pooler :5432, NEVER Transaction Pooler :6543) ---"
        "DATABASE_URL=REPLACE_ME"
        ""
        "# --- Telegram Bot (@BotFather) ---"
        "TELEGRAM_BOT_TOKEN=REPLACE_ME"
        "TELEGRAM_WEBHOOK_SECRET=$webhookSecret"
        ""
        "# --- LLM (OpenAI-compatible endpoint) ---"
        "LLM_BASE_URL=REPLACE_ME"
        "LLM_API_KEY=REPLACE_ME"
        "LLM_MODEL=muse-glimmer-1.5-30b"
        ""
        "# --- Admin & Demo ---"
        "ADMIN_TOKEN=$adminToken"
        "ADMIN_TELEGRAM_IDS="
        "DEMO_TELEGRAM_IDS="
        ""
        "# --- App & Public URLs ---"
        "APP_ENV=production"
        "CLOCK_TODAY="
        "ALLOW_MOCK_AUTH=false"
        "CORS_ORIGINS=https://uz-agents.pages.dev"
        "MINIAPP_URL=https://uz-agents.pages.dev"
        "API_BASE_URL=https://uz-agents-api.onrender.com"
        ""
        "# --- Notifier ---"
        "NOTIFIER_MODE=dm"
        "TELEGRAM_CHANNEL_MAP="
        "TELEGRAM_MINIAPP_LINK="
        ""
        "# --- Agent / Playground / Tracing ---"
        "AGENT_ENABLED=true"
        "PLAYGROUND_DAILY_LIMIT=300"
        "TRACE_HMAC_KEY=$traceHmacKey"
        "TRUSTED_PROXY_HOPS=1"
        "OTLP_ENDPOINT="
        "OTLP_AUTH_HEADER="
        ""
        "# --- Cloudflare Pages Build (public in frontend bundle) ---"
        "VITE_API_BASE_URL=https://uz-agents-api.onrender.com"
        "VITE_ALLOW_MOCK_WEBAPP=false"
    )

    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($EnvPath, $lines, $utf8NoBom)
    Write-Host "[OK] Created $EnvPath (gitignored)." -ForegroundColor Green
    Write-Host "     Generated cryptographic values for ADMIN_TOKEN, TELEGRAM_WEBHOOK_SECRET, TRACE_HMAC_KEY."
    Write-Host "     Next: edit $EnvPath to replace REPLACE_ME and URLs, then run:"
    Write-Host "     powershell -ExecutionPolicy Bypass -File .\ops\deploy\deploy_secrets.ps1 -Step validate"
}

function Invoke-Validate {
    $envMap = Read-DotEnv -Path $EnvPath
    $errors = New-Object System.Collections.Generic.List[string]

    foreach ($key in $RequiredKeys) {
        if (-not $envMap.Contains($key) -or [string]::IsNullOrWhiteSpace($envMap[$key]) -or $envMap[$key] -like "*REPLACE_ME*") {
            $errors.Add("Missing or placeholder value: $key")
        }
    }

    if ($envMap.Contains("APP_ENV") -and $envMap["APP_ENV"] -ne "production") {
        $errors.Add("APP_ENV must be 'production' for live deployment.")
    }
    if ($envMap.Contains("ALLOW_MOCK_AUTH") -and $envMap["ALLOW_MOCK_AUTH"].ToLowerInvariant() -ne "false") {
        $errors.Add("ALLOW_MOCK_AUTH must be 'false' in production.")
    }
    if ($envMap.Contains("VITE_ALLOW_MOCK_WEBAPP") -and -not [string]::IsNullOrWhiteSpace($envMap["VITE_ALLOW_MOCK_WEBAPP"]) -and $envMap["VITE_ALLOW_MOCK_WEBAPP"].ToLowerInvariant() -ne "false") {
        $errors.Add("VITE_ALLOW_MOCK_WEBAPP must be 'false' in production.")
    }

    if ($envMap.Contains("DATABASE_URL") -and -not [string]::IsNullOrWhiteSpace($envMap["DATABASE_URL"])) {
        $dbUrl = $envMap["DATABASE_URL"]
        if ($dbUrl -match ":6543(/|\?|$)") {
            $errors.Add("DATABASE_URL uses port :6543 (Supabase Transaction Pooler). Use Session Pooler :5432 so pg_try_advisory_lock works.")
        }
        if ($dbUrl -notmatch "^postgres(ql)?(\+[a-z0-9_]+)?://") {
            $errors.Add("DATABASE_URL must start with postgres://, postgresql://, or postgresql+psycopg://.")
        }
    }

    if ($envMap.Contains("TELEGRAM_WEBHOOK_SECRET") -and -not [string]::IsNullOrWhiteSpace($envMap["TELEGRAM_WEBHOOK_SECRET"])) {
        if ($envMap["TELEGRAM_WEBHOOK_SECRET"] -notmatch "^[A-Za-z0-9_-]{16,256}$") {
            $errors.Add("TELEGRAM_WEBHOOK_SECRET must be 16-256 chars matching [A-Za-z0-9_-].")
        }
    }

    if ($envMap.Contains("API_BASE_URL") -and $envMap.Contains("VITE_API_BASE_URL")) {
        $apiBase = $envMap["API_BASE_URL"].TrimEnd("/")
        $viteApi = $envMap["VITE_API_BASE_URL"].TrimEnd("/")
        if ($apiBase -ne $viteApi) {
            $errors.Add("VITE_API_BASE_URL does not match API_BASE_URL.")
        }
    }

    if ($envMap.Contains("CORS_ORIGINS") -and $envMap.Contains("MINIAPP_URL") -and -not [string]::IsNullOrWhiteSpace($envMap["MINIAPP_URL"])) {
        $miniOrigin = ([System.Uri]$envMap["MINIAPP_URL"]).GetLeftPart([System.UriPartial]::Authority)
        $origins = @($envMap["CORS_ORIGINS"].Split(",") | ForEach-Object { $_.Trim().TrimEnd("/") })
        if ($origins -notcontains $miniOrigin) {
            $errors.Add("CORS_ORIGINS must include MINIAPP_URL origin ($miniOrigin).")
        }
    }

    if ($errors.Count -gt 0) {
        Write-Host "[FAIL] Validation failed:" -ForegroundColor Red
        foreach ($e in $errors) {
            Write-Host "  - $e" -ForegroundColor Red
        }
        exit 1
    }

    # Verify with the real backend settings parser (names only on error, never values)
    Invoke-WithEnv -EnvMap $envMap -Action {
        $py = "from app.core.settings import load_settings; load_settings('api'); load_settings('cli'); print('backend load_settings(api/cli): OK')"
        & uv run --directory (Join-Path $RepoRoot "backend") --frozen python -c $py
        if ($LASTEXITCODE -ne 0) {
            throw "Backend settings check failed (see variable names above)."
        }
    }

    Write-Host "[OK] All deployment env checks passed." -ForegroundColor Green
}

function Invoke-DbInit {
    $envMap = Read-DotEnv -Path $EnvPath
    if (-not $envMap.Contains("DATABASE_URL") -or [string]::IsNullOrWhiteSpace($envMap["DATABASE_URL"]) -or $envMap["DATABASE_URL"] -like "*REPLACE_ME*") {
        throw "DATABASE_URL is not set in $EnvPath."
    }
    if ($envMap["DATABASE_URL"] -match ":6543(/|\?|$)") {
        throw "DATABASE_URL uses :6543 (Transaction Pooler). Switch to Supabase Session Pooler :5432 first."
    }

    Invoke-WithEnv -EnvMap @{ DATABASE_URL = $envMap["DATABASE_URL"] } -Action {
        $py = @"
import os
from app.core.db import check_db, make_engine
from app.main import create_all_tables
engine = make_engine(os.environ["DATABASE_URL"])
create_all_tables(engine)
check_db(engine)
engine.dispose()
print("db-init: all 22 tables created and SELECT 1 verified.")
"@
        & uv run --directory (Join-Path $RepoRoot "backend") --frozen python -c $py
        if ($LASTEXITCODE -ne 0) {
            throw "db-init failed."
        }
    }

    Write-Host "[OK] Database tables initialized." -ForegroundColor Green
    Write-Host "     Next: paste ops\deploy\supabase_rls_lockdown.sql into Supabase SQL Editor and run it."
}

function Invoke-RenderEnv {
    $envMap = Read-DotEnv -Path $EnvPath
    $renderPath = Join-Path $RepoRoot ".env.render.local"
    $outLines = New-Object System.Collections.Generic.List[string]
    $setCount = 0

    foreach ($key in $RenderKeys) {
        if ($envMap.Contains($key) -and -not [string]::IsNullOrWhiteSpace($envMap[$key]) -and $envMap[$key] -notlike "*REPLACE_ME*") {
            $outLines.Add("$key=$($envMap[$key])")
            $setCount++
        }
    }

    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($renderPath, $outLines, $utf8NoBom)
    Write-Host "[OK] Wrote $setCount variables to $renderPath (gitignored)." -ForegroundColor Green
    if ($CopyToClipboard) {
        Set-Clipboard -Value ($outLines -join "`n")
        Write-Host "     Copied to clipboard! Paste into Render -> Environment -> 'Add from .env'."
    } else {
        Write-Host "     Upload/paste $renderPath into Render -> Environment -> 'Add from .env' (or re-run with -CopyToClipboard)."
    }
}

function Invoke-GithubSecrets {
    $envMap = Read-DotEnv -Path $EnvPath

    & gh auth status 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "gh CLI is not authenticated. Run 'gh auth login -h github.com -p https -w' first."
    }

    $tmpPath = Join-Path $RepoRoot ".env.github.local"
    $outLines = New-Object System.Collections.Generic.List[string]
    $names = New-Object System.Collections.Generic.List[string]

    foreach ($key in $GithubSecretKeys) {
        if ($envMap.Contains($key) -and -not [string]::IsNullOrWhiteSpace($envMap[$key]) -and $envMap[$key] -notlike "*REPLACE_ME*") {
            $outLines.Add("$key=$($envMap[$key])")
            $names.Add($key)
        }
    }

    if ($outLines.Count -eq 0) {
        throw "No GitHub secrets found in $EnvPath."
    }

    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($tmpPath, $outLines, $utf8NoBom)
    try {
        $ghArgs = @("secret", "set", "-f", $tmpPath)
        if (-not [string]::IsNullOrWhiteSpace($Repo)) {
            $ghArgs += @("-R", $Repo)
        }
        & gh @ghArgs
        if ($LASTEXITCODE -ne 0) {
            throw "gh secret set failed."
        }
    } finally {
        if (Test-Path -LiteralPath $tmpPath) {
            Remove-Item -LiteralPath $tmpPath -Force
        }
    }

    Write-Host "[OK] Uploaded $($names.Count) GitHub Actions secrets: $($names -join ', ')" -ForegroundColor Green
}

function Invoke-WebDeploy {
    $envMap = Read-DotEnv -Path $EnvPath
    if (-not $envMap.Contains("VITE_API_BASE_URL") -or [string]::IsNullOrWhiteSpace($envMap["VITE_API_BASE_URL"])) {
        throw "VITE_API_BASE_URL is required in $EnvPath."
    }

    $webDir = Join-Path $RepoRoot "web"
    $distDir = Join-Path $webDir "dist"

    if (-not (Test-Path -LiteralPath (Join-Path $webDir "node_modules"))) {
        & npm.cmd --prefix $webDir ci
        if ($LASTEXITCODE -ne 0) { throw "npm ci failed." }
    }

    Invoke-WithEnv -EnvMap @{
        VITE_API_BASE_URL = $envMap["VITE_API_BASE_URL"]
        VITE_ALLOW_MOCK_WEBAPP = "false"
    } -Action {
        & npm.cmd --prefix $webDir run build
        if ($LASTEXITCODE -ne 0) { throw "web build failed." }
    }

    if (-not (Test-Path -LiteralPath (Join-Path $distDir "_redirects"))) {
        throw "Missing web/dist/_redirects after build (SPA routing guard)."
    }

    Write-Host "[INFO] Deploying $distDir to Cloudflare Pages project '$PagesProject'..."
    & npx.cmd --yes wrangler@latest pages deploy $distDir --project-name $PagesProject
    if ($LASTEXITCODE -ne 0) {
        throw "wrangler pages deploy failed. Run 'npx.cmd --yes wrangler@latest login' if not authenticated."
    }
    Write-Host "[OK] Cloudflare Pages deployed." -ForegroundColor Green
}

function Invoke-BotSetup {
    $envMap = Read-DotEnv -Path $EnvPath
    $botVars = @{}
    foreach ($key in @("TELEGRAM_BOT_TOKEN", "TELEGRAM_WEBHOOK_SECRET", "MINIAPP_URL", "API_BASE_URL")) {
        if (-not $envMap.Contains($key) -or [string]::IsNullOrWhiteSpace($envMap[$key]) -or $envMap[$key] -like "*REPLACE_ME*") {
            throw "Missing required variable for bot_setup: $key"
        }
        $botVars[$key] = $envMap[$key]
    }

    Invoke-WithEnv -EnvMap $botVars -Action {
        & uv run --directory (Join-Path $RepoRoot "backend") --frozen --no-dev python -m app.jobs.bot_setup
        if ($LASTEXITCODE -ne 0) {
            throw "bot_setup failed."
        }
    }
    Write-Host "[OK] Telegram webhook, menu button, and /start command configured." -ForegroundColor Green
}

function Invoke-Smoke {
    $envMap = Read-DotEnv -Path $EnvPath
    $apiBase = $envMap["API_BASE_URL"].TrimEnd("/")
    $miniapp = $envMap["MINIAPP_URL"].TrimEnd("/")

    Write-Host "[1/4] Checking GET $apiBase/health ..."
    $health = Invoke-RestMethod -Method Get -Uri "$apiBase/health" -TimeoutSec 60
    if ($health.status -ne "ok" -or $health.db -ne "ok") {
        throw "Unexpected /health payload: $($health | ConvertTo-Json -Compress)"
    }
    Write-Host "      OK (status=$($health.status), db=$($health.db), date=$($health.business_date), version=$($health.version))" -ForegroundColor Green

    Write-Host "[2/4] Checking GET $apiBase/config ..."
    $cfg = Invoke-RestMethod -Method Get -Uri "$apiBase/config" -TimeoutSec 30
    Write-Host "      OK (demo_mode=$($cfg.demo_mode), agent_enabled=$($cfg.agent_enabled), business_date=$($cfg.business_date))" -ForegroundColor Green

    Write-Host "[3/4] Checking POST $apiBase/playground/chat ..."
    $payload = @{
        persona_id = "D"
        session_id = "deploy_smoke_0001"
        lang       = "ko"
        message    = "지금 신청 가능한 공지 알려줘"
    } | ConvertTo-Json -Compress
    $chat = Invoke-RestMethod -Method Post -Uri "$apiBase/playground/chat" -ContentType "application/json; charset=utf-8" -Body ([System.Text.Encoding]::UTF8.GetBytes($payload)) -TimeoutSec 60
    if ($chat.trace.run.mode -ne "playground" -or [string]::IsNullOrWhiteSpace($chat.reply.trace_id)) {
        throw "Unexpected /playground/chat payload."
    }
    Write-Host "      OK (status=$($chat.trace.run.status), trace_id=$($chat.reply.trace_id), cards=$($chat.reply.cards.Count))" -ForegroundColor Green

    Write-Host "[4/4] Checking GET $miniapp/playground (SPA routing) ..."
    $resp = Invoke-WebRequest -Method Get -Uri "$miniapp/playground" -UseBasicParsing -TimeoutSec 30
    if ($resp.StatusCode -ne 200) {
        throw "Expected HTTP 200 from $miniapp/playground, got $($resp.StatusCode)."
    }
    Write-Host "      OK (HTTP $($resp.StatusCode))" -ForegroundColor Green
    Write-Host "[ALL SMOKE CHECKS PASSED]" -ForegroundColor Green
}

switch ($Step) {
    "init"           { Invoke-Init }
    "validate"       { Invoke-Validate }
    "db-init"        { Invoke-DbInit }
    "render-env"     { Invoke-RenderEnv }
    "github-secrets" { Invoke-GithubSecrets }
    "web-deploy"     { Invoke-WebDeploy }
    "bot-setup"      { Invoke-BotSetup }
    "smoke"          { Invoke-Smoke }
}
