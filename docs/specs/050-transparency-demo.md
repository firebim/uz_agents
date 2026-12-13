# 050: 판단 과정·대시보드·시연

## 메타
| 항목 | 값 |
|---|---|
| ID | 050 |
| 상태 | Draft |
| Intent | [intent.md §3 성공 지표, §4 범위 '투명성', §5 '현장'](../intent.md) |
| ADR | [ADR-0003](../decisions/0003-demo-clock.md)(시연 기준일·리플레이·`[DEMO]`), [ADR-0001](../decisions/0001-tech-stack.md)(대시보드 버튼으로 작업 실행) |
| 코드 SSOT | `backend/app/api/admin.py`, `backend/app/schemas/admin.py`, `web/src/pages/admin/` (구현 후) |
| 의존 | 000(관리자 인증·`PUT /admin/clock`·`POST /admin/jobs/{job}`·출처 표시), 010(판·`VerificationIssue`·`NoticeEvent`·`extraction_runs`·`PipelineRunRequest`), 020(`Eligibility`·공지 단계), 030(`SentAlert`·`NotifyReport`) |

## 1. 목적과 범위
- 목적: 에이전트가 공지를 어떻게 읽고(원문 → 추출 → 인용 검증 → 판정) 누구에게 알렸는지를 저장된 기록 그대로 보이고, 같은 파이프라인으로 2026 실제 공지 리플레이와 2027-07-04 `[DEMO]` 공지 시연을 되풀이할 수 있게 한다.
- 포함:
  - 판단 과정 API·화면 `GET /admin/notices/{id}/trace`(판 이력, 추출 기록, 인용 검증 결과, 코드가 해석한 값, 판정 집계)
  - 이주청 대시보드 `GET /admin/dashboard`(공지별 상태·해당 인원·도달 수·게시→알림 지연, 최근 작업 실행)
  - 작업 실행 기록 `job_runs`와 시연 프리셋 버튼(000의 `PUT /admin/clock`·`POST /admin/jobs/{job}`을 정해진 순서로 부름)
  - 시연 데이터 초기화 `POST /admin/demo/reset`
  - `[DEMO]` 픽스처 요건. 공지 본문·페르소나·순서는 [시연 시나리오](../demo/scenario-2027-07-04.md)가 정하고, §5의 AC와 장면이 1:1로 맞는다
- 제외:
  - 수집·추출·검증 규칙(010), 판정·알림 시점(020), 발송·문구(030), 사용자 화면과 사용자별 이유 표시(040)
  - `held` 판 승인 API(010 Q9). 판단 과정 화면은 이유만 보인다
  - 사용자 한 사람의 판정·프로필을 관리자에게 보이는 것. 관리자 화면은 집계만 보인다([constitution](../constitution.md) 3)
- 자르는 순서([tasks.md](../tasks.md)): 대시보드는 '공지 표 1개 + 프리셋 버튼'까지 줄일 수 있다. 판단 과정 화면은 자르지 않는다.

### 1.1 이 spec에서 쓰는 말
- **판단 과정(trace):** 공지 하나의 판마다 저장된 스냅샷·`ExtractionRun`·LLM 출력·`VerificationIssue`·`NoticeForRules`·`NoticeEvent`와 유효 판의 판정 집계를 모은 읽기 전용 보기.
- **인용 확인(`QuoteCheck`):** LLM 출력의 인용 하나(`window`, `conditions[i]`, `documents[i]`, `deadline_may_change`, `submit_where`)가 010 검증에서 어떻게 됐는지(DT-050-1~4).
- **대상자:** 한 공지의 판정이 `eligible`·`needs_check`인 사용자(020 DT-020-50의 '대상').
- **도달:** 그 공지의 `SentAlert`가 `sent`인 것. 텔레그램이 메시지를 받았다는 뜻이고, 사용자가 읽었다는 뜻은 아니다.
- **프리셋:** 시연 장면 하나를 만드는 고정된 호출 순서(§3.4).
- **시연 계정:** `DEMO_TELEGRAM_IDS`에 적힌 팀원 텔레그램 계정. 가상 프로필 값만 넣는다.

## 2. 동작 규칙
### 2.1 시스템 동작 (EARS)
**판단 과정**
- **REQ-050-1** WHEN 관리자(REQ-000-10)가 `GET /admin/notices/{id}/trace`를 부르면 THE SYSTEM SHALL 그 공지의 모든 판을 최신 판부터 `NoticeTrace`(§3.2)로 돌려주고, 공지 id가 없으면 404(`notice_not_found`)를 준다. `held`·`extract_failed`·`info` 판도 보인다(010의 `GET /notices/{id}`와 다름).
- **REQ-050-2** THE SYSTEM SHALL 판마다 LLM 출력의 모든 인용 자리를 `QuoteCheck`로 만들고 결과를 DT-050-1~4로 정한다. 010이 저장한 `VerificationIssue`만 쓰고 인용 대조·날짜 해석을 다시 하지 않는다.
- **REQ-050-3** THE SYSTEM SHALL 판단 과정을 저장된 기록(010의 `notice_snapshots`·`notice_versions`·`extraction_runs`·`notice_events`, 020의 판정, 030의 `sent_alerts`)으로만 만들고, LLM·네트워크·규칙 엔진을 부르지 않는다.
- **REQ-050-4** THE SYSTEM SHALL 유효 판이 `kind=opportunity`이면 판정 집계(`EligibilitySummary`: 결과별 인원, 조건별 `pass`·`fail`·`unknown` 인원과 이유 코드별 인원)를 붙이고, 사용자 id·프로필 값·`threshold`·`user_value`는 넣지 않는다.
- **REQ-050-5** THE SYSTEM SHALL 추출 출처(`llm`·`cache`·`recorded`)를 판마다 그대로 보이고, 화면은 `recorded`를 숨기거나 `llm`처럼 보이게 하지 않는다([constitution](../constitution.md) 5).
- **REQ-050-6** WHEN 화면이 본문을 보일 때 THE SYSTEM SHALL 통과한 인용을 본문 글에서 대소문자 구분 문자열 검색으로 찾아 강조하고, 못 찾으면 강조 없이 인용만 보인다. 이 강조는 표시일 뿐 검증 결과를 바꾸지 않는다.

**대시보드**
- **REQ-050-7** WHEN 관리자가 `GET /admin/dashboard`를 부르면 THE SYSTEM SHALL 지금 `ConfigResponse`(000), `notifier_mode`, 사용자 집계(프로필 수, `dm_status=allowed` 수, `selected=true` 수), 모든 공지의 `NoticeStat`(`published_on` 내림차순, `null`은 뒤, 같으면 id), 최근 `job_runs` 10개(`started_at` 내림차순)를 돌려준다.
- **REQ-050-8** THE SYSTEM SHALL 공지 행의 상태와 채울 칸을 DT-050-5~9로 정하고, 공지 단계·`days_left`는 020 DT-020-45~47과 그 요청의 `BusinessClock.today()`로 계산한다.
- **REQ-050-9** THE SYSTEM SHALL 도달 집계를 DT-050-10~15로 낸다. 발송 기록이 있는 사용자는 그 공지의 모든 `SentAlert` 중 가장 높은 상태 하나로 한 번만 세고, 발송 기록이 없는 대상자는 따로 센다.
- **REQ-050-10** THE SYSTEM SHALL `first_sent_on`을 그 공지의 `kind=new_notice`이고 `status`가 `sent`·`unknown`인 `SentAlert`의 가장 이른 `business_date`로, `lag_days`를 `first_sent_on − published_on`(일)으로 낸다. 없으면 둘 다 `null`이다(intent §3 '같은 날' 지표).
- **REQ-050-11** THE SYSTEM SHALL 관리자 응답(`NoticeTrace`·`DashboardResponse`)에 telegram user id, 프로필 값, 메시지 본문, 비밀값(§3.5 포함)을 넣지 않는다.

**작업 실행 기록**
- **REQ-050-12** WHEN `pipeline`·`remind`가 잠금(REQ-000-19)을 잡으면 THE SYSTEM SHALL `job_runs`에 `status=running` 행을 넣고(`business_date`는 그 실행의 기준일, `started_at`은 `RealClock`), 끝나면 `succeeded`와 요약(공지별 결과, `NotifyReport`)을, 예외로 끝나면 `failed`와 `error_code`(예외 클래스 이름만, 메시지 없음, REQ-000-26)를 같은 행에 적는다. 잠금을 못 잡아 건너뛴 실행은 행을 남기지 않는다.
- **REQ-050-13** THE SYSTEM SHALL `extraction_runs` 행에 그 판을 만든 `run_id`를 적어 판단 과정이 판과 작업 실행을 잇게 한다(010 REQ-010-22에 더함, [Q2](#7-열린-질문)).
- **REQ-050-14** THE SYSTEM SHALL `job_runs`의 표시 상태를 DT-050-16~19로 정한다.

**화면·프리셋**
- **REQ-050-15** THE SYSTEM SHALL 대시보드와 판단 과정을 미니앱 안 관리자 화면(`web/src/pages/admin/`)으로 두고, API가 403(`admin_forbidden`)을 주면 UI 키 `admin.forbidden`만 보인다. 관리자 화면의 UI 키는 `admin.*` 6개 이하로 하고(REQ-000-23 한도 안), 이유 코드·상태 값·필드 이름은 번역하지 않고 계약 값 그대로 보인다.
- **REQ-050-16** WHEN 관리자가 프리셋 버튼을 누르면 THE SYSTEM SHALL §3.4의 호출을 차례로 보내고, 작업 호출 뒤에는 `GET /admin/dashboard`를 3초마다 읽어 그 `run_id`의 표시 상태가 `running`이 아니게 되면 다음 호출로 간다. 응답이 2xx가 아니거나, 표시 상태가 `failed`·`abandoned`이거나, 5분이 지나면 남은 호출을 멈추고 그 코드를 보인다.
- **REQ-050-17** THE SYSTEM SHALL 공지를 보이는 모든 관리자 화면 행에 DT-000-12~15의 출처 표시와 원문 링크를 붙인다. 시연 기준일 표시는 REQ-000-5를 따른다.

**시연 초기화**
- **REQ-050-18** WHEN 관리자가 `POST /admin/demo/reset`을 부르면 THE SYSTEM SHALL DT-050-20~22를 적용하고, 허용되면 한 트랜잭션에서 ① id가 `demo:`로 시작하는 공지의 `notices`·`notice_snapshots`·`notice_versions`·`notice_events`·`extraction_runs`·판정·자기 신고·`sent_alerts`·`channel_posts` 행과 ② `DEMO_TELEGRAM_IDS` 사용자의 프로필·판정·자기 신고·`sent_alerts` 행을 지우고 `DemoResetResult`를 돌려준다.
- **REQ-050-19** THE SYSTEM SHALL 초기화에서 `demo:`가 아닌 공지의 데이터, `bot_contacts`(DM 허용 상태), `job_runs`, `extraction_cache`, `notice_summaries`, `DEMO_TELEGRAM_IDS`에 없는 사용자의 데이터를 지우지 않는다. 지운 행 수는 로그에 테이블별 숫자로만 남긴다.

**`[DEMO]` 픽스처**
- **REQ-050-20** THE SYSTEM SHALL `[DEMO]` 공지를 `fixtures/notices/demo/<이름>/`(010 §3.1 형식: `page.html`·`meta.json`·`llm.json`)로만 넣고, `meta.json`은 `id`가 `demo:`로 시작하고 `source_kind=demo_fixture`이며, `page.html`은 실제 gov.uz 쪽과 같은 본문·제목·게시 시각 요소([fixtures/README §1.3](../../fixtures/README.md))를 써서 같은 수집 코드로 읽히게 한다.
- **REQ-050-21** THE SYSTEM SHALL `[DEMO]` 본문을 영어로 쓰고, 실제 공지의 날짜·번호를 옮겨 오지 않으며, 실존 인물·기업 이름과 첨부 링크를 넣지 않는다. 가상 공지라는 문장은 본문 요소 밖에 둔다([constitution](../constitution.md) 3·5). 모든 `llm.json` 인용은 그 본문 글에 글자 그대로 있어야 하되, 일부러 지어낸 인용을 넣는 보류 시연용 픽스처(`-fabricated`로 끝나는 이름)만 예외다.

### 2.2 결정표
**인용 확인 결과** (REQ-050-2). '이슈'는 그 판의 `VerificationIssue` 중 `target`이 같은 것이다. 위에서부터 처음 맞는 행을 쓴다. LLM 출력이 없는 판(`held`(`too_long`)·`extract_failed`)은 `checks`가 빈 목록이다.

| ID | 이슈 | LLM 출력의 인용 | `result` | `code` |
|---|---|---|---|---|
| DT-050-1 | `severity=error` | 상관없음 | `failed` | 이슈 `code` |
| DT-050-2 | `severity=warn` | 상관없음 | `dropped`(그 항목을 버리거나 기본값으로 둠, REQ-010-17) | 이슈 `code` |
| DT-050-3 | 없음 | `null`(예: `deadline_may_change_quote`) | `absent` | `null` |
| DT-050-4 | 없음 | 있음 | `passed` | `null` |

**공지 행 상태** (REQ-050-8). '유효 판'은 `current_version`, '최신 판'은 `latest_version`이다.

| ID | 유효 판 | 최신 판 | `state` | 채우는 칸 (나머지는 `null`) |
|---|---|---|---|---|
| DT-050-5 | 있음, `kind=opportunity`, 최신 판과 같음 | `passed` | `active` | 날짜·`phase`·`days_left`(유효 판), `counts`, `reach`, `first_sent_on`·`lag_days` |
| DT-050-6 | 있음, `kind=opportunity`, 최신 판보다 앞 | `held`·`extract_failed` | `active_with_held` | DT-050-5의 칸 + `latest_reason_codes`(최신 판) |
| DT-050-7 | 있음, `kind=info` | 상관없음 | `info` | `published_on`, 최신 판이 유효 판과 다르면 `latest_reason_codes` |
| DT-050-8 | 없음 | `held` | `held` | `latest_reason_codes` |
| DT-050-9 | 없음 | `extract_failed` | `extract_failed` | `latest_reason_codes`(`llm_failed`) |

`latest_reason_codes`는 최신 판의 `severity=error` 이슈 `code`를 중복 없이 처음 나온 순서로, 이슈가 없는 보류(`too_long`·`no_conditions`·`window_missing`·`published_on_missing`·`llm_failed`)는 010 DT-010-20~26의 이유 코드 하나를 넣는다.

**도달 집계** (REQ-050-9). 상태 순위는 `sent` > `unknown` > `pending` > `blocked` > `failed`·`failed_permanent`이다. DT-050-10~13은 발송 기록이 있는 모든 사용자(지금 대상자가 아니어도), DT-050-14·15는 발송 기록이 없는 대상자를 센다.

| ID | 그 사용자의 이 공지 `SentAlert` | 대상자 | DM 상태(`notifier_mode=dm`일 때만 봄) | 세는 칸 |
|---|---|---|---|---|
| DT-050-10 | 가장 높은 상태 `sent` | 상관없음 | 상관없음 | `reached` |
| DT-050-11 | 가장 높은 상태 `unknown` | 상관없음 | 상관없음 | `unknown` |
| DT-050-12 | 가장 높은 상태 `pending` | 상관없음 | 상관없음 | `in_progress` |
| DT-050-13 | 가장 높은 상태 `blocked`, 또는 `failed`·`failed_permanent` | 상관없음 | 상관없음 | `blocked`, 또는 `failed` |
| DT-050-14 | 없음 | 예 | `allowed`이거나 모드가 `dm`이 아님 | `not_sent` |
| DT-050-15 | 없음 | 예 | `not_allowed`·`blocked` | `not_sent`와 `not_sent_no_dm` 둘 다 |

`targets`는 대상자 수다. 공지 알림이 아닌 `expiry_90d`(`notice_id=null`)는 공지 행에 세지 않는다.

**작업 실행 표시 상태** (REQ-050-14). 나이는 `RealClock` 현재 시각 − `started_at`이다.

| ID | `status` | 나이 | `display_status` |
|---|---|---|---|
| DT-050-16 | `running` | 30분 이하 | `running` |
| DT-050-17 | `running` | 30분 초과(프로세스가 죽어 행이 남음, 000 §4) | `abandoned` |
| DT-050-18 | `succeeded` | - | `succeeded` |
| DT-050-19 | `failed` | - | `failed` |

**시연 초기화** (REQ-050-18). 관리자 인증(403)은 000이 먼저 검사한다. 잠금은 `pipeline`·`remind` 둘 다 REQ-000-19와 같은 advisory lock으로 잡고, 초기화가 끝날 때까지 쥐고 있다.

| ID | `demo_mode`(000 `ConfigResponse`) | 두 작업 잠금 | 결과 | 이유 코드 |
|---|---|---|---|---|
| DT-050-20 | `false` | - | 409, 아무것도 지우지 않음 | `demo_mode_required` |
| DT-050-21 | `true` | 하나라도 못 잡음 | 409, 아무것도 지우지 않음 | `job_running` |
| DT-050-22 | `true` | 둘 다 잡음 | 200 `DemoResetResult`, REQ-050-18의 행 삭제 | - |

## 3. 인터페이스와 데이터 계약
Draft 동안 아래 표가 계약이다. 구현하면 `backend/app/schemas/admin.py`가 원본이 되고 `docs/contracts/`를 다시 생성한다([constitution](../constitution.md) 7). 다른 spec 모델은 이름으로만 쓴다.

### 3.1 API (모두 관리자 인증, REQ-000-10: `X-Admin-Token` 또는 `ADMIN_TELEGRAM_IDS`의 initData)
| 메서드·경로 | 요청 | 응답 |
|---|---|---|
| `GET /admin/dashboard` | - | 200 `DashboardResponse` / 403 `admin_forbidden` |
| `GET /admin/notices/{id}/trace` | `{id}` = 010 공지 id(url 인코딩) | 200 `NoticeTrace` / 404 `notice_not_found` / 403 |
| `POST /admin/demo/reset` | 본문 없음 | 200 `DemoResetResult` / 409 `demo_mode_required`·`job_running` / 403 |
| `PUT /admin/clock` (000) | `ClockSetRequest` | 000 §3.4 그대로 |
| `POST /admin/jobs/{pipeline\|remind}` (000·010) | `pipeline`만 선택 본문 `PipelineRunRequest{mode, path, llm}`(010 §3.1) | 202 `JobAccepted{job, run_id}` / 409 `job_running` / 422 / 403 |

`trace`·`demo/reset` 경로는 000 §3.3 표에 아직 없다([Q1](#7-열린-질문)). 프리셋의 `path`는 010 §3.1대로 `fixtures/notices/real/`·`fixtures/notices/demo/` 아래 공지 디렉터리 하나의 상대 경로로 본다([Q2](#7-열린-질문)).

### 3.2 판단 과정 `NoticeTrace`
| 모델 | 필드 | 타입·값 |
|---|---|---|
| `NoticeTrace` | `notice` | `id`, `source_kind`, `source_url`, `snapshot_at`, `current_version`(`int \| null`), `latest_version`(`int`) |
| | `versions`, `eligibility` | `list[VersionTrace]`(최신 판부터), `EligibilitySummary \| null`(REQ-050-4) |
| `VersionTrace` | `version`, `is_current`, `kind`, `verification`, `reason_codes` | `int`, `bool`, `opportunity`\|`info`\|`null`, 010 값, `list[str]`(DT-050-5~9 아래 규칙과 같음) |
| | `snapshot` | `fetched_at`, `content_hash`, `html_title`, `published_on`, `body_text`(010 `notice_snapshots`) |
| | `run` | `run_id`, `model`, `prompt_version`, `duration_ms`, `extraction_source`(`llm`\|`cache`\|`recorded`), `created_at` 또는 `null`(010 `extraction_runs`의 그 판 최신 행) |
| | `extraction`, `checks` | `LlmExtraction \| null`(010 §3.2 그대로), `list[QuoteCheck]` |
| | `rules_input`, `events` | `NoticeForRules \| null`(`passed` 판만, 010 §3.3), `list[NoticeEvent]`(그 판) |
| `QuoteCheck` | `target`, `quote`, `result`, `code` | 010 `VerificationIssue.target` 형식, `str \| null`, `passed`\|`failed`\|`dropped`\|`absent`, `str \| null` |
| `EligibilitySummary` | `version`, `counts` | `int`(유효 판), `EligibilityCounts` |
| | `conditions` | `list[ConditionStat]`(`rules_input.conditions` 순서) |
| `EligibilityCounts` | `eligible`, `needs_check`, `not_eligible` | `int` (그 공지 판정 행 수, 020) |
| `ConditionStat` | `condition_id`, `type`, `group`, `evidence_quote`, `inferred` | 020 `Condition`·`ConditionResult` 값 |
| | `pass`, `fail`, `unknown`, `codes` | `int`, `int`, `int`, `dict[str, int]`(이유 코드별 인원) |

### 3.3 대시보드 `DashboardResponse`
| 모델 | 필드 | 타입·값 |
|---|---|---|
| `DashboardResponse` | `config`, `notifier_mode` | `ConfigResponse`(000), `NotifierMode`(030) |
| | `users` | `profiles`, `dm_allowed`, `selected` (`int`) |
| | `notices`, `runs` | `list[NoticeStat]`, `list[JobRunView]` |
| `NoticeStat` | `id`, `title`, `source_kind`, `source_url`, `snapshot_at` | `str`, `str`(최신 판 `html_title`), 010 `notices` 현재 값 |
| | `state`, `current_version`, `latest_version`, `latest_reason_codes` | DT-050-5~9, `int \| null`, `int`, `list[str] \| null` |
| | `published_on`, `open_on`, `deadline`, `phase`, `days_left` | 유효 판 값과 020 계산(DT-050-5~9가 정한 행만) |
| | `counts`, `reach`, `first_sent_on`, `lag_days` | `EligibilityCounts \| null`, `ReachStat \| null`, `date \| null`, `int \| null` |
| `ReachStat` | `targets`, `reached`, `unknown`, `in_progress`, `blocked`, `failed`, `not_sent`, `not_sent_no_dm` | `int` (DT-050-10~15) |
| `JobRun` (DB `job_runs`) | `run_id`(PK), `job`, `trigger` | `str`(000 `JobAccepted.run_id`와 같음), `pipeline`\|`remind`, `cli`\|`api` |
| | `request`, `business_date`, `clock_source` | `PipelineRunRequest \| null`, `date`, `ClockSource` |
| | `started_at`, `finished_at`, `status`, `error_code` | `datetime`, `datetime \| null`, `running`\|`succeeded`\|`failed`, `str \| null` |
| | `notices` | `list[{notice_id, version, verification, new_version: bool}]`(`pipeline`이 이번에 본 공지) |
| | `issues`, `notify_report` | `list[str]`(`fetch_failed`·`list_fetch_failed`·`fixture_kind_mismatch` 등 010 실행 코드), `NotifyReport \| null`(030) |
| `JobRunView` | `JobRun`의 모든 필드 + `display_status` | DT-050-16~19 |
| `DemoResetResult` | `notices_deleted`, `users_reset`, `rows_deleted` | `int`, `int`, `dict[str, int]`(테이블 이름별 지운 행 수) |

불변식:
- 관리자 응답에는 사용자 한 사람을 가리키는 값(telegram user id, 프로필, `threshold`·`user_value`, `recipient`, 메시지 본문)이 없다(REQ-050-4·11).
- `reached + unknown + in_progress + blocked + failed` = 그 공지 `SentAlert`가 있는 사용자 수. `not_sent_no_dm ≤ not_sent ≤ targets`.
- `QuoteCheck.result=passed`는 그 인용에 `VerificationIssue`가 없다는 뜻이다. 050은 검증 결과를 새로 만들지 않는다(REQ-050-2·3).
- `job_runs`의 `status=running` 행은 같은 `job`에 많아야 하나다(잠금, REQ-000-19). `abandoned`는 표시 값일 뿐 저장하지 않는다.

### 3.4 시연 프리셋 (REQ-050-16)
픽스처 이름은 [시연 시나리오 §3](../demo/scenario-2027-07-04.md)이 정한다. 모든 `pipeline` 프리셋은 `llm=recorded`다(010 REQ-010-11, [constitution](../constitution.md) 10).

| 프리셋 | ① `PUT /admin/clock` | ② 작업(차례로) | 시나리오 장면 |
|---|---|---|---|
| `replay_2026` | `2026-10-08` | `pipeline{snapshot, "229236", recorded}` → `pipeline{snapshot, "231352", recorded}` | 1 |
| `demo_open` | `2027-07-04` | `pipeline{demo_fixture, "welding-2027-v1", recorded}` | 2 |
| `demo_d7` (선택) | `2027-07-07` | `remind` | 4 |
| `demo_change` (선택) | `2027-07-10` | `pipeline{demo_fixture, "welding-2027-v2", recorded}` | 4 |
| `demo_fabricated` (선택) | `2027-07-10` | `pipeline{demo_fixture, "welding-2027-v3-fabricated", recorded}` | 4 |
| `clock_system` | `null` | 없음 | 끝 |

초기화(`POST /admin/demo/reset`)는 프리셋이 아니라 따로 확인 창을 거치는 버튼이다(`admin.confirm_reset`).

### 3.5 환경변수와 UI 키
- `DEMO_TELEGRAM_IDS`(API ○, 비밀 예): 쉼표로 구분한 양의 정수. 없으면 초기화는 `demo:` 공지 데이터만 지운다. 형식이 틀리면 REQ-000-27처럼 시작하지 않는다. 000 §3.5에 더할 것([Q1](#7-열린-질문)).
- UI 키(6개): `admin.dashboard`, `admin.trace`, `admin.run`, `admin.reset`, `admin.confirm_reset`, `admin.forbidden`.

## 4. 예외·폴백·보안 경계
| 상황 | 처리 | 관련 |
|---|---|---|
| 프리셋 중간 작업이 `failed`·`abandoned`·5분 초과 | 남은 호출을 멈추고 코드를 보임. 다시 누르면 처음부터(작업이 멱등, REQ-000-18) | REQ-050-16 |
| 프리셋을 누를 때 cron 작업이 도는 중 | 409 `job_running`을 보이고 멈춤. 시연 시간에는 `pipeline`·`remind` cron을 꺼 둔다(시나리오 §1) | REQ-000-19 |
| 리허설로 `[DEMO]` 판·발송 기록이 이미 있음 | 같은 해시라 새 판·알림이 없다(REQ-010-8, DT-020-50). 본편 전에 초기화한다 | DT-050-22 |
| 리플레이 때 시연 계정 프로필이 있음 | 2026 공지의 `new_notice`가 시연 폰에 간다. 초기화 → 리플레이 → 프로필 입력 순서를 지킨다(시나리오 §1) | REQ-020-5 |
| 시연장에서 텔레그램 발송 불가 | 대시보드 `reach`·`notify_report`와 녹화 영상으로 이어 감(030 §4) | DT-050-10~15 |
| 관리자 미니앱이 안 열림 | 노트북에서 `X-Admin-Token`으로 같은 API를 부름(시나리오 §5) | REQ-000-10 |
| Qwen 장애 | 프리셋은 처음부터 `recorded`라 영향 없음. 화면에 `recorded`가 보인다 | REQ-050-5 |

보안·원칙 경계:
- 관리자 API는 000의 두 인증만 받는다. `X-Admin-Token`은 CORS 허용 헤더가 아니므로(REQ-000-16) 브라우저 화면은 initData 경로만 쓴다.
- 관리자 화면은 집계만 보이고, 본문은 공개 공지 글뿐이다. 명단 파일은 수집하지 않으므로 보일 것도 없다([constitution](../constitution.md) 3).
- 초기화는 시연 모드에서만, `demo:` 공지와 `DEMO_TELEGRAM_IDS` 사용자만 지운다. 실제 공지(`govuz:`·`tme:`)와 다른 사용자는 건드리지 않는다(REQ-050-19).
- 기준일은 전역 값이라(000 DT-000-8) 시연 중에는 모든 사용자에게 같은 기준일이 걸린다. 시연 배포에는 시연 계정만 프로필을 두는 것으로 한다([Q5](#7-열린-질문)).
- `[DEMO]` 공지는 늘 `[DEMO]` 표시와 이주청 뉴스 목록 링크로 보이고(DT-000-15), 실제 공지의 날짜를 바꾼 픽스처를 만들지 않는다([constitution](../constitution.md) 5, [ADR-0003](../decisions/0003-demo-clock.md)).
- 관리자 화면·대시보드 문구에 선발·접수를 대신한다는 표현을 쓰지 않는다([constitution](../constitution.md) 4) `[manual]`.
