# 010: 공지 수집·추출·검증

## 메타
| 항목 | 값 |
|---|---|
| ID | 010 |
| 상태 | Draft |
| Intent | [intent.md §2 문제, §3 '잘못된 날짜를 보내지 않는다'·'판정이 맞다', §4 범위](../intent.md) |
| ADR | [ADR-0001](../decisions/0001-tech-stack.md), [ADR-0003](../decisions/0003-demo-clock.md) |
| 코드 SSOT | `backend/app/schemas/notice.py`, `backend/app/schemas/extraction.py` (구현 후) |
| 의존 | 000 (Clock·출처 표시·작업·환경변수). 020이 이 spec의 `NoticeConditions`를 입력으로 쓴다 |

## 1. 목적과 범위
- 목적: 이주청 공지를 모아 원문을 보존하고, Qwen으로 조건을 뽑은 뒤 원문 인용 대조와 코드 날짜 해석을 통과한 것만 판정(020)·발송(030)으로 넘긴다. 검증을 못 넘은 추출은 저장하되 내보내지 않는다([constitution](../constitution.md) 2).
- 포함:
  - `pipeline` 작업의 앞 세 단계(collect → extract → verify)와 저장. 입력 모드 `live`·`snapshot`·`demo_fixture`
  - 원문 스냅샷 저장, 받기 실패 시 스냅샷 폴백(표시는 DT-000-13)
  - LLM 출력 스키마, 근거 인용 검증, 인용구에서 날짜·경계·숫자 해석
  - 공지 상태(`verified`·`held` 등)와 판 바뀜(마감 변경) 이벤트
  - 4개 언어 짧은 요약 생성·캐시(판정에 쓰지 않음)
  - `GET /notices/{id}` 응답 계약
- 제외:
  - 판정과 알림 시점(020), 발송·문구(030), 화면(040), 판단 과정 화면·대시보드·`[DEMO]` 공지 내용(050)
  - 이름이 든 명단 파일(PDF·엑셀) 받기·저장·LLM 전송([constitution](../constitution.md) 3)
  - 실제 공지 원문 스냅샷과 기대값 파일 만들기(T-07)

### 1.1 이 spec에서 쓰는 말
- **공지 키(`notice_key`):** 출처를 합친 공지 식별자. `govuz:<뉴스 번호>`, `tme:<게시 번호>`, `demo:<slug>`.
- **본문(`body_text`):** 원문 HTML에서 공지 본문만 꺼낸 글. 첨부 링크를 지운 뒤의 것이며, LLM 입력과 인용 대조의 기준이다.
- **판(version):** 같은 공지 키에서 본문 해시(`content_hash`)가 달라질 때마다 하나 늘어나는 번호.
- **접수 기간(window):** 공지가 정한 신청·서류 제출 기간. 끝(`window_end`)은 필수, 시작은 없을 수 있다.
- **게시일(`published_on`):** 원문 HTML의 게시 날짜를 코드가 읽은 값. LLM이 내지 않는다.
- **정규화:** 인용 대조 전에 본문과 인용에 똑같이 하는 글자 정리(§2.2 첫 표 위 설명).

## 2. 동작 규칙
### 2.1 시스템 동작 (EARS)
**수집(collect)**
- **REQ-010-1** WHEN `pipeline`이 `live` 모드로 돌면 THE SYSTEM SHALL gov.uz 이주청 영어 뉴스 목록과 `https://t.me/s/uzmigration`에서 각각 최근 20개 항목을 읽고, gov.uz 항목은 `https://gov.uz/en/migration/news/view/<번호>` 개별 페이지를 받는다. 요청은 차례로 1초 간격, 제한 시간 15초, 개인 정보가 없는 일반 User-Agent로 한다.
- **REQ-010-2** WHEN 원문을 받으면 THE SYSTEM SHALL 원문 HTML, 본문, `content_hash`(정규화한 본문의 SHA-256), 원문 URL, `source_kind`, `RealClock`으로 잰 `fetched_at`을 스냅샷으로 저장한다(DT-010-28~32).
- **REQ-010-3** THE SYSTEM SHALL 본문을 만들 때 첨부 링크(확장자 `.pdf`·`.xls`·`.xlsx`·`.doc`·`.docx`·`.zip`, 또는 `api-portal.gov.uz/uploads/` 아래 주소)를 지우고, 그 링크를 따라가거나 내려받거나 저장하지 않는다.
- **REQ-010-4** WHEN 텔레그램 게시가 gov.uz 이주청 뉴스 개별 페이지로 링크하면 THE SYSTEM SHALL 그 게시를 `govuz:<번호>` 공지로 합치고 본문은 gov.uz 페이지에서 가져온다. 링크가 없으면 `tme:<게시 번호>` 공지로 두고 게시 글을 본문으로 쓴다.
- **REQ-010-5** WHEN `pipeline`이 `snapshot`·`demo_fixture` 모드로 돌면 THE SYSTEM SHALL 네트워크를 쓰지 않고 `fixtures/notices/real/`·`fixtures/notices/demo/` 아래 디렉터리를 입력으로 읽으며, 원문 URL·`fetched_at`·게시일은 그 디렉터리의 `meta.json` 값을 바꾸지 않고 쓴다.
- **REQ-010-6** IF `demo_fixture` 입력의 공지 키가 `demo:`로 시작하지 않거나 `snapshot` 입력의 공지 키가 `demo:`로 시작하면 THEN THE SYSTEM SHALL 그 입력을 거절하고(`fixture_kind_mismatch`) 나머지 입력을 계속 처리한다.

**추출(extract)**
- **REQ-010-7** WHEN 공지 키와 `content_hash` 조합이 처음 나오면 THE SYSTEM SHALL `backend/app/llm/`을 통해 Qwen에 시스템 프롬프트와 본문만 보내고, `LlmExtraction`(§3.2)의 JSON Schema를 구조화 출력으로 요구하며, `temperature=0`, 제한 시간 60초로 부른다.
- **REQ-010-8** WHEN 같은 공지 키와 `content_hash`가 다시 나오면 THE SYSTEM SHALL 새 판을 만들지 않고 LLM을 부르지 않으며 `last_seen_at`(`RealClock`)만 고친다(REQ-000-18).
- **REQ-010-9** IF LLM 호출이 실패하거나 시간을 넘기거나 응답이 `LlmExtraction` 검증(필드 밖 값 금지, 유형에 맞지 않는 파라미터 금지)을 통과하지 못하면 THEN THE SYSTEM SHALL 한 번만 다시 부르고, 또 실패하면 그 판을 `extract_failed`로 둔다.
- **REQ-010-10** THE SYSTEM SHALL 추출 결과를 `(content_hash, prompt_version, LLM_MODEL)` 키로 저장하고, 같은 키가 있으면 LLM을 부르지 않고 그것을 쓴다.
- **REQ-010-11** WHERE 작업 CLI에 `--llm recorded`를 주면 THE SYSTEM SHALL LLM을 부르지 않고 입력 디렉터리의 `llm.json`을 LLM 응답으로 쓰며, 이 옵션은 `snapshot`·`demo_fixture` 모드에서만 받는다(CI·시연 폴백, [constitution](../constitution.md) 10).
- **REQ-010-12** IF 본문이 20,000자를 넘으면 THEN THE SYSTEM SHALL LLM을 부르지 않고 그 판을 `held`(`too_long`)로 둔다.

**검증(verify)**
- **REQ-010-13** THE SYSTEM SHALL `LlmExtraction`의 모든 근거 인용(접수 기간, 조건, 서류, 마감 변경 가능 문구)을 DT-010-1~6으로 본문과 대조한다.
- **REQ-010-14** THE SYSTEM SHALL 날짜를 검증을 통과한 인용구에서만 DT-010-7~14로 코드가 해석하고, 경계(이후·까지)는 DT-010-15~19로 정한다. `LlmExtraction`에는 날짜 필드를 두지 않는다.
- **REQ-010-15** THE SYSTEM SHALL 숫자 파라미터(`min_months`, `months`, `min_score`)가 그 조건의 인용구에 같은 값의 아라비아 숫자 토큰으로 있을 때만 받아들인다(DT-010-5).
- **REQ-010-16** THE SYSTEM SHALL 판의 상태를 DT-010-20~27로 정하고, `verified` 판만 020 판정과 030 발송으로 넘긴다.
- **REQ-010-17** IF 서류 항목이나 마감 변경 가능 문구의 인용이 검증에 실패하면 THEN THE SYSTEM SHALL 그 항목만 버리거나 `deadline_may_change=false`로 두고 경고(`VerificationIssue`, `severity=warn`)를 남기며 판 상태는 바꾸지 않는다.
- **REQ-010-18** WHEN 공지의 새 판이 `verified`가 되고 이전 `verified` 판이 있으면 THE SYSTEM SHALL 새 판을 유효 판으로 바꾸고, `window_end`가 다르면 `deadline_changed` 이벤트(이전·새 마감)를 한 번만 남긴다. 처음 `verified`가 된 공지에는 `notice_verified` 이벤트를 남긴다.
- **REQ-010-19** IF 새 판이 `verified`가 아니면 THEN THE SYSTEM SHALL 이전 `verified` 판을 유효 판으로 유지하고, 새 판으로 이벤트를 남기지 않는다.
- **REQ-010-20** THE SYSTEM SHALL 이 spec의 모든 날짜 해석을 게시일과 인용구만으로 하고 `BusinessClock`을 쓰지 않는다. 그래서 같은 입력은 기준일이 달라도 같은 추출 결과를 낸다(리플레이 재현성, [ADR-0003](../decisions/0003-demo-clock.md)).

**요약·기록**
- **REQ-010-21** WHEN 판이 `verified`가 되면 THE SYSTEM SHALL 본문만 넣어 `uz`·`ru`·`ko`·`en` 요약(각 280자 이하)을 만들고 `(content_hash, lang)` 키로 캐시한다. 요약에 숫자가 있거나 `uz` 요약에 키릴 문자(U+0400~U+04FF)가 있으면 그 언어 요약을 버리고 원문 제목을 대신 쓴다. 요약 실패는 판 상태를 바꾸지 않는다.
- **REQ-010-22** THE SYSTEM SHALL 판마다 실행 기록(`ExtractionRun`: 모델, `prompt_version`, 걸린 시간, 추출 출처 `llm`·`cache`·`recorded`, `VerificationIssue` 목록, 상태)을 남겨 050 판단 과정 화면이 읽게 하고, 기록에 `LLM_API_KEY`와 요청 헤더를 남기지 않는다(REQ-000-26).

### 2.2 결정표
**근거 인용 대조** (REQ-010-13·15). 본문과 인용에 똑같이 정규화를 한다: NFKC → 폭 없는 문자(U+200B~U+200D, U+2060, U+FEFF) 삭제 → 대시(U+2010~U+2015, U+2212)를 `-`로, 따옴표(`“ ” „ « »`)를 `"`로, (`‘ ’ ‚`)를 `'`로 → 연속 공백을 공백 하나로 → 앞뒤 공백 삭제 → casefold. 이모지는 그대로 둔다. 검사 순서는 행 순서다. 숫자 토큰은 앞뒤가 숫자가 아닌 아라비아 숫자 묶음이다(`2026` 안의 `6`은 토큰이 아님).

| ID | 인용 상태 | 결과 | 이유 코드 |
|---|---|---|---|
| DT-010-1 | 없음 또는 빈 문자열 | 실패 | `quote_missing` |
| DT-010-2 | 정규화 뒤 10자 미만 | 실패 | `quote_too_short` |
| DT-010-3 | `...` 또는 `…`를 포함(여러 곳을 이어 붙임) | 실패 | `quote_elided` |
| DT-010-4 | 정규화한 본문의 부분 문자열이 아님 | 실패 | `quote_not_found` |
| DT-010-5 | 본문에는 있으나, 그 조건의 숫자 파라미터가 인용에 같은 값의 숫자 토큰으로 없음 | 실패 | `number_not_in_quote` |
| DT-010-6 | 위 어디에도 걸리지 않음 | 통과 | - |

**인용구에서 날짜 해석** (REQ-010-14·20). 정규화한 인용에서 '완전 날짜'(일·월, 연도는 있을 수도)를 찾는다. 인식 형식: `Month D, YYYY`, `D Month YYYY`, `Month D`, `D Month`, `YYYY-MM-DD`, `DD.MM.YYYY`. 달 이름은 영어 전체·세 글자 약어(러시아어·우즈벡어는 Q3). `August 2027`처럼 일이 없는 '달-연도'는 완전 날짜가 아니며 DT-010-14 확인에만 쓴다. 게시일은 `P`라 쓴다.

| ID | 인용 속 날짜 | 연도 | 결과 | 이유 코드 |
|---|---|---|---|---|
| DT-010-7 | 완전 날짜 1개 | 있음 | 그 날짜 | - |
| DT-010-8 | 완전 날짜 1개 | 없음, `P`의 연도를 붙인 날짜 ≥ `P` − 30일 | `P`의 연도 | - |
| DT-010-9 | 완전 날짜 1개 | 없음, `P`의 연도를 붙인 날짜 < `P` − 30일 | `P`의 연도 + 1 | - |
| DT-010-10 | 같은 달 일 범위(`October 6-23`, `6-23 October`) | DT-010-7~9와 같음 | 시작·끝 두 날짜 | - |
| DT-010-11 | 완전 날짜 없음, 모르는 달 이름, 없는 날짜(`February 30`), 범위 끝 < 시작 | - | 실패 | `date_unparseable` |
| DT-010-12 | 완전 날짜 있음 | 없음, 게시일도 없음 | 실패 | `published_on_missing` |
| DT-010-13 | 범위가 아닌 완전 날짜 2개 이상 | - | 실패 | `date_ambiguous` |
| DT-010-14 | (`validity_after`만) 완전 날짜 1개와 달-연도 1개 | - | 기준일 + `min_months`개월의 연·월이 달-연도와 다르면 실패, 같으면 DT-010-7~9 결과 | `date_inconsistent` |

**경계 단어** (REQ-010-14). 접수 기간 인용에 날짜가 1개일 때와 `birth_year_range` 인용에만 쓴다. 단어는 정규화한 인용에서 날짜 앞에 있어야 하고, 긴 단어를 먼저 맞춘다(`on or after`가 `after`보다 먼저). 출생 연도: 하한은 `(날짜 + 1일 if 미포함).year`, 상한은 `(날짜 − 1일 if 미포함).year`.

| ID | 날짜 앞 단어(영어) | 경계 | 접수 기간 | 출생 연도 | 이유 코드 |
|---|---|---|---|---|---|
| DT-010-15 | `after` | 하한, 미포함 | `window_start` = 날짜 + 1일 | `birth_year_min` | - |
| DT-010-16 | `from`, `since`, `starting`, `on or after` | 하한, 포함 | `window_start` = 날짜 | `birth_year_min` | - |
| DT-010-17 | `by`, `until`, `till`, `no later than`, `on or before`, `deadline` | 상한, 포함 | `window_end` = 날짜 | `birth_year_max` | - |
| DT-010-18 | `before` | 상한, 미포함 | `window_end` = 날짜 − 1일 | `birth_year_max` | - |
| DT-010-19 | 없음, 또는 하한·상한 단어가 함께 있음 | - | 실패 | 실패 | `bound_unknown` |

**판 상태** (REQ-010-9·12·16). 위에서부터 처음 맞는 행을 쓴다. '조건 오류'는 조건 인용 대조·날짜·경계 중 하나라도 실패한 것이다.

| ID | 본문 길이 | LLM 결과 | `is_opportunity` | `window_end` | 조건 | 상태 | 020·030으로 | 이유 코드 |
|---|---|---|---|---|---|---|---|---|
| DT-010-20 | 20,000자 초과 | 부르지 않음 | - | - | - | `held` | 안 넘김 | `too_long` |
| DT-010-21 | 이하 | 다시 불러도 실패 | - | - | - | `extract_failed` | 안 넘김 | `llm_failed` |
| DT-010-22 | 이하 | 성공 | `false` | - | - | `irrelevant` | 안 넘김 | - |
| DT-010-23 | 이하 | 성공 | `true` | 없음·실패 | - | `held` | 안 넘김 | `window_missing` 또는 날짜 이유 코드 |
| DT-010-24 | 이하 | 성공 | `true` | 있음 | 0개 | `held` | 안 넘김 | `no_conditions` |
| DT-010-25 | 이하 | 성공 | `true` | 있음 | 1개 이상 오류 | `held` | 안 넘김 | 조건별 이유 코드 |
| DT-010-26 | 이하 | 성공 | `true` | 있음 | 모두 통과, `other` 포함 | `verified` | 넘김(020이 `needs_check`) | - |
| DT-010-27 | 이하 | 성공 | `true` | 있음 | 모두 통과 | `verified` | 넘김 | - |

**수집과 폴백** (REQ-010-2·5·8). 표시(`[CACHED]`·`[DEMO]`)는 DT-000-12~15가 정한다. '받기 실패'는 연결 오류, 15초 초과, 2xx가 아닌 응답, 본문을 못 찾음이다.

| ID | 모드 | 받기 | 최신 스냅샷 | 결과 | `source_kind` | 추출 |
|---|---|---|---|---|---|---|
| DT-010-28 | `live` | 성공 | 없음 또는 해시 다름 | 새 스냅샷·새 판 | `live` | 함 |
| DT-010-29 | `live` | 성공 | 해시 같음 | `last_seen_at`만 고침 | `live` | 안 함 |
| DT-010-30 | `live` | 실패 | 있음 | 최신 스냅샷 사용(DT-000-13) | `snapshot` | 그 해시의 판이 없을 때만 |
| DT-010-31 | `live` | 실패 | 없음 | 그 공지 건너뜀, `fetch_failed` 기록, 작업은 계속(CLI 종료 코드 0) | - | 안 함 |
| DT-010-32 | `snapshot`·`demo_fixture` | 받지 않음 | - | 픽스처를 스냅샷으로 저장(DT-010-28·29와 같은 해시 규칙) | 모드 값 | 새 해시일 때 |

## 3. 인터페이스와 데이터 계약
Draft 동안 아래 표가 계약이다. 구현하면 `backend/app/schemas/`가 원본이 되고 `docs/contracts/`를 다시 생성한다([constitution](../constitution.md) 7). 새 환경변수는 없다. `LLM_BASE_URL`·`LLM_API_KEY`·`LLM_MODEL`·`DATABASE_URL`·`APP_ENV`(000 §3.5)만 쓰고, 이 spec의 제한값(20개, 15초, 60초, 20,000자, 280자, 10자, 30일)은 코드 상수다.

### 3.1 작업 입력
- CLI: `python -m app.jobs pipeline [--mode live|snapshot|demo_fixture] [--path DIR] [--llm live|recorded]`. 기본값은 `live`, `live`. `--path`는 `snapshot`·`demo_fixture`에서 필수다.
- 대시보드: `POST /admin/jobs/pipeline`의 본문(선택) `PipelineRunRequest{mode, path, llm}`. 없으면 CLI 기본값과 같다. 응답은 000의 `JobAccepted`.
- 픽스처 디렉터리 `fixtures/notices/{real|demo}/<이름>/`: `page.html`(원문 그대로), `meta.json`(`notice_key`, `source_url`, `source_kind`, `fetched_at`, `published_on`), `llm.json`(선택, 녹화한 `LlmExtraction`). 실제 공지 2건은 T-07이 만든다.

### 3.2 LLM 출력 `LlmExtraction` (LLM에 보이는 스키마, 날짜 필드 없음)
| 필드 | 타입 | 뜻 |
|---|---|---|
| `is_opportunity` | `bool` | SPAS 후보에게 신청·서류 제출 기간을 여는 공지인가 |
| `title` | `str`(200자 이하) | 공지 제목 |
| `window_quote` | `str \| null` | 접수 기간이나 마감을 담은 원문 인용 |
| `deadline_may_change_quote` | `str \| null` | 일정이 바뀔 수 있다는 원문 인용 |
| `conditions` | `list[LlmCondition]`(10개 이하) | 대상 조건 |
| `documents` | `list[{quote: str}]`(15개 이하) | 내야 할 서류 인용 |
| `submit_where_quote` | `str \| null` | 접수 장소 인용 |

`LlmCondition` = `type`, `evidence_quote`, `alt_group`(`str \| null`), 그리고 아래 표의 파라미터(나머지는 `null`이어야 하며 어기면 REQ-010-9의 검증 실패).

| `type` | LLM 파라미터 | 코드가 인용에서 해석 | 020에 넘기는 값 |
|---|---|---|---|
| `validity_after` | `min_months: int` | 완전 날짜 → `anchor_date` (DT-010-7~14) | `anchor_date`, `min_months` |
| `expiring_within_months` | `months: int \| null` (공지에 숫자가 없으면 `null`) | 없음 | `months` |
| `on_list` | 없음 | 없음 | 없음(사용자 자기 신고, 명단 파일은 보지 않음) |
| `birth_year_range` | 없음 | 날짜 + 경계 단어 → 한쪽 경계 (DT-010-15~19) | `birth_year_min` 또는 `birth_year_max`. 양쪽 경계는 조건 2개 |
| `min_score` | `min_score: int` | 없음 | `min_score` |
| `industry` | `sector: Sector` | 없음 | `sector`(후보의 현재 명부 업종) |
| `other` | `note: str`(200자 이하, 원문 요지) | 없음 | `note`(020이 `needs_check`) |

`Sector` = `manufacturing` \| `construction` \| `agriculture` \| `fishery` \| `service` \| `shipbuilding` (Q6).

### 3.3 020으로 넘기는 계약 `NoticeConditions` (`verified` 판에서만 만든다)
| 필드 | 타입 |
|---|---|
| `notice_key`, `version` | `str`, `int` |
| `source_kind`, `source_url` | `SourceKind`(000 §3.4), `str` |
| `published_on` | `date \| null` |
| `window_start`, `window_end` | `date \| null`(없으면 020·030은 게시일부터 열린 것으로 본다), `date` |
| `deadline_may_change` | `bool` |
| `conditions` | `list[Condition]` |
| `documents` | `list[str]`(검증을 통과한 인용) |

`Condition` = `type`, `alt_group`, `evidence_quote`, `anchor_date`, `min_months`, `months`, `birth_year_min`, `birth_year_max`, `min_score`, `sector`, `note`. 유형에 맞지 않는 필드는 `null`이다. 조합: `alt_group`이 `null`인 조건끼리는 AND, 같은 `alt_group` 안은 OR, 그룹과 그룹은 AND로 넘긴다(의미는 020이 정한다, Q4).

이벤트 `NoticeEvent` = `notice_key`, `version`, `kind`(`notice_verified` \| `deadline_changed`), `old_window_end`, `new_window_end`, `created_at`(`RealClock`). `(notice_key, version, kind)`는 유일하다. 020은 이 이벤트로 새 공지·마감 변경 알림 시점을 정한다.

### 3.4 저장
| 테이블 | 키 | 주요 열 |
|---|---|---|
| `notices` | `notice_key` | `source_url`, `source_kind`, `title`, `current_version`(유효 판, `null` 가능), `latest_version`, `last_seen_at` |
| `notice_snapshots` | `id` | `notice_key`, `content_hash`, `raw_html`, `body_text`, `source_kind`, `fetched_at`, `published_on` |
| `notice_versions` | `(notice_key, version)` | `snapshot_id`, `status`(`verified`\|`held`\|`irrelevant`\|`extract_failed`), `extraction`(JSON), `conditions`(`NoticeConditions` JSON, `verified`만), `issues`(`list[VerificationIssue]`) |
| `extraction_cache` | `(content_hash, prompt_version, model)` | `extraction`(JSON) |
| `notice_summaries` | `(content_hash, lang)` | `text` |
| `notice_events` | `(notice_key, version, kind)` | §3.3 |
| `extraction_runs` | `id` | REQ-010-22의 기록 |

`VerificationIssue` = `target`(`window` \| `conditions[i]` \| `documents[i]` \| `deadline_may_change`), `code`(§2.2 이유 코드), `severity`(`error` \| `warn`).

### 3.5 API `GET /notices/{notice_key}` (인증 initData, 000 §3.3)
- 200 `NoticeDetail` = `notice_key`, `title`, `summary`(사용자 `lang`, 없으면 `title`), `source_kind`, `source_url`, `snapshot_at`(`source_kind`가 `snapshot`일 때 `fetched_at`, 아니면 `null`), `published_on`, `window_start`, `window_end`, `deadline_may_change`, `conditions`(`Condition` 목록, 근거 인용 포함), `documents`, `submit_where`(인용 또는 `null`). 값은 유효 판에서만 가져온다.
- 404 `notice_not_found`: 키가 없거나 유효 판이 없음(`held`·`extract_failed`만 있는 공지 포함). 개인 판정은 이 응답에 넣지 않는다(020·040의 `/opportunities`).

불변식:
- `verified` 판의 모든 날짜(`window_*`, `anchor_date`, `birth_year_*`)는 검증을 통과한 인용에서 코드가 해석한 값이다. `LlmExtraction` 스키마에는 `date`·`datetime` 필드가 없다.
- `NoticeConditions`·`NoticeEvent`는 `verified` 판에서만 생긴다. `held` 판은 발송·판정으로 가지 않는다.
- `live`·`snapshot` 공지의 날짜는 원문 해석값 그대로다(REQ-000-30). 010의 결과는 기준일에 따라 바뀌지 않는다(REQ-010-20).

## 4. 예외·폴백·보안 경계
| 실패 | 처리 | 관련 |
|---|---|---|
| 목록 페이지(gov.uz 목록, t.me/s) 받기 실패 | 그 출처의 새 공지는 이번 실행에서 못 찾음. `list_fetch_failed` 기록, 이미 저장한 공지는 그대로 | REQ-010-1 |
| 개별 페이지 받기 실패 | 최신 스냅샷 `[CACHED]`, 없으면 건너뜀 | DT-010-30·31 |
| GitHub Actions 러너에서 gov.uz 접속이 막힘 | 위 두 행과 같음. 수집 위치 변경은 Q2 | [ADR-0001](../decisions/0001-tech-stack.md) 확인할 것 |
| Qwen 장애·시간 초과·스키마 불일치 | 한 번 다시 시도 → `extract_failed`, 이전 유효 판 유지. 같은 본문은 캐시. 시연은 `--llm recorded` | REQ-010-9~11, DT-010-21 |
| 검증 실패 | `held`, 발송·판정 안 함, 이전 유효 판 유지, 판단 과정 화면(050)에 이유 코드 표시 | DT-010-23~25, REQ-010-19 |

보안 경계:
- LLM 입력은 시스템 프롬프트와 공지 본문뿐이다. 사용자 프로필·telegram user id·명단 파일 내용은 넣지 않는다(REQ-000-28). 첨부 링크는 본문에서 지우고 따라가지 않는다(REQ-010-3).
- 공지 본문은 바깥 글이라 LLM에게 지시하는 문장이 섞일 수 있다. LLM에는 도구가 없고, 출력은 스키마 밖 필드를 받지 않으며, 모든 값은 원문 인용 대조와 코드 해석을 거친다. 그래서 본문 속 지시가 판정·발송을 직접 바꾸지 못한다.
- `demo_fixture`는 `demo:` 키만, `snapshot`은 실제 키만 받는다(REQ-010-6). 실제 공지의 날짜를 바꾼 픽스처를 만들지 않는다([constitution](../constitution.md) 5, [ADR-0003](../decisions/0003-demo-clock.md)).
- 수집 요청에는 사용자·팀 정보를 넣지 않는다(일반 User-Agent).

## 5. 수락 기준
- **AC-010-1** 조선 훈련 공지(229236) 리플레이가 원문대로 추출된다
  - Given `fixtures/notices/real/229236/`(게시일 2026-10-06)과 녹화 `llm.json`이 있다
  - When `pipeline --mode snapshot --llm recorded`를 돌린다
  - Then 판은 `verified`이고 네트워크·LLM 호출이 0번이다. 접수 기간 인용 "Document submission — October 6–23"에서 `window_start=2026-10-06`, `window_end=2026-10-23`(DT-010-8·10), "at least 6 months after February 5, 2027 , meaning they are valid until August 2027"에서 `anchor_date=2027-02-05`, `min_months=6`(DT-010-14 일치), `min_score=80`, "born after January 1, 1992"에서 `birth_year_min=1992`, "born by December 31, 2006"에서 `birth_year_max=2006`, `deadline_may_change=true`다. 전체 값은 T-07의 `fixtures/expected/229236.extraction.json`과 같다
- **AC-010-2** 업종 전환 공지(231352)는 명단 파일 없이 조건만 넘긴다
  - Given `fixtures/notices/real/231352/`(게시일 2026-10-08, 본문에 명단 PDF 링크가 있음)과 녹화 `llm.json`이 있다
  - When `pipeline --mode snapshot --llm recorded`를 돌린다
  - Then 판은 `verified`이고 인용 "by 18 October"에서 `window_end=2026-10-18`(DT-010-8·17), `window_start=null`이다. 조건은 `on_list`, `industry`(`manufacturing`), `expiring_within_months`(`months=null`)이고, `body_text`에 PDF 링크가 없으며 그 링크로 요청을 보내지 않았다
- **AC-010-3** LLM이 지어낸 날짜는 나가지 않는다
  - Given `govuz:231352`의 1판이 `verified`(`window_end=2026-10-18`)이고, 원문이 바뀌어 새 해시가 됐으며, LLM이 본문에 없는 `window_quote` "by 25 October"를 낸다
  - When `pipeline`을 돌린다
  - Then 2판은 `held`(`window`, `quote_not_found`)이고 `NoticeEvent`가 생기지 않으며, `current_version=1`이고 `GET /notices/govuz:231352`는 1판 값을 준다
- **AC-010-4** gov.uz가 막혀도 스냅샷으로 이어 간다
  - Given `govuz:231352`의 스냅샷과 `verified` 판이 저장돼 있고 gov.uz 요청이 모두 시간을 넘긴다
  - When `pipeline --mode live`를 돌린다
  - Then 그 공지는 `source_kind=snapshot`이고 `GET /notices/govuz:231352`의 `snapshot_at`이 스냅샷 `fetched_at`이다(`[CACHED]` 표시, DT-000-13). LLM은 불리지 않고 CLI 종료 코드는 0이다
- **AC-010-5** 마감 변경 이벤트는 한 번만 생긴다
  - Given 1판이 `verified`(`window_end=2026-10-18`)이고, 원문이 "by 25 October"로 실제로 바뀌었다
  - When `pipeline`을 두 번 돌린다
  - Then 첫 실행에서 2판이 `verified`가 되고 `deadline_changed`(이전 2026-10-18, 새 2026-10-25)가 1건 생긴다. 두 번째 실행은 새 판·새 이벤트를 만들지 않는다

## 6. 테스트 매핑
| ID | 테스트 |
|---|---|
| DT-010-1~6 | `backend/tests/ingest/test_quote_verify.py::test_quote_verify` (parametrize) |
| DT-010-7~14 | `backend/tests/ingest/test_date_parse.py::test_parse_quote_date` (parametrize) |
| DT-010-15~19 | `backend/tests/ingest/test_date_parse.py::test_bound_words` (parametrize) |
| DT-010-20~27 | `backend/tests/ingest/test_version_status.py::test_version_status` (parametrize) |
| DT-010-28~32 | `backend/tests/ingest/test_collect.py::test_collect_fallback` (parametrize) |
| AC-010-1 | `backend/tests/replay/test_real_notices.py::test_shipbuilding_229236` |
| AC-010-2 | `backend/tests/replay/test_real_notices.py::test_sector_switch_231352` |
| AC-010-3 | `backend/tests/jobs/test_pipeline.py::test_fabricated_date_held` |
| AC-010-4 | `backend/tests/jobs/test_pipeline.py::test_fetch_fail_uses_snapshot` |
| AC-010-5 | `backend/tests/jobs/test_pipeline.py::test_deadline_changed_once` |
| REQ-010-3·7 | `backend/tests/ingest/test_body_text.py::test_attachment_links_removed`, `backend/tests/llm/test_extract_input.py::test_only_body_sent` |
| REQ-010-14 | `backend/tests/schemas/test_extraction_schema.py::test_no_date_fields` |
| REQ-010-21 | `backend/tests/ingest/test_summary.py::test_summary_rejects_digits_and_cyrillic` |

## 7. 열린 질문
**원문·출처 (T-07에서 확인)**
- [Q1] gov.uz 이주청 영어 뉴스 목록의 정확한 URL, 개별 페이지에서 본문·게시일이 들어 있는 HTML 요소, t.me/s 미리보기의 게시 번호·게시 시각 요소를 모른다. 원문을 받을 때 확인해 수집 코드의 선택자로 정한다(000 Q5와 같은 작업).
- [Q2] GitHub Actions 러너(미국 IP)에서 gov.uz가 열리는지 모른다([ADR-0001](../decisions/0001-tech-stack.md)). 막히면 수집만 다른 곳에서 돌리고 DB에 스냅샷을 넣는 방법을 따로 정해야 한다.
- [Q3] 날짜·경계 해석은 영어(gov.uz `/en`)만 정했다. 러시아어·우즈벡어 달 이름과 경계 단어(예: '까지'에 해당하는 말)는 지어내지 않았다. 표를 현지 팀원이 채우기 전까지 gov.uz 링크가 없는 텔레그램 게시(`tme:` 공지, 우즈벡어·러시아어 본문)는 대부분 `date_unparseable`로 `held`가 된다. P0 범위에서 괜찮은지 사용자가 정한다.
- [Q4] 229236 원문(v4 출처 4)에는 효력 조건 줄과 함께 "Those who successfully passed the 2026 EPS-TOPIK test, ... currently undergoing the approval process" 줄이 있다. 두 줄이 AND인지 OR(다른 대상군)인지 v4 인용만으로는 알 수 없다. T-07에서 원문 구조를 보고 정하며, OR이면 `alt_group`으로 넘긴다. AC-010-1 기대값도 그때 확정한다.

**020과의 경계 (T-02와 맞출 것)**
- [Q5] 231352는 효력 만료 시점을 숫자로 적지 않았다("validity period is approaching its end"). 010은 `expiring_within_months(months=null)`로 넘긴다. `null`일 때 쓸 기본 창(v4는 '공지일부터 6개월')은 020이 정한다.
- [Q6] 조건 유형은 020 뼈대의 6개(`validity_after`, `expiring_within_months`, `on_list`, `birth_year_range`, `min_score`, `industry`)에 `other`를 더했다. `alt_group` 조합 의미(§3.3), 출생 연도 경계를 연 단위로 줄이는 규칙(DT-010-15~18), `Sector` 값 목록(EPS 업종 구분이 맞는지 확인 필요)을 020 작성자가 확인한다. 020 쪽 이름이 다르면 한쪽으로 맞춘다.
- [Q7] `window_start`가 없으면 게시일부터 열린 것으로 본다고 적었다(§3.3). 020의 D-day·알림 시점 규칙과 맞는지 확인한다.

**동작 선택 (사용자 확인)**
- [Q8] 조건이 0개인 기회 공지를 `held`(`no_conditions`)로 둔 것은 '추출 누락으로 모두에게 보내는 것'을 막기 위해서다. 조건 없이 모두에게 열린 공지(예: EPS-TOPIK 접수)를 보내려면 관리자 승인 경로가 필요하다.
- [Q9] `held` 판을 사람이 보고 승인하는 API가 없다. 지금은 050 판단 과정 화면에 이유만 보인다. 승인 API(예: `POST /admin/notices/{key}/approve`)를 둘지 사용자가 정한다. 두면 000 §3.3 표도 고친다.
- [Q10] `is_opportunity=false`(`irrelevant`)를 LLM 판단 하나로 정한다. 기회 공지를 무관으로 잘못 고르면 놓친다. 대시보드에 `irrelevant` 목록을 보일지 050과 정한다.
- [Q11] 숫자를 글자로 쓴 공지("six months")는 `number_not_in_quote`로 `held`가 된다. 영어 숫자 단어를 받을지 정한다.
- [Q12] 한 인용에 두 경계가 있는 출생 조건("born between 1992 and 2006", 또는 229236의 두 줄을 한 인용으로 묶은 경우)은 지금 `bound_unknown`이다. 프롬프트는 경계마다 조건을 나누라고 지시한다. 범위 형식을 더할지 실제 공지를 더 보고 정한다.
- [Q13] 제안값: 목록 20개, 요청 1초 간격·15초, LLM 60초·재시도 1번, 본문 20,000자, 인용 최소 10자, 연도 없는 날짜의 30일 되돌아보기, 요약 280자.

**기술·문서**
- [Q14] 연구실 Qwen4-35B가 `response_format=json_schema`를 지원하는지는 ADR-0001에서도 '가정'이다. 안 되면 JSON 모드 + Pydantic 검증(REQ-010-9)으로 바꾼다. 세팅할 때 확인한다.
- [Q15] 000 §3.6 저장소 구조에 수집·검증 코드 위치가 없다. `backend/app/ingest/`(collect, body_text, quote_verify, date_parse)를 제안하며, 테스트 경로(§6)도 그 기준이다. 승인되면 000을 고친다. `POST /admin/jobs/pipeline`의 선택 본문 `PipelineRunRequest`(§3.1)도 000 §3.3에 반영할지 정한다.
- [Q16] 용어집에 넣을 말(우즈벡어·러시아어는 모름): 공지 키 `notice_key`, 본문 `body_text`, 판 `version`, 접수 기간 `window`(`window_start`·`window_end`), 게시일 `published_on`, 보류 `held`, 무관 공지 `irrelevant`, 대체 그룹 `alt_group`, 마감 변경 `deadline_changed`, 업종 `sector`, 기준일(효력 조건의) `anchor_date`.

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
| 2026-12-12 | Draft | 본문 작성 (coder(Claude)): 수집·폴백, LLM 출력 스키마, 근거 인용 대조, 인용구 날짜·경계 해석, 판 상태·이벤트, 020 전달 계약, `GET /notices/{key}` | REQ-010-1~22, DT-010-1~32, AC-010-1~5 |
