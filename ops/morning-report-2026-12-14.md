# 야간 자동 실행 아침 보고 (2026-12-14, 1단계 구현)

- **브랜치:** `night/2026-12-14` (`main` 분기, 미푸시)
- **실행 시각:** `2026-12-14 00:01 KST` ~ `2026-12-14 04:36 KST` (01:18~03:51 구간 5시간 한도 자동 대기 후 재개 포함)
- **종료 사유:** `ops/night-run.md` §7-3 멈춤 조건 도달 — `agy usage` Gemini 주간 잔량 **29%** (`< 30%`). `T-10`~`T-15`(전체 백엔드 코어·수집·추출·규칙·봇·캘린더·미니앱 UI)를 모두 리뷰 PASS로 병합·회귀 검증하고, 남은 `T-16`·`T-17`은 시작하지 않고 깔끔히 마무리함.
- **설계·기술 결정 로그:** [docs/decisions/0005-implementation-decisions.md](../docs/decisions/0005-implementation-decisions.md)에 0단계 결정(`D-01`~`D-08`)과 `T-10`~`T-15` 구현 트레이드오프를 모두 누적 기록함.

---

## 1. 작업별 결과 표

| ID | 결과 | 리뷰 회차 | 테스트 결과 | 한 줄 요약 | 리뷰 파일 |
|---|---|---|---|---|---|
| `T-10` | 완료 (리뷰 PASS) | 1회차 PASS | `pytest` 79 passed · `ruff` OK · `vitest` 2 passed · `web build` OK | 백엔드·프론트 뼈대, `backend/app/schemas/` SSOT, `contracts.py` 계약 생성기, `.env.example` | [T-10-r1.md](reviews/T-10-r1.md) |
| `T-11` | 완료 (리뷰 PASS) | 1회차 PASS | `pytest` 219 passed · `ruff` OK | 코어 인프라(`BusinessClock`/`RealClock`, `initData`·관리자 인증, 설정, DB·advisory lock, 비밀 마스킹 로깅, `/health`·`/config`·`/admin/clock`·CORS) | [T-11-r1.md](reviews/T-11-r1.md) |
| `T-12` | 완료 (리뷰 PASS) | 2회차 PASS | `pytest` 417 passed · `ruff` OK | 순수 규칙 엔진(`rules/` Clock·DB·LLM 무의존, `DT-020-1~66`·`AC-020-1~5`), 프로필·기회·자기신고 API, 2026 리플레이 16건 100% 일치 | [T-12-r1.md](reviews/T-12-r1.md), [T-12-r2.md](reviews/T-12-r2.md) |
| `T-13` | 완료 (리뷰 PASS) | 2회차 PASS | `pytest` 596 passed · `ruff` OK | 공지 수집·추출·검증 파이프라인(`gov.uz`·`t.me/s`, Qwen 클라이언트·캐시·`recorded`, 인용·날짜·경계 검증 `DT-010-1~32`, `GET /notices/{id}`, `pipeline` CLI), 실제 공지 229236·231352 리플레이 100% 일치 | [T-13-r1.md](reviews/T-13-r1.md), [T-13-r2.md](reviews/T-13-r2.md) |
| `T-14` | 완료 (리뷰 PASS) | 1회차 PASS | `pytest` 725 passed · `ruff` OK | 봇·알림·캘린더(`Notifier` DM/채널/Log 전환, 선점·멱등 `DT-030-10~26`, 웹훅·`/me/notify`, 문구 `ko`+`uz` 초안·`ru`/`en` 키, `.ics`/`sendDocument`, `remind`·`bot_setup` CLI) | [T-14-r1.md](reviews/T-14-r1.md) |
| `T-15` | 완료 (리뷰 PASS) | 1회차 PASS | `vitest` 82 passed (9 files) · `web build` OK | 텔레그램 미니앱 UI(`TelegramPort`/`RealWebApp`/`MockWebApp` 트리셰이킹 격리, 딥링크, 온보딩·내 기회·공지 상세·캘린더 3단 폴백·내 정보·사기 대응, 43키 다국어, `DT-040-1~40`·`AC-040-1~5`) | [T-15-r1.md](reviews/T-15-r1.md) |
| `T-16` | 미시작 (`할 일`) | - | - | 판단 과정·대시보드·프리셋·초기화(`050`), `[DEMO]` 픽스처, `main.py`·`jobs` 통합 연결 (의존 `T-13`~`T-15` 모두 해제됨, 주간 한도 도달로 다음 세션 대기) | - |
| `T-17` | 미시작 (`할 일`) | - | - | CI 검사(spec ID 추적·금지 호출·i18n 키·계약 스냅샷) + GitHub Actions(`ci`·`health`·`pipeline`·`remind`) + 배포 설정 (의존 모두 해제됨, 다음 세션 대기) | - |

---

## 2. 최종 전체 회귀 테스트 결과 (메인 체크아웃 `night/2026-12-14`)

- **`uv run --directory backend pytest`:** **725 passed in 15.22s** (실패 0, 코어 spec `010`·`020`·`030`의 모든 DT·AC 커버 + 실제 공지 229236·231352 추출·판정 리플레이 100% 일치)
- **`uv run --directory backend ruff check .`:** **All checks passed!**
- **`uv run --directory backend python scripts/contracts.py --check`:** **contracts up to date** (`docs/contracts/` 및 `web/src/types/contracts.ts` 스냅샷 100% 일치)
- **`npm.cmd --prefix web test -- --run`:** **9 test files, 82 passed in 9.64s** (`DT-040-1~40`, `AC-040-1~5`, `AC-000-5`, `REQ-040-24·25` 포함)
- **`npm.cmd --prefix web run build`:** **`tsc --noEmit && vite build` 성공 (159ms)** (`dist/assets/index-*.js` 314.38 kB, 기본 번들에서 `MockWebApp` 완전 제외 확인)

---

## 3. 사용자 확인 필요 사항 및 구현 중 발견된 스펙·인수인계 메모

### A. 스펙 경계·수동 검수 확인 사항 (`Approved` spec 무수정 유지)
1. **우즈벡어(`uz`) 문구 현지 검수 및 비알선 문구 수동 확인 (`030 REQ-030-6`, `040 REQ-040-26`):**
   - 봇 문구(`backend/app/notify/messages/uz.json`)와 미니앱 문구(`web/src/i18n/uz.json`) 모두 라틴 문자 전용(키릴 0건)·자리표시자 100% 일치 초안으로 작성됨. 발표·배포 전 우즈벡어 현지 팀원 검수 필요.
2. **`040-miniapp-ui.md` 경미한 스펙 경계 2건 (`T-15`에서 무수정 호환 구현, 추후 스펙 동기화 권장):**
   - `REQ-040-15`(카드에 `codes` 첫 코드 줄 표시) vs `AC-040-1`(229236에서 `already_registered`가 `condition_id` 사전순으로 `validity_too_short`보다 앞서지만 `AC-040-1`은 기준값이 있는 `validity_too_short` 줄을 기대): 첫 코드에 기준값이 없을 때 기준값이 있는 다음 코드 줄을 우선 표시하도록 구현(`040 §7 Q4` 범위).
   - `040 §2.2` L118에 `profile.registered`로 적힌 키가 `§3.4` 43키 표에는 `profile.registered_ym`으로 되어 있어, `§3.4` 43키 한도를 지켜 `profile.registered_ym`에 연결함.
3. **로컬 `MockWebApp` 실행 시 시연 시계 필요 (`T-15 r1 S3`):**
   - 운영 보호를 위해 `/config`의 `demo_mode=false`이면 `MockWebApp`이 `Gate`에서 차단됨. 로컬 개발에서 `MockWebApp`을 쓸 때는 `CLOCK_TODAY` 또는 `/admin/clock`으로 시연 시계를 설정해야 함.
4. **실제 사이트 DOM/셀렉터 미검증 (`010` 열린 질문 Q1):**
   - `gov.uz` 뉴스 목록 URL 및 `t.me/s` HTML 셀렉터는 모의 HTML로만 검증함(라이브 외부 호출 금지 규칙 준수). 실제 배포 전 1회 확인 권장.

### B. 다음 세션 `T-16`·`T-17` 착수 시 필수 통합 체크리스트
- **`T-16` 통합 연결 목록 (`T-11`~`T-15` 병렬 충돌 방지로 의도적으로 분리해 둔 배선):**
  1. `backend/app/main.py`: `me`, `opportunities`, `notices`, `telegram`, `calendar`, `admin` 라우터 등록 + DB 기반 `ProfileStore`·`SqlNoticeReader`·`configure_notify_api`·`build_calendar_url` 의존성 연결.
  2. `backend/app/jobs/__init__.py` & `__main__.py`: `JOBS`에 `pipeline`(`make_pipeline_job`)·`remind` 등록 및 CLI 서브커맨드 연결, `pipeline`의 `evaluate`·`notify_intents` 훅 연결.
  3. `backend/app/api/jobs.py` (`T-13 r1 S4` ④): `POST /admin/jobs/pipeline` 응답(202) 전 `resolve_fixture_dir` 심볼릭 링크·존재 여부 검증을 동기 호출해 422 `invalid_request` 반환.
  4. `backend/app/core/auth.py`·`api/deps.py` (`T-11 r1 S3`, `T-14 r1 S5`): `initData`의 `allows_write_to_pm=true` 전역 `REQ-030-8` 반영.
  5. `web/src/i18n/index.ts` (`T-15 r1 S5` ①): `admin.*` 6키 추가 시 `UI_KEYS`에서 `!k.startsWith("admin.")`로 걸러 사용자 43키 계약 유지.
- **`T-17` CI·배포 체크리스트:**
  1. `REQ-000-27` 프로덕션 빌드 시 `VITE_API_BASE_URL` 미설정 실패 검사 활성화.
  2. `test_spec_traceability.py`에서 `030 REQ-030-22` 테스트 위치(`tests/notify/test_config.py`) 포함해 pytest+vitest 전체 spec ID 추적 확인.

---

## 4. 남은 워크트리·브랜치

- **남은 워크트리:** 없음 (메인 체크아웃 `C:/Users/guszh/uz_agents` 단독)
- **남은 작업 브랜치:** 없음 (`main`, `night/2026-12-14`만 존재; `task/T-10`~`task/T-15` 및 코더 pane 전원 정리 완료)

---

## 5. 사용량 및 한도 기록

- **시작 `agy usage` (`2026-12-14 00:01 KST`):** Gemini 주간 **58%** / 5시간 **90%** (Claude & GPT 100% / 100%)
- **종료 `agy usage` (`2026-12-14 04:35 KST`):** Gemini 주간 **29%** (`2026-12-18T10:48:23Z` 초기화) / 5시간 **72%** (`2026-12-13T23:49:18Z` 초기화) (Claude & GPT 100% / 100%)
- **Gemini 5시간 한도 자동 대기:** 1회 (`01:18 KST` 잔량 3% 도달 → `watchdog.sh`가 초기화 시각 + 2분인 `03:51 KST`까지 대기 후 자동 재개)
- **코더(Claude) 한도 도달 횟수:** **1회** (`01:08 KST` `coder-t-14` 최종 커밋 직후 5시간 한도 도달, `coder-t-13` r1 수정 프롬프트가 `03:20 KST` 자동 재개 대기 후 `03:26 KST` 무인 수정·커밋 완료)
