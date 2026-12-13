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
- **REQ-050-12** WHEN `pipeline`·`remind`가 잠금(REQ-000-19)을 잡으면 THE SYSTEM SHALL 먼저 같은 `job`의 남은 `status=running` 행(잠금이 풀린 채 남은 죽은 실행)을 `failed`·`error_code="abandoned"`·`finished_at`=지금(`RealClock`)으로 마감한 뒤, `job_runs`에 `status=running` 행을 넣고(`business_date`는 그 실행의 기준일, `started_at`은 `RealClock`), 끝나면 `succeeded`와 요약(공지별 결과, `NotifyReport`)을, 예외로 끝나면 `failed`와 `error_code`(예외 클래스 이름만, 메시지 없음, REQ-000-26)를 같은 행에 적는다. 잠금을 못 잡아 건너뛴 실행은 행을 남기지 않는다.
- **REQ-050-13** THE SYSTEM SHALL `extraction_runs` 행에 그 판을 만든 `run_id`를 적어 판단 과정이 판과 작업 실행을 잇게 한다(010 REQ-010-22에 더함, [Q2](#7-열린-질문)).
- **REQ-050-14** THE SYSTEM SHALL `job_runs`의 표시 상태를 DT-050-16~19로 정한다.

**화면·프리셋**
- **REQ-050-15** THE SYSTEM SHALL 대시보드와 판단 과정을 미니앱 안 관리자 화면(`web/src/pages/admin/`)으로 두고, API가 403(`admin_forbidden`)을 주면 UI 키 `admin.forbidden`만 보인다. 관리자 화면의 UI 키는 `admin.*` 6개 이하로 하고(REQ-000-23 한도 안), 이유 코드·상태 값·필드 이름은 번역하지 않고 계약 값 그대로 보인다.
- **REQ-050-16** WHEN 관리자가 프리셋 버튼을 누르면 THE SYSTEM SHALL §3.4의 호출을 차례로 보내고, 작업 호출 뒤에는 `GET /admin/dashboard`를 3초마다 읽어 그 `run_id`의 표시 상태가 `running`이 아니게 되면 다음 호출로 간다. 응답이 2xx가 아니거나, 표시 상태가 `failed`·`abandoned`이거나, 5분이 지나면 남은 호출을 멈추고 그 코드를 보인다. 작업이 없는 프리셋(`clock_demo`·`clock_system`)은 `PUT /admin/clock`만 보내고 끝난다.
- **REQ-050-17** THE SYSTEM SHALL 공지를 보이는 모든 관리자 화면 행에 DT-000-12~15의 출처 표시와 원문 링크를 붙인다. 시연 기준일 표시는 REQ-000-5를 따른다.

**시연 초기화**
- **REQ-050-18** WHEN 관리자가 `POST /admin/demo/reset`을 부르면 THE SYSTEM SHALL DT-050-20~22를 적용하고, 허용되면 한 트랜잭션에서 ① id가 `demo:`로 시작하는 공지의 `notices`·`notice_snapshots`·`notice_versions`·`notice_events`·`extraction_runs`·판정·자기 신고·`sent_alerts` 행, `post_key`가 `c:{chat_id}:demo:`로 시작하는 `channel_posts` 행(030 §3.3, `channel_posts`에는 `notice_id` 열이 없음)과 ② `DEMO_TELEGRAM_IDS` 사용자의 프로필·판정·자기 신고·`sent_alerts` 행을 지우고 `DemoResetResult`를 돌려준다.
- **REQ-050-19** THE SYSTEM SHALL 초기화에서 `demo:`가 아닌 공지 자체의 데이터(`notices`·판·스냅샷·이벤트·추출 기록), 그 공지의 `DEMO_TELEGRAM_IDS`가 아닌 사용자 판정·발송 기록, `bot_contacts`(DM 허용 상태), `job_runs`, `extraction_cache`, `notice_summaries`, `DEMO_TELEGRAM_IDS`에 없는 사용자의 데이터를 지우지 않는다. 지운 행 수는 로그에 테이블별 숫자로만 남긴다.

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
| DT-050-17 | `running` | 30분 초과(프로세스가 죽어 행이 남음, 000 §4. 다음 실행이 REQ-050-12로 마감하기 전까지) | `abandoned` |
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
| | `pass_count`, `fail_count`, `unknown_count`, `codes` | `int`, `int`, `int`, `dict[str, int]`(이유 코드별 인원). `pass`는 Python 예약어라 쓰지 않는다 |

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
- `job_runs`의 `status=running` 행은 같은 `job`에 많아야 하나다. 새 실행은 잠금(REQ-000-19)을 잡은 뒤 남은 `running` 행을 `failed`(`abandoned`)로 마감하고 나서 행을 넣으므로 크래시 뒤에도 성립한다(REQ-050-12). 다음 실행 전까지 남은 행은 DT-050-17로 `abandoned`라고 표시만 한다.

### 3.4 시연 프리셋 (REQ-050-16)
픽스처 이름은 [시연 시나리오 §3](../demo/scenario-2027-07-04.md)이 정한다. 모든 `pipeline` 프리셋은 `llm=recorded`다(010 REQ-010-11, [constitution](../constitution.md) 10).

| 프리셋 | ① `PUT /admin/clock` | ② 작업(차례로) | 시나리오 장면 |
|---|---|---|---|
| `replay_2026` | `2026-10-08` | `pipeline{snapshot, "229236", recorded}` → `pipeline{snapshot, "231352", recorded}` | 1 |
| `demo_open` | `2027-07-04` | `pipeline{demo_fixture, "welding-2027-v1", recorded}` | 2 |
| `demo_d7` (선택) | `2027-07-07` | `remind` | 4 |
| `demo_change` (선택) | `2027-07-10` | `pipeline{demo_fixture, "welding-2027-v2", recorded}` | 4 |
| `demo_fabricated` (선택) | `2027-07-10` | `pipeline{demo_fixture, "welding-2027-v3-fabricated", recorded}` | 4 |
| `clock_demo` | `2027-07-04` | 없음(공지를 넣지 않고 기준일만 둠) | 0, 2 |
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

## 5. 수락 기준
[시연 시나리오](../demo/scenario-2027-07-04.md)의 장면 0~4와 순서대로 1:1이다. 시연 계정은 D·E·H(시나리오 §2, 모두 `manufacturing`, `dm_status=allowed`)다: D 등록 2026-09·85점·1998년생(`uz`), E 등록 2026-02·85점·1995년생(`ko`, 관리자 겸함), H 등록 2026-07·82점·1997년생(`ru`). 텔레그램은 가짜 HTTP 서버, `RealClock`은 고정 시각으로 시험한다.
- **AC-050-1** 초기화는 시연 모드에서만, 시연 데이터만 지운다 (장면 0)
  - Given `govuz:229236`의 판과 `[DEMO]` 공지 `demo:welding-2027`의 판·발송 기록, D·E·H의 프로필이 있고, `DEMO_TELEGRAM_IDS`=D·E·H다
  - When `clock_source=system`일 때 `POST /admin/demo/reset`을 부르고, `PUT /admin/clock {"date":"2027-07-04"}` 뒤 다시 부르고, `pipeline`이 도는 중에 한 번 더 부른다
  - Then 첫 호출은 409 `demo_mode_required`, 셋째는 409 `job_running`이고 둘 다 아무것도 지우지 않는다. 둘째는 200이고 `demo:welding-2027`의 모든 행과 D·E·H의 프로필·판정·`sent_alerts`가 없으며, `govuz:229236`의 판, D·E·H의 `bot_contacts`, `job_runs`는 그대로다. 이어 `demo_open`을 다시 돌리면 `demo:welding-2027` 1판이 새로 생긴다
- **AC-050-2** 실제 2026 공지 리플레이가 저장된 기록 그대로 보인다 (장면 1)
  - Given AC-050-1 뒤라 프로필이 있는 시연 계정이 없다
  - When 관리자가 `replay_2026` 프리셋을 누르고 끝난 뒤 두 공지의 판단 과정과 대시보드를 연다
  - Then `job_runs` 2행이 `succeeded`, `business_date=2026-10-08`, `request.mode=snapshot`·`llm=recorded`이고 네트워크·LLM 호출은 0번이다. `govuz:229236` 판단 과정은 유효 판 `passed`, `run.extraction_source=recorded`, `failed`·`dropped`인 `QuoteCheck`가 없고, `rules_input`이 [fixtures/expected/229236.extraction.json](../../fixtures/expected/229236.extraction.json)의 `rules_input`과 같다(`open_on=2026-10-06`, `deadline=2026-10-23`). 231352도 같은 방식으로 맞다. 대시보드 두 행은 `active`, 출처 표시 `[CACHED] 2026-12-13 12:44`, `phase=open`, `days_left` 15·10이고 `notify_report.sent=0`이다
- **AC-050-3** `[DEMO]` 공지가 대상자에게만 같은 날 간다 (장면 2)
  - Given 기준일 2027-07-04, D·E·H가 프로필을 넣었다
  - When 관리자가 `demo_open` 프리셋을 누른다
  - Then 1판은 `passed`, `open_on=2027-07-04`, `deadline=2027-07-14`이고, `sendMessage`는 D와 H에게 1번씩(`new_notice`, 첫 줄 `[DEMO]`, 끝 `footer.demo_clock`(2027-07-04), 030 AC-030-1과 같은 블록 순서), E에게 0번이다. 그 `job_runs` 행의 `notify_report.sent=2`이고, 대시보드 행은 `active`, `counts`={eligible 1, needs_check 1, not_eligible 1}, `reach`={targets 2, reached 2, not_sent 0}, `first_sent_on=2027-07-04`, `lag_days=0`, `days_left=10`이다
- **AC-050-4** 미니앱의 개인 이유와 판단 과정의 집계가 같은 판정을 보인다 (장면 3)
  - Given AC-050-3 뒤
  - When D·E·H가 `GET /opportunities`를 부르고, H가 `PUT /me/profile`로 `expiry_date_exact=2028-07-20`을 넣고, 관리자가 `demo:welding-2027` 판단 과정과 대시보드를 열고, D가 `GET /admin/dashboard`를 부른다
  - Then D는 `eligible`, E는 `not_eligible`(`validity_too_short`), H는 처음 `needs_check`(`validity_boundary_month`, 기준값 2028-07-15)이고 정확한 만료일 뒤 `eligible`이다. 판단 과정은 인용 `window`·`conditions[0..3]`·`documents[0..2]`·`deadline_may_change`·`submit_where`가 모두 `passed`이고, `eligibility.counts`={eligible 2, needs_check 0, not_eligible 1}, `validity_after` 조건은 `pass_count` 2·`fail_count` 1(`codes={"validity_too_short":1}`)이다. 두 관리자 응답 JSON에 D·E·H의 telegram user id와 등록 연·월이 없다. D는 403 `admin_forbidden`을 받는다
- **AC-050-5** 마감 변경은 알리고, 지어낸 날짜는 보류한다 (장면 4)
  - Given AC-050-4 뒤
  - When 관리자가 `demo_d7`, `demo_change`, `demo_fabricated`를 차례로 누른다
  - Then `demo_d7`의 `remind` `job_runs` 행은 `succeeded`·`business_date=2027-07-07`이고 D·H는 `deadline_d7`을 1번씩, E는 0번 받는다. 2판은 `passed`·유효 판, `NoticeEvent` `deadline_changed`(2027-07-14 → 2027-07-20)가 1건이고 D·H는 `deadline_changed`를 1번씩, E는 0번 받는다. 3판은 `held`(`window`, `quote_not_found`)이고 `current_version=2`, `latest_version=3`, 대시보드 행은 `active_with_held`·`latest_reason_codes=["quote_not_found"]`이며 새 `sendMessage`·`NoticeEvent`는 0이다. 판단 과정은 3·2·1판 순서로 보인다

## 6. 테스트 매핑
| ID | 테스트 |
|---|---|
| DT-050-1~4 | `backend/tests/admin/test_trace.py::test_quote_check_result` (parametrize) |
| DT-050-5~9 | `backend/tests/admin/test_dashboard.py::test_notice_state` (parametrize) |
| DT-050-10~15 | `backend/tests/admin/test_dashboard.py::test_reach_counts` (parametrize) |
| DT-050-16~19 | `backend/tests/admin/test_dashboard.py::test_run_display_status` (parametrize) |
| DT-050-20~22 | `backend/tests/admin/test_demo_reset.py::test_reset_guard` (parametrize) |
| AC-050-1 | `backend/tests/admin/test_demo_reset.py::test_reset_scope_and_repeat` |
| AC-050-2 | `backend/tests/demo/test_scenario.py::test_scene1_replay` |
| AC-050-3 | `backend/tests/demo/test_scenario.py::test_scene2_demo_open` |
| AC-050-4 | `backend/tests/demo/test_scenario.py::test_scene3_reasons_match_trace`, vitest `AC-050-4 admin forbidden` |
| AC-050-5 | `backend/tests/demo/test_scenario.py::test_scene4_d7_change_and_fabricated` |
| REQ-050-11·19 | `test_dashboard.py::test_no_personal_values`, `test_demo_reset.py::test_keeps_real_notices` |
| REQ-050-12·16 | `backend/tests/jobs/test_job_runs.py::test_run_row_lifecycle`(크래시로 남은 행을 `abandoned`로 마감 포함), vitest `REQ-050-16 preset stops on failure` |
| REQ-050-20·21 | `backend/tests/demo/test_fixtures.py::test_demo_fixtures_parse_and_quotes` (`-fabricated` 예외 포함) |

## 7. 열린 질문
- [Q1] 000 담당자가 고칠 것: §3.3 표에 `GET /admin/notices/{id}/trace`·`POST /admin/demo/reset`과 오류 코드 `demo_mode_required`, §3.5에 `DEMO_TELEGRAM_IDS`. 또 000 REQ-000-17·030 REQ-030-9가 말하는 '작업 기록'을 이 spec의 `job_runs`(REQ-050-12)로 보고 000으로 옮길지 정한다.
- [Q2] 010 담당자에게: `extraction_runs`에 `run_id`·`version` 열이 있어야 한다(REQ-050-13). `PipelineRunRequest.path`가 공지 디렉터리 하나인지 그 위 디렉터리(여러 공지)인지 010 §3.1이 분명하지 않다. 하나로 가정해 `replay_2026`이 작업을 두 번 부른다. 이슈 없는 보류 이유 코드(`too_long`·`no_conditions` 등)를 `notice_versions`에 저장하는 칸도 필요하다.
- [Q3] `[DEMO]` 공지의 `source_url`인 이주청 영어 뉴스 목록 URL을 아직 확인하지 않았다(000 Q5, 010 Q1). 시나리오의 `meta.json`은 자리표시로 두고, 확인되면 채운다.
- [Q4] 리플레이의 `[CACHED]` 시각은 스냅샷을 받은 2026-12-13이라 기준일 2026-10-08보다 늦다(T07-Q9). 원문을 바꾸지 않는 원칙(constitution 5)대로 그대로 보이고 발표에서 말로 설명하기로 제안한다. `[REPLAY]` 표시를 따로 둘지는 000 Q4와 같이 사용자가 정한다.
- [Q5] 기준일이 전역이라 시연 중 실제 사용자가 있으면 그들에게도 시연 기준일로 판정·알림이 간다. 해커톤 동안은 시연 계정만 프로필을 두는 것으로 하고, 실제 운영과 시연을 함께 할 때 시연용 배포를 따로 둘지 사용자가 정한다.
- [Q6] 시연 시간에 `pipeline`·`remind` cron을 꺼 두는 방법(GitHub Actions 워크플로 끄기)과, 끄는 것을 잊었을 때 막는 장치가 필요한지 정한다. `health` cron은 켜 둔다.
- [Q7] 000 Q3의 답으로, 이주청 역할은 팀원 1명이 노트북의 텔레그램 데스크톱에서 관리자 화면을 여는 것으로 제안한다(그 계정을 `ADMIN_TELEGRAM_IDS`에 넣고 페르소나 E를 겸함). 텔레그램 데스크톱에서 미니앱 initData가 휴대폰과 같게 오는지 세팅할 때 확인한다.
- [Q8] 관리자 화면은 UI 키 6개만 쓰고 이유 코드·필드 이름을 영어 계약 값 그대로 보인다(REQ-050-15). 청중(이주청·우즈벡 심사위원)에게 충분한지, 040의 UI 키 한도 계산에 6개를 넣는지 040 담당자와 정한다.
- [Q9] 리플레이 기대값은 T07-Q1~Q3 결정 전이다. 장면 1에서 "판정이 기대값과 맞다"고 말하는 근거는 CI의 리플레이 테스트이고, 무대에서는 판단 과정의 추출·검증 값만 보인다. 결정이 바뀌면 `fixtures/expected/`와 시나리오의 말을 같이 고친다.
- [Q10] 녹화 `llm.json`은 실제 Qwen 출력이 아니라 사람이 손으로 쓴 것이다(fixtures/README §1.2). 화면에 `recorded`로 보이지만, 질의응답에서 `llm=live`로 `[DEMO]` 픽스처를 실제 Qwen에 보내는 장면을 넣을지 정한다. 결과가 녹화본과 다르면 `held`가 될 수 있다.
- [Q11] 초기화는 지우는 동작이라 시연 모드·`DEMO_TELEGRAM_IDS`로만 막았다. 이 정도 막음으로 충분한지 사용자가 정한다.
- [Q12] 제안값: 작업 `abandoned` 30분, 프리셋 3초 간격·5분 한도, 최근 실행 10개, 관리자 UI 키 6개.
- [Q13] `[DEMO]` 공지 내용(용접 훈련 선발, 날짜, 조건)은 시연을 위해 지어낸 것이고 실제 2027 계획과 상관없다. 제목에 `FICTIONAL NOTICE`를 넣고 본문 밖에 가상 공지 문장을 둔 것으로 오해를 막는 데 충분한지 사용자가 확인한다.
- [Q14] 용어집에 넣을 말(우즈벡어·러시아어는 모름): 판단 과정 `trace`, 인용 확인 `quote_check`, 대상자 `target`, 도달 `reached`, 게시→알림 지연 `lag_days`, 작업 실행 기록 `job_run`, 시연 프리셋 `demo_preset`, 시연 초기화 `demo_reset`, 시연 계정 `demo_account`.

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
| 2026-12-13 | Draft | 본문 작성 (coder(Claude)): 판단 과정 `NoticeTrace`·인용 확인, 대시보드 `NoticeStat`·도달 집계·게시→알림 지연, `job_runs`, 시연 프리셋, 시연 초기화, `[DEMO]` 픽스처 요건, 시나리오 장면과 1:1인 수락 기준 | REQ-050-1~21, DT-050-1~22, AC-050-1~5 |
| 2026-12-13 | Draft | r1 리뷰 반영 (coder(Claude)): 공지 없이 기준일만 두는 `clock_demo` 프리셋(R1), 새 실행이 남은 `running` 행을 `failed`(`abandoned`)로 마감해 `running` 1행 불변식 성립(R2), `ConditionStat` 필드를 `pass_count` 등으로(S1), `channel_posts` 삭제 기준·초기화 보존 범위(S2), AC-050-5에 `demo_d7` 추가(S3) | REQ-050-12·16·18·19, DT-050-17, AC-050-4·5 |
