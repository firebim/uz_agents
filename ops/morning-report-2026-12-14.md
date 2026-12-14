# 1단계 구현 완료 보고 (2026-12-14, T-10~T-17 전원 완료)

- **브랜치:** `night/2026-12-14` (`main` 분기, 미푸시)
- **실행 시각:**
  - 1차 야간 실행: `2026-12-14 00:01 KST` ~ `04:36 KST` (`T-10`~`T-15` 완료, 01:18~03:51 한도 자동 대기·재개 포함, Gemini 주간 29%로 1차 일시 중단)
  - 2차 재개 완료: `2026-12-14 20:45 KST` ~ `21:36 KST` (사용자 지시로 주간 하한 30%→10% 하향, `T-16`·`T-17` 2병렬 실행 및 리뷰 PASS 완료)
- **종료 사유:** `ops/night-run.md` §7-1 완료 조건 달성 — **`T-10`~`T-17` 8/8 전원 `완료 (리뷰 PASS)`**, 병합·최종 회귀 테스트·워크트리 정리 완료.
- **설계·기술 결정 로그:** [docs/decisions/0005-implementation-decisions.md](../docs/decisions/0005-implementation-decisions.md)에 0단계 결정(`D-01`~`D-08`)과 1단계 전체(`T-10`~`T-17`) 기술 트레이드오프·이유·대안을 누적 기록함.

---

## 1. 작업별 결과 표 (`T-10`~`T-17`, 8/8 완료)

| ID | 결과 | 리뷰 회차 | 테스트 결과 (병합 시점) | 한 줄 요약 | 리뷰 파일 |
|---|---|---|---|---|---|
| `T-10` | 완료 (리뷰 PASS) | 1회차 PASS | `pytest` 79 · `ruff` OK · `vitest` 2 · `build` OK | 백엔드·프론트 뼈대, `backend/app/schemas/` SSOT, `contracts.py` 계약 생성기, `.env.example` | [T-10-r1.md](reviews/T-10-r1.md) |
| `T-11` | 완료 (리뷰 PASS) | 1회차 PASS | `pytest` 219 · `ruff` OK | 코어 인프라(`BusinessClock`/`RealClock`, `initData`·관리자 인증, 설정, DB·advisory lock, 비밀 마스킹 로깅, `/health`·`/config`·`/admin/clock`·CORS) | [T-11-r1.md](reviews/T-11-r1.md) |
| `T-12` | 완료 (리뷰 PASS) | 2회차 PASS | `pytest` 417 · `ruff` OK | 순수 규칙 엔진(`rules/` Clock·DB·LLM 무의존, `DT-020-1~66`·`AC-020-1~5`), 프로필·기회·자기신고 API, 2026 리플레이 16건 100% 일치 | [T-12-r1.md](reviews/T-12-r1.md), [T-12-r2.md](reviews/T-12-r2.md) |
| `T-13` | 완료 (리뷰 PASS) | 2회차 PASS | `pytest` 596 · `ruff` OK | 공지 수집·추출·검증 파이프라인(`gov.uz`·`t.me/s`, Qwen 클라이언트·캐시·`recorded`, 인용·날짜·경계 검증 `DT-010-1~32`, `GET /notices/{id}`, `pipeline` CLI), 실제 공지 229236·231352 리플레이 100% 일치 | [T-13-r1.md](reviews/T-13-r1.md), [T-13-r2.md](reviews/T-13-r2.md) |
| `T-14` | 완료 (리뷰 PASS) | 1회차 PASS | `pytest` 725 · `ruff` OK | 봇·알림·캘린더(`Notifier` DM/채널/Log 전환, 선점·멱등 `DT-030-10~26`, 웹훅·`/me/notify`, 문구 `ko`+`uz` 초안·`ru`/`en` 키, `.ics`/`sendDocument`, `remind`·`bot_setup` CLI) | [T-14-r1.md](reviews/T-14-r1.md) |
| `T-15` | 완료 (리뷰 PASS) | 1회차 PASS | `vitest` 82 (9 files) · `build` OK | 텔레그램 미니앱 UI(`TelegramPort`/`RealWebApp`/`MockWebApp` 트리셰이킹 격리, 딥링크, 온보딩·내 기회·공지 상세·캘린더 3단 폴백·내 정보·사기 대응, 43키 다국어, `DT-040-1~40`·`AC-040-1~5`) | [T-15-r1.md](reviews/T-15-r1.md) |
| `T-16` | 완료 (리뷰 PASS) | 2회차 PASS | `pytest` 863 · `ruff` OK · `vitest` 104 · `build` OK | 판단 과정(`/trace`)·대시보드(`/dashboard`)·프리셋 7종·시연 초기화(`/demo/reset`), `[DEMO]` 픽스처 3종(`welding-2027-v1..v3-fabricated`), 관리자 미니앱(`/admin` lazy chunk), `main.py`·`jobs` 전체 통합 배선 및 장면 0~4 E2E | [T-16-r1.md](reviews/T-16-r1.md), [T-16-r2.md](reviews/T-16-r2.md) |
| `T-17` | 완료 (리뷰 PASS) | 2회차 PASS | `pytest` 812 · `ruff` OK · `vitest` 87 · `build` OK | CI 검사(금지 호출 AST/소스·i18n 키·spec ID 추적·워크플로/배포 검증), GitHub Actions(`ci`·`health`·`pipeline`·`remind`), `render.yaml`, `vite.config.ts` `VITE_API_BASE_URL` 빌드 가드 | [T-17-r1.md](reviews/T-17-r1.md), [T-17-r2.md](reviews/T-17-r2.md) |

---

## 2. 최종 전체 회귀 테스트 결과 (메인 체크아웃 `night/2026-12-14`)

- **`uv run --directory backend pytest`:** **863 passed in 32.45s**
  - 코어 spec `010`·`020`·`030`의 모든 DT·AC 및 `050` 전체(DT·AC·REQ) 100% 추적 통과, 미정의 spec ID 참조 **0건**
  - 금지 호출(직접 시계·`openai`·`rules/` 순수성·`window.Telegram`·웹 저장소) 위반 **0건**
  - 실제 공지 229236·231352 추출·판정 리플레이 + 시연 시나리오 장면 0~4(`AC-050-1~5`) E2E 통과
- **`uv run --directory backend ruff check .`:** **All checks passed!**
- **`uv run --directory backend python scripts/contracts.py --check`:** **contracts up to date** (`docs/contracts/` 및 `web/src/types/contracts.ts` 스냅샷 100% 일치)
- **`npm.cmd --prefix web test -- --run`:** **11 test files, 104 passed in 8.88s** (`DT-040-1~40`, `AC-040-1~5`, `AC-000-5`, `REQ-040-24·25`, `REQ-000-27`, `AC-050-4`, `REQ-050-16` 포함)
- **`web run build` (`REQ-000-27` 빌드 가드 검증):**
  - `VITE_API_BASE_URL=https://api.example.com` 설정 시: **`tsc --noEmit && vite build` 성공 (178ms)** (`dist/assets/index-*.js` 317.52 kB, `AdminApp-*.js` 16.49 kB lazy chunk, `MockWebApp` 기본 번들 미포함)
  - `VITE_API_BASE_URL` 미설정 시: **종료 코드 1 실패**, `[config_error] missing required build env: VITE_API_BASE_URL` (변수 이름만 출력)

---

## 3. 사용자 확인·배포 전 체크리스트

1. **브랜치 병합 및 원격 반영:** 현재 모든 구현이 로컬 `night/2026-12-14`에 커밋돼 있으며 `main` 병합과 `git push`는 규칙에 따라 하지 않았습니다. 검토 후 `main` 병합 및 push 진행.
2. **우즈벡어(`uz`) 문구 현지 검수 및 비알선 문구 수동 확인 (`030 REQ-030-6`, `040 REQ-040-26`, `050 §4`):**
   - `backend/app/notify/messages/uz.json`과 `web/src/i18n/uz.json`(사용자 43키 + 관리자 `admin.*` 6키)은 라틴 문자 전용(키릴 0건) 초안입니다. 배포·발표 전 현지 팀원 검수 필요.
3. **`040-miniapp-ui.md` 경미한 스펙 경계 2건 (코드 호환 완료, 추후 스펙 동기화 권장):**
   - `REQ-040-15`(카드 첫 코드 줄) vs `AC-040-1`(229236에서 `already_registered`가 사전순 선행하나 기준값 있는 `validity_too_short` 기대) → 첫 코드에 기준값이 없을 때 기준값 있는 다음 코드 우선 표시.
   - `040 §2.2` L118 `profile.registered` 오기 → `§3.4` 43키 표의 `profile.registered_ym` 연결.
4. **배포 세팅 시 실환경 확인 항목:**
   - Render(`render.yaml`의 `pip install uv && uv sync --frozen --no-dev`), Supabase Postgres(세션 수준 advisory lock 연결 풀러 모드), Cloudflare Pages(`VITE_API_BASE_URL`·필요 시 `VITE_ALLOW_MOCK_WEBAPP`), GitHub Secrets(`API_BASE_URL` 등), 텔레그램 봇 웹훅·메뉴 등록(`python -m app.jobs bot_setup`).
   - `gov.uz` 실제 뉴스 목록 URL·`t.me/s` 셀렉터(`010` Q1) 및 `[DEMO]` `meta.json`의 이주청 영어 뉴스 목록 `source_url`(`050` Q3, 현재 `https://gov.uz/en/migration/news`).
   - 로컬 개발에서 `MockWebApp`을 열 때는 `/config`가 `demo_mode=true`여야 통과하므로 `CLOCK_TODAY` 또는 `/admin/clock`을 설정(`T-15 r1 S3`).

---

## 4. 남은 워크트리·브랜치

- **남은 워크트리:** 없음 (메인 체크아웃 `C:/Users/guszh/uz_agents` 단독)
- **남은 작업 브랜치:** 없음 (`main`, `night/2026-12-14`만 존재; `task/T-10`~`task/T-17` 및 코더 pane 전원 정리 완료)

---

## 5. 사용량 및 한도 기록

- **시작 `agy usage` (`2026-12-14 00:01 KST`):** Gemini 주간 **58%** / 5시간 **90%** (Claude & GPT 100% / 100%)
- **1차 종료 (`2026-12-14 04:35 KST`):** Gemini 주간 **29%** / 5시간 **72%**
- **최종 종료 (`2026-12-14 21:35 KST`):** Gemini 주간 **22%** (`2026-12-18T10:48:23Z` 초기화) / 5시간 **69%** (`2026-12-14T16:43:58Z` 초기화) (Claude & GPT 100% / 100%)
- **Gemini 5시간 한도 자동 대기:** 1회 (`01:18 KST` 잔량 3% → `03:51 KST` 자동 재개)
- **코더(Claude) 한도 도달 횟수:** **1회** (`01:08 KST` Wave 3 `coder-t-14` 커밋 직후 도달 → `03:20 KST` 자동 재개로 `coder-t-13` r1 수정 완료)
