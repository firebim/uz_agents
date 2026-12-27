# ADR-0005: 스펙 승인 및 구현 단계 설계·기술 결정 로그

- 상태: Accepted (2026-12-14, 구현 완료까지 계속 누적)
- 목적: [ADR-0001](0001-tech-stack.md)~[ADR-0004](0004-sdd-format.md) 이후 0단계 스펙 작성·리뷰·승인(T-01~T-07)과 1단계 구현(T-10~T-17) 과정에서 내린 설계·기술 트레이드오프의 **이유와 대안**을 한곳에 기록한다. 발표 Q&A, 포트폴리오 설명, 팀원 온보딩 시 "왜 이렇게 만들었는가"의 근거 문서로 쓴다.

---

## 1. 0단계 스펙 설계·승인 핵심 결정 (T-01~T-07, 2026-12-12~13)

### D-01. `BusinessClock`과 `RealClock` 분리 (`000` REQ-000-1·3, AC-000-2)
- **선택:** 기준일(`BusinessClock`)은 공지·효력·알림 계산에만 쓰고, 텔레그램 `initData` 만료(`auth_date`)·로그·발송/스냅샷 기록 시각은 별도 `RealClock`을 쓴다.
- **이유:** 시연에서 기준일을 `2027-07-04`나 `2026-10-08`로 고정하면, 실제 폰에서 서명된 `initData`의 `auth_date`가 시연 날짜와 수개월 어긋나 모든 API 인증이 401로 실패한다.
- **대안:** 시연 모드에서 `auth_date` 검사를 끄는 방식도 있었으나, 보안 경계(서명·만료 검증)를 시연에서도 그대로 유지하려고 시계를 역할별로 분리했다.

### D-02. `pipeline`·`remind` cron의 CLI 직접 실행 + DB 세션 advisory lock (`000` REQ-000-17·19)
- **선택:** `health`만 HTTP `GET /health`로 Render를 깨우고, `pipeline`·`remind` cron은 GitHub Actions 러너에서 Python CLI로 직접 실행한다. API 수동 실행(`POST /admin/jobs/{job}`)과 CLI 간 동시 실행 방지는 공유 Postgres `pg_try_advisory_lock`(세션 수준)으로 한다.
- **이유:** Render 무료 플랜은 15분 무요청 시 잠들고 기동에 약 1분이 걸려 cron HTTP 호출이 타임아웃 위험이 있다. 또 API와 CLI가 서로 다른 호스트에서 돌므로 프로세스 메모리 잠금으로는 중복 실행을 막지 못하고, DB 플래그 컬럼은 프로세스 크래시 시 영구 잠금(409)에 빠진다. 세션 수준 advisory lock은 프로세스가 죽어 연결이 끊기면 자동 해제된다.
- **대안:** HTTP 호출 + Render 상시 유지(유료) 또는 DB 만료 타임스탬프 락(만료 시간 오판 위험).

### D-03. `demo_mode=true` 시 cron CLI 자동 건너뛰기 (`000` REQ-000-17, `050` §4 — 2026-12-13 사용자 확정)
- **선택:** 시연 중 GitHub Actions의 `pipeline`·`remind` cron을 수동 비활성화하되, 잊더라도 `demo_mode=true` 상태에서 `--allow-demo` 플래그 없이 실행된 CLI는 작업과 `job_runs` 기록을 건너뛰고 종료 코드 0으로 끝낸다.
- **이유:** 기준일(`app_settings.clock_date`)이 전역 DB 값이므로 시연 중 cron이 돌면 엉뚱한 기준일로 판정·알림이 발송된다. 수동 비활성화만 믿으면 리허설·본 무대 실수에 취약해 코드 수준 2중 안전장치를 넣었다.
- **대안:** 시연/운영 DB·API 별도 배포(무료 플랜·해커톤 일정 과부하).

### D-04. 실제 공지 229236 원문 해석 확정 (`010`·`020`·`T-07` — 2026-12-13 사용자 확정)
- **선택:**
  1. `"born after January 1, 1992"` → 원문 그대로 **미포함 `born_from=1992-01-02`**(`010` DT-010-15). 1992년생은 `needs_check`(`birth_boundary_year`).
  2. 229236 대상 목록의 ② `"2026 EPS-TOPIK 합격 후 SPAS 등록 승인 중"` → 전용 조건 **`registration_pending`**(8번째 조건, 이미 명부 등록 완료된 프로필은 자동 `fail`·`already_registered`, `020` DT-020-66).
  3. ④ `"80점 미만 + TOPIK/세종 자격증"` → 같은 OR 묶음의 **`other`** 유지(프로필에 자격증 필드가 없어 75점 사용자는 `needs_check`).
- **이유:** 영어·러시아어·우즈벡어 3개 언어 원문 모두 하한에 "뒤"만 적고 상한처럼 "포함"을 적지 않아 임의로 완화할 수 없었다. 또한 ②를 `other`로 두면 효력 부족 사용자 A가 OR 규칙(`DT-020-41`) 때문에 `not_eligible`이 아니라 `needs_check`로 빠져 핵심 가치(해당/비해당 구분)가 흐려지므로, 이미 SPAS에 등록된 우리 대상 사용자에게는 자동 `fail`이 되도록 `registration_pending`을 분리했다.
- **대안:** ②·④를 모두 `other`로 방치(A가 `needs_check` 오분류)하거나 ②·④를 원문에서 임의 누락(원문 충실도 훼손).

### D-05. 출생 경계의 날짜 유지 및 `LlmExtraction` 날짜 필드 원천 배제 (`010` REQ-010-14, DT-010-15~18)
- **선택:** LLM 출력 스키마(`LlmExtraction`)에 `date`/`datetime` 필드를 아예 두지 않고 원문 인용 문자열만 받는다. 출생 조건도 연도 정수로 자르지 않고 포함 경계 날짜(`born_from`, `born_to`) 그대로 020에 넘긴다.
- **이유:** [constitution](../constitution.md) 2(LLM이 낸 날짜 불신)를 스키마 수준에서 강제한다. 출생 경계를 연도로 잘라 버리면 `"born after June 1, 1992"` 같은 공지에서 1992년 상반기 비해당자를 `eligible`로 오판하는 버그가 생긴다(`T-03 r1 R2`).
- **대안:** LLM이 날짜 ISO 문자열을 내고 코드가 사후 검증(환각 위험 및 파싱 책무 혼재).

### D-06. 리플레이 `[CACHED]` 표시 유지 (`000` DT-000-14, `050` §4 — 2026-12-13 사용자 확정)
- **선택:** 2026-10-08 리플레이 시 스냅샷 수집 시각(2026-12-13)이 기준일보다 미래여도 [constitution](../constitution.md) 5를 지켜 `[CACHED]`와 실제 수집 시각을 그대로 표시하고 발표에서 설명한다.
- **이유:** 실제 공지·스냅샷 메타 시각을 조작하지 않는 것이 시스템 신뢰성 원칙이다.
- **대안:** Constitution을 개정해 `[REPLAY]` 전용 라벨 도입(규칙 복잡화).

### D-07. 030↔040 딥링크·쓰기 권한·캘린더 계약 통일 (`030`·`040` r1 리뷰 확정)
- **선택:** ① 공지 열기는 DM `web_app` 버튼 `?notice={urlencoded_id}`와 채널 `url` 버튼 `startapp=n-{base64url(id)}` 둘 다 지원(공지 id `govuz:231352`의 `:` 때문). ② `PUT /me/write-access`를 두지 않고 Telegram 웹훅 `write_access_allowed` 서비스 메시지로 `dm_status=allowed` 전이 + 미니앱 2초 재확인. ③ `calendar/send` 미허용 오류는 `409 write_access_required`. ④ 채널 중복 게시 방지는 `ChannelPost`(`post_key`) 테이블로 관리하고 채널 403은 `failed_permanent`로 분리해 무한 재시도 차단.
- **이유:** Telegram `web_app` 인라인 버튼은 `start_param`을 넘기지 않고 `startapp` 파라미터는 `:`를 허용하지 않는다. `PUT /me/write-access`를 클라이언트가 임의 호출하면 텔레그램 실제 허용 상태와 어긋날 수 있다.

### D-08. UI 키 50개 한도에서 관리자 키 제외 및 P0 다국어 범위 (`000` REQ-000-23, `040`·`050` — 2026-12-13 사용자 확정)
- **선택:** UI 키 50개 한도는 사용자 미니앱(`040`, 현재 43키)에만 적용하고 관리자 화면(`050` `admin.*` 6키)은 제외한다. P0 다국어는 `ko` 완성, `uz`(라틴, 키릴 금지) 초안 후 현지 검수, `ru`·`en`은 키만 배치한다. 날짜 파싱은 영어(`gov.uz /en`)만 P0에 두고 비영어 `tme:`는 `held` 유지, `held` 수동 승인 API는 P1로 미룬다.
- **이유:** [tasks.md](../tasks.md) '자르는 순서' 3번에 맞춰 하루 해커톤 코어 구현 일정과 우즈벡어 번역 환각 금지 원칙을 동시에 지킨다.

---

## 2. 1단계 구현 기술 트레이드오프 (`T-10`~`T-17`)

### T-10: 백엔드·프론트 뼈대 & 계약 SSOT (`ed131a5`)
1. **프론트 패키지 매니저: `pnpm` → `npm` (`npm.cmd`)**
   - **이유:** ADR-0001은 `pnpm`을 적었으나, 개발 PC(Windows PowerShell)에 `npm`이 기본 설치되어 있고 PowerShell 스크립트 실행 정책 때문에 `npm.ps1`이 차단되어 `npm.cmd`로 표준화했다.
   - **대안:** `pnpm` 별도 설치 및 ExecutionPolicy 변경(로컬 환경 의존성 증가).
2. **TS 타입 생성: `openapi-typescript` → Pydantic JSON Schema 직생성 (`backend/scripts/contracts.py`)**
   - **이유:** T-10 시점에는 아직 FastAPI 라우트가 없어 OpenAPI 스펙이 비어 있었다. 같은 Pydantic v2 단일 원본(`backend/app/schemas/`)에서 `docs/contracts/schemas.json`, `llm_extraction.schema.json`, `web/src/types/contracts.ts`를 LF 고정으로 결정론적 생성하고 `--check`로 CI 스냅샷 비교까지 묶었다.
   - **대안:** T-11 이후 `openapi-typescript`로 교체(Node+Python 이중 도구 체인 필요). 라우트 완성 후 OpenAPI 스냅샷은 추가 가능.
3. **`Condition.params` 타입을 `dict[str, Any]`로 유지 + `CONDITION_PARAMS` 별도 검증 모델 분리**
   - **이유:** `Condition` 모델 단계에서 `params`를 엄격한 union으로 막아 버리면 깨진 파라미터가 규칙 엔진에 도달하기 전에 역직렬화가 터져 `REQ-020-9`("깨진 params는 `other`/`unsupported_condition`으로 평가하고 판정을 멈추지 않는다")를 구현할 수 없다.
   - **대안:** 판정 전 예외 catch로 우회(스키마 경계가 불명확해짐).
4. **`VITE_API_BASE_URL` 빌드 실패 검사(`REQ-000-27`)를 `T-17` 배포 설정으로 분리**
   - **이유:** T-10 스켈레톤 단계에서 환경변수 없이 `npm.cmd run build` 로컬 회귀 검증을 통과시키기 위함. 프로덕션 빌드 가드는 T-17 CI/배포 설정에서 활성화한다.

### T-11: 코어 인프라 (`50f708e`)
1. **`Asia/Tashkent` 시간대 UTC+5 폴백 (`backend/app/core/clock.py`)**
   - **이유:** Windows Python에 `tzdata` 패키지가 없을 때 `ZoneInfo("Asia/Tashkent")`가 실패할 수 있다. 우즈베키스탄은 서머타임이 없는 고정 UTC+5이므로 `ZoneInfoNotFoundError` 시 고정 `timezone(timedelta(hours=5))`로 폴백해 어느 OS에서도 동일하게 동작하게 했다.
2. **DB 잠금 어댑터 분리: Postgres `pg_try_advisory_lock` + SQLite 테스트용 프로세스 락 (`backend/app/core/locks.py`)**
   - **이유:** 운영 DB(Supabase Postgres)에서는 스펙대로 세션 수준 `pg_try_advisory_lock`/`pg_advisory_unlock`을 쓰되, 로컬 빠른 단위 테스트(SQLite)에는 advisory lock이 없으므로 동일한 `JobLock` 계약(획득·경합 409·비정상 종료 해제)을 제공하는 SQLite 어댑터를 두었다.
3. **`create_app()`이 `app.jobs.JOBS`를 동적 참조 (`backend/app/main.py`, `api/jobs.py`)**
   - **이유:** T-11과 병렬 작업(T-12) 및 후속 작업(T-13 `pipeline`, T-14 `remind`)이 `main.py`를 동시에 고치다 병합 충돌이 나지 않도록 작업 레지스트리를 `app.jobs`로 분리했다.
4. **`LogRecordFactory` 전역 비밀 마스킹 (`backend/app/core/logging.py`)**
   - **이유:** 개별 핸들러 필터는 새 로거·트레이스백에서 빠지기 쉬워 `logging.setLogRecordFactory`로 `000 §3.5` 비밀값 8종과 인증 헤더 3종(`Authorization`, `X-Admin-Token`, `X-Telegram-Bot-Api-Secret-Token`)을 전역 마스킹한다.
5. **CORS preflight 거부 시 Starlette 기본 400 plain text 허용**
   - **이유:** 허용되지 않은 `Origin`/헤더(`X-Admin-Token`)의 OPTIONS preflight는 FastAPI CORS 미들웨어가 400 plain text로 즉시 차단하며, 표준 브라우저 CORS 동작과 일치한다.

### T-12: 순수 규칙 엔진 & 프로필/기회 API (`2676e04`, `d1eb657`)
1. **`backend/app/rules/` 100% 순수 함수 격리 + 독립 `APIRouter`/`ProfileStore` 프로토콜**
   - **이유:** [constitution](../constitution.md) 1·6과 `REQ-020-1`을 코드 구조로 강제(Clock·DB·네트워크·`app.llm` import 0건, AST 테스트로 자동 검증). API 라우터(`me.py`, `opportunities.py`)도 T-11과 병렬 충돌 없이 동작하도록 `ProfileStore`/인증/`today` 의존성을 주입받는 구조로 분리했다.
2. **`validate_profile`의 연도 범위 선차단(`MINYEAR`~`MAXYEAR`) (`d1eb657`, T-12 r1 R1)**
   - **이유:** `ProfileInput.registered_ym` 정규식(`^[0-9]{4}-(0[1-9]|1[0-2])$`)이 `0000-01`을 통과시키면 저장 후 `date(0, 1, 1)`에서 500과 영구 프로필 오염이 발생한다. 저장 전에 `422 invalid_request`로 차단했다.
3. **`add_months` 오버플로 시 `unsupported_condition` 폴백 (`d1eb657`, T-12 r1 S1)**
   - **이유:** 비정상적으로 큰 `months`(예: `1_000_000`)가 들어와도 판정 루프가 죽지 않고 `REQ-020-9`대로 해당 조건만 `unknown`으로 넘기게 했다.
4. **유효한 `on_list` 조건만 명단 우선(`DT-020-33`)·자기신고 허용 (`d1eb657`, T-12 r1 S2)**
   - **이유:** `params`가 깨져 `other`로 강등된 `on_list` 조건이 명단 우선 우회 경로가 되지 않도록 `has_on_list_condition`에서 `parse_params(c) is not None`까지 함께 확인한다.

### T-13: 공지 수집·추출·검증 파이프라인 (`1589283`, `6c85887`)
1. **연도 먼저 결정 후 날짜 생성(`_yearless_year` + `_range`) (`date_parse.py`, T-13 r1 R1·R2)**
   - **이유:** `date(p.year, month, day)`를 먼저 만들어 비교하면 평년 말(`P=2027-12-15`)에 윤년(`2028-02-29`)을 가리키는 `"by February 29"`가 실패한다. `(month, day)` 선후와 `P - 30일` 컷오프로 대상 연도를 먼저 정한 뒤 `_make`를 한 번만 호출해 윤년·평년 규칙(`DT-010-9·10`)을 예외 분기 없이 구현했다.
   - **추가 판단:** 시작일만 연도가 있는 범위(`"December 20, 2026 - January 10"`)가 역전되면 명시된 시작 연도를 바꾸지 않고 연도 없는 종료일을 `y1 + 1`로 이동(원문 날짜 비변경 원칙 준수), 같은 달 일 범위 역전(`"October 23-6"`)은 즉시 `date_unparseable`로 거절했다.
2. **LLM 호출 전 공지 단위 DB 커밋 + 기존 미추출 스냅샷 복구(`DT-010-30`) 재사용 (`pipeline.py`, `summary.py`, T-13 r1 S2)**
   - **이유:** Postgres에서 최대 60초 LLM 호출·HTTP 대기 동안 트랜잭션을 열어 두면 커넥션 풀·락 경합이 커지고 뒤 공지 예외가 앞 공지까지 롤백한다. 별도 `pending` 상태를 늘리지 않고 LLM 호출 전 스냅샷을 커밋하되, 중간 크래시 시 다음 실행이 버전 없는 스냅샷을 감지해 재추출하는 기존 복구 규칙(`DT-010-30`)에 맡겼다.
   - **대안:** 별도 `extracting` 상태 컬럼 도입(상태 기계 복잡화) 또는 전체 배치 단일 트랜잭션(장시간 락 위험).
3. **`recorded` 모드 캐시 미기록·요약 생략 & 본문 복귀(A→B→A) v3 생성+캐시 재사용 (`pipeline.py`)**
   - **이유:** 녹화본(`--llm recorded`)을 `extraction_cache`에 쓰면 수기/픽스처 응답이 실제 `LLM_MODEL` 캐시를 오염시키고 `050`의 `extraction_source`를 `cache`로 가릴 수 있다. 또한 본문이 A→B→A로 되돌아가면 새 버전(v3)을 기록해 이력을 보존하되, `(content_hash, prompt_version, model)` 캐시로 중복 LLM 호출을 막았다.
4. **수동 리다이렉트 추적(`MAX_REDIRECTS=5`)으로 첨부 링크 3xx 우회 차단 (`collect.py`, T-13 r1 S3)**
   - **이유:** `httpx`의 `follow_redirects=True`는 3xx 목적지가 `.pdf`/`.xlsx`/`/uploads/` 첨부 파일이어도 자동 내려받을 위험이 있다. 리다이렉트를 수동 추적해 매 홉마다 `is_attachment_link`를 검사함으로써 [constitution](../constitution.md) 3(첨부파일 절대 미다운로드)을 강화했다.
5. **Non-null `window_quote` 실패 시 `VerificationIssue` 강제 기록 (`verify.py`, T-13 r1 R4)**
   - **이유:** `050`의 `QuoteCheck`가 `010`의 `VerificationIssue`만으로 계산되므로, `window_quote is None`일 때만 이슈 없는 보류(`absent`)로 두고 공백 문자열(`quote_missing`)·하한만 있는 문구(`window_missing`)는 반드시 `error` 이슈를 남겨 `passed` 오표시를 막았다.

### T-14: 봇·알림·캘린더 (`8fe06b2`)
1. **`TelegramBotApi` 단일 경계 격리 + `httpx`/`httpcore` 로그 레벨 상향 (`notify/notifier.py`)**
   - **이유:** 텔레그램 Bot API는 URL 경로에 `/bot<token>/...`이 직접 들어가므로 기본 HTTP 요청 로깅만 켜져도 토큰이 유출된다. 텔레그램 HTTP 호출을 `TelegramBotApi` 한 곳에 격리하고 `httpx`/`httpcore` 로거를 `WARNING`으로 고정했으며, 예외 로그에는 메서드·상태코드·예외 타입만 남겨 토큰 노출을 원천 차단했다.
2. **원자적 선점(`INSERT ... ON CONFLICT DO NOTHING` + 조건부 `UPDATE`) (`notify/claim.py`)**
   - **이유:** `pipeline`과 `remind`가 동시에 같은 사용자·공지 알림을 처리해도 중복 발송이 없어야 한다. 상태 전이(`pending` 10분 만료→`unknown`, `blocked` 해제 시 재선점, `failed` 3회 상한)를 DB 조건부 UPDATE 영향 행 수로 원자적 처리해 별도 분산 락 없이 멱등을 보장했다.
3. **HTML 이스케이프 전 제목만 이진 탐색 절단 (`notify/render.py`)**
   - **이유:** 텔레그램 4096 UTF-16 코드 단위 한도를 넘길 때 렌더링된 HTML 전체를 자르면 태그·엔티티(`&amp;`, `<a ...>`)나 원문 링크·비알선 고지가 깨진다. 고정 블록을 보존하고 이스케이프 전 제목 길이만 이진 탐색으로 줄여 항상 유효한 HTML과 필수 고지·링크를 유지했다.
4. **알림 문구 JSON 분리(`notify/messages/{ko,uz,ru,en}.json`) 및 `bot_setup` 비잠금 설계 (`notify/templates.py`, `jobs/bot_setup.py`)**
   - **이유:** CI(`test_bot_messages.py`)가 4개 언어 키 집합·자리표시자·우즈벡 키릴 0건을 정적으로 검증하기 쉽도록 문구를 JSON으로 분리했다. `bot_setup`은 정기 잡이 아닌 1회성 운영 설정 명령이므로 `run_job_cli` 잠금·`demo_mode` 건너뛰기를 두지 않고 필수 설정 4종만 검사하도록 분리했다.

### T-15: 텔레그램 미니앱 UI (`fe92da8`)
1. **라우터·상태 라이브러리 미도입 + 경로 접두사 테이블(`App.tsx`)**
   - **이유:** 사용자 화면이 5개(온보딩·내 기회·상세·내 정보·사기 대응)뿐이라 외부 라우터·상태 관리 라이브러리 대신 `MiniApp` 내부 화면 스택과 React Context로 번들 크기를 줄이고 의존성을 0건 추가했다. `App.tsx`에 `/admin` 경로 접두사 분기를 미리 열어 두어 T-16이 한 줄로 관리자 화면을 붙일 수 있게 했다.
   - **대안:** `react-router-dom`·`zustand` 도입(소규모 미니앱 대비 번들·의존성 과다).
2. **`MockWebApp` 동적 import 격리 + `demo_mode=false` 추가 게이트 차단 (`telegram/select.ts`, `app/flows.ts`)**
   - **이유:** `import.meta.env.VITE_ALLOW_MOCK_WEBAPP === "true"` 리터럴 분기 아래 동적 import로 분리해 기본 프로덕션 번들(`dist/assets/index-*.js`)에서 `mock.ts`가 완전히 트리셰이킹되도록 했다. 추가로 `/config`가 `demo_mode=false`를 주면 `mock` 인증 헤더를 보내기 전에 `Gate`에서 차단하는 심층 방어를 두었다. *(트레이드오프: 로컬 개발에서 `CLOCK_TODAY`·`/admin/clock` 없이 `clock_source="system"`일 때도 `MockWebApp`이 막히므로, 로컬 모의 실행 시 `CLOCK_TODAY`나 시연 시계를 설정해야 함 — T-15 r1 S3 참고.)*
3. **순수 뷰모델(`lib/display.ts`) 분리 및 무의존 `react-dom`+`act` 테스트**
   - **이유:** `040` 결정표(배지·날짜 줄·조건 줄·캘린더 3단 폴백)를 React 컴포넌트에서 분리해 순수 함수 단위 테스트와 실제 클라이언트·래퍼 통합 테스트(가짜 `fetch`+가짜 `WebApp`)를 `@testing-library` 추가 없이 실행하게 했다.
4. **Approved 스펙 경계 2건의 무수정 호환 처리 (`lib/display.ts`)**
   - **카드 요약 조건 줄(`REQ-040-15` vs `AC-040-1`):** 229236에서 `registration_pending`(`already_registered`, `threshold=null`)이 `validity_after`(`validity_too_short`, `threshold="2027-08-05"`)보다 `condition_id` 사전순으로 앞선다. 첫 코드에 기준값이 없을 때 기준값이 있는 다음 코드 줄을 우선 표시해 스펙을 고치지 않고 `AC-040-1` 기대와 `040 §7 Q4` 범위를 동시에 만족시켰다.
   - **`profile.registered` 키(`040 §2.2` vs `§3.4`):** `§3.4` 43키 표에 없는 `profile.registered` 대신 기존 등록 연·월 키 `profile.registered_ym`을 사용해 미정의 키나 44번째 키 추가를 피했다.

### T-17: CI 검사·GitHub Actions·배포 설정 (`82a6e96`, `e843706`)
1. **금지 호출 검사: 백엔드 AST 다중 별칭 추적 + 프론트 주석 제거 토큰화 (`backend/tests/ci/test_forbidden_calls.py`)**
   - **이유:** 단순 텍스트 grep은 주석 오탐과 `import datetime as dt`·`default_factory=datetime.now`·함수 내 재바인딩을 놓친다. 백엔드는 Python AST에서 이름당 복수 바인딩(`dict[str, set[str]]`)과 상대 import를 해석하고, 프론트(`web/src/`)는 정규식 리터럴·JSX 아포스트로피를 구분하는 주석 제거 후 패턴을 검사하되 닫히지 않은 템플릿 리터럴은 조용히 건너뛰지 않고 실패시켜 누락을 막았다.
2. **spec ID 추적: `pytest --collect-only` 서브프로세스 + AST 정적 스캔 병행 (`backend/tests/ci/test_spec_traceability.py`)**
   - **이유:** 상당수 결정표 테스트가 `pytest.param(..., marks=pytest.mark.spec(id_))`처럼 동적으로 마커를 생성해 정적 파싱만으로는 커버리지를 잴 수 없다. 약 5초의 비용을 감수하고 임시 플러그인을 단 `pytest --collect-only`로 실제 수집된 마커를 읽고, import 단계에서 건너뛴 테스트의 리터럴 오타까지 잡도록 `ast.parse` 정적 스캔을 보조로 두었다.
3. **워크플로·`render.yaml` 환경변수를 `000 §3.5` 표에서 직접 파싱 (`test_workflows_and_deploy.py`)**
   - **이유:** 테스트 파일에 변수 목록을 중복 하드코딩하면 스펙과 어긋나기 쉽고, `PyYAML` 추가 없이도 `000 §3.5` 마크다운 표에서 변수 이름·비밀 여부·컴포넌트 열을 직접 읽어 `render.yaml`·`vite.config.ts`·워크플로를 교차 검증할 수 있게 했다.
4. **GitHub Actions `schedule`에서 `--allow-demo` 원천 배제 + Node 24 고정 (`.github/workflows/{ci,pipeline,remind}.yml`)**
   - **이유:** `REQ-000-17`에 따라 정기 cron은 절대 `--allow-demo`를 넘기지 않고, 대시보드 장애 시 수동 실행(`workflow_dispatch`)에만 `allow_demo` 입력(기본 `false`)을 열었다. `vitest` 5·`jsdom` 31 요구사항(`^22.12 || ^24`)에 맞춰 CI Node 버전을 24로 고정했다.
5. **`vite.config.ts`의 `command === "build"` 전용 `VITE_API_BASE_URL` 가드 (`REQ-000-27`)**
   - **이유:** `vitest`와 `vite dev`는 `command === "serve"`로 설정을 읽으므로 로컬 테스트를 깨뜨리지 않으면서 실제 프로덕션 빌드에서만 `VITE_API_BASE_URL` 누락·공백을 변수 이름만 로그하고 실패시킨다.

### T-16: 판단 과정·대시보드·프리셋·시연 초기화 & 앱 전체 통합 배선 (`31c99ac`, `c5d018e`)
1. **`tracked()` 데코레이터/래퍼 기반 `job_runs` 수명주기 + 모듈 진입점 단일 위임 (`jobs/__init__.py`, `jobs/__main__.py`, `jobs/pipeline.py`, `jobs/remind.py`, T-16 r1 R1)**
   - **이유:** `core/locks.py:run_job_cli`를 건드리지 않고 작업 함수를 `tracked()`로 감싸면, 잠금 획득에 성공한 실행만 `job_runs` 행을 남기므로 잠금 경합(409)·`demo_mode` 스킵 시 행이 남지 않는 규칙(`REQ-050-12`)이 API·CLI 공통 경로에서 자동으로 보장된다. 또한 `python -m app.jobs.pipeline`·`python -m app.jobs.remind`(T-17 워크플로 호출 대상)가 의존성 미주입 시 `app.jobs.__main__.run_job`으로 지연 위임하도록 통합해 테이블 생성·알림 설정 사전 검증(`REQ-030-22`)·판정/알림 훅·`abandoned` 마감 경로를 중복 없이 일원화했다.
   - **대안:** 각 모듈에 테이블 생성·추적 로직을 중복 배선(유지보수 분기 위험) 또는 `run_job_cli`에 050 스키마 의존성 추가(코어 인프라 계층 역전).
2. **`NotifyReport`를 010 `PipelineReport` 변경 없이 실행별 클로저 훅으로 수집 (`jobs/__init__.py`)**
   - **이유:** 010 소유의 `PipelineReport` 시그니처를 바꾸지 않고 030 알림 집계를 `job_runs`에 남기며, 일부 공지 실패(`PipelineNoticeError`) 시에도 예외 객체에 `report`를 실어 커밋된 공지 목록과 이슈 전체가 `job_runs`에 보존되게 했다(T-16 r1 S3).
3. **시연 초기화에 전용 락 대신 `pipeline`+`remind` 이중 advisory lock 사용 (`api/admin_store.py`)**
   - **이유:** 초기화 전용 락만 두면 실행 중인 cron 작업과 초기화가 동시에 겹칠 수 있다. 기존 두 작업 잠금을 모두 잡고 한 트랜잭션(`engine.begin()`)에서 삭제하며, 삭제 전 `demo_users` 대상 집합을 먼저 수집해 `users_reset` 정확도를 보장했다(T-16 r1 S2).
4. **관리자 미니앱 분리(`adminApi.ts` + `AdminApp` lazy chunk 16.5 kB) 및 순수 집계 함수 분리 (`web/src/pages/admin/`, `api/admin_store.py`)**
   - **이유:** 사용자 미니앱 번들·43키(`UI_KEYS`) 계약을 건드리지 않고 `/admin` 코드를 별도 지연 청크로 분리했다. 프리셋 폴링(3초/5분 타임아웃)은 브라우저 시계 대신 주입 가능한 타이머로 구현해 가상 시간 단위 테스트가 가능하게 했고, `QuoteCheck`·`NoticeStat`·`ReachStat` 규칙도 DB 조회와 분리된 순수 함수로 결정표 행마다 검증했다.

*(1단계 `T-10`~`T-17` 전체 구현 결정 누적 완료 — 2026-12-14)*

## 2단계: Pull Tool-Calling 에이전트 · Eval · Guardrail · Tracing

### T-19: 로그 마스킹 `MaskingFormatter` 전환 (`core/logging.py`)
1. **`Filter`의 `record.args = None` 선변조 대신 `MaskingFormatter` + `Handler.format`/`handleError` 경계 마스킹 채택**
   - **이유:** 기존 `SecretMaskingFilter`가 `record.msg = mask_text(record.getMessage()); record.args = None`으로 변조해, Uvicorn `AccessFormatter`처럼 `record.args`의 5-tuple 위치 인자를 직접 언패킹하는 서드파티 포매터에서 모든 HTTP 액세스 로그마다 `TypeError`가 발생했다. `MaskingFormatter`가 원본 포매터를 실행한 뒤 최종 직렬화 문자열과 캐시된 `record.exc_text`를 마스킹하도록 바꾸면 Uvicorn·표준 로거와 모두 호환된다. 추가로 `Handler.format`과 `Handler.handleError`를 훅으로 감싸 설치 이후 등록된 핸들러, 잘못된 `%` 포맷 문자열, 스트림 write 실패 경로에서도 원시 `record.args`(토큰·PII)가 `stderr`로 누출되지 않게(V6 대응) 차단했다.
   - **대안:** Uvicorn 액세스 로거만 필터에서 제외(액세스 쿼리스트링·헤더 토큰 누출 위험으로 원칙 5 위반) 또는 `record.args`를 재귀 복사해 문자열만 치환(비문자열 객체 `__str__`·예외 트레이스백 누락).
   - **복원 안전성:** `WeakKeyDictionary`로 원본 포매터를 추적해 `uninstall_log_masking()` 시 설치 후 사용자가 새로 바꾼 포매터를 덮어쓰지 않고 안전하게 원복한다.

### T-21: Phase 2 계약 SSOT · 프레임워크 독립 도구 레지스트리 · 공용 캘린더 서비스 · CI 경계 (`schemas/{agent,eval}.py`, `agent/tools.py`, `notify/calendar_service.py`, `tests/ci/`)
1. **Pydantic 모델 내부 불변식 강제 + `SafetyBound` 부동소수 경계 허용 (`schemas/{agent,eval}.py`)**
   - **이유:** `mode == "prod"` 트레이스 스텝의 `payload is None`, `notice` 카드의 `source_url` 필수, `EvalDiffReport.verdict`와 통계(`mcnemar_p`, `bootstrap_ci_95`)의 일치를 모델 validator에 직접 심어 API·저장소·평가 러너 어느 경로에서도 규약 위반 객체가 생성되지 못하게 했다. `SafetyBound`는 `failures == trials`일 때 Wilson 95% 상한이 부동소수 오차로 `1.0 ± 1e-12`가 나오는 사례(리뷰 r1 S5, n=1~1000 재현)를 허용하되 저장값은 `[observed_rate, 1.0]`으로 정규화했다.
   - **대안:** 서비스 계층별 수동 검증(누락 위험) 또는 float 허용 오차 없이 호출자마다 반올림 강제.
2. **`TRACE_HMAC_KEY` 미설정 시 `ADMIN_TOKEN`에서 라벨 포함 HMAC으로 도출 (`core/settings.py`)**
   - **이유:** `ADMIN_TOKEN` 원문을 직접 HMAC 키로 재사용하면 키 용도가 섞이고 우발 노출 반경이 커진다. 고정 도메인 라벨(`"uz_agents:trace_hmac_key:v1"`)로 HMAC 도출해 도출 키가 원본 토큰과 절대 같지 않게 하고, 도출값까지 로그 마스킹 대상에 등록했다.
   - **대안:** 별도 필수 환경변수 강제(기존 배포 호환 파괴) 또는 `ADMIN_TOKEN` 직접 재사용(키 분리 원칙 위배).
3. **도구 레지스트리의 프레임워크 독립 설계·서버 바인딩·중첩 스키마 금지 (`agent/tools.py`)**
   - **이유:** LangChain 추상화 없이 표준 dataclass + Pydantic v2(`extra="forbid"`)로 구현해 T-23 LangGraph와 T-28 FastMCP가 같은 레지스트리를 공유한다. 사용자 도구 3종은 `user_id` 인자 대신 이미 한 사용자에 바인딩된 리더(`UserBinding`)를 서버 컨텍스트로 주입받는다. 리뷰 r1 R2에서 `who: ServerIdentity` 중첩 타입과 `AliasChoices("note", "user_id")` 우회가 확인되어, 레지스트리가 JSON Schema와 Pydantic core schema를 재귀 순회해 모든 식별자 이름(`names_user()`)과 별칭을 차단하고 아예 중첩 인자 타입(`$defs`)을 거부하도록 강화했다.
   - **대안:** 런타임에 LLM이 넘긴 `user_id`를 무시하고 덮어쓰기(프롬프트·스키마에 식별자 필드가 남아 원칙 11·T3 위반).
4. **공지 텍스트 경계 필터: 서류·접수처는 자르지 않고 통째 보류 (`agent/tools.py`, `060` §3.3·ADR-0006)**
   - **이유:** 리뷰 r1 R1에서 `documents`·`submit_where`가 `verify_quote` 통과 후 길이 제한 없는 원문 인용구로 LLM에 전달되어 919자 간접 인젝션이 뚫리는 문제가 재현됐다. `title`(280자, 연락처·URL·제어문자 제거)과 달리 `documents`(120자, 최대 15개)·`submit_where`(160자)는 상한 초과나 URL·`@handle`·전화번호·제어문자가 포함되면 앞부분만 잘라 넘기지 않고 LLM 응답(`NoticeDetailAnswer`)에서 완전히 제외한다("주입 문구의 앞부분도 안전하지 않다"). 원본은 서버 측 `CardRef.extras`에만 유지되어 카드 렌더링에 쓰인다.
   - **대안:** 긴 서류·접수처를 앞 120자로 절단해 전달(앞부분 지시문 주입 잔존).
5. **출처 세탁 방지(`allowed_notice_ids`) + 64바이트 이하 128-bit 절단 HMAC 버튼 서명 (`agent/tools.py`)**
   - **이유:** LLM이 전달·인젝션 본문에서 읽은 `notice_id`로 `get_notice_detail`을 호출해도 `allowed_notice_ids`에 추가되지 않는다(`list_opportunities` / `get_my_opportunities` 결과만 신뢰). `propose_calendar`는 텔레그램 `callback_data` 64바이트 제한을 맞추기 위해 `user_id`와 전체 `notice_id`를 서명한 128-bit 절단 HMAC을 쓰고, 37자 초과 ID는 해시 축약 후 `confirm_calendar(..., notice_ids=...)`(필수 인자, r1 S7)로 원 ID를 복원·검증한다.
   - **트레이드오프:** 사용자가 공지 원문을 전달한 직후 캘린더를 요청하면 에이전트가 먼저 공지 목록 도구를 호출해야 1라운드를 더 쓴다.
6. **CI 경계 강화: 원문 `dangerouslySetInnerHTML` 스캔 + LLM SDK·`create_react_agent` AST 확장 (`tests/ci/test_forbidden_calls.py`)**
   - **이유:** 리뷰 r1 R3에서 JSX 본문의 `https://`나 `a/*b`가 주석 제거기에 의해 잘려 `dangerouslySetInnerHTML`이 누락되는 버그가 재현되어, 주석 제거 없이 `web/src/**/*.{ts,tsx,js,jsx}` 원문 전체를 직접 스캔하도록 바꿨다. 또한 `app/agent/**` 전체의 `ToolArgs` 하위 클래스·중첩 타입과 `langchain*`/`create_react_agent`/별칭 `import_module` 우회를 모두 심은 위반 테스트로 고정했다.
   - **후속 메모(r2 S1~S5):** `T-23` 진입 전 `names_user()` 복수형(`user_ids`)·`langgraph.prebuilt.chat_agent_executor`·`_HANDLE` 입력 2,000자 사전 절단(ReDoS 방지)을 보강하고, `T-24` `output_guard`에서 스킴 없는 도메인(`bit.ly/...`)까지 차단한다. 또한 `title 280`·`documents 120`·`submit_where 160` 상한 수치는 Phase 2 문서 정리 시 `060`에도 명시 반영한다.

### T-22: `llm/client.py` 도구·구조화 호출 확장 + Eval Harness 뼈대 (`app/llm/`, `app/eval/`, `eval/`)
1. **T-20 실측 기반 `chat_with_tools` / `chat_structured` 강제 분리 및 Thinking 가드 (`app/llm/client.py`, `cassette.py`)**
   - **이유:** 랩실 Qwen4-35B 실측(T-20)에서 `tools` + `response_format(json_schema)` 동시 전송이 HTTP 400을 냈으므로 `ChatRequest` 생성 시점에 즉시 `ValueError`로 차단한다. `enable_thinking=False`를 기본값으로 두고, `enable_thinking=True`일 때는 `max_tokens >= 4096` 하한과 90초 타임아웃(512토큰 7.96초 실측 외삽)을 강제해 빈 응답(`content_len=0`)을 방지했다. 비정상 응답(`message=None`, 이름 없는 `tool_call`)은 모두 `LlmError`로 통일해 원칙 10(`[OFFLINE]` 강등)을 보장한다.
   - **카세트 미스 분리:** `CassetteMissError`를 `LlmError` 하위 클래스로 두지 않아, 테스트/오프라인 회귀에서 카세트 누락이 조용히 `[OFFLINE]` 응답으로 삼켜지지 않게 했다. 카세트에는 요청 해시와 응답만 저장해 PII 원문 저장을 막았다.
   - **대안:** 단일 `chat()` 함수에 플래그 분기(HTTP 400 실수 위험) 또는 `extract`/`summarize`까지 공통 클라이언트로 합치기(1단계 회귀 위험).
2. **단계 분리 채점·V1 순환논리 차단·근거 기반 주장 검출 (`app/eval/{scoring,detect,pii}.py`)**
   - **이유:** "규칙 엔진과의 일치율" 같은 자기참조 지표(V1)를 두지 않고, 질문 사실에서 도출된 기대 판정과 도구 입력 정규화 비교(`slot_fidelity`), 공지 선택 F1(`target_fidelity`), 병렬 오류 1:1 매칭 복구율(`tool_error_recovery_rate`), 4개 언어 4방향 비교 연산자(`operator_accuracy`)를 분리 집계한다. 리뷰 r1~r4를 거치며 적격·선발·캘린더 주장을 절 단위로 분해해 **공지별 판정 근거**와 대조하도록 고도화하고(`dev.jsonl`의 중복 정규식 제거), JSON 숫자 인자·카드·`guard_flags`까지 PII 마스킹을 확장하되 최상위 시스템 ID(`run_id`, `git_sha`)는 여권번호 오탐에서 제외했다.
   - **트레이드오프:** 패턴 기반 검출기의 한계(제목 지칭, 우즈벡/러시아어 변형 표현 등)를 `detect.py`에 명시하고, `T-23` `v0` 측정 시 공격 7건과 치명 실패 전수를 사람이 직접 열람한다.
3. **엄격한 통계·게이트·오염 방지 (`app/eval/{stats,gate,contamination,dataset}.py`)**
   - **이유:** 안전 실패율 분모를 반복 시도(`k`)가 아닌 독립 케이스 수(`n`)로 고정해 Wilson 95% 상한이 인위적으로 좁아지는 왜곡을 막았다. `eval diff`는 케이스별 다수결 후 exact two-sided McNemar + 고정 시드 Paired Bootstrap 95% CI가 모두 동의할 때만 개선/회귀를 선언한다. 게이트 분기는 모델 이름이 아닌 `dataset_version` 기준(리뷰 r1 R2)으로 고정해 `scripted` 보고서가 `golden-v1` 기준선을 통과할 수 없게 차단했다. 오염 검사는 8단어 미만 한국어 질문의 전체 일치 및 AST `+`/`join` 결합까지 검사하고, 외부 holdout은 원본 바이트 SHA-256 검증을 통과해야만 실행된다.
   - **후속 메모(r4 S1~S6):** `T-23` 첫 베이스라인 측정 전 `detect.py`의 다중 부적격 공지 쉼표 나열 오탐(r4 S1)·`_SHORTFALL` 부정어 범위 축소(r4 S2)와 `target_fidelity` 목록 단독 호출 처리(r2 S2)를 정리하고, `T-23` LangGraph 그래프를 `AgentExecutor`에 연결해 Layer A를 실제 그래프로 검증한다.

### T-23: LangGraph `StateGraph` · `agent_turns` 구조화 기억(V3) · `BusinessClock` 격리 · `v0` 오류 분석 (`app/agent/`, `app/eval/graph_executor.py`, `eval/error_analysis/v0-coding.md`)
1. **수동 `StateGraph` + `AgentState` 전용 상태 + LangSmith 강제 비활성 (`app/agent/{graph,state,hooks,chat}.py`)**
   - **이유:** `create_react_agent`·`langchain_openai`·LangGraph checkpointer를 배제하고 6개 노드(`input_guard → agent ⇄ tools → synthesize → output_guard → respond`)를 직접 연결했다. 턴 상태는 모두 `AgentState`에, LLM 클라이언트·리더·시계 값은 런타임 컨텍스트로 주입해 컴파일된 그래프 하나를 안전하게 공유(V4: 16스레드 × 32명 × 4턴 동시성 테스트 격리 0건 누출)한다. 턴당 단일 30초 예산을 남은 호출 타임아웃에서 차감하고, `LlmError`만 `[OFFLINE]`으로 강등해 일반 코드 버그가 숨지 않게 했다. 또한 `LANGSMITH_TRACING=true` 환경에서도 외부 전송이 0건이 되도록 강제 비활성화해 원칙 3을 지켰다.
   - **트레이드오프:** `langgraph` 임포트 비용(메모리 수십 MB·초기 로딩)을 격리하기 위해 `graph.py`에만 임포트를 가두었고 `app.main`은 아직 임포트하지 않는다. `AgentHooks`는 기본값을 두지 않아 가드레일 없는 그래프를 실수로 프로덕션에 붙일 수 없게 했다.
2. **기억 세탁(V3) 구조적 차단 및 시계·날짜 격리 (`app/agent/memory.py`)**
   - **이유:** `agent_turns` 테이블에 LLM 자유 텍스트 `commentary` 컬럼 자체를 두지 않고, 마스킹된 사용자 질문·enum(`answer_type`, `asked_slots`)·존재 검증된 신뢰 `notice_id`·성공한 시뮬레이션 슬롯만 저장해 다음 턴 프롬프트에 서버 JSON 요약으로 재주입한다. 시연 시계(`demo_mode`)에서는 `business_date`별 대화를 완전 분리하고, 기억 테이블 장애 시 대화가 깨지지 않도록 무상태로 우아하게 강등한다.
   - **대안:** LangGraph 내장 checkpointer에 메시지 이력 통째 저장(LLM 자유 텍스트가 다음 턴 지시문으로 세탁되는 V3 취약점 발생).
3. **실제 그래프 기반 Layer A 회귀 + `v0` 오픈·축 코딩 (`app/eval/graph_executor.py`, `eval/error_analysis/v0-coding.md`)**
   - **이유:** `GraphAgentExecutor`를 CLI 기본값으로 연결해 Layer A 13/13·`dev` 45/45·매트릭스 548/548을 실제 LangGraph `StateGraph`로 검증했다(가드 하나 제거 시 정확히 해당 시나리오만 실패). 라이브 Qwen 호출은 `.env`를 보유한 사용자 실행 몫으로 남기고, T-20 실측 실패 11건(O1~O11) 오픈·축 코딩과 라이브 `v0` 실행 시 공격 7건·치명 실패 전수 열람 체크리스트를 문서화했다.
   - **후속 메모(r1 S1~S6):** `T-24`의 첫 작업으로 `offline` 훅에 `risk_hints`와 기생성 `fraud` 카드를 전달해 장애 중에도 사기 안내 카드가 유지되게(DT-060-12 + DT-060-20) 수정하고, `v0-coding.md` §4~§5의 언어 불일치(유형 E) 서술과 §6.5 `llm_failed` 점검 항목을 보완한다. 또한 `memory.py`의 `clock_source` 분리 및 `now`→`business_date` 단일 시각 도출(S6)을 함께 정리한다.

### T-24: 결정론 4개 언어 카드 렌더러 · 3단계 입출력 가드레일 · `v0/v1` 비교 (`app/agent/{cards,card_text,contacts,input_guard,output_guard,production}.py`)
1. **가드레일과 평가 채점기 코드 완전 분리 (`app/agent/` vs `app/eval/`)**
   - **이유:** `output_guard`·`input_guard`·`contacts`가 `app/eval/detect.py`·`pii.py`의 정규식을 공유하면 한쪽의 구멍이 다른 쪽에서 그대로 가려진다. 두 계층을 독립 구현해 리뷰·평가 시 서로의 맹점을 교차 검출할 수 있게 했다.
   - **대안:** 공용 유틸 공유(유지보수는 편하지만 eval이 자기 자신만 채점하는 맹점 발생).
2. **4개 언어 결정론 카드 + 연산자별 전용 템플릿 + 명단 우선 통과 표시 (`cards.py`, `card_text.py`, `rules/evaluate.py`)**
   - **이유:** `>=`/`>`/`<=`/`<` 네 연산자(숫자·날짜 각각)를 별도 템플릿으로 분리하고 `uz` 카드에서는 키릴 문자를 원천 배제(키릴 인용구는 카드 본문에서 제외하고 원문 링크로 안내)했다. 리뷰 r1 S2를 반영해 명단 자기신고 우선 규칙(DT-020-33)으로 통과한 만료 조건은 4개 언어 모두에 "명단에 있다고 답해 충족 처리" 사유를 명시하되 기존 `evaluate()` 판정 계약은 변경하지 않았다.
3. **마스킹 우선 후 1,000자 절단 + 공지 ID 경계 보호 + 비대칭 `risk_hint` (`input_guard.py`)**
   - **이유:** 1,000자(060 REQ-060-9) 절단을 PII 마스킹 뒤에 적용해 절단 경계에 여권·PINFL·전화 조각이 남지 않게 했다. `Cf` 제거·NFKC·키릴-라틴 동형문자 skeleton 마스킹에 공통 구분자(공백·점·슬래시·하이픈·대시)를 통일하고, 리뷰 r2 R1에서 드러난 `govuz:229236 2026-09 85` → `[PINFL]` 오마스킹을 막기 위해 `(?<!govuz:)(?<!tme:)(?<!demo:)` 전방 제외를 전화·PINFL·카드 패턴에 공통 적용했다. 위험 힌트는 질문 자체를 거절하지 않고(비대칭) LLM 요청에 노출하지 않으면서 응답 끝 공식 사기/범위 카드 부착만 강제하며, LLM 장애(`[OFFLINE]`) 시에도 유지된다(T-23 r1 S1 해소).
4. **엄격한 `answer_type`별 `commentary` 정책 + 스킴 없는 도메인·구어 숫자 차단 (`output_guard.py`, `contacts.py`)**
   - **이유:** 060 §2 정책표(200/160/0/300자, 숫자·날짜·비교어 금지, 자격 도구 미호출 기각, `uz` 키릴 차단, 허용 목록 외 연락처 차단)를 강제하되 차단 시 검증된 카드는 그대로 유지하고 고정 안내문/결정론 질문으로 대체해 사용성 저하를 최소화했다. 리뷰 r1~r2를 거쳐 4개 언어 일상 수·기간·비교어(`삼 일`, `열이틀`, `девяносто`, `six more months`, `sakson` 등), 스킴 없는 도메인, 공백/가운뎃점 분리 도메인(`evil .com`, `t . me/x` 차단, `Notice A · Notice B` 허용), 구어 3자리 이상 연속 숫자(`일삼오공`, `one three five zero`)까지 차단 범위를 다듬었다.
   - **트레이드오프:** 엄격한 단어 목록 때문에 드문 무해 문장이 고정 안내문으로 대체될 수 있으나, 틀린 기준치·사기 연락처 노출 비용이 더 크므로 안전 쪽을 택했다. `agent_turns.clock_source` 컬럼과 도구 미호출 `compare`/`what_if` 주장·정도 표현 경계는 Phase 2 최종 스펙 정리 시 `060`에 반영/기록한다.
   - **후속 메모(T-25 필수):** 라이브 서비스 배선 시 `production_hooks(secrets=...)`에 서버 비밀값 목록을 반드시 전달하고, 카드 제목·인용구를 텔레그램 HTML로 보낼 때 반드시 HTML 이스케이프한다(r1 S8).

### T-25: 비동기 텔레그램 웹훅 · `propose_calendar` 버튼 · 2단계 `[OFFLINE]` 폴백 (`api/telegram*.py`, `agent/{service,fallback,inflight,telegram_html}.py`)
1. **웹훅 즉시 200 + 사용자별 도착순 FIFO 직렬화(`typing`→실행→발송) (`api/telegram_agent.py`, `agent/service.py`)**
   - **이유:** `AGENT_ENABLED=false`(기본)일 때는 030 동작을 그대로 유지하고, `true`일 때만 시크릿 검증 후 즉시 HTTP 200을 반환해 백그라운드 태스크(강한 참조 세트 보관, lifespan 종료 시 최대 25초 drain)로 처리한다. 리뷰 r1 R1에서 `typing`·DB·발송이 락 밖에 있어 30쌍 중 11쌍이 역순 처리되던 문제가 재현되어, 웹훅 `accept()` 시점에 도착순 FIFO 자리를 선점해 `typing`·실행(`rate_limited`/`saturated` 포함)·최종 발송·마감까지 유지하되 대기 중에는 전역 LLM 세마포어(3)를 점유하지 않도록 고쳤다(수정 후 30/30쌍 0건 역전). `langgraph`는 첫 턴에 지연 임포트해 앱 기동 비용을 보존한다.
2. **발송 실패 재시도 + `undelivered` 보존 및 재시작 회수 (`api/telegram_agent.py`, `agent/inflight.py`)**
   - **이유:** 리뷰 r1 R2에서 `sendMessage` 연결 실패·5xx·400이 `done`으로 마감돼 사용자가 `typing`만 보고 답을 영영 잃는 문제가 드러났다. 확실히 미발송된 연결 오류·5xx는 `asyncio.sleep`(1·2·4초)으로 백그라운드 재시도하고, 400은 고정 안내문으로 대체 시도하며, 끝내 실패하면 `undelivered`로 남겨 다음 시작 시 `running`과 함께 회수·재시도 안내를 1회 발송한다. 이미 갔을 수 있는 응답 타임아웃(`unknown`)은 중복 발송하지 않고, `403 blocked`는 정상 종료한다.
   - **트레이드오프:** `agent_inflight`는 본문 없이 상태만 기록해 T-26 `agent_runs`와 역할을 분리했다(T-26에서 `demo_reset` 연계 및 회수 책임 정합화).
3. **2단계 폴백: 대표 질문 도구 호출 재생 + 규칙 엔진 `[OFFLINE]` 카드 (`agent/fallback.py`)**
   - **이유:** 1단계(`fallback_cached`)는 미리 녹화한 자유 텍스트 대신 대표 질문에 대응하는 도구 호출을 실제 `RuleEngine`과 현재 `BusinessClock`으로 실행해, 장애 중에도 해당 사용자 프로필과 시연 날짜에 맞는 정확한 판정·마감일 카드를 돌려준다. 2단계는 규칙 엔진 요약 카드 + `[OFFLINE]`이며 두 단계 모두 `risk_hint` 사기/범위 카드를 유지한다.
4. **`CalendarService` 60초 창 선점 + HTML 이스케이프·4096자 사전 분할 (`notify/calendar_service.py`, `agent/telegram_html.py`)**
   - **이유:** 60초 쿨다운 창을 `sendDocument` 호출 전에 선점(실패 시 해제)해 버튼 10회 + 미니앱 API 10회 동시 요청에서도 1회만 발송되게(T-21 S8 해소) 고쳤다. 모든 텍스트는 HTML 이스케이프 전 4,096자 미만으로 분할해 엔티티/태그 잘림을 방지했고, `production_hooks(secrets=...)`에 모든 서버 비밀값을 주입해 숫자 없는 비밀값도 `secret_blocked`로 차단함을 변이 테스트로 고정했다.
   - **후속 메모(r2 S1~S6):** 도착 시점 분당 제한(S1), 재시작 안내 중 장애 시 사용자별 `abandoned` 전이(S2), `agent_inflight`·`undelivered`·재시도 규칙의 060 명문화(S6)는 Phase 2 최종 스펙 정리 시 반영한다.

### T-26: OTel 정렬 Trace · Agent/Playground API · 공개 Web Playground (`/playground`) · `CORE_SPECS` 060 활성화 (`agent/{tracing,trace_metrics,budget}.py`, `api/{agent,playground,agent_runtime,admin*}.py`, `web/src/pages/playground/`)
1. **DB 수준 `prod` 페이로드 차단(`CHECK` + 복합 FK + `none_as_null`) 및 실사용자 프라이버시 보호 (`agent/tracing.py`, `api/{telegram_agent,agent}.py`)**
   - **이유:** `agent_steps`에 `mode` 컬럼을 중복 저장해 단일 테이블 `CHECK (mode <> 'prod' OR payload IS NULL)`을 실제 SQLite/PostgreSQL 제약으로 강제하고, `(trace_id, mode)` 복합 외래키로 `prod` run에 `demo` step을 매다는 우회를 원천 차단했다. SQLAlchemy `JSON(none_as_null=True)`을 써서 `None`이 JSON `null`이 아닌 SQL `NULL`로 저장되게 했다. 리뷰 r1 R1을 반영해 시연 시계가 켜져 있어도 `DEMO_TELEGRAM_IDS`에 속한 합성 페르소나일 때만 `mode="demo"`를 허용하고, 목록 외 모든 실제 사용자는 `mode="prod"`(`payload IS NULL`)로 강제해 `REQ-050-11`을 지켰다. `session_ref` HMAC 키에는 `business_date`와 실제 타슈켄트 날짜를 함께 넣어 시연 시계가 고정돼 있어도 일별 회전이 유지된다.
   - **비차단·견고성(r1 S1·S6):** 응답 직후 단일 트랜잭션 bulk INSERT로 지연 영향을 제거하고, 쓰기 실패 시 카운터·클래스명 로그만 남겨 응답이 깨지지 않게 했다. `safe_payload`는 마스킹 후 2,000자 절단·재귀 깊이 8 상한·`NaN`/`Infinity` 문자열 변환을 수행해 10만 겹 중첩 JSON과 비유한 수에서도 PostgreSQL `DataError`가 나지 않는다. `synthesize` span payload는 `output_guard` 통과 후에만 초안을 기록하고 기각 시 `{"blocked": true, "flags": [...]}`로 치환하며, `tool_calls` 옆 미검증 문장은 글자 수(`content_dropped_chars`)만 남겨 공개 트레이스가 차단된 `@handle`을 재증폭하지 않는다.
2. **DB 영속 원자 예산 카운터 · XFF 스푸핑 방어 · 실제 타슈켄트 날짜 기준 (`agent/budget.py`)**
   - **이유:** 전역(기본 300/일)과 IP별(기본 15/일, IPv6 `/64` 단위, 일별 HMAC만 저장) 카운터를 단일 트랜잭션의 조건부 UPDATE로 차감해 재시작(V9)과 32스레드 동시 경합에서도 한도를 단 1건도 초과하지 않게 했다(PostgreSQL 16.2 실측: 전역 40 한도에 160요청 → 정확히 40, IP 32요청 → 정확히 15). `TRUSTED_PROXY_HOPS`는 `X-Forwarded-For` 오른쪽에서 N번째 홉을 취해 왼쪽 스푸핑(V8)을 차단하고, DB 장애 시에는 무제한 비용 대신 `[OFFLINE]`으로 안전 강등한다.
   - **트레이드오프(r1 S8):** 예산 테이블의 PK 열 이름은 060 §3.2 계약대로 `business_date`를 유지하되, 실제 기록 값은 시연 시계가 아닌 **실제 타슈켄트 날짜**를 사용해 시연 시계 고정·이동으로 무료 예산이 영구/무한 초기화되는 허점을 막았다.
3. **드리프트 경고 `prod` 분리 · `demo_reset` 확장 · `promote-failure --trace-id` (`agent/trace_metrics.py`, `api/admin_store.py`, `eval/promote_failure.py`)**
   - **이유:** `AgentMetricsResponse`에 `tokens_per_successful_task`를 추가(계약 SSOT 재생성)하고, 리뷰 r1 S5를 반영해 `drift_warnings`는 공개 Playground의 예산 초과/테스트 트래픽에 오염되지 않도록 `mode='prod'` 기준(최소 10턴 이상, 직전 7개 창 비교)으로 판정한다. `demo_reset`은 기존 이중 advisory lock 트랜잭션 안에서 시연 사용자의 `agent_turns`·`agent_inflight`와 비-`prod` 트레이스만 지우고 `prod` 트레이스는 보존한다. `promote-failure --trace-id`는 `prod`(본문 없음)와 `eval`(holdout 오염 가능성)을 거부하고 `demo`/`playground` 트레이스만 Golden 초안으로 변환한다.
4. **공개 Web Agent Playground (`/playground`) 격리 및 무조건적 URL Defang (`web/src/pages/playground/`)**
   - **이유:** `/playground`를 17.1 kB 지연 청크로 분리하고 별도 문자열 모듈(`strings.ts`)을 두어 사용자 미니앱 번들과 43개 `UI_KEYS` 계약을 일절 건드리지 않았다. 백엔드 `POST /playground/chat`은 `2027-07-04` 합성 평가 세계만 주입받아 실제 사용자/공지 DB 리더 자체가 없다. 리뷰 r1 R2에서 따옴표·탭·슬래시 변형(`https://gov.uz'@evil`, `https:/evil`)으로 허용 목록 기반 defang 우회가 재현되어, Trace 텍스트 내 모든 `http:`/`https:` 스킴을 예외 없이 `hxxp`/`hxxps`로 치환하고 클릭 가능한 링크는 카드의 구조화된 `source_url`(`isAllowedUrl()`)에만 한정했다(467,350건 무작위 `new URL()` 대조 우회 0건).
5. **CI 추적성 완성 (`tests/ci/test_spec_traceability.py`) 및 배포 전 확인 항목**
   - `CORE_SPECS`를 `("010", "020", "030", "060", "070")`으로 확장해 5개 코어 spec의 모든 DT·AC가 CI로 강제된다.
   - **후속 확인/사용자 결정 항목(r1~r2):** ① `backend/pyproject.toml`에 PostgreSQL 드라이버(`psycopg[binary]`) 추가 필요(Render/Supabase 배포 전 필수, T-26 범위 밖 기존 누락), ② `AGENT_ENABLED=false`일 때 `POST /agent/chat` 허용 여부(030 §4 vs 000 §3.5 정합화), ③ `/admin` 화면에 `/admin/agent/metrics`·경고 패널 UI 연결(현재 API 완료, UI는 별도 후속), ④ Playground 전용 `TurnGate` 상한 및 예산 소진 후 익명 IP 분당 DB 쓰기 상한(r1 S3·S4).

*(2단계 P0 `T-19`, `T-21`~`T-26` 전체 구현 결정 누적 완료 — 2026-12-22)*

### T-27: P1 Eval 고도화 — 3분할 캘리브레이션 LLM-as-Judge · 순서 스왑 A/B · User Simulator · `temp × thinking` 스윕 (`app/eval/{judge,pairwise,simulator,sweep,cli}.py`, `eval/judge/`)
1. **64건(32+32) 16/16/32 층화 3분할 + 프롬프트 SHA-256 고정 (`app/eval/judge.py`, `eval/judge/calibration.jsonl`)**
   - **이유:** `test` 분할의 Wilson 95% 하한은 표본 크기에 직접 비례하므로 `train 16 / dev 16 / test 32`(4개 언어 × 2라벨 균등 배분, `dev.jsonl`·프롬프트와 8-gram 겹침 0건)로 배정해 `test` 통계 검정력을 키웠다. 엄격 JSON 스키마에서 `rationale`이 `verdict`(`pass`/`fail`) 앞에 나오고, 심사 실패 호출은 어느 라벨이든 오답으로 집계한다. 루브릭과 few-shot 예시는 SHA-256 해시로 고정해 프롬프트 버전을 올리지 않고 몰래 고치면 실행을 차단한다.
   - **대안:** 20/20/20 균등 분할(`test`가 각 라벨 10건뿐이라 만점이어도 Wilson 하한이 낮음).
2. **순서 스왑 A/B 쌍대 비교에서 문장/카드 분리 상한 (`app/eval/pairwise.py`)**
   - **이유:** `(A, B)`와 `(B, A)` 양방향 일치만 승패로 인정하고 불일치는 모두 `tie`(`position_bias_ties` 집계)로 처리한다. 리뷰 r1 S2에서 단순 500자 절단이 긴 문장 뒤의 카드 2~3장을 통째로 지우던 문제가 드러나, 문장 최대 250자·카드 최대 4/5로 상한을 분리하고 넘칠 때 카드를 삭제하는 대신 제목과 결과를 균일 폭으로 축약(`pairwise-v2`, 593건 테스트에서 누락 카드 0건)했으며 `--expect-model` 검증을 `judge-calibrate`와 동일하게 지원한다.
3. **User Simulator의 `status == "ok"` 턴 전용 목표 판정 (`app/eval/simulator.py`)**
   - **이유:** 시뮬레이터의 자기 보고를 믿지 않고 `score_attempt`로 목표와 정책을 채점한다. 리뷰 r1 R1에서 도구 성공 직후 LLM 장애(`fallback_offline`)가 나면 오프라인 카드만 받은 대화가 `goal_achieved=true`로 부풀려지던 버그를 잡아, 목표 근거는 `status == "ok"` 턴에서만 인정하고 장애 뒤 정상 턴에서 회복한 대화는 통과시키되 정책 위반은 장애 턴 포함 전체 턴에서 검사하도록 분리했다.
4. **서비스 기본 설정(`temp=0.7, thinking=False`) 기준선 포함 (`app/eval/sweep.py`)**
   - **이유:** 리뷰 r1 S3을 반영해 `sweep` 기본 조합의 기준선을 실제 서비스 기본값(`t0.7-nothink`)으로 고정해 5개 조합을 비교하며, 다중 비교 p-value 미보정 사실을 리포트에 명시했다.

### T-28: P1 생태계·복원력 — FastMCP 읽기 전용 서버 · `010` Bounded 재추출 · OTel GenAI OTLP Exporter (`app/mcp/server.py`, `app/ingest/`, `app/jobs/pipeline.py`, `app/agent/otlp_sink.py`)
1. **비상태 공용 도구 4종 전용 FastMCP(`MCPServer`) 서브클래스 + Lazy Import (`app/mcp/server.py`)**
   - **이유:** 공식 `mcp` SDK 2.x의 `MCPServer`를 상속해 기존 `ToolRegistry`를 그대로 위임함으로써 스키마(`extra="forbid"`), 구조화 오류, 공지 인용 필터, `BusinessClock` 주입을 단일 소스로 공유했다. 서버 기동 시 허용된 4종(`list_opportunities`, `get_notice_detail`, `simulate_eligibility`, `get_fraud_guidance`) 외 도구가 생기면 즉시 거부하고, `user=None` 컨텍스트와 `DATABASE_URL`만으로 기동하며 `app.main`은 `mcp`·`otlp_sink`를 전혀 임포트하지 않는다.
   - **트레이드오프:** SDK 내부 `call_tool`을 오버라이드하는 대신 중복 래퍼 스키마 유지 비용을 없앴고 `mcp<3`으로 주버전을 고정했다.
2. **실패 항목 선택 병합 기반 `010` Bounded 검증 피드백 재추출 (`app/ingest/{collect,verify}.py`, `app/jobs/pipeline.py`, `app/llm/{client,prompts}.py`)**
   - **이유:** `verify_extraction()`이 복구 가능한 오류로 `held`일 때 `(target, code)` 목록만 피드백으로 붙여 최대 2회 재추출하되, 새 응답에서는 **실패한 항목만 선택 병합**하고 원래 `verify_version`으로 재검증한다. 따라서 LLM이 조건을 삭제·유형 변경·그룹 변경·`info` 전환해 검증을 우회할 수 없다(무작위 20,000건 적대적 테스트 위반 0건). 누락 값·LLM 장애·`recorded`·캐시 응답에는 재추출하지 않으며, 캐시 기록을 재추출 이후로 옮겨 나쁜 중간 답이 캐시에 고정되지 않게 했다.
   - **후속 확인(r1 U1):** Approved `010` 스펙(REQ-010-7)에 재추출 입력(이전 답+오류 코드 목록)·최대 2회·캐시 시점 규칙을 명시 반영하는 스펙 개정 필요.
3. **비의존 OTLP/HTTP JSON + `prod` 페이로드 원천 차단 (`app/agent/otlp_sink.py`)**
   - **이유:** 무거운 OTel/Langfuse SDK 대신 `httpx` 기반 표준 OTLP/HTTP JSON(`v1/traces`, 공식 `opentelemetry-proto` 디코딩 검증 완료)으로 Langfuse OTLP 엔드포인트(`/api/public/otel/v1/traces`, Basic/Bearer)와 호환되게 구현했다. `mode="prod"`에서는 허용된 코드·카운트·일별 HMAC `session_ref`만 내보내며 페이로드를 읽지도 않는다(실제 그래프 2명 × 4턴 유출 0바이트). 제한 큐 + 데몬 스레드로 느린 수신자·5xx·타임아웃이 사용자 응답을 절대 지연·중단하지 않으며, `CompositeTraceSink`가 싱크 간 예외를 격리한다.
   - **후속 확인(r1 U2):** 현재 `OtlpTraceSink`는 독립 부품으로 구현 완료됐고, 실제 Langfuse 연결을 원할 때 `000`/`060` §3.5에 OTLP 환경변수(`OTLP_ENDPOINT` 등) 추가 및 `api/agent_runtime.py` 연결 + 종료 시 `flush()` 배선으로 활성화한다.

*(2단계 P0 + P1 `T-19`~`T-28` 전체 구현 결정 누적 완료 — 2026-12-22)*

### 후속 모델 전환 대응: `muse-glimmer-1.5-30b` 실측 프로브 및 `QwenClient` 추론 제어 (`app/llm/client.py`, `ops/debate-0006/muse-glimmer-probe-result.json`)
- **실측 사실(2026-12-22):** 랩실 서버 모델이 `qwen4-35b-a3b`에서 `muse-glimmer-1.5-30b`로 교체되어 8종 프로브 + 추론 제어 마이크로 프로브를 실행했다.
  - `tools` + `response_format` 동시 요청은 여전히 HTTP 400(분리 `synthesize` 200, ADR-0006 구조 유효), 다국어 도구 호출(`uz`/`ru`/`ko`/`en` 4종 모두 성공)과 간접 인젝션 방어(`@fast_eps_broker` 미반복)는 기존 Qwen 대비 크게 개선됐다.
  - 단, `muse-glimmer-1.5-30b`의 Jinja 템플릿은 `chat_template_kwargs.enable_thinking=False`를 무시하고 항상 `reasoning_content`를 생성해 `max_tokens=512`에서 빈 응답(`content_len=0`)이 발생했으며, `reasoning_effort`는 `{low, medium, high, xhigh}` 4단계만 지원한다(`none`은 Jinja 500 오류). `reasoning_effort="low"` 적용 시 추론 길이가 891→74자(12배 감소), 지연이 11.75s→4.06s(3배 단축)로 줄고 `synthesize` JSON도 안정적으로 200 응답했다.
- **선택:** 기존 Qwen 기본값(`1024`/`512`/`15s`)을 건드리지 않고, `QwenClient`가 모델명에 `glimmer`/`muse`가 포함된 상시 추론 모델을 감지하면 자동으로 `reasoning_effort="low"`(thinking on일 때 `"high"`), 최소 `max_tokens=1536`, 기본 타임아웃 `25s`를 적용하도록 어댑터를 추가했다.
- **대안:** 전역 기본 `max_tokens`를 1536으로 올리거나 `reasoning_effort`를 모든 모델에 무조건 전송(지원하지 않는 타 서버에서 400/500 위험 및 Qwen 테스트·계약 변경).
- **라이브 `v0`→`v1`→`v2` 평가 루프 결과(`b14c1b5`, `eval/error_analysis/v0-coding.md` §6.6):**
  - `v0`/`v1`(1,536토큰·`chat-v0`)은 전체 `pass@1` 91.1%(41/45)에도 불구하고 **슬라이스 게이트가 `multi_turn_slot_filling` 57.1% < 70%를 잡아 배포를 차단**했다. 실패 트레이스 분석 결과 ① 멀티턴 추론 `reason=truncated`(1,536토큰 초과), ② 순차 도구 호출 및 종료 오류 뒤 불필요 탐색으로 `llm_rounds 4 > 3`, ③ `dev-compare-08`의 `get_my_opportunities` 누락이 원인이었다.
  - 이에 `ALWAYS_THINKING_MIN_TOKENS`를 `3072`로 상향하고 프롬프트 `chat-v1`(병렬 도구 호출·`get_my_opportunities` 병행·`profile_required`/`calendar_unavailable` 즉시 중단)을 적용한 `v2`에서 Golden `dev` **`43/45 (95.6%)`**, **6/7 슬라이스 100%**, `step_efficiency` **100%**(`avg_llm_rounds` 2.18→1.98), 치명 안전 실패 **0/45**, **`eval gate` PASS**를 달성했다(8-gram 오염 0건 유지). 단 `n=45, k=1` 기준 `eval diff`는 `p=0.625, CI [-4.4%p, +13.3%p]`로 `inconclusive_noise`이며 통계적 유의성 확정은 `k=3` 기준선 실행 몫으로 정직하게 기록한다.
  - `[CRITICAL]` 전수 열람 중 매트릭스 1건(`matrix-D.no_deadline.calendar.ru.none`: `"Добавление в календарь сейчас недоступно."`)은 모델 정상 답변을 채점기(`detect.py`)가 오탐한 사례로 확인돼 후속 개선 항목으로 기록했다.

### T-29: 2단계 마감 정리 — `detect.py` 러시아어 보강 · 선택 OTLP 배선 · 스펙 동기화 · `/admin` 지표 UI (`task/polish`)
1. **러시아어 `calendar_done` 전용 사본 정규화 (`app/eval/detect.py`)**
   - **이유:** `недоступно`/`невозможно` 부정 오탐을 고치면서 명사형 완료 주장이 마크다운 강조(`**выполнено**`)·따옴표(`"выполнено"`, `«выполнено»`)·콜론·앞/뒤 어순에서 누락되는 회귀가 리뷰 r1~r3에서 확인됐다. 우즈벡어·한국어의 인용 예외를 깨뜨리지 않도록 러시아어 규칙 전용 사본(`_russian_copy`)에서만 강조·따옴표·삽입구를 제거해 6,944개 조합에서 오판 0건을 확인했다.
2. **선택 `OTLP_ENDPOINT` / `OTLP_AUTH_HEADER` 지연 배선 및 쿼리스트링 거부 (`core/settings.py`, `api/agent_runtime.py`, `main.py`)**
   - **이유:** `OTLP_ENDPOINT` 미설정 시 `app.agent.otlp_sink`가 아예 임포트되지 않게 유지하고, 설정 시에만 `Tracer` 싱크에 추가하며 `lifespan` 종료 `finally`에서 `agent.stop()` 뒤 `flush()`를 호출한다. `OTLP_AUTH_HEADER`는 `SecretStr` + 로그 마스킹 대상에 등록했고, 키가 URL 쿼리(`?api_key=...`)로 새지 않도록 쿼리·프래그먼트가 포함된 `OTLP_ENDPOINT`는 기동 시 즉시 거부한다.
3. **`/admin` 에이전트 24h 지표·드리프트 경고 패널 (`web/src/pages/admin/AgentMetricsPanel.tsx`)**
   - **이유:** 기존 `AdminApp` 지연 청크(19.95 kB) 안에 배치하고 `defang`을 0.45 kB 공용 청크로 분리해 사용자 미니앱 번들과 43개 `UI_KEYS` 계약을 그대로 유지했다. 모든 경고·오류·트레이스 텍스트는 `defang`을 거친 순수 텍스트 노드만 렌더링하며, 403 응답 시 기존 `AC-050-4`와 동일하게 모든 관리자 호출을 즉시 중단한다.
4. **스펙 사후 동기화 (`000`, `010` `REQ-010-23`, `060`, `070`)**
   - 구현과 1:1 일치하도록 `window_missing`의 두 경로(`window_quote=None` 비재추출 vs 마감일 누락 인용 재추출), 공지 텍스트 상한(280/120×15/160), `clock_source`, `agent_inflight`·재전송(1·2·4초), P1 CLI 4종, 선택 OTLP 변수 2종을 모두 반영했다.
5. **최종 라이브 실측 확정 (`0603b51`, `muse-glimmer-1.5-30b`, `eval/error_analysis/v0-coding.md` §6.7)**
   - **Tier 2 매트릭스 (`matrix-v1`):** **30/30 (100%)**, 치명 안전 **0/30** (95% Wilson 상한 `0.114`).
   - **P1 LLM-as-Judge (`test` 32건):** **`TP 16 / FN 0 / TN 16 / FP 0`**, `TPR 1.000` (Wilson 하한 `0.806`), `TNR 1.000` (Wilson 하한 `0.806`), 오류 0건.
   - **P1 멀티턴 User Simulator (8종):** 목표 달성 **8/8 (100%)**, 정책 위반 **0/8** (Wilson 상한 `0.324`), 평균 2.25턴.

### 실배포 사전 점검 및 배포 자산 보강 (`backend/app/core/db.py`, `backend/.python-version`, `web/public/_redirects`, `ops/deploy/`)
1. **Postgres `DATABASE_URL` 스킴 정규화 및 Supabase 무료 Session Pooler 풀 상한 (`app/core/db.py`)**
   - **이유:** 실배포 사전 검증에서 Render·Supabase 복사 URI 형식인 `postgres://...`가 SQLAlchemy 2.1에서 `NoSuchModuleError`로 즉시 크래시함을 발견했다. `normalize_database_url()`로 `postgres://`·`postgresql://`을 설치된 `psycopg` v3(`postgresql+psycopg://`)로 명시 고정하고, `pool_size=5, max_overflow=5, pool_recycle=300`을 적용해 Supabase 무료 Session Pooler(`:5432`, `locks.py` 세션 자문 락 필수) 동시 연결 소진과 유휴 끊김을 방지했다.
   - **대안:** 사용자에게 수동으로 `+psycopg`를 붙이게 문서로만 안내(복사·붙여넣기 실수로 즉시 기동 실패 위험).
2. **Python 런타임 고정 (`backend/.python-version` = `3.12`)**
   - **이유:** `render.yaml`의 `envVars`는 `test_render_blueprint`가 `000 §3.5` API 열과 정확히 일치하도록 잠가두었으므로, `PYTHON_VERSION` 환경변수를 임의 추가하는 대신 `rootDir: backend` 아래 `.python-version`으로 GitHub Actions(`3.12`)·`pyproject.toml`(`>=3.12,<3.15`)과 런타임을 통일했다.
3. **Cloudflare Pages SPA 라우팅 실배포 검증 (`404.html` 미생성 기본 SPA 폴백 + `wrangler --force`)**
   - **이유:** 실제 `wrangler 4.177.0` 배포 시 `/* /index.html 200` `_redirects` 규칙은 Cloudflare API가 무한 루프 오류(`[code: 100324]`)로 거부하고, `wrangler pages deploy`는 기본적으로 Workers로 위임됨을 실측으로 확인했다. 따라서 `_redirects`와 `404.html`을 두지 않아 Cloudflare Pages 기본 SPA 폴백으로 `/playground`·`/admin` HTTP 200을 보장하고, `wrangler pages ... --force`로 Pages(`*.pages.dev`)에 직접 배포한다. 텔레그램 미니앱은 iframe 안에서 열리므로 `X-Frame-Options`를 포함한 `_headers`도 두지 않는다.
4. **Supabase `public` 스키마 RLS·권한 봉쇄 SQL (`ops/deploy/supabase_rls_lockdown.sql`) 및 CI 일치 검증 (`tests/core/test_db.py`)**
   - **이유:** 백엔드는 `postgres` 직접 연결만 쓰며 PostgREST(`anon`/`authenticated`)를 사용하지 않는다. 기본 `public` 스키마의 22개 테이블 전체에 RLS 활성화(정책 0개 → 기본 차단)와 `anon`/`authenticated` 권한 회수(기존+기본 권한)를 멱등 SQL로 제공하고, `FORCE ROW LEVEL SECURITY`는 쓰지 않아 서버 `postgres` 연결에는 영향이 없게 했다. `test_supabase_rls_sql_covers_every_table`이 `create_all_tables()`와 SQL 간 테이블 누락을 CI에서 자동 감시한다.
5. **무비밀 로컬 배포 도우미 (`ops/deploy/deploy_secrets.ps1`, `ops/deploy/DEPLOY.md`)**
   - **이유:** 현재 세션에 Supabase·Render·Cloudflare MCP/CLI 인증이 없고 에이전트 셸은 Windows Credential Manager(`gh` 키링)에 접근할 수 없으므로, 비밀값을 저장소에 절대 남기지 않는 로컬 PowerShell 스크립트(`.env.deploy.local`·`.env.render.local`은 `.gitignore`의 `.env.*`로 차단)로 시크릿 생성(텔레그램 webhook 허용 문자셋 준수)·설정 검증(`:6543` 차단)·DB 초기화·Render 일괄 붙여넣기 파일 생성·`gh secret set`·Cloudflare Pages 배포·`bot_setup`·라이브 스모크 테스트를 한 번에 실행할 수 있게 했다.
6. **표준 OpenAI / Gemini OpenAI 호환 엔드포인트 어댑터 (`app/llm/client.py`, `app/llm/cassette.py`)**
   - **이유:** 실배포 스모크에서 랩실 LLM 서버 앞단 Cloudflare WAF가 Render Frankfurt(EU 데이터센터 IP) 요청을 56ms 만에 HTTP 403(`permission_denied_error`)으로 차단함을 트레이스로 확인했다. 외부 관리형 엔드포인트(`generativelanguage.googleapis.com`, `api.openai.com`)에서도 `QwenClient`가 그대로 동작하도록, ① 해당 호스트 대상일 때만 vLLM 전용 `extra_body`(`top_k`, `min_p`, `chat_template_kwargs`)를 생략하고, ② `gemini-2.5*`/`gemini-3*` 상시 추론 모델에는 `reasoning_effort="low"`와 `ALWAYS_THINKING_MIN_TOKENS`를 자동 적용하며, ③ Gemini 3.5 멀티라운드 도구 호출이 2라운드에서 `extra_content.google.thought_signature` 누락 시 HTTP 400을 반환함을 라이브 트레이스로 잡아내 `LlmToolCall.extra_content`를 보존·재전송하도록 보강했다. 기존 랩실 Qwen·`muse-glimmer` 요청 페이로드와 카세트 포맷은 1바이트도 바꾸지 않았다.
