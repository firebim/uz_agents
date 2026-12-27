# uz_agents 실배포 런북 (Supabase + Render + Cloudflare Pages + GitHub Actions)

이 문서는 무료 스택(000 §3.1)으로 `uz_agents`를 실배포하는 전체 절차입니다.  
비밀값은 절대 저장소에 넣지 않고, 로컬의 `.gitignore` 대상 파일(`.env.deploy.local`, `.env.render.local`)과 각 플랫폼 대시보드·GitHub Secrets에만 둡니다.

---

## 0. 사전 준비 (최초 1회)

1. 로컬 `main` 최신 커밋을 GitHub에 푸시합니다(사용자 PowerShell에서 실행):
   ```powershell
   git push origin main
   ```
2. 아래 외부 계정이 필요합니다:
   - **Supabase** (무료, 리전 `EU Central (Frankfurt)` 권장 — Render와 동일 리전)
   - **Render** (무료 Web Service, `render.yaml` Blueprint 자동 인식)
   - **Cloudflare Pages** (무료 정적 호스팅)
   - **Telegram Bot** (`@BotFather`에서 봇 토큰 발급 + 본인 Telegram 숫자 ID는 `@userinfobot`으로 확인)
   - **LLM 서버** (`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` — Render/GitHub Actions에서 HTTPS로 접근 가능해야 함)

---

## 1. 로컬 배포 설정 파일 초기화

```powershell
powershell -ExecutionPolicy Bypass -File .\ops\deploy\deploy_secrets.ps1 -Step init
```

- 암호학적으로 안전한 난수로 `ADMIN_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`(텔레그램 허용 문자셋 `[A-Za-z0-9_-]` 준수), `TRACE_HMAC_KEY`를 자동 생성해 `.env.deploy.local`(gitignored)을 만듭니다.

---

## 2. Supabase 생성 및 DB 보안 잠금

1. Supabase에서 새 프로젝트 생성 (리전: **Frankfurt / eu-central-1**).
2. **Connect → Connection String → Method: Session pooler (포트 `:5432`)** 주소를 복사해 `.env.deploy.local`의 `DATABASE_URL`에 붙여넣습니다.
   > **주의:** `locks.py`가 PostgreSQL **세션 단위 자문 락(`pg_try_advisory_lock`)**을 사용합니다.  
   > **Transaction pooler (`:6543`)는 절대 쓰지 마세요.** 반드시 **Session pooler (`:5432`)**를 사용해야 합니다(`deploy_secrets.ps1 -Step validate`가 `:6543`을 자동 차단합니다).
   > Render 무료 인스턴스는 IPv4이므로 Direct 연결 대신 Session pooler(`:5432`)가 필수입니다.
3. `.env.deploy.local`의 `DATABASE_URL`을 저장한 뒤 테이블 22개를 먼저 생성합니다:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\ops\deploy\deploy_secrets.ps1 -Step db-init
   ```
4. Supabase 대시보드 **SQL Editor**에서 [`ops/deploy/supabase_rls_lockdown.sql`](supabase_rls_lockdown.sql) 전체를 복사해 실행합니다.
   - 22개 앱 테이블 전체에 **RLS 활성화(공개 정책 0개 → PostgREST 차단)** + `anon`/`authenticated` 권한 회수(기존+향후 기본 권한)를 적용합니다.
   - 마지막 `SELECT` 결과에서 **22행 모두 `rls_enabled = true`, `anon_select = false`, `authenticated_select = false`**인지 확인합니다.
   - `FORCE ROW LEVEL SECURITY`를 걸지 않으므로 백엔드 `postgres` 연결에는 영향이 없습니다.

---

## 3. Render API 배포 (`render.yaml` Blueprint)

1. `.env.deploy.local`에 `TELEGRAM_BOT_TOKEN`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `ADMIN_TELEGRAM_IDS`(본인 텔레그램 ID)를 채워 넣습니다.
2. Render 대시보드에서 **New + → Blueprint** 선택 → `firebim/uz_agents` 저장소 연결 (`render.yaml` 자동 인식: `region: frankfurt`, `rootDir: backend`, `backend/.python-version` = `3.12`).
3. Render 서비스의 확정 URL(예: `https://uz-agents-api.onrender.com`)을 확인한 뒤 `.env.deploy.local`의 `API_BASE_URL`과 `VITE_API_BASE_URL`을 동일하게 맞춥니다.
4. Cloudflare Pages 도메인(예: `https://uz-agents.pages.dev`)을 `.env.deploy.local`의 `MINIAPP_URL`과 `CORS_ORIGINS`에 맞춘 뒤 검증하고 Render용 파일을 생성합니다:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\ops\deploy\deploy_secrets.ps1 -Step validate
   powershell -ExecutionPolicy Bypass -File .\ops\deploy\deploy_secrets.ps1 -Step render-env -CopyToClipboard
   ```
5. Render 대시보드 → 서비스 → **Environment → Add from .env**를 눌러 클립보드(`.env.render.local`)를 한 번에 붙여넣고 저장/배포합니다.

---

## 4. Cloudflare Pages 미니앱·Playground·Admin 배포

두 가지 중 편한 방법을 선택합니다.

### 방법 A — CLI 즉시 배포 (가장 빠름)
```powershell
npx.cmd --yes wrangler@latest login
npx.cmd --yes wrangler@latest pages project create uz-agents --production-branch main --force
powershell -ExecutionPolicy Bypass -File .\ops\deploy\deploy_secrets.ps1 -Step web-deploy -PagesProject uz-agents
```
- `404.html`이 없는 빌드이므로 Cloudflare Pages 기본 SPA 폴백으로 `/playground`·`/admin` 직접 접속·새로고침이 HTTP 200으로 동작합니다(`/* /index.html 200` `_redirects`는 Cloudflare 코드 `100324` 무한 루프 거부 대상이므로 두지 않습니다).

### 방법 B — Cloudflare 대시보드 GitHub 자동 배포
- Cloudflare Dashboard → **Workers & Pages → Create → Pages → Connect to Git** (`firebim/uz_agents`)
- **Root directory:** `web`
- **Build command:** `npm run build`
- **Build output directory:** `dist`
- **Environment variables (Production):**
  - `VITE_API_BASE_URL` = Render API URL (예: `https://uz-agents-api.onrender.com`)
  - `VITE_ALLOW_MOCK_WEBAPP` = `false`

> 실제 배포된 Cloudflare Pages URL이 예상과 다르면 `.env.deploy.local`의 `MINIAPP_URL`·`CORS_ORIGINS`를 수정한 뒤 `-Step render-env`로 Render 환경변수를 갱신하세요.

---

## 5. GitHub Actions Secrets 일괄 등록 (`health`·`pipeline`·`remind` 크론)

```powershell
powershell -ExecutionPolicy Bypass -File .\ops\deploy\deploy_secrets.ps1 -Step github-secrets
```
- `health.yml`(14분마다 `/health` 호출로 Render·Supabase 슬립 방지), `pipeline.yml`(하루 4회 공지 수집·추출·검증), `remind.yml`(매일 D-3/D-1 알림)에 필요한 시크릿을 파일 모드(`gh secret set -f`)로 한 번에 안전하게 등록합니다.

---

## 6. 텔레그램 봇 Webhook·메뉴 버튼 등록 및 스모크 검증

```powershell
powershell -ExecutionPolicy Bypass -File .\ops\deploy\deploy_secrets.ps1 -Step bot-setup
powershell -ExecutionPolicy Bypass -File .\ops\deploy\deploy_secrets.ps1 -Step smoke
```

- `bot-setup`: `setWebhook` (`{API_BASE_URL}/telegram/webhook` + `secret_token`), `setChatMenuButton` (`MINIAPP_URL`), `setMyCommands` (`/start`)를 순서대로 등록합니다.
- `smoke`: 라이브 `/health`, `/config`, `/playground/chat`(페르소나 `D`), `{MINIAPP_URL}/playground` HTTP 200을 자동 확인합니다.
- 마지막으로 GitHub 저장소 **Actions** 탭에서 `health`와 `pipeline` 워크플로를 각각 **Run workflow**로 1회 수동 실행해 초기 공지 적재와 크론 정상 동작을 확인합니다.

---

## 7. 선택 연동 (나중에 필요할 때)

- **Langfuse 외부 OTLP 트레이스 수집:** `.env.deploy.local`에 `OTLP_ENDPOINT=https://<host>/api/public/otel/v1/traces`와 `OTLP_AUTH_HEADER=Basic <base64>`를 넣고 `-Step render-env`로 Render에 반영하면 자동 활성화됩니다(미설정 시 비활성).
- **Supabase MCP를 에이전트에 연결하고 싶을 때:** 프로젝트 루트에 `.mcp.json`(`https://mcp.supabase.com/mcp`)을 추가하고 OAuth 로그인(또는 범위 제한 PAT)을 완료하면 이후 세션에서 에이전트가 직접 Supabase SQL/Advisors를 실행할 수 있습니다.
