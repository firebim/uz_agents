# 000: 전체 구조

## 메타
| 항목 | 값 |
|---|---|
| ID | 000 |
| 상태 | Approved (2026-12-15) |
| Intent | [intent.md §4 범위, §5 제약, §6 v4와 달라진 결정](../intent.md) |
| ADR | [ADR-0001](../decisions/0001-tech-stack.md), [ADR-0002](../decisions/0002-direct-bot-privacy-deferred.md), [ADR-0003](../decisions/0003-demo-clock.md), [ADR-0004](../decisions/0004-sdd-format.md) |
| 코드 SSOT | `backend/app/core/`(Clock·인증·설정), `backend/app/schemas/common.py` (구현 후) |
| 의존 | - (010~050이 이 spec을 참조한다) |

## 1. 목적과 범위
- 목적: 기능 spec(010~050)이 함께 쓰는 구성요소, 데이터 흐름, 공통 규칙(Clock·인증·깨우기·CORS·i18n·비밀값·출처 표시)을 한곳에 정한다. 기능 spec은 이 규칙을 다시 쓰지 않고 ID로 참조한다.
- 포함: 구성요소(미니앱·API·봇 웹훅·작업 CLI·DB·cron·LLM)와 데이터 흐름, `Clock` 주입과 기준일 결정(시연 2027-07-04, 리플레이 2026-10-08), 미니앱·웹훅·관리자 인증, `/health` 깨우기(Render·Supabase), CORS, i18n(uz·ru·ko·en, UI 키 50개 이하), 환경변수·비밀값, 배포 환경, CI 공통 검사, `[DEMO]`·`[CACHED]` 표시
- 제외:
  - 공지 수집·추출·검증 세부(010), 판정 결정표(020), 알림 시점·발송·.ics(030), 화면(040), 판단 과정·대시보드·시연 시나리오(050)
  - 개인정보 법 대응([ADR-0002](../decisions/0002-direct-bot-privacy-deferred.md)에서 뒤로 미룸), 접수 대행·선발 개입(intent §4 비범위)

### 1.1 이 spec에서 쓰는 말
- **기준일(business date):** 서비스가 '오늘'로 보는 날짜. 공지 열림·마감, D-day, 효력 만료, 알림 시점 계산에 쓴다. 시연에서는 고정한다. 코드에서는 `BusinessClock`.
- **실제 시각(real time):** 실제 시스템 시각. 인증 만료, 로그, 발송·스냅샷 기록 시각처럼 보안·운영에만 쓴다. 코드에서는 `RealClock`.
- **작업(job):** `pipeline`(collect → extract → verify → store → evaluate → notify)과 `remind`(D-7·D-2·마감 변경·만료 90일 전) 둘이다.
- **출처 종류(`source_kind`):** `live`(이번 실행에서 받은 실제 원문), `snapshot`(저장해 둔 실제 원문), `demo_fixture`(실제 공지 형식을 본뜬 가상 공지).

## 2. 동작 규칙
### 2.1 시스템 동작 (EARS)
**Clock** ([constitution](../constitution.md) 6, [ADR-0003](../decisions/0003-demo-clock.md))
- **REQ-000-1** THE SYSTEM SHALL 기준일이 필요한 모든 계산(공지 열림·마감, D-day, 효력 만료, 알림 시점)에서 주입된 `BusinessClock.today()`만 쓴다.
- **REQ-000-2** THE SYSTEM SHALL 기준일을 `Asia/Tashkent` 시간대의 날짜(`date`)로 정하고, 기준일 계산에 시각(시·분)을 쓰지 않는다.
- **REQ-000-3** THE SYSTEM SHALL 인증 만료 검사, 로그 시각, 발송·스냅샷 기록 시각에는 `BusinessClock`이 아니라 따로 주입된 `RealClock`을 쓴다.
- **REQ-000-4** WHEN 관리자가 `PUT /admin/clock`으로 기준일을 정하거나 지우면 THE SYSTEM SHALL 그 값을 DB `app_settings.clock_date`(`DATE NULL`)에 저장하고, API와 작업 CLI가 다음 요청·실행부터 DT-000-8~10에 따라 같은 기준일을 읽게 한다.
- **REQ-000-5** WHILE `clock_source`가 `system`이 아니면 THE SYSTEM SHALL 미니앱 모든 화면 상단에 시연 기준일 표시(UI 키 `demo.clock_banner`, 기준일 값 포함)를, 봇 알림 끝에 030이 정하는 시연 기준일 문구를 붙인다.
- **REQ-000-6** THE SYSTEM SHALL 미니앱이 '오늘'을 브라우저 시계로 구하지 않고 `GET /config`의 `today`로 받게 한다.
- **REQ-000-7** IF `backend/app/`·`web/src/` 안에서 `backend/app/core/clock.py`·`web/src/lib/clock.ts` 밖의 코드가 `date.today()`·`datetime.today()`·`datetime.now()`·`datetime.utcnow()`·`time.time()`·`Date.now()`·인자 없는 `new Date()`를 부르면 THEN THE SYSTEM SHALL CI를 실패시킨다.

**인증**
- **REQ-000-8** WHEN 미니앱이 인증이 필요한 API(§3.3 '인증' 열이 `initData`)를 부르면 THE SYSTEM SHALL `Authorization` 헤더를 DT-000-1~7·16에 따라 검사하고, 사용자 id는 검증을 통과한 initData의 `user.id`에서만 꺼낸다.
- **REQ-000-9** WHEN 텔레그램이 `POST /telegram/webhook`을 부르면 THE SYSTEM SHALL `X-Telegram-Bot-Api-Secret-Token` 헤더를 `TELEGRAM_WEBHOOK_SECRET`과 상수 시간 비교하고, 다르거나 없으면 401(`webhook_unauthorized`)로 거절한다(처리 세부는 030).
- **REQ-000-10** WHEN `/admin/*`가 불리면 THE SYSTEM SHALL `X-Admin-Token`이 `ADMIN_TOKEN`과 같거나(상수 시간 비교), DT-000-4·6으로 통과한 initData의 `user.id`가 `ADMIN_TELEGRAM_IDS`에 있을 때만 허용하고, 아니면 403(`admin_forbidden`)을 준다.
- **REQ-000-11** IF `APP_ENV=production`이고 `ALLOW_MOCK_AUTH=true`이면 THEN THE SYSTEM SHALL 시작하지 않고 설정 오류를 로그에 남긴다.

**깨우기·상태** ([ADR-0001](../decisions/0001-tech-stack.md) 스케줄)
- **REQ-000-12** WHEN `GET /health`가 불리면 THE SYSTEM SHALL DB에 실제 쿼리(`SELECT 1`과 `app_settings` 읽기)를 하고 200과 `HealthResponse`(§3.4)를 돌려준다.
- **REQ-000-13** IF `/health`의 DB 쿼리가 실패하거나 5초 안에 끝나지 않으면 THEN THE SYSTEM SHALL 503과 `status="degraded"`, `db="error"`, `business_date=null`, `clock_source=null`을 돌려준다.
- **REQ-000-14** THE SYSTEM SHALL GitHub Actions cron이 14분마다 HTTP로 `GET {API_BASE_URL}/health`를 부르게 한다.
- **REQ-000-15** WHEN 미니앱의 API 요청이 10초 안에 응답하지 않으면 THE SYSTEM SHALL "서버를 깨우는 중" 안내(UI 키 `common.waking`)를 보이고, 90초까지 응답이 없으면 다시 시도 버튼을 보인다.

**CORS**
- **REQ-000-16** THE SYSTEM SHALL `CORS_ORIGINS`에 적힌 출처에만 `Access-Control-Allow-Origin`을 그 출처 그대로 돌려주고(`*` 금지), 허용 메서드는 `GET`·`PUT`·`POST`·`OPTIONS`, 허용 헤더는 `Authorization`·`Content-Type`으로 한다. `X-Admin-Token`은 서버 간 호출 전용이라 허용 헤더에 넣지 않는다.

**작업**
- **REQ-000-17** THE SYSTEM SHALL 작업(`pipeline`, `remind`)을 `backend/app/jobs/`의 함수 하나씩으로 두고, cron은 GitHub Actions 러너에서 CLI로 그 함수를 직접 실행하며(HTTP 호출 아님), 대시보드는 `POST /admin/jobs/{job}`으로 같은 함수를 실행하게 한다. 단, CLI가 `--allow-demo` 인자 없이 실행됐는데 `demo_mode=true`이면 실행을 건너뛰고 종료 코드 0으로 끝낸다(시연 중 cron 충돌 방지, 050).
- **REQ-000-18** WHEN 같은 작업이 같은 입력·같은 기준일로 다시 실행되면 THE SYSTEM SHALL 공지·조건·판정을 중복 저장하지 않고 이미 보낸 알림을 다시 보내지 않는다(발송 멱등 키는 030).
- **REQ-000-19** IF 같은 이름의 작업이 API나 CLI 어느 쪽에서든 이미 실행 중이면 THEN THE SYSTEM SHALL 새 실행을 시작하지 않고 API는 409(`job_running`), CLI는 종료 코드 0으로 건너뛴다. 잠금은 공유 DB의 세션 수준 advisory lock(`pg_try_advisory_lock`, 작업 이름별 키)으로 잡고 작업 내내 그 연결을 유지해, 프로세스가 비정상 종료돼 연결이 끊기면 잠금이 자동으로 풀리게 한다.

**i18n**
- **REQ-000-20** THE SYSTEM SHALL 미니앱 UI 문자열을 `web/src/i18n/{uz,ru,ko,en}.json`의 키로만 보이고, 화면 코드에 문장을 직접 쓰지 않는다. 봇 알림 문구는 UI 키가 아니며 030이 정한다.
- **REQ-000-21** WHEN 사용자가 미니앱을 처음 열면 THE SYSTEM SHALL initData의 `user.language_code`를 `-` 앞부분만 소문자로 보고(예: `en-US` → `en`) 그것이 `uz`·`ru`·`ko`·`en` 중 하나면 그 언어를, 아니면 `uz`를 고른다. 사용자가 바꾼 언어는 프로필 `lang`에 저장해 미니앱과 봇 알림에 함께 쓴다.
- **REQ-000-22** IF 고른 언어 파일에 키가 없거나 값이 빈 문자열이면 THEN THE SYSTEM SHALL `uz` → `ko` 순서로 값을 찾아 보이고, 둘 다 없으면 키 이름을 보인다.
- **REQ-000-23** IF 네 언어 파일에서 관리자 키(`admin.*`, 050)를 뺀 사용자 미니앱 리프 키 합집합이 50개를 넘거나, `uz`·`ko` 파일에 없거나 빈 키가 있으면 THEN THE SYSTEM SHALL CI를 실패시킨다. `ru`·`en`의 없거나 빈 키는 리포트만 한다([tasks.md](../tasks.md) '자르는 순서' 3).
- **REQ-000-24** IF `uz.json`의 값에 키릴 문자(U+0400~U+04FF)가 있으면 THEN THE SYSTEM SHALL CI를 실패시킨다(우즈벡어는 라틴 문자로만 쓴다).

**환경변수·비밀값·로그**
- **REQ-000-25** THE SYSTEM SHALL 비밀값(§3.5 '비밀' 열이 `예`)을 환경변수로만 읽고, 코드·문서·커밋·`docs/contracts/`·API 응답·`VITE_` 빌드 변수에 넣지 않는다.
- **REQ-000-26** THE SYSTEM SHALL 로그에 §3.5 '비밀' 열이 `예`인 모든 값과 `Authorization`·`X-Admin-Token`·`X-Telegram-Bot-Api-Secret-Token` 헤더 원문을 남기지 않는다.
- **REQ-000-27** IF 구성요소(API·CLI)가 시작할 때 자기 열에서 필수(●)인 환경변수가 없거나 빈 문자열·공백뿐이거나, `APP_ENV`가 `development`·`production`이 아니거나, `CLOCK_TODAY`·`ADMIN_TELEGRAM_IDS`가 §3.5 형식에 맞지 않으면 THEN THE SYSTEM SHALL 문제가 된 변수 이름만 로그에 적고 시작하지 않는다. 미니앱 빌드는 `web` 열의 필수 변수가 없으면 빌드를 실패시킨다.

**원칙 경계** ([constitution](../constitution.md) 3·4·5·8)
- **REQ-000-28** THE SYSTEM SHALL LLM 호출을 `backend/app/llm/` 한 곳에서만 하고(`openai` SDK 직접 사용, `langchain_openai`·`langchain_core.language_models` 금지), 입력은 ① 추출(010) 시 공개 공지 본문, ② 대화 에이전트(060) 시 PII 마스킹된 사용자 대화와 신뢰된 구조화 코드·핸들만으로 한정한다. 원본 식별자·프로필 원본 값·명단 파일·비신뢰 공지 본문 원문(대화 경로)은 넣지 않는다([ADR-0006](../decisions/0006-agent-architecture.md)).
- **REQ-000-29** THE SYSTEM SHALL 사용자 알림을 `Notifier` 인터페이스로만 보내고, 봇 토큰으로 메시지를 보내는 코드를 `backend/app/notify/` 밖에 두지 않는다.
- **REQ-000-30** THE SYSTEM SHALL 공지를 보여 주거나 알리는 모든 화면·알림에 이주청 원문 링크와 DT-000-12~15의 출처 표시를 붙이고, `live`·`snapshot` 공지의 날짜는 원문에서 해석한 값을 바꾸지 않는다.

### 2.2 결정표
**미니앱 요청 인증** (REQ-000-8). 검사 순서는 헤더 형식 → 서명 → 필드 → 나이다. 서명 키는 `secret_key = HMAC-SHA256(key="WebAppData", msg=TELEGRAM_BOT_TOKEN)`, 검증값은 `hex(HMAC-SHA256(key=secret_key, msg=data_check_string))`이고 `hash`와 상수 시간 비교한다(`data_check_string`은 `hash`를 뺀 필드를 키 이름순 `key=value`로 줄바꿈 연결). Login Widget 방식(`SHA256(bot_token)` 키)이 아니다. `나이` = `RealClock` 현재 시각 − `auth_date`(초).

| ID | `Authorization` 헤더 | 서명 | 필드·나이 | `ALLOW_MOCK_AUTH` | 결과 | 이유 코드 |
|---|---|---|---|---|---|---|
| DT-000-1 | 없음, `tma`·`mock` 외 scheme, 또는 `mock` 뒤가 양의 정수가 아님 | - | - | - | 401 | `auth_missing` |
| DT-000-2 | `tma <initData>` | 틀림 또는 `hash` 없음 | - | - | 401 | `auth_bad_signature` |
| DT-000-16 | `tma <initData>` | 맞음 | `auth_date`·`user.id`가 없거나 정수가 아님 | - | 401 | `auth_malformed` |
| DT-000-3 | `tma <initData>` | 맞음 | 나이 86400 초과 | - | 401 | `auth_expired` |
| DT-000-4 | `tma <initData>` | 맞음 | 나이 −60 이상 86400 이하 | - | 허용 | - |
| DT-000-5 | `tma <initData>` | 맞음 | 나이 −60 미만(미래) | - | 401 | `auth_clock_skew` |
| DT-000-6 | `mock <양의 정수>` | - | - | `true` | 허용(mock 사용자) | - |
| DT-000-7 | `mock <양의 정수>` | - | - | `false`/없음 | 401 | `auth_mock_disabled` |

**기준일 출처** (REQ-000-1·4). `CLOCK_TODAY`는 시작할 때 한 번 검사하고(DT-000-11), DB 값은 요청·작업 실행마다 읽는다. `CLOCK_TODAY`가 빈 문자열이거나 공백뿐이면 '없음'이다. DB 열은 `DATE NULL`이라 형식이 틀린 DB 값은 없다.

| ID | 시점 | DB `app_settings.clock_date` | `CLOCK_TODAY` | 기준일 | `clock_source` |
|---|---|---|---|---|---|
| DT-000-11 | 시작 | 상관없음 | 형식 틀림(예: `2027-7-4`, `2027-02-30`) | 시작 실패 | - (`config_error` 로그) |
| DT-000-8 | 요청·실행 | 날짜 | 없음 또는 유효 | DB 값 | `admin` |
| DT-000-9 | 요청·실행 | `NULL` | 유효 `YYYY-MM-DD` | 환경변수 값 | `env` |
| DT-000-10 | 요청·실행 | `NULL` | 없음 | `RealClock`의 `Asia/Tashkent` 날짜 | `system` |

**출처 표시** (REQ-000-30, [constitution](../constitution.md) 4·5). 수집·폴백 판단은 010, 이 표는 표시만 정한다. 스냅샷 저장 시각은 `RealClock`으로 기록하고 `Asia/Tashkent` 기준 `YYYY-MM-DD HH:mm`으로 보인다.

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
| 미니앱 (`web/`) | Cloudflare Pages | React + Vite + TS + Tailwind, 공식 `telegram-web-app.js` 위 자체 래퍼(+`MockWebApp`), react-i18next | 온보딩, 내 기회, 공지 상세, 판단 과정, 대시보드, 공개 Agent Playground(`/playground`) | 040, 050, 060 |
| API (`backend/`) | Render 무료(Frankfurt), 서비스 1개 | FastAPI + LangGraph (`StateGraph`) | 미니앱 API, 관리자 API, 대화 에이전트·Playground API, `/health`, `/config`, .ics | 000, 020, 040, 050, 060 |
| 봇 웹훅 | API와 같은 Render 서비스 | FastAPI 라우트 + httpx 래퍼 | `/start`, 메뉴 버튼, `Notifier` 발송, 자유 대화 비동기 에이전트·캘린더 확인 콜백 | 030, 060 |
| 작업 CLI · Eval CLI | GitHub Actions 러너 / 로컬 | Python, `backend` 패키지를 그대로 씀 | cron의 `pipeline`·`remind` 실행, Eval 하네스(`app.eval`) | 010, 020, 030, 070 |
| DB | Supabase 무료 Postgres(Frankfurt) | SQLModel | 공지·스냅샷·조건·프로필·판정·발송·`app_settings`·잠금·`agent_turns`·`agent_runs`·`agent_steps` | 각 spec |
| cron | GitHub Actions schedule | workflow YAML | `health`: HTTP `GET /health`. `pipeline`·`remind`: 러너에서 CLI 실행 | 000 |
| LLM | 연구실 Qwen4-35B | `openai` SDK + `base_url` (`app/llm/` 단일 경계) | 공지 조건 추출(010), 대화 에이전트 도구 선택·구조화 `commentary`(060) | 010, 060 |

Render 무료는 월 750시간이라 상시 켜는 서비스는 API 1개뿐이고, 봇 웹훅을 같은 서비스에 둔다([ADR-0001](../decisions/0001-tech-stack.md) 결과). `pipeline`·`remind`를 러너에서 직접 돌리면 Render 잠듦과 상관없이 실행된다.

### 3.2 데이터 흐름
```
[gov.uz 이주청 뉴스 · t.me/s/uzmigration]
   │ ① collect ── 원문 스냅샷 저장 (실패 → 저장된 스냅샷, [CACHED])
   ▼
 ② extract (Qwen, 공지 본문만) → ③ verify (evidence_quote 대조, 날짜는 인용구에서 코드로 해석)
   │ 검증 실패 → 저장하되 자동 발송 보류 (010)
   ▼
 DB: notices · conditions ── ④ evaluate (규칙 엔진, BusinessClock) ──▶ DB: eligibility (020)
   ▼
 ⑤ notify (Notifier → TelegramDM) ──▶ 사용자 텔레그램 (030)
 ⑥ remind ── D-7·D-2·마감 변경·만료 90일 전 ──▶ Notifier (020 시점, 030 발송)

 사용자 ─/start─▶ 봇 웹훅 ─메뉴 버튼─▶ 미니앱(Pages) ─Authorization: tma …─▶ API ─▶ DB
 cron ─러너 CLI─▶ ①~⑤ pipeline, ⑥ remind      관리자 ─대시보드─▶ POST /admin/jobs/{job} ─▶ 같은 함수
```
- `[DEMO]` 공지 투입과 리플레이도 같은 `pipeline` 함수에 `demo_fixture`·`snapshot` 입력을 넣어 돌린다(050).
- 판정은 ④의 규칙 엔진만 한다. LLM은 ②에서 조건을 뽑기만 한다([constitution](../constitution.md) 1).

### 3.3 API 목록 (경로·담당만. 요청·응답은 담당 spec이 정한다)
| 메서드·경로 | 인증 | 담당 | 요약 |
|---|---|---|---|
| `GET /health` | 없음 | 000 | DB 쿼리 포함 상태 (REQ-000-12·13) |
| `GET /config` | 없음 | 000 | 기준일·언어 목록 (`ConfigResponse`) |
| `POST /telegram/webhook` | 웹훅 비밀 (REQ-000-9) | 030 | 텔레그램 업데이트 수신 |
| `GET /me`, `PUT /me/profile` | initData | 020·040 | 내 프로필·만료 월 |
| `GET /me/notify` | initData | 030·040 | DM 알림 허용 상태 |
| `GET /opportunities` | initData | 020·040 | 내 기회(판정 결과와 이유) |
| `PUT /me/notices/{id}/self-report` | initData | 020·040 | 명단 포함 자기 신고 |
| `GET /notices/{id}` | initData | 010·040 | 공지 상세·조건·근거 인용·`calendar_url` |
| `GET /notices/{id}/calendar.ics` | 없음 (개인 값을 넣지 않는 공지 공통 파일) | 030 | 마감 캘린더 |
| `POST /me/notices/{id}/calendar/send` | initData | 030·040 | 봇 `sendDocument` `.ics` 발송 |
| `GET /admin/dashboard` | 관리자 (REQ-000-10) | 050 | 공지별 해당 인원·도달 수·`job_runs` |
| `GET /admin/notices/{id}/trace` | 관리자 | 050 | 판단 과정·인용 검증 기록 |
| `POST /admin/jobs/{pipeline\|remind}` | 관리자 | 000 (`JobAccepted`), 010 (`PipelineRunRequest`), 050 (`job_runs`) | 대시보드 작업 실행 (REQ-000-17·19) |
| `PUT /admin/clock` | 관리자 | 000 | 기준일 설정·해제 (REQ-000-4) |
| `POST /admin/demo/reset` | 관리자 | 050 | 시연 데이터 초기화 (`demo_mode` 전용) |
| `POST /agent/chat` | initData | 060 | 인증 사용자 대화 에이전트(동기/JSON, 개발·시연·확장용) |
| `POST /playground/chat` | 없음 (합성 페르소나 전용, IP·전역 일일 예산 제한) | 060 | 공개 Web Agent Playground + 실시간 Trace |
| `GET /admin/agent/traces`, `GET /admin/agent/metrics` | 관리자 (REQ-000-10) | 050·060 | 에이전트 Trace 조회(비식별/`demo`·`playground` 한정) 및 24h 드리프트 지표 |

기능 spec이 경로를 바꾸면 이 표도 같이 고친다. 모든 오류 응답은 `ErrorResponse`를 쓰고, 요청 본문·경로 검증 실패는 모든 경로에서 422(`invalid_request`)다.

### 3.4 공통 데이터 계약 (Draft 동안 이 표가 계약)
| 모델 | 필드 | 타입·값 |
|---|---|---|
| `Lang` / `ClockSource` / `SourceKind` | - | `uz`\|`ru`\|`ko`\|`en` / `system`\|`env`\|`admin` / `live`\|`snapshot`\|`demo_fixture` |
| `ConfigResponse` | `today`, `clock_source`, `demo_mode`, `languages` | `date`(`YYYY-MM-DD`, 기준일), `ClockSource`, `bool`, `list[Lang]`(순서 uz, ru, ko, en) |
| `HealthResponse` | `status`, `db` | `ok`\|`degraded`, `ok`\|`error` |
| | `business_date`, `clock_source` | `date \| null`, `ClockSource \| null` (DB를 못 읽으면 `null`) |
| | `version` | `str` (배포한 git 커밋 앞 7자) |
| `ClockSetRequest` | `date` | `date \| null` (`null`이면 DB 값을 지움) |
| `JobAccepted` | `job`, `run_id` | `pipeline`\|`remind`, `str`. 작업은 응답 뒤 백그라운드에서 돈다 |
| `ErrorResponse` | `code`, `message_key` | `str`(이유 코드), `str`(UI 키) |

000이 직접 담당하는 응답:
- `GET /health` → 200 `HealthResponse` / 503 `HealthResponse`(REQ-000-13).
- `PUT /admin/clock` → 200 `ConfigResponse`(바뀐 기준일) / 422 `invalid_request`(날짜 형식 틀림) / 403 `admin_forbidden`.
- `POST /admin/jobs/{job}` → 202 `JobAccepted` / 404 `job_unknown` / 409 `job_running` / 403 `admin_forbidden`.
- `POST /telegram/webhook` 비밀 불일치 → 401 `webhook_unauthorized`. 미니앱 인증 실패 → 401과 DT-000-1~7·16의 이유 코드.

불변식:
- `demo_mode == (clock_source != "system")`. `HealthResponse.status == "ok"` ⇔ `db == "ok"`, `db == "error"`이면 `business_date`·`clock_source`는 `null`.
- 공지를 담는 모든 응답은 `source_kind`와 비어 있지 않은 `source_url`을 갖는다.
- `ConfigResponse`·`HealthResponse`에는 비밀값과 사용자 정보가 없다.

### 3.5 환경변수 (이름만. 값은 Render 환경변수·GitHub Secrets·Cloudflare Pages 설정에 둔다)
●필수, ○선택, 빈칸은 안 씀. 빈 문자열·공백뿐인 값은 '없음'으로 본다. 저장소 `.env.example`의 이름(`LLM_*`, `CLOCK_TODAY` 등)을 따르고, 표에만 있는 이름은 구현 작업에서 `.env.example`에 이름만 더한다.

| 이름 | API | CLI | cron | web 빌드 | 비밀 | 형식·비고 |
|---|---|---|---|---|---|---|
| `DATABASE_URL` | ● | ● | | | 예 | |
| `TELEGRAM_BOT_TOKEN` | ● | ● | | | 예 | |
| `TELEGRAM_WEBHOOK_SECRET` | ● | ○ | | | 예 | 봇 설정 CLI(`bot_setup`, 030) 필수 |
| `LLM_BASE_URL`, `LLM_API_KEY` | ● | ● | | | 예 | 연구실 Qwen 주소·키 |
| `LLM_MODEL` | ● | ● | | | 아니오 | |
| `ADMIN_TOKEN` | ● | | | | 예 | `X-Admin-Token` 비교값(서버 간 수동 호출용) |
| `ADMIN_TELEGRAM_IDS` | ○ | | | | 예 | 쉼표로 구분한 양의 정수. 없으면 대시보드 관리자 없음 |
| `DEMO_TELEGRAM_IDS` | ○ | | | | 예 | 쉼표로 구분한 양의 정수. 시연 초기화 대상(050) |
| `APP_ENV` | ● | ● | | | 아니오 | `development` \| `production` |
| `CLOCK_TODAY` | ○ | ○ | | | 아니오 | `YYYY-MM-DD` |
| `ALLOW_MOCK_AUTH` | ○ | | | | 아니오 | `true` \| `false`(기본) |
| `CORS_ORIGINS` | ● | | | | 아니오 | 쉼표로 구분한 출처 |
| `MINIAPP_URL` | ● | ● | | | 아니오 | 봇 메뉴 버튼·알림 링크 |
| `API_BASE_URL` | ● | ○ | ● | | 아니오 | `/health` 호출, `.ics` URL·봇 웹훅 등록(030) |
| `NOTIFIER_MODE`, `TELEGRAM_CHANNEL_MAP`, `TELEGRAM_MINIAPP_LINK` | ○ | ○ | | | 아니오 | 발송 모드(`dm`\|`channel`\|`log`)·채널 맵·직접 링크(030) |
| `AGENT_ENABLED` | ○ | | | | 아니오 | `true` \| `false`(기본). 텔레그램 자유 대화 에이전트 켜기(060) |
| `PLAYGROUND_DAILY_LIMIT` | ○ | | | | 아니오 | 1 이상 정수(기본 `300`). 공개 Playground 전역 일일 라이브 상한(060) |
| `TRACE_HMAC_KEY` | ○ | | | | 예 | Trace `session_ref` HMAC 키. 없으면 `ADMIN_TOKEN`에서 도출(060) |
| `TRUSTED_PROXY_HOPS` | ○ | | | | 아니오 | 0 이상 정수(기본 `1`). IP 제한에서 신뢰할 프록시 hop 수(060) |
| `OTLP_ENDPOINT` | ○ | | | | 아니오 | OTLP/HTTP Trace 수신 URL 전체(`http` \| `https`, URL 안의 사용자·비밀번호 금지). 없으면 내보내지 않음(060) |
| `OTLP_AUTH_HEADER` | ○ | | | | 예 | `OTLP_ENDPOINT`로 보낼 `Authorization` 헤더 값 전체(`Basic …` \| `Bearer …`)(060) |
| `VITE_API_BASE_URL` | | | | ● | 아니오 | 번들에 공개됨 |
| `VITE_ALLOW_MOCK_WEBAPP` | | | | ○ | 아니오 | `true` \| `false`(기본) |

*(Phase 2 에이전트·Playground·Trace용 선택 환경변수 `AGENT_ENABLED`, `PLAYGROUND_DAILY_LIMIT`, `TRACE_HMAC_KEY`, `TRUSTED_PROXY_HOPS`, `OTLP_ENDPOINT`, `OTLP_AUTH_HEADER` 등은 [060-agent-chat.md §3.5](060-agent-chat.md)에서 정의하며, 구현 시 이 표와 `render.yaml`·`.env.example`을 함께 갱신한다.)*

### 3.6 저장소 구조와 CI 공통 검사
- 구조: `backend/app/{core,schemas,api,ingest,jobs,llm,notify,rules,agent,eval}/`, `backend/tests/`, `web/src/{telegram,i18n,lib/clock.ts,pages}/`, `fixtures/notices/{real,demo}/`, `fixtures/expected/`, `.github/workflows/{ci,health,pipeline,remind}.yml`. 작업 실행 기록(`job_runs`) 스키마·표시는 050이, 에이전트 대화·추적(`agent_turns`·`agent_runs`·`agent_steps`)은 060이, 평가 하네스(`app/eval/`)는 070이 소유한다.
- CI(`ci.yml`)는 push·PR마다 ruff, pytest(Layer A 스크립트 에이전트 회귀 포함), vitest, `docs/contracts/` 스냅샷 비교, spec ID 추적([ADR-0004](../decisions/0004-sdd-format.md)), 금지 호출 검사(REQ-000-7·28, 사용자 바인딩 도구 `user_id` 인자 금지, web `dangerouslySetInnerHTML` 금지), i18n 키 검사(REQ-000-23·24), 프롬프트↔Golden 8-gram 누수 검사(070)를 돌린다.
- cron 시각(UTC): `health` `*/14 * * * *`, `pipeline` 03·07·11·15시(타슈켄트 08·12·16·20시), `remind` 04시(타슈켄트 09시).

## 4. 예외·폴백·보안 경계
| 실패 | 폴백 | 관련 |
|---|---|---|
| Render 잠듦(15분 무요청, 깨는 데 약 1분) | 14분 `/health` cron, 미니앱 대기 안내 | REQ-000-14·15 |
| Supabase 정지(7일 DB 무활동) | `/health`가 실제 쿼리를 함 | REQ-000-12 |
| GitHub Actions cron 지연·미실행 | 대시보드 버튼으로 같은 작업 실행. 시연은 cron에 기대지 않는다 | REQ-000-17 |
| 작업 프로세스 비정상 종료 | DB 연결이 끊기며 advisory lock 자동 해제, 다음 실행은 멱등 | REQ-000-18·19 |
| gov.uz·텔레그램 미리보기 접속 실패 | 저장된 스냅샷 `[CACHED]` | DT-000-13, 010 |
| Qwen 실패·검증 실패 | 새 공지는 발송 보류, 이전 결과 유지 | 010 |
| `downloadFile` 실패 | 봇 `sendDocument` | 030 |
| 텔레그램 밖에서 미니앱을 엶 | `VITE_ALLOW_MOCK_WEBAPP=true` 빌드면 `MockWebApp`, 아니면 "텔레그램에서 열어 주세요" 안내 | 040 |
| 현장 와이파이 불안정 | 클라우드 상시 배포, 현지 SIM 핫스폿, 녹화 영상 | 050 |

보안 경계:
- 서버는 `initDataUnsafe` 값을 믿지 않는다. 사용자 식별은 검증된 initData의 `user.id`만 쓰고, 경로·본문으로 받은 사용자 id로 남의 프로필을 읽거나 쓰지 않는다.
- LLM으로 가는 것은 공지 본문뿐이다(REQ-000-28). 명단 파일(PDF·엑셀) 링크는 따라가지 않는다(010).
- 미니앱·알림 문구에 선발·접수를 대신하거나 돕는다는 표현을 쓰지 않는다([constitution](../constitution.md) 4). i18n 파일 검토로 확인한다 `[manual]`.
- 개인정보 법 대응은 이번 범위가 아니다. 되돌리는 경로는 `Notifier`를 `TelegramChannel`로 바꾸는 것이다([ADR-0002](../decisions/0002-direct-bot-privacy-deferred.md)).

## 5. 수락 기준
- **AC-000-1** 시연 기준일이 API와 작업에 똑같이 걸린다
  - Given `CLOCK_TODAY`가 없고, 관리자가 `PUT /admin/clock {"date": "2027-07-04"}`를 보내 200을 받았다
  - When 미니앱이 `GET /config`를 부르고, 작업 CLI가 같은 DB로 `pipeline`을 돌린다
  - Then 응답은 `today=2027-07-04`, `clock_source=admin`, `demo_mode=true`이고, 미니앱 상단에 `demo.clock_banner`가 보이며, CLI 실행 기록의 기준일도 2027-07-04다
- **AC-000-2** 기준일을 고정해도 인증은 실제 시각으로 한다
  - Given 기준일이 2027-07-04로 고정돼 있고, 프로필을 등록한 사용자의 initData가 실제 시각 1분 전에 서명됐다
  - When 그 initData로 `GET /me`를 부른다
  - Then 200을 받는다. 같은 initData의 `hash`를 한 글자 바꾸면 401 `auth_bad_signature`를 받는다
- **AC-000-3** `/health`가 DB까지 깨운다
  - Given API가 떠 있다
  - When DB가 정상일 때와 DB 연결을 끊었을 때 각각 `GET /health`를 부른다
  - Then 정상이면 200·`status=ok`·`db=ok`이고 DB 쿼리가 실행된다. 끊겼으면 5초 안에 503·`status=degraded`·`db=error`·`business_date=null`을 받는다
- **AC-000-4** 허용한 출처만 CORS를 받는다
  - Given `CORS_ORIGINS=https://app.example.pages.dev`
  - When `Origin: https://evil.example`과 `Origin: https://app.example.pages.dev`로 각각 `Authorization` 헤더를 묻는 preflight를 보낸다
  - Then 앞의 요청에는 `Access-Control-Allow-Origin`이 없고, 뒤의 요청에는 `https://app.example.pages.dev`와 허용 헤더 `Authorization`이 온다
- **AC-000-5** 빠진 번역은 uz로 대신하고 키 수를 지킨다
  - Given 사용자 언어가 `ru`이고, `ru.json`의 `common.waking` 값이 빈 문자열이고 `uz.json`에는 값이 있다
  - When 미니앱이 `common.waking`을 보인다
  - Then `uz` 값이 보인다. 그리고 리프 키 합집합을 51개로 늘리면 i18n 키 검사가 실패한다

## 6. 테스트 매핑
| ID | 테스트 |
|---|---|
| DT-000-1~7·16 | `backend/tests/core/test_auth.py::test_init_data_auth` (parametrize) |
| DT-000-8~11 | `backend/tests/core/test_clock.py::test_clock_source` (parametrize) |
| DT-000-12~15 | `backend/tests/core/test_source_label.py::test_source_label` (parametrize) |
| AC-000-1 | `backend/tests/api/test_config.py::test_admin_clock_shared_with_jobs`, vitest `AC-000-1 demo clock banner` |
| AC-000-2 | `backend/tests/core/test_auth.py::test_auth_uses_real_clock` |
| AC-000-3 | `backend/tests/api/test_health.py::test_health_db_ok_and_down` |
| AC-000-4 | `backend/tests/api/test_cors.py::test_cors_allowlist` |
| AC-000-5 | vitest `AC-000-5 i18n fallback to uz`, `backend/tests/ci/test_i18n_keys.py::test_key_limit` |
| REQ-000-7·24 | `backend/tests/ci/test_forbidden_calls.py::test_no_direct_now`, `test_i18n_keys.py::test_uz_latin_only` |
| REQ-000-11·19·27 | `backend/tests/core/test_settings.py::test_startup_config_errors`, `backend/tests/jobs/test_job_lock.py::test_lock_shared_and_released` |

## 7. 열린 질문
- [Q1] ADR-0001은 cron 대상을 `/remind`로 적었다. 이 spec은 `remind`를 HTTP가 아니라 러너의 CLI로 직접 돌리게 정했다(REQ-000-17, r1 R3). Render 잠듦과 상관없이 돌기 때문이다. ADR의 `/remind`를 '`remind` 작업'으로 읽어도 되는지 사용자가 확인한다.
- [Q2] initData 허용 나이 86400초(24시간)와 미래 허용 60초는 제안값이다. 텔레그램 문서에 권장값이 있는지, 시연 중 미니앱을 오래 열어 둘 때 문제가 없는지 확인이 필요하다.
- [Q3] 관리자 인증은 두 경로(`ADMIN_TOKEN`, `ADMIN_TELEGRAM_IDS`)로 둔다. 시연 이주청 역할은 050 Q7 제안을 따른다.
- [Q5] `[DEMO]` 원문 링크인 이주청 영어 뉴스 목록 URL은 배포 세팅 시 확인한다.
- [Q6] GitHub Actions schedule 지연·비활성화 조건과 14분 간격의 Render 잠듦 방지 여부는 세팅 때 확인한다.
- [Q7] Supabase 연결 풀러 트랜잭션 모드에서 세션 수준 advisory lock(REQ-000-19) 유지 여부를 세팅 때 확인한다(필요 시 직접·세션 연결 사용).
- [Q8] 우즈벡어 라틴 문자 전용 정책(REQ-000-24)과 키릴 우즈벡어 `language_code`는 현지 팀원이 확인한다.
- [Q9] `pipeline` 하루 4번(타슈켄트 08·12·16·20시)은 제안값이며 운영 중 조정할 수 있다.

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
| 2026-12-12 | Draft | 본문 작성: 구성요소·데이터 흐름, Clock·인증·깨우기·CORS·i18n·비밀값·출처 표시 규칙 (coder(Claude)) | REQ-000-1~30, DT-000-1~15, AC-000-1~5 |
| 2026-12-12 | Draft | r1 리뷰 반영 (coder(Claude)): 환경변수 이름을 `.env.example`(`LLM_*`, `CLOCK_TODAY`)에 맞춤, 프론트 경로 `web/`, 기준일 시작 검사 분리, cron 실행 경로 확정, 000 담당 응답·오류 코드, 작업 잠금, 구성요소별 필수 변수, 인증 경계 DT-000-16 추가 | REQ-000-4·5·7·9·10·12·13·14·16·17·19~24·26·27, DT-000-1·2·8~11·16, AC-000-1~5 |
| 2026-12-13 | Approved | 사용자 결정 7건 반영(010~050 API·환경변수·`ingest/`·`job_runs` 역반영, `demo_mode` cron CLI 자동 스킵, 50키 한도에서 `admin.*` 제외, `[CACHED]` 유지, 용어집 반영) 및 승인 (agy) | REQ-000-17·23, §3.3·3.5·3.6 |
| 2026-12-15 | Approved | ADR-0006 반영: REQ-000-28 LLM 경계 개정(`langchain_openai` 금지·마스킹 대화 허용), 060/070 구성요소·API·CI 검사 목록 추가 및 사용자 승인 (agy) | REQ-000-28, §3.1·3.3·3.5·3.6 |
| 2026-12-15 | Approved | 060 §3.5에서 승인된 선택 API 환경변수 4종(`AGENT_ENABLED`·`PLAYGROUND_DAILY_LIMIT`·`TRACE_HMAC_KEY`·`TRUSTED_PROXY_HOPS`)을 §3.5 표에 동기화, 규칙 변경 없음 (Claude, T-21) | §3.5 |
| 2026-12-22 | Approved | 060 §3.5의 선택 API 환경변수 2종(`OTLP_ENDPOINT`, 비밀 `OTLP_AUTH_HEADER`)을 §3.5 표에 동기화. 사용자 승인 (Claude) | §3.5 |
