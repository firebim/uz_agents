# ADR-0001: 기술 스택과 무료 배포

- 상태: Accepted (2026-12-12)
- 결정 방식: Claude Opus 5.5 × Gemini 4 Neon xhigh 토론, 사용자 확정

## 맥락
텔레그램 미니앱 + 1:1 봇 + 에이전트 서버를 만든다. 해커톤 중 하루에 코어를 구현할 수 있어야 하고, 타슈켄트 현장 와이파이에 시연이 의존하면 안 된다. 포트폴리오 URL은 오래 살아 있어야 하고 비용은 0이어야 한다. 연구실 서버에는 서비스를 올릴 수 없다.

## 결정
| 항목 | 선택 | 대안 | 이유 |
|---|---|---|---|
| 백엔드 | FastAPI (API·봇 웹훅만) | Node.js + Hono | 파싱·정규식·Pydantic에 강함 |
| 봇 | FastAPI 웹훅 + httpx 얇은 래퍼 + `Notifier` 추상화(TelegramDM / TelegramChannel) | aiogram 3 | 봇은 /start와 단방향 발송뿐 |
| 프론트 | React + Vite + TypeScript + Tailwind(themeParams CSS 변수) + 공식 `telegram-web-app.js` 위 자체 래퍼(Mock 포함) + react-i18next | @telegram-apps/sdk-react + telegram-ui | 쓰는 메서드가 적음. SDK 버전이 자주 바뀌어 생성 코드가 섞일 위험, UI 키트와 Tailwind 충돌 |
| 데이터 계약 | Pydantic v2(`backend/app/schemas/`)가 단일 원본 → OpenAPI → `openapi-typescript`로 TS 타입, `model_json_schema()`로 LLM 추출 스키마 | spec 안 표, 별도 JSON Schema | 한곳에서 파생, CI가 `docs/contracts/` 스냅샷 불일치를 잡음 |
| DB | Supabase 무료 Postgres + SQLModel | Neon 무료 | 사용자 결정. Render 무료엔 영구 디스크가 없음 |
| LLM | 연구실 서빙 Qwen4-35B. OpenAI 호환 API 가정, `openai` SDK + `base_url`, 구조화 출력(json_schema) | Claude API | 키 보유, 비용 없음, 학교 밖에서도 접속됨 |
| 수집·추출 | CLI(`collect` → `extract` → `verify` → DB 저장)를 GitHub Actions cron이 하루 몇 번 실행 | 서버 안 스케줄러 | Render 슬립과 무관, 결과만 DB로 |
| 스케줄 | GitHub Actions cron: ① 14분마다 `/health`(실제 DB 쿼리) ② 수집·추출 ③ `/remind`. 모두 멱등. 시연은 대시보드 버튼으로 같은 작업 실행 | APScheduler | Render(15분 무요청 시 잠듦)와 Supabase(7일 무활동 시 정지)를 함께 깨워 둠 |
| 캘린더 | 백엔드 HTTPS URL의 .ics → `WebApp.downloadFile`(8.0+) → 실패 시 봇 `sendDocument` | `<a download>` | 웹뷰 다운로드 차단 회피 |
| 인증 | initData HMAC + `auth_date` 만료 검사. Mock은 `ALLOW_MOCK_AUTH`일 때만 | — | |
| 배포 | 미니앱 화면 = Cloudflare Pages, API·웹훅 = Render 무료(Frankfurt), DB = Supabase(Frankfurt). 터널은 개발용만 | Railway(유료), 연구실 서버(불가) | 비용 0, 고정 HTTPS, 현장 망과 분리 |
| 도구 | uv + ruff + pytest, pnpm + vitest, 모노레포 | Poetry + npm | |

## 결과
- 비밀값(Qwen 키, 봇 토큰, DB URL)은 GitHub Secrets·Render 환경변수에만 둔다. `.env.example`에는 이름만 적는다.
- 화면(Pages)과 API(Render)의 출처가 달라 CORS 설정이 필요하다.
- Render 무료는 매달 750시간이라 서비스 1개만 상시 켤 수 있다.

## 확인할 것
- 무료 플랜 조건(2026-12 확인): Render 15분 무요청 시 잠듦·깨는 데 약 1분·월 750시간·파일시스템 유실. Supabase 7일 DB 무활동 시 정지(1주 전 메일). 세팅할 때 다시 확인한다.
- gov.uz가 GitHub Actions(미국 IP)에서 열리는지는 아직 모른다(한국에서는 200). 막히면 수집만 다른 곳에서 한다.
- 토론 기록: Gemini conversation `b32b9b3d-d5ea-4315-81fb-8dcd27d94f5b`
