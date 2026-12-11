# 000: 전체 구조

## 메타
| 항목 | 값 |
|---|---|
| ID | 000 |
| 상태 | Draft |
| Intent | [intent.md §4 범위, §5 제약, §6 v4와 달라진 결정](../intent.md) |
| ADR | [ADR-0001](../decisions/0001-tech-stack.md), [ADR-0002](../decisions/0002-direct-bot-privacy-deferred.md), [ADR-0003](../decisions/0003-demo-clock.md), [ADR-0004](../decisions/0004-sdd-format.md) |
| 코드 SSOT | `backend/app/core/`(Clock·인증·설정), `backend/app/schemas/common.py` (구현 후) |
| 의존 | - (010~050이 이 spec을 참조한다) |

## 1. 목적과 범위
- 목적: 기능 spec(010~050)이 함께 쓰는 구성요소, 데이터 흐름, 공통 규칙(Clock·인증·깨우기·CORS·i18n·비밀값·출처 표시)을 한곳에 정한다. 기능 spec은 이 규칙을 다시 쓰지 않고 ID로 참조한다.
- 포함:
  - 구성요소(미니앱·API·봇 웹훅·작업 CLI·DB·cron·LLM)와 그 사이 데이터 흐름
  - `Clock` 주입과 기준일 결정(시연 2027-07-04, 리플레이 2026-10-08)
  - 미니앱 요청 인증(initData), 봇 웹훅 인증, 관리자 API 인증
  - `/health` 깨우기(Render·Supabase), CORS
  - i18n 규칙(uz·ru·ko·en, UI 키 50개 이하)
  - 비밀값·환경변수 관리, 배포 환경, CI 공통 검사
  - `[DEMO]`·`[CACHED]` 출처 표시의 공통 규칙
- 제외:
  - 공지 수집·추출·검증의 세부(010), 판정 결정표(020), 알림 시점·발송·.ics(030), 화면(040), 판단 과정·대시보드·시연 시나리오(050)
  - 개인정보 법 대응([ADR-0002](../decisions/0002-direct-bot-privacy-deferred.md)에서 뒤로 미룸)
  - 접수 대행·선발 개입(intent §4 비범위)

### 1.1 이 spec에서 쓰는 말
- **기준일(business date):** 서비스가 '오늘'로 보는 날짜. 공지 열림·마감, D-day, 효력 만료, 알림 시점 계산에 쓴다. 시연에서는 고정한다. 코드에서는 `BusinessClock`.
- **실제 시각(real time):** 실제 시스템 시각. 인증 만료, 로그, 발송 기록 시각처럼 보안·운영에만 쓴다. 코드에서는 `RealClock`.
- **작업(job):** 정해진 순서로 돌리는 배치. `pipeline`(collect → extract → verify → store → evaluate → notify)과 `remind`(D-7·D-2·마감 변경·만료 90일 전) 둘이다.
- **출처 종류(`source_kind`):** `live`(이번 실행에서 받은 실제 원문), `snapshot`(저장해 둔 실제 원문), `demo_fixture`(실제 공지 형식을 본뜬 가상 공지).

## 2. 동작 규칙
### 2.1 시스템 동작 (EARS)
**Clock** ([constitution](../constitution.md) 6, [ADR-0003](../decisions/0003-demo-clock.md))
- **REQ-000-1** THE SYSTEM SHALL 기준일이 필요한 모든 계산(공지 열림·마감, D-day, 효력 만료, 알림 시점)에서 주입된 `BusinessClock.today()`만 쓴다.
- **REQ-000-2** THE SYSTEM SHALL 기준일을 `Asia/Tashkent` 시간대의 날짜(`date`)로 정하고, 기준일 계산에 시각(시·분)을 쓰지 않는다.
- **REQ-000-3** THE SYSTEM SHALL 인증 만료 검사, 로그 시각, 발송 기록 시각에는 `BusinessClock`이 아니라 따로 주입된 `RealClock`을 쓴다.
- **REQ-000-4** WHEN 관리자가 `PUT /admin/clock`으로 기준일을 정하거나 지우면 THE SYSTEM SHALL 그 값을 DB `app_settings.clock_date`에 저장하고, API와 작업 CLI가 다음 요청·실행부터 DT-000-8~11에 따라 같은 기준일을 읽게 한다.
- **REQ-000-5** WHILE `clock_source`가 `system`이 아니면 THE SYSTEM SHALL 미니앱 모든 화면 상단과 봇 알림 끝에 시연 기준일 표시(i18n 키 `demo.clock_banner`, 기준일 값 포함)를 붙인다.
- **REQ-000-6** THE SYSTEM SHALL 미니앱이 '오늘'을 브라우저 시계로 구하지 않고 `GET /config`의 `today`로 받게 한다.
- **REQ-000-7** IF `backend/app/core/clock.py`·`frontend/src/lib/clock.ts` 밖의 코드가 `date.today()`·`datetime.now()`·`datetime.utcnow()`·`Date.now()`·인자 없는 `new Date()`를 부르면 THEN THE SYSTEM SHALL CI를 실패시킨다.

**인증**
- **REQ-000-8** WHEN 미니앱이 인증이 필요한 API(§3.3 '인증' 열이 `initData`)를 부르면 THE SYSTEM SHALL `Authorization` 헤더를 DT-000-1~7에 따라 검사하고, 사용자 id는 검증을 통과한 initData의 `user.id`에서만 꺼낸다.
- **REQ-000-9** WHEN 텔레그램이 `POST /telegram/webhook`을 부르면 THE SYSTEM SHALL `X-Telegram-Bot-Api-Secret-Token` 헤더를 `TELEGRAM_WEBHOOK_SECRET`과 상수 시간 비교하고, 다르거나 없으면 401로 거절한다(처리 세부는 030).
- **REQ-000-10** WHEN `/admin/*`가 불리면 THE SYSTEM SHALL `X-Admin-Token`이 `ADMIN_TOKEN`과 같거나, DT-000-4·6으로 통과한 initData의 `user.id`가 `ADMIN_TELEGRAM_IDS`에 있을 때만 허용하고, 아니면 403(`admin_forbidden`)을 준다.
- **REQ-000-11** IF `APP_ENV=production`이고 `ALLOW_MOCK_AUTH=true`이면 THEN THE SYSTEM SHALL 시작하지 않고 설정 오류를 로그에 남긴다.

**깨우기·상태** ([ADR-0001](../decisions/0001-tech-stack.md) 스케줄)
- **REQ-000-12** WHEN `GET /health`가 불리면 THE SYSTEM SHALL DB에 실제 쿼리(`SELECT 1`)를 하고 200과 `HealthResponse`(§3.4)를 돌려준다.
- **REQ-000-13** IF `/health`의 DB 쿼리가 실패하거나 5초 안에 끝나지 않으면 THEN THE SYSTEM SHALL 503과 `db: "error"`를 돌려준다.
- **REQ-000-14** THE SYSTEM SHALL GitHub Actions cron으로 14분마다 `GET /health`를 부른다.
- **REQ-000-15** WHEN 미니앱의 API 요청이 10초 안에 응답하지 않으면 THE SYSTEM SHALL "서버를 깨우는 중" 안내(i18n 키 `common.waking`)를 보이고, 90초까지 응답이 없으면 다시 시도 버튼을 보인다.

**CORS**
- **REQ-000-16** THE SYSTEM SHALL `CORS_ORIGINS`에 적힌 출처에만 `Access-Control-Allow-Origin`을 그 출처 그대로 돌려주고, `*`를 쓰지 않는다.

**작업**
- **REQ-000-17** THE SYSTEM SHALL 작업(`pipeline`, `remind`)을 `backend/app/jobs/`의 함수 하나씩으로 두고, GitHub Actions CLI와 `POST /admin/jobs/{job}`이 같은 함수를 부르게 한다.
- **REQ-000-18** WHEN 같은 작업이 같은 입력·같은 기준일로 다시 실행되면 THE SYSTEM SHALL 공지·조건·판정을 중복 저장하지 않고 이미 보낸 알림을 다시 보내지 않는다(발송 멱등 키는 030).
- **REQ-000-19** IF 같은 이름의 작업이 이미 실행 중이면 THEN THE SYSTEM SHALL 새 실행을 시작하지 않고 409(`job_running`)를 준다(CLI는 종료 코드 0으로 건너뛴다).

**i18n**
- **REQ-000-20** THE SYSTEM SHALL 미니앱 UI 문자열을 `frontend/src/i18n/{uz,ru,ko,en}.json`의 키로만 보이고, 화면 코드에 문장을 직접 쓰지 않는다.
- **REQ-000-21** WHEN 사용자가 미니앱을 처음 열면 THE SYSTEM SHALL initData의 `user.language_code`가 `uz`·`ru`·`ko`·`en` 중 하나면 그 언어를, 아니면 `uz`를 고른다. 사용자가 바꾼 언어는 프로필 `lang`에 저장해 미니앱과 봇 알림에 함께 쓴다.
- **REQ-000-22** IF 고른 언어 파일에 키의 값이 없으면 THEN THE SYSTEM SHALL `uz` → `ko` 순서로 값을 찾아 보이고, 둘 다 없으면 키 이름을 보인다.
- **REQ-000-23** IF UI 키가 50개를 넘거나 `uz`·`ko` 파일에 빠진 키가 있으면 THEN THE SYSTEM SHALL CI를 실패시킨다. `ru`·`en`의 빠진 키는 실패시키지 않고 리포트만 한다([tasks.md](../tasks.md) '자르는 순서' 3).
- **REQ-000-24** THE SYSTEM SHALL 우즈벡어를 라틴 문자로만 쓴다.

**비밀값·로그**
- **REQ-000-25** THE SYSTEM SHALL 비밀값(§3.5 '비밀' 열)을 환경변수로만 읽고, 코드·문서·커밋·`docs/contracts/`·API 응답·`VITE_` 빌드 변수에 넣지 않는다.
- **REQ-000-26** THE SYSTEM SHALL 로그에 initData 원문, 봇 토큰, API 키, DB URL, `ADMIN_TOKEN`을 남기지 않는다.
- **REQ-000-27** IF 필수 환경변수(§3.5 '필수' 열)가 없으면 THEN THE SYSTEM SHALL 빠진 변수 이름만 로그에 적고 시작하지 않는다.

**원칙 경계** ([constitution](../constitution.md) 3·4·5·8)
- **REQ-000-28** THE SYSTEM SHALL LLM 호출을 `backend/app/llm/` 한 곳에서만 하고, 입력은 공지 본문(공개 글)으로만 한다. 사용자 프로필·telegram user id·명단 파일 내용을 넣지 않는다.
- **REQ-000-29** THE SYSTEM SHALL 사용자 알림을 `Notifier` 인터페이스로만 보내고, 봇 토큰으로 메시지를 보내는 코드를 `backend/app/notify/` 밖에 두지 않는다.
- **REQ-000-30** THE SYSTEM SHALL 공지를 보여 주거나 알리는 모든 화면·알림에 이주청 원문 링크와 DT-000-12~15의 출처 표시를 붙이고, `live`·`snapshot` 공지의 날짜는 원문에서 해석한 값을 바꾸지 않는다.

### 2.2 결정표
**미니앱 요청 인증** (REQ-000-8). `나이` = `RealClock` 현재 시각 − initData `auth_date`(초). 서명 검사는 텔레그램 공식 Mini App 초기 데이터 검증 절차(`hash` 필드 제외 정렬 문자열, 봇 토큰에서 만든 키로 HMAC-SHA256)를 따른다.

| ID | `Authorization` 헤더 | 서명 | 나이 | `ALLOW_MOCK_AUTH` | 결과 | 이유 코드 |
|---|---|---|---|---|---|---|
| DT-000-1 | 없음 또는 형식 틀림 | - | - | - | 401 | `auth_missing` |
| DT-000-2 | `tma <initData>` | 틀림 | - | - | 401 | `auth_bad_signature` |
| DT-000-3 | `tma <initData>` | 맞음 | 86400 초과 | - | 401 | `auth_expired` |
| DT-000-4 | `tma <initData>` | 맞음 | −60 이상 86400 이하 | - | 허용 | - |
| DT-000-5 | `tma <initData>` | 맞음 | −60 미만(미래) | - | 401 | `auth_clock_skew` |
| DT-000-6 | `mock <user_id>` | - | - | `true` | 허용(mock 사용자) | - |
| DT-000-7 | `mock <user_id>` | - | - | `false`/없음 | 401 | `auth_mock_disabled` |

**기준일 출처** (REQ-000-1·4). 시작할 때와 요청·작업 실행마다 판정한다.

| ID | DB `app_settings.clock_date` | 환경변수 `APP_CLOCK_DATE` | 기준일 | `clock_source` |
|---|---|---|---|---|
| DT-000-8 | 있음 | 상관없음 | DB 값 | `admin` |
| DT-000-9 | 없음 | `YYYY-MM-DD`로 유효 | 환경변수 값 | `env` |
| DT-000-10 | 없음 | 없음 | `RealClock`의 `Asia/Tashkent` 날짜 | `system` |
| DT-000-11 | 없음 | 형식 틀림(예: `2027-7-4`, `2027-02-30`) | 시작 실패 | - (`config_error` 로그) |

**출처 표시** (REQ-000-30, [constitution](../constitution.md) 4·5). 수집·폴백 판단은 010, 이 표는 표시만 정한다.

| ID | `source_kind` | 이번 실행의 원문 받기 | 표시 | 원문 링크 |
|---|---|---|---|---|
| DT-000-12 | `live` | 성공 | 없음 | 공지의 gov.uz·t.me 원문 URL |
| DT-000-13 | `snapshot` | 실패해 스냅샷으로 폴백 | `[CACHED]` + 스냅샷 저장 시각 | 원문 URL |
| DT-000-14 | `snapshot` | 받지 않음(리플레이) | `[CACHED]` + 스냅샷 저장 시각 | 원문 URL |
| DT-000-15 | `demo_fixture` | 받지 않음 | `[DEMO]` | 이주청 뉴스 목록 URL(가상 공지라 개별 원문이 없음) |

## 3. 인터페이스와 데이터 계약
### 3.1 구성요소
| 구성요소 | 위치 | 기술 | 하는 일 | 세부 spec |
|---|---|---|---|---|
| 미니앱 | Cloudflare Pages | React + Vite + TS + Tailwind, 공식 `telegram-web-app.js` 위 자체 래퍼(+`MockWebApp`), react-i18next | 온보딩, 내 기회, 공지 상세, 판단 과정, 대시보드 | 040, 050 |
| API | Render 무료(Frankfurt), 서비스 1개 | FastAPI | 미니앱 API, 관리자 API, `/health`, `/config`, .ics | 000, 020, 040, 050 |
| 봇 웹훅 | API와 같은 Render 서비스 | FastAPI 라우트 + httpx 래퍼 | `/start`, 메뉴 버튼, `Notifier` 발송 | 030 |
| 작업 CLI | GitHub Actions 러너 | Python, `backend` 패키지를 그대로 씀 | `pipeline`, `remind` | 010, 020, 030 |
| DB | Supabase 무료 Postgres(Frankfurt) | SQLModel | 공지·스냅샷·조건·프로필·판정·발송 기록·`app_settings` | 각 spec |
| cron | GitHub Actions schedule | workflow YAML | `/health` 14분마다, `pipeline` 하루 4번, `remind` 하루 1번 | 000 |
| LLM | 연구실 Qwen4-35B | `openai` SDK + `base_url`, 구조화 출력(json_schema) | 공지 조건 추출만 | 010 |

Render 무료는 월 750시간이라 상시 켜는 서비스는 API 1개뿐이다. 봇 웹훅을 같은 서비스에 둔다([ADR-0001](../decisions/0001-tech-stack.md) 결과).

### 3.2 데이터 흐름
```
[gov.uz 이주청 뉴스 · t.me/s/uzmigration]
   │ ① collect ── 원문 스냅샷 저장 (실패 → 저장된 스냅샷, [CACHED])
   ▼
 ② extract (Qwen, 공지 본문만) → ③ verify (evidence_quote 원문 대조, 날짜는 인용구에서 코드로 해석)
   │ 검증 실패 → 저장하되 자동 발송 보류 (010)
   ▼
 DB: notices · conditions ── ④ evaluate (규칙 엔진, BusinessClock) ──▶ DB: eligibility (020)
   ▼
 ⑤ notify (Notifier → TelegramDM) ──▶ 사용자 텔레그램 (030)
 ⑥ remind (매일) ── D-7·D-2·마감 변경·만료 90일 전 ──▶ Notifier (020 시점, 030 발송)

 사용자 ─/start─▶ 봇 웹훅 ─메뉴 버튼─▶ 미니앱(Pages) ─Authorization: tma …─▶ API ─▶ DB
 관리자 ─대시보드 버튼─▶ POST /admin/jobs/{job} ─▶ ①~⑥과 같은 함수 (REQ-000-17)
```
- ①~⑤는 `pipeline` 작업 하나다. `[DEMO]` 공지 투입과 리플레이도 같은 함수에 `demo_fixture`·`snapshot` 입력을 넣어 돌린다(050).
- 판정은 ④의 규칙 엔진만 한다. LLM은 ②에서 조건을 뽑기만 한다([constitution](../constitution.md) 1).

### 3.3 API 목록 (경로·담당만. 요청·응답은 담당 spec이 정한다)
| 메서드·경로 | 인증 | 담당 | 요약 |
|---|---|---|---|
| `GET /health` | 없음 | 000 | DB 쿼리 포함 상태 (REQ-000-12) |
| `GET /config` | 없음 | 000 | 기준일·언어 목록 (`ConfigResponse`) |
| `POST /telegram/webhook` | 웹훅 비밀 (REQ-000-9) | 030 | 텔레그램 업데이트 수신 |
| `GET /me`, `PUT /me/profile` | initData | 020·040 | 내 프로필·만료 월 |
| `GET /opportunities` | initData | 020·040 | 내 기회(판정 결과와 이유) |
| `GET /notices/{id}` | initData | 010·040 | 공지 상세·조건·근거 인용 |
| `GET /notices/{id}/calendar.ics` | 없음 (개인 값을 넣지 않는 공지 공통 파일) | 030 | 마감 캘린더 |
| `GET /admin/dashboard` | 관리자 (REQ-000-10) | 050 | 공지별 해당 인원·도달 수 |
| `POST /admin/jobs/{pipeline\|remind}` | 관리자 | 000·010·030 | 작업 실행 (REQ-000-17·19) |
| `PUT /admin/clock` | 관리자 | 000 | 기준일 설정·해제 (REQ-000-4) |

기능 spec이 경로를 바꾸면 이 표도 같이 고친다. 모든 오류 응답은 `ErrorResponse`를 쓴다.

### 3.4 공통 데이터 계약 (Draft 동안 이 표가 계약)
| 모델 | 필드 | 타입·값 |
|---|---|---|
| `Lang` | - | `"uz"` \| `"ru"` \| `"ko"` \| `"en"` |
| `ClockSource` | - | `"system"` \| `"env"` \| `"admin"` |
| `SourceKind` | - | `"live"` \| `"snapshot"` \| `"demo_fixture"` |
| `ConfigResponse` | `today` | `date` (`YYYY-MM-DD`, 기준일) |
| | `clock_source` | `ClockSource` |
| | `demo_mode` | `bool` |
| | `languages` | `list[Lang]` (순서 고정: uz, ru, ko, en) |
| `HealthResponse` | `status` | `"ok"` \| `"degraded"` |
| | `db` | `"ok"` \| `"error"` |
| | `business_date`, `clock_source` | `date`, `ClockSource` |
| | `version` | `str` (배포한 git 커밋 앞 7자) |
| `ClockSetRequest` | `date` | `date` \| `null` (`null`이면 DB 값을 지움) |
| `ErrorResponse` | `code` | `str` (이 spec과 기능 spec의 이유 코드) |
| | `message_key` | `str` (i18n 키) |

불변식:
- `demo_mode == (clock_source != "system")`.
- `HealthResponse.status == "ok"`이면 `db == "ok"`다.
- 공지를 담는 모든 응답은 `source_kind`와 비어 있지 않은 `source_url`을 갖는다.
- `ConfigResponse`·`HealthResponse`에는 비밀값과 사용자 정보가 없다.

### 3.5 환경변수 (이름만. 값은 Render 환경변수·GitHub Secrets·Cloudflare Pages 설정에 둔다)
| 이름 | 쓰는 곳 | 필수 | 비밀 |
|---|---|---|---|
| `DATABASE_URL` | API, CLI | 예 | 예 |
| `TELEGRAM_BOT_TOKEN` | API, CLI | 예 | 예 |
| `TELEGRAM_WEBHOOK_SECRET` | API | 예 | 예 |
| `QWEN_API_KEY`, `QWEN_BASE_URL` | CLI, API(대시보드 작업 실행) | 예 | 예 |
| `QWEN_MODEL` | CLI, API | 예 | 아니오 |
| `ADMIN_TOKEN` | API, cron | 예 | 예 |
| `ADMIN_TELEGRAM_IDS` | API | 아니오 | 아니오 (사람 id라 저장소에 두지 않음) |
| `APP_ENV` | API, CLI | 예 (`development` \| `production`) | 아니오 |
| `APP_CLOCK_DATE` | API, CLI | 아니오 | 아니오 |
| `ALLOW_MOCK_AUTH` | API | 아니오 (기본 `false`) | 아니오 |
| `CORS_ORIGINS` | API | 예 (쉼표 구분) | 아니오 |
| `MINIAPP_URL` | API(봇 메뉴 버튼) | 예 | 아니오 |
| `API_BASE_URL` | cron(`/health`·작업 호출) | 예 | 아니오 |
| `VITE_API_BASE_URL` | 미니앱 빌드 | 예 | 아니오 (번들에 공개됨) |
| `VITE_ALLOW_MOCK_WEBAPP` | 미니앱 빌드 | 아니오 (기본 `false`) | 아니오 |

### 3.6 저장소 구조와 CI 공통 검사
```
backend/app/{core/(clock, auth, settings), schemas/, api/, jobs/, llm/, notify/, rules/}
backend/tests/
frontend/src/{telegram/, i18n/, lib/clock.ts, pages/}
.github/workflows/{ci, health, pipeline, remind}.yml
```
- CI(`ci.yml`)는 push·PR마다 ruff, pytest, vitest, `docs/contracts/` 스냅샷 비교, spec ID 추적([ADR-0004](../decisions/0004-sdd-format.md)), 금지 호출 검사(REQ-000-7), i18n 키 검사(REQ-000-23)를 돌린다.
- cron 시각(UTC): `health` `*/14 * * * *`, `pipeline` 03·07·11·15시(타슈켄트 08·12·16·20시), `remind` 04시(타슈켄트 09시).

## 4. 예외·폴백·보안 경계

## 5. 수락 기준

## 6. 테스트 매핑

## 7. 열린 질문

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
