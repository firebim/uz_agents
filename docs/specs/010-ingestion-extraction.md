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

## 4. 예외·폴백·보안 경계

## 5. 수락 기준

## 6. 테스트 매핑

## 7. 열린 질문

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
