# 010: 공지 수집·추출·검증

## 메타
| 항목 | 값 |
|---|---|
| ID | 010 |
| 상태 | Approved (2026-12-13) |
| Intent | [intent.md §2 문제, §3 '잘못된 날짜를 보내지 않는다'·'판정이 맞다', §4 범위](../intent.md) |
| ADR | [ADR-0001](../decisions/0001-tech-stack.md), [ADR-0003](../decisions/0003-demo-clock.md) |
| 코드 SSOT | `backend/app/schemas/notice.py`, `backend/app/schemas/extraction.py` (구현 후) |
| 의존 | 000 (Clock·출처 표시·작업·환경변수). 020이 이 spec의 `NoticeForRules`·`Condition`(§3.3)을 입력으로 쓴다 |

## 1. 목적과 범위
- 목적: 이주청 공지를 모아 원문을 보존하고, Qwen으로 조건을 뽑은 뒤 원문 인용 대조와 코드 날짜 해석을 통과한 것만 판정(020)·발송(030)으로 넘긴다. 검증을 못 넘은 추출은 저장하되 내보내지 않는다([constitution](../constitution.md) 2).
- 포함:
  - `pipeline` 작업의 앞 세 단계(collect → extract → verify)와 저장. 입력 모드 `live`·`snapshot`·`demo_fixture`
  - 원문 스냅샷 저장, 받기 실패 시 스냅샷 폴백(표시는 DT-000-13)
  - LLM 출력 스키마, 근거 인용 검증, 인용구에서 날짜·경계·숫자 해석
  - 판의 `kind`·`verification`, 유효 판 교체, 판 이력 이벤트(050 기록용)
  - 4개 언어 짧은 요약 생성·캐시(판정에 쓰지 않음)
  - `GET /notices/{id}` 응답 계약
- 제외:
  - 판정과 알림 시점(마감 변경 알림 포함, 020), 발송·문구(030), 화면(040), 판단 과정 화면·대시보드·`[DEMO]` 공지 내용(050)
  - 이름이 든 명단 파일(PDF·엑셀) 받기·저장·LLM 전송([constitution](../constitution.md) 3)
  - 실제 공지 원문 스냅샷과 기대값 파일 만들기(T-07)

### 1.1 이 spec에서 쓰는 말
- **공지 id(`id`):** 출처를 합친 공지 식별자. `govuz:<뉴스 번호>`, `tme:<게시 번호>`, `demo:<slug>`. 000 §3.3·020의 `/notices/{id}`와 같은 값이다.
- **본문(`body_text`):** 원문 HTML에서 공지 본문만 꺼낸 글. 첨부 링크를 지운 뒤의 것이며, LLM 입력과 인용 대조의 기준이다.
- **판(version):** 같은 공지 id에서 본문 해시(`content_hash`)가 달라질 때마다 하나 늘어나는 번호. **유효 판**은 `verification=passed`인 가장 최근 판이다.
- **접수 기간:** 공지가 정한 신청·서류 제출 기간. 시작 `open_on`(없을 수 있음)과 마지막 날 `deadline`(포함). 020과 같은 이름이다.
- **게시일(`published_on`):** 원문 HTML의 게시 날짜를 코드가 읽은 값. LLM이 내지 않는다.
- **효력 기준일(`anchor_date`):** 효력 조건 "날짜 D 뒤 N개월"의 D. 000의 기준일(`business_date`)과 다른 말이다.
- **정규화:** 인용 대조 전에 본문과 인용에 똑같이 하는 글자 정리(§2.2 첫 표 위 설명).

## 2. 동작 규칙
### 2.1 시스템 동작 (EARS)
**수집(collect)**
- **REQ-010-1** WHEN `pipeline`이 `live` 모드로 돌면 THE SYSTEM SHALL gov.uz 이주청 영어 뉴스 목록과 `https://t.me/s/uzmigration`에서 각각 최근 20개 항목을 읽고, gov.uz 항목은 `https://gov.uz/en/migration/news/view/<번호>` 개별 페이지를 받는다. 요청은 차례로 1초 간격, 제한 시간 15초, 개인 정보가 없는 일반 User-Agent로 한다.
- **REQ-010-2** WHEN 원문을 받으면 THE SYSTEM SHALL 원문 HTML, 본문, HTML에서 코드로 꺼낸 제목(`html_title`)과 게시일, `content_hash`(정규화한 본문의 SHA-256), 원문 URL, `source_kind`, `RealClock`으로 잰 `fetched_at`을 스냅샷으로 저장한다(DT-010-28~32).
- **REQ-010-3** THE SYSTEM SHALL 본문을 `div.body_body__*` DOM에서 HTML 엔티티를 풀고 인라인 태그(`strong`·`em`·`a`·`span`)는 구분자 없이 이어 붙이고 `<br>`·블록 태그는 줄바꿈으로 합쳐 만들며, 첨부 링크(확장자 `.pdf`·`.xls`·`.xlsx`·`.doc`·`.docx`·`.zip` 또는 `api-portal.gov.uz/uploads/` 아래 주소)의 `<a>` 요소는 글째 지우고 따라가거나 내려받지 않는다.
- **REQ-010-4** WHEN 텔레그램 게시가 gov.uz 이주청 뉴스 개별 페이지(언어 경로 `/en/`·`/uz/`·`/ru/` 상관없이)로 링크하면 THE SYSTEM SHALL 링크의 `<번호>`로 그 게시를 `govuz:<번호>` 공지로 합치고 본문은 `/en/` 개별 페이지에서 가져온다. 링크가 없으면 `tme:<게시 번호>` 공지로 두고 게시 글을 본문으로 쓴다.
- **REQ-010-5** WHEN `pipeline`이 `snapshot`·`demo_fixture` 모드로 돌면 THE SYSTEM SHALL 네트워크를 쓰지 않고 `fixtures/notices/real/`·`fixtures/notices/demo/` 아래 디렉터리를 입력으로 읽으며, 원문 URL·`fetched_at`·게시일은 그 디렉터리의 `meta.json` 값을 바꾸지 않고 쓴다.
- **REQ-010-6** IF `demo_fixture` 입력의 공지 id가 `demo:`로 시작하지 않거나 `snapshot` 입력의 공지 id가 `demo:`로 시작하면 THEN THE SYSTEM SHALL 그 입력을 거절하고(`fixture_kind_mismatch`) 나머지 입력을 계속 처리한다.

**추출(extract)**
- **REQ-010-7** WHEN 공지 id와 `content_hash` 조합이 처음 나오면 THE SYSTEM SHALL `backend/app/llm/`을 통해 Qwen에 시스템 프롬프트와 본문만 보내고(재추출 입력은 REQ-010-23), `LlmExtraction`(§3.2)의 JSON Schema를 구조화 출력으로 요구하며, `temperature=0`, 제한 시간 60초로 부른다.
- **REQ-010-8** WHEN 같은 공지 id와 `content_hash`가 다시 나오면 THE SYSTEM SHALL 새 판을 만들지 않고 LLM을 부르지 않으며 `last_seen_at`(`RealClock`)과 DT-010-29의 출처 상태만 고친다(REQ-000-18).
- **REQ-010-9** IF LLM 호출이 실패하거나 시간을 넘기거나 응답이 `LlmExtraction` 검증(필드 밖 값 금지, 유형에 맞지 않는 파라미터 금지, §3.2 숫자 범위)을 통과하지 못하면 THEN THE SYSTEM SHALL 한 번만 다시 부르고, 또 실패하면 그 판을 `extract_failed`로 둔다.
- **REQ-010-10** THE SYSTEM SHALL 추출 결과를 `(content_hash, prompt_version, LLM_MODEL)` 키로 저장하고, 같은 키가 있으면 LLM을 부르지 않고 그것을 쓴다.
- **REQ-010-11** WHERE 작업에 `--llm recorded`를 주면 THE SYSTEM SHALL LLM을 부르지 않고 입력 디렉터리의 `llm.json`을 LLM 응답으로 쓴다. 이 옵션은 `snapshot`·`demo_fixture` 모드에서만 받고, `live`와 함께 오면 CLI는 종료 코드 2로 끝나고 API는 422(`invalid_request`)를 준다(CI·시연 폴백, [constitution](../constitution.md) 10).
- **REQ-010-12** IF 본문이 20,000자를 넘으면 THEN THE SYSTEM SHALL LLM을 부르지 않고 그 판을 `held`(`too_long`)로 둔다.
- **REQ-010-23** IF 이번 실행에서 LLM이 새로 낸 추출이 복구 가능한 오류만으로 `held`가 되면 THEN THE SYSTEM SHALL 검증 피드백을 붙여 최대 2회 다시 추출하고, 매번 같은 검증(DT-010-1~27)을 처음부터 다시 거친다([ADR-0006](../decisions/0006-agent-architecture.md) D1).
  - 복구 가능한 오류: 접수 기간·조건의 `quote_missing`·`quote_too_short`·`quote_elided`·`quote_not_found`·`number_not_in_quote`·`date_unparseable`·`date_ambiguous`·`date_inconsistent`·`bound_unknown`과, `window_quote`는 있으나 그 인용에 마감일이 없는 `window_missing` 이슈(예: 시작일만 있는 `Documents are accepted from 12 October 2026.`). `window_quote`가 없는 `window_missing`(`hold_reason`), 게시일 없음, 조건 0개, 본문 초과, LLM 실패처럼 값 자체가 없는 보류는 다시 묻지 않는다. 이런 보류와 복구 가능한 오류가 함께 있어도 묻지 않는다.
  - 입력: REQ-010-7의 시스템 프롬프트·본문에 이전 답과 `(target, code)` 오류 목록만 더한다.
  - 병합: 새 답에서 실패한 항목만 이전 답에 바꿔 넣는다. 조건은 개수와 `type`이 같을 때만 바꾸고 `alt_group`은 이전 값을 지킨다. 새 답이 `is_opportunity=false`이거나, 바꾼 조건이 다른 조건과 같아져 조건 수가 줄면 받지 않고 멈춘다.
  - 종료: 처음 통과한 답을 쓴다. 2회 안에 통과하지 못하거나 재추출 호출이 실패하면 첫 답과 그 이유 코드로 `held`를 확정한다(DT-010-23·25). 재추출 호출에는 REQ-010-9의 재시도를 하지 않으므로 공지 하나의 추출 호출은 최대 4회(첫 추출 2 + 재추출 2)다.
  - 캐시(REQ-010-10)에는 재추출이 끝난 뒤의 최종 답만 저장한다. 캐시에서 읽은 답과 `--llm recorded` 답은 재추출하지 않는다.

**검증(verify)**
- **REQ-010-13** THE SYSTEM SHALL `LlmExtraction`의 모든 근거 인용(접수 기간, 조건, 서류, 마감 변경 가능 문구, 접수 장소)을 DT-010-1~6으로 본문과 대조한다.
- **REQ-010-14** THE SYSTEM SHALL 날짜를 검증을 통과한 인용구에서만 DT-010-7~14로 코드가 해석하고, 경계(이후·까지)는 DT-010-15~19로 정한다. `LlmExtraction`에는 날짜 필드를 두지 않는다.
- **REQ-010-15** THE SYSTEM SHALL 숫자 파라미터(`months`, `min_score`)가 그 조건의 인용구에 같은 값의 아라비아 숫자 토큰으로 있을 때만 받아들인다(DT-010-5).
- **REQ-010-16** THE SYSTEM SHALL 판의 `kind`·`verification`을 DT-010-20~27로 정하고, 020에는 유효 판으로 만든 `NoticeForRules`만 넘긴다. 020은 그중 `kind=opportunity`만 판정한다(REQ-020-3).
- **REQ-010-17** IF 서류 항목, 마감 변경 가능 문구, 접수 장소의 인용이 검증에 실패하면 THEN THE SYSTEM SHALL 그 서류 항목만 버리거나 `deadline_may_change=false`·`submit_where=null`로 두고 경고(`VerificationIssue`, `severity=warn`)를 남기며 `verification`은 바꾸지 않는다.
- **REQ-010-18** WHEN 공지의 새 판이 `verification=passed`가 되면 THE SYSTEM SHALL 그 판을 유효 판으로 바꾸고, 판 이력 이벤트(`NoticeEvent`)를 한 번만 남긴다: 첫 유효 판이면 `notice_verified`, 이전 유효 판과 `deadline`이 다르면 `deadline_changed`(이전·새 값). 이 이벤트는 050 이력·감사 기록용이고, 020은 마감 변경을 유효 판의 `deadline`과 030 보낸 기록을 비교해 스스로 알아챈다(DT-020-56).
- **REQ-010-19** IF 새 판이 `passed`가 아니면 THEN THE SYSTEM SHALL 이전 유효 판을 그대로 유지하고, 새 판으로 이벤트를 남기지 않는다.
- **REQ-010-20** THE SYSTEM SHALL 이 spec의 모든 날짜 해석을 게시일과 인용구만으로 하고 `BusinessClock`을 쓰지 않는다. 그래서 같은 입력은 기준일이 달라도 같은 추출 결과를 낸다(리플레이 재현성, [ADR-0003](../decisions/0003-demo-clock.md)).

**요약·기록**
- **REQ-010-21** WHEN 판이 유효 판이 되면 THE SYSTEM SHALL 본문만 넣어 `uz`·`ru`·`ko`·`en` 요약을 만들고 `(content_hash, lang)` 키로 캐시한다. 요약이 280자를 넘거나, 숫자가 있거나, `uz` 요약에 키릴 문자(U+0400~U+04FF)가 있으면 그 언어 요약을 버리고 `html_title`을 대신 쓴다. 요약 실패는 `verification`을 바꾸지 않는다.
- **REQ-010-22** THE SYSTEM SHALL 판마다 실행 기록(`ExtractionRun`: 모델, `prompt_version`, 걸린 시간, 추출 출처 `llm`·`cache`·`recorded`, `VerificationIssue` 목록, `kind`·`verification`)을 남겨 050 판단 과정 화면이 읽게 하고, 기록에 `LLM_API_KEY`와 요청 헤더를 남기지 않는다(REQ-000-26).

### 2.2 결정표
**근거 인용 대조** (REQ-010-13·15). 본문과 인용에 똑같이 정규화를 한다: NFKC → 폭 없는 문자(U+200B~U+200D, U+2060, U+FEFF) 삭제 → 대시(U+2010~U+2015, U+2212)를 `-`로, 따옴표(`“ ” „ « »`)를 `"`로, (`‘ ’ ‚`)를 `'`로 → 연속 공백을 공백 하나로 → 앞뒤 공백 삭제 → casefold. 이모지는 그대로 둔다. 검사 순서는 행 순서다. 숫자 토큰은 앞뒤가 숫자가 아닌 아라비아 숫자 묶음이다(`2026` 안의 `6`은 토큰이 아님).

| ID | 인용 상태 | 결과 | 이유 코드 |
|---|---|---|---|
| DT-010-1 | 없음 또는 빈 문자열 | 실패 | `quote_missing` |
| DT-010-2 | 정규화 뒤 10자 미만(서류 인용은 3자 미만. `Passport` 같은 짧은 서류명을 살림) | 실패 | `quote_too_short` |
| DT-010-3 | `...` 또는 `…`를 포함(여러 곳을 이어 붙임) | 실패 | `quote_elided` |
| DT-010-4 | 정규화한 본문의 부분 문자열이 아님 | 실패 | `quote_not_found` |
| DT-010-5 | 본문에는 있으나, 그 조건의 숫자 파라미터가 인용에 같은 값의 숫자 토큰으로 없음 | 실패 | `number_not_in_quote` |
| DT-010-6 | 위 어디에도 걸리지 않음 | 통과 | - |

**인용구에서 날짜 해석** (REQ-010-14·20). '완전 날짜'는 일·월(연도는 있을 수도)이다. 인식 형식: `Month D, YYYY`, `D Month YYYY`, `Month D`, `D Month`, `YYYY-MM-DD`, `DD.MM.YYYY`. 달 이름은 영어 전체·세 글자 약어(러시아어·우즈벡어는 Q3). `August 2027`처럼 일이 없는 '달-연도'는 완전 날짜가 아니며 DT-010-14 확인에만 쓴다. 게시일은 `P`라 쓴다. 연도 규칙(DT-010-8·9)으로 정한 해에 없는 날(예: 평년의 `February 29`)이면 다른 해를 찾지 않고 DT-010-11로 실패한다. '범위'(DT-010-10)는 접수 기간 인용에서만 받고, 다른 인용의 범위는 DT-010-13으로 본다.

| ID | 인용 속 날짜 | 연도 | 결과 | 이유 코드 |
|---|---|---|---|---|
| DT-010-7 | 완전 날짜 1개 | 있음 | 그 날짜 | - |
| DT-010-8 | 완전 날짜 1개 | 없음, `P`의 연도를 붙인 날짜 ≥ `P` − 30일 | `P`의 연도 | - |
| DT-010-9 | 완전 날짜 1개 | 없음, `P`의 연도를 붙인 날짜 < `P` − 30일 | `P`의 연도 + 1 | - |
| DT-010-10 | 범위: 같은 달 일 범위(`October 6-23`, `6-23 October`, `October 6-23, 2026`), 또는 완전 날짜 두 개를 `-`·`to`·`until`·`till`로 이은 것(`from January 12 to January 23`, `October 25 - November 5`, `12.01.2027 - 23.01.2027`) | 한쪽만 있으면 다른 쪽도 그 연도(시작 > 끝이 되면 시작 연도 −1). 둘 다 없으면 시작에 DT-010-8·9, 끝은 시작 연도(끝 < 시작이면 +1) | 시작 ≤ 끝인 두 날짜 | - |
| DT-010-11 | 완전 날짜 없음, 모르는 달 이름, 없는 날짜(`February 30`, 평년의 `February 29`), 범위 끝 < 시작 | - | 실패 | `date_unparseable` |
| DT-010-12 | 완전 날짜 있음 | 없음, 게시일도 없음 | 실패 | `published_on_missing` |
| DT-010-13 | 범위로 이어지지 않은 완전 날짜 2개 이상, 또는 접수 기간 밖 인용의 범위 | - | 실패 | `date_ambiguous` |
| DT-010-14 | (`validity_after`만) 완전 날짜 1개와 달-연도 1개 | - | 효력 기준일 + `months`개월의 연·월이 달-연도와 다르면 실패, 같으면 DT-010-7~9 결과 | `date_inconsistent` |

**경계 단어** (REQ-010-14). 접수 기간 인용에 날짜가 1개일 때와 `birth_year_range` 인용에만 쓴다. 단어는 정규화한 인용에서 날짜 앞에 있어야 하고, 긴 단어를 먼저 맞춘다(`on or after`가 `after`보다 먼저). 결과는 모두 포함 경계 날짜로 넘긴다(020 §3.3). 연 단위로 자르지 않으며 경계 연도 판단은 020이 한다(DT-020-23).

| ID | 날짜 앞 단어(영어) | 경계 | 접수 기간 | 출생 | 이유 코드 |
|---|---|---|---|---|---|
| DT-010-15 | `after` | 하한, 미포함 | `open_on` = 날짜 + 1일 | `born_from` = 날짜 + 1일 | - |
| DT-010-16 | `from`, `since`, `starting`, `on or after` | 하한, 포함 | `open_on` = 날짜 | `born_from` = 날짜 | - |
| DT-010-17 | `by`, `until`, `till`, `no later than`, `on or before`, `deadline` | 상한, 포함 | `deadline` = 날짜 | `born_to` = 날짜 | - |
| DT-010-18 | `before` | 상한, 미포함 | `deadline` = 날짜 − 1일 | `born_to` = 날짜 − 1일 | - |
| DT-010-19 | 없음, 또는 하한·상한 단어가 함께 있음 | - | 실패 | 실패 | `bound_unknown` |

**판 `kind`·`verification`** (REQ-010-9·12·16). 위에서부터 처음 맞는 행을 쓴다. '조건 오류'는 조건 인용 대조·날짜·경계 중 하나라도 실패한 것이다. `passed`인 판만 유효 판이 될 수 있다.

| ID | LLM 결과 | `is_opportunity` | 게시일 | `deadline` | 조건 | `kind` | `verification` | 이유 코드 |
|---|---|---|---|---|---|---|---|---|
| DT-010-20 | 부르지 않음(본문 20,000자 초과) | - | - | - | - | `null` | `held` | `too_long` |
| DT-010-21 | 다시 불러도 실패 | - | - | - | - | `null` | `extract_failed` | `llm_failed` |
| DT-010-22 | 성공 | `false` | 상관없음 | - | - | `info` | `passed` | - |
| DT-010-23 | 성공 | `true` | 있음 | 없음·실패 | - | `opportunity` | `held` | `window_missing` 또는 접수 기간 인용·날짜·경계 이유 코드 |
| DT-010-24 | 성공 | `true` | 있음 | 있음 | 0개 | `opportunity` | `held` | `no_conditions` |
| DT-010-25 | 성공 | `true` | 있음 | 있음 | 1개 이상 오류 | `opportunity` | `held` | 조건별 이유 코드 |
| DT-010-26 | 성공 | `true` | 없음 | 상관없음 | 상관없음 | `opportunity` | `held` | `published_on_missing` |
| DT-010-27 | 성공 | `true` | 있음 | 있음 | 모두 통과(`other` 포함 가능. 020이 `unknown`) | `opportunity` | `passed` | - |

**수집과 폴백** (REQ-010-2·5·8). 표시(`[CACHED]`·`[DEMO]`)는 DT-000-12~15가 정한다. '받기 실패'는 연결 오류, 15초 초과, 2xx가 아닌 응답, 본문을 못 찾음이다. 이 표는 개별 페이지 받기에 적용한다. 목록 페이지가 실패하면 그 출처에서 이번 실행에 받을 개별 페이지가 없을 뿐, 기존 공지의 `source_kind`·`snapshot_at`은 바꾸지 않는다(§4).

| ID | 모드 | 받기 | 최신 스냅샷 | 결과 | `notices.source_kind` / `snapshot_at` | 추출 |
|---|---|---|---|---|---|---|
| DT-010-28 | `live` | 성공 | 없음 또는 해시 다름 | 새 스냅샷·새 판 | `live` / `null` | 함 |
| DT-010-29 | `live` | 성공 | 해시 같음 | `last_seen_at`만 고침. 앞 실행이 폴백이었어도 `live`로 되돌림 | `live` / `null` | 안 함 |
| DT-010-30 | `live` | 실패 | 있음 | 최신 스냅샷 사용(DT-000-13) | `snapshot` / 그 스냅샷의 `fetched_at` | 그 해시의 판이 없을 때만 |
| DT-010-31 | `live` | 실패 | 없음 | 그 공지 건너뜀, `fetch_failed` 기록, 작업은 계속(CLI 종료 코드 0) | 바꾸지 않음 | 안 함 |
| DT-010-32 | `snapshot`·`demo_fixture` | 받지 않음 | - | 픽스처를 스냅샷으로 저장(DT-010-28·29와 같은 해시 규칙) | 모드 값 / `snapshot`이면 `meta.json`의 `fetched_at`, 아니면 `null` | 새 해시일 때 |

## 3. 인터페이스와 데이터 계약
Draft 동안 아래 표가 계약이다. 구현하면 `backend/app/schemas/`가 원본이 되고 `docs/contracts/`를 다시 생성한다([constitution](../constitution.md) 7). 새 환경변수는 없다. `LLM_BASE_URL`·`LLM_API_KEY`·`LLM_MODEL`·`DATABASE_URL`·`APP_ENV`(000 §3.5)만 쓰고, 이 spec의 제한값(20개, 15초, 60초, 20,000자, 280자, 10자·3자, 30일)은 코드 상수다.

### 3.1 작업 입력
- CLI: `python -m app.jobs pipeline [--mode live|snapshot|demo_fixture] [--path DIR] [--llm live|recorded] [--allow-demo]`. 기본값은 `live`, `live`. `--path`는 `snapshot`·`demo_fixture`에서 필수이며 **공지 디렉터리 하나**(`fixtures/notices/{real|demo}/<이름>/`)를 가리킨다.
- 대시보드: `POST /admin/jobs/pipeline`의 본문(선택) `PipelineRunRequest{mode, path, llm}`. 없으면 CLI 기본값과 같다. 응답은 000의 `JobAccepted`. `path`는 `fixtures/notices/real/`(`snapshot`)·`fixtures/notices/demo/`(`demo_fixture`) 아래 **단일 공지 상대 경로**만 받고, 절대 경로·`..`·심볼릭 링크로 그 밖을 가리키면 422(`invalid_request`)다.
- 픽스처 디렉터리 `fixtures/notices/{real|demo}/<이름>/`: `page.html`(원문 그대로), `meta.json`(`id`, `source_url`, `source_kind`, `fetched_at`, `published_on`), `llm.json`(선택, 녹화한 `LlmExtraction`). 실제 공지 2건은 T-07이 만든다.

### 3.2 LLM 출력 `LlmExtraction` (LLM에 보이는 스키마, 날짜 필드 없음)
| 필드 | 타입 | 뜻 |
|---|---|---|
| `is_opportunity` | `bool` | SPAS 후보에게 신청·서류 제출 기간을 여는 공지인가 |
| `window_quote` | `str \| null` | 접수 기간이나 마감을 담은 원문 인용 |
| `deadline_may_change_quote` | `str \| null` | 일정이 바뀔 수 있다는 원문 인용 |
| `submit_where_quote` | `str \| null` | 접수 장소 원문 인용 |
| `conditions` | `list[LlmCondition]`(10개 이하) | 대상 조건 |
| `documents` | `list[{quote: str}]`(15개 이하) | 내야 할 서류 인용 |

제목은 LLM이 내지 않는다(`html_title`을 쓴다). `LlmCondition` = `type`, `evidence_quote`, `alt_group`(`str \| null`), 그리고 아래 표의 파라미터(나머지는 `null`이어야 하며 어기면 REQ-010-9의 검증 실패). 숫자 범위는 JSON Schema `minimum`·`maximum`으로도 준다.

| `type` | LLM 파라미터 | 코드가 인용에서 해석 | 020 `params` (020 §3.3) |
|---|---|---|---|
| `validity_after` | `months: int`(0 이상) | 완전 날짜 → `anchor_date` (DT-010-7~14) | `anchor_date`, `months` |
| `expiring_within_months` | `months: int \| null`(1 이상, 공지에 숫자가 없으면 `null`) | 완전 날짜가 있으면 `anchor_date`, 없으면 `null` | `anchor_date`, `months` (`null`이면 020이 `inferred`로 채움) |
| `on_list` | 없음 | 없음 | 없음(사용자 자기 신고, 명단 파일은 보지 않음) |
| `birth_year_range` | 없음 | 날짜 + 경계 단어 → 한쪽 포함 경계 (DT-010-15~19) | `born_from` 또는 `born_to`(`date`). 양쪽 경계는 인용 2개라 조건 2개 |
| `min_score` | `min_score: int`(0~200) | 없음 | `min_score` |
| `industry` | `industries: list[Industry]`(1개 이상) | 없음 | `industries`(후보의 현재 명부 업종) |
| `registration_pending` | 없음 | 없음 | 없음(신규 시험 합격 후 명부 등록 승인 대기 중 대상군. 이미 등록된 SPAS 프로필 사용자는 020에서 `fail`) |
| `other` | 없음 | 없음 | 없음(`evidence_quote`가 확인할 내용, 020이 `unknown`) |

`Industry`는 020 §3.2의 값(`manufacturing`\|`construction`\|`agriculture`\|`fishery`\|`service`)을 그대로 쓴다. 조선 같은 다른 업종 문구는 `other`로 뽑는다(Q6).

### 3.3 020으로 넘기는 계약 (020 §3.3 `NoticeForRules`·`Condition`과 같은 이름)
| 모델 | 필드 | 타입 |
|---|---|---|
| `NoticeForRules` | `id`, `version` | `str`, `int`(유효 판 번호) |
| | `kind`, `verification` | `opportunity`\|`info`, `passed`(유효 판만 넘기므로 늘 `passed`) |
| | `published_on` | `date`(`opportunity`는 DT-010-26으로 늘 있음. `info`인데 없으면 넘기지 않음) |
| | `open_on`, `deadline` | `date \| null`(없으면 020은 비교를 건너뜀), `date`(포함. `opportunity`는 늘 있음) |
| | `deadline_may_change` | `bool` |
| | `source_kind`, `source_url`, `snapshot_at` | `SourceKind`(000 §3.4), `str`, `datetime \| null`(`notices`의 현재 값, DT-010-28~32. `snapshot`이면 필수) |
| | `conditions` | `list[Condition]` |
| `Condition` | `id`, `notice_id`, `type`, `group`, `params`, `evidence_quote` | `str`, `str`, 8종, `int`, §3.2 표, `str` |

- `Condition.id` = `c` + UTF-8 SHA-256(`type + "|" + json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "|" + 정규화한 evidence_quote`)의 앞 10자리 16진수(빈 params는 `{}`, 날짜는 ISO 문자열). 같은 내용이면 판이 바뀌어도 같은 id라 020의 `input_hash`가 불필요하게 바뀌지 않는다. 한 판 안에서 id가 같은 조건은 하나만 남긴다.
- `group`: LLM의 `alt_group`이 `null`인 조건은 저마다 새 묶음, 같은 `alt_group` 문자열은 한 묶음으로 하고, 처음 나온 순서대로 1부터 번호를 붙인다(묶음 안 OR, 묶음끼리 AND는 020이 평가).
- 판 이력 `NoticeEvent` = `notice_id`, `version`, `kind`(`notice_verified`\|`deadline_changed`), `old_deadline`, `new_deadline`, `created_at`(`RealClock`). `(notice_id, version, kind)`는 유일하다. 050 이력·감사 화면만 읽고 020·030의 입력이 아니다.

### 3.4 저장
| 테이블 | 키 | 주요 열 |
|---|---|---|
| `notices` | `id` | `source_url`, `source_kind`, `snapshot_at`, `current_version`(유효 판, `null` 가능), `latest_version`, `last_seen_at` |
| `notice_snapshots` | `id` | `notice_id`, `content_hash`, `raw_html`, `body_text`, `html_title`, `published_on`, `source_kind`, `fetched_at` |
| `notice_versions` | `(notice_id, version)` | `snapshot_id`, `kind`, `verification`, `hold_reason`(`str \| null`, 이슈 없는 보류 코드), `extraction`(JSON), `rules_input`(`NoticeForRules` JSON, `passed`만), `issues`(`list[VerificationIssue]`) |
| `extraction_cache` | `(content_hash, prompt_version, model)` | `extraction`(JSON) |
| `notice_summaries` | `(content_hash, lang)` | `text` |
| `notice_events` | `(notice_id, version, kind)` | §3.3 |
| `extraction_runs` | `id` | `run_id`, `notice_id`, `version`, REQ-010-22의 기록(050 REQ-050-13 연계) |

`VerificationIssue` = `target`(`window` \| `conditions[i]` \| `documents[i]` \| `deadline_may_change` \| `submit_where`), `code`(§2.2 이유 코드), `severity`(`error` \| `warn`).

### 3.5 API `GET /notices/{id}` (인증 initData, 000 §3.3)
- 200 `NoticeDetail` = `id`, `title`(사용자 `lang` 요약, 없으면 `html_title`), `html_title`, `source_kind`, `source_url`, `snapshot_at`, `published_on`, `open_on`, `deadline`, `deadline_may_change`, `conditions`(`Condition` 목록, 근거 인용 포함), `documents`(`list[str]`), `submit_where`(검증된 인용 또는 `null`), `calendar_url`(`str \| null`, 030 §3.1 규칙). 값은 유효 판과 `notices`의 현재 출처 값에서 가져온다.
- 404 `notice_not_found`: id가 없거나, 유효 판이 없거나(`held`·`extract_failed`만 있음), 유효 판이 `kind=info`다. 개인 판정은 이 응답에 넣지 않는다(020 `/opportunities`).

불변식:
- 유효 판의 모든 날짜(`open_on`, `deadline`, `anchor_date`, `born_from`, `born_to`)는 검증을 통과한 인용에서 코드가 해석한 값이다. `LlmExtraction` 스키마에는 `date`·`datetime` 필드가 없다.
- `NoticeForRules`·`NoticeEvent`는 `passed` 판에서만 생긴다. `held`·`extract_failed` 판은 판정·발송으로 가지 않는다.
- `source_kind == "snapshot"` ⇔ `snapshot_at != null`. `live`·`snapshot` 공지의 날짜는 원문 해석값 그대로다(REQ-000-30). 010의 결과는 기준일에 따라 바뀌지 않는다(REQ-010-20).

## 4. 예외·폴백·보안 경계
| 실패 | 처리 | 관련 |
|---|---|---|
| 목록 페이지(gov.uz 목록, t.me/s) 받기 실패 | 그 출처의 새 공지는 이번 실행에서 못 찾음. `list_fetch_failed` 기록. 이미 저장한 공지의 `source_kind`·`snapshot_at`·유효 판은 그대로(받으려 하지 않았으므로 폴백도 아님) | REQ-010-1 |
| 개별 페이지 받기 실패 | 최신 스냅샷 `[CACHED]`, 없으면 건너뜀. 다음에 성공하면 `live`로 되돌림 | DT-010-29~31 |
| GitHub Actions 러너에서 gov.uz 접속이 막힘 | 위 두 행과 같음. 수집 위치 변경은 Q2 | [ADR-0001](../decisions/0001-tech-stack.md) 확인할 것 |
| Qwen 장애·시간 초과·스키마 불일치 | 한 번 다시 시도 → `extract_failed`, 이전 유효 판 유지. 같은 본문은 캐시. 시연은 `--llm recorded` | REQ-010-9~11, DT-010-21 |
| 검증 실패 | 복구 가능한 오류면 최대 2회 재추출(REQ-010-23). 그래도 실패하면 `held`, 판정·발송 안 함, 이전 유효 판 유지, 판단 과정 화면(050)에 이유 코드 표시 | DT-010-23~26, REQ-010-19·23 |

보안 경계:
- LLM 입력은 시스템 프롬프트와 공지 본문뿐이다. 재추출(REQ-010-23)에는 LLM 자신의 이전 답과 오류 코드 목록만 더한다. 사용자 프로필·telegram user id·명단 파일 내용은 넣지 않는다(REQ-000-28). 첨부 링크는 본문에서 지우고 따라가지 않는다(REQ-010-3).
- 공지 본문은 바깥 글이라 LLM에게 지시하는 문장이 섞일 수 있다. LLM에는 도구가 없고, 출력은 스키마 밖 필드를 받지 않으며, 사용자에게 보이는 값(날짜·조건·서류·접수 장소)은 모두 원문 인용 대조를 거친다. 제목은 HTML에서 코드로 꺼낸다.
- `demo_fixture`는 `demo:` id만, `snapshot`은 실제 id만 받는다(REQ-010-6). 실제 공지의 날짜를 바꾼 픽스처를 만들지 않는다([constitution](../constitution.md) 5, [ADR-0003](../decisions/0003-demo-clock.md)).
- `PipelineRunRequest.path`는 픽스처 디렉터리 밖을 읽지 못한다(§3.1). 수집 요청에는 사용자·팀 정보를 넣지 않는다(일반 User-Agent).

## 5. 수락 기준
- **AC-010-1** 조선 훈련 공지(229236) 리플레이가 원문대로 추출된다
  - Given `fixtures/notices/real/229236/`(게시일 2026-10-06)과 녹화 `llm.json`이 있다
  - When `pipeline --mode snapshot --llm recorded`를 돌린다
  - Then 판은 `kind=opportunity`, `verification=passed`이고 네트워크·LLM 호출이 0번이다. "Document submission — October 6–23"에서 `open_on=2026-10-06`, `deadline=2026-10-23`(DT-010-8·10), "at least 6 months after February 5, 2027, meaning they are valid until August 2027"에서 `validity_after`의 `anchor_date=2027-02-05`, `months=6`(DT-010-14 일치), 2026 승인 대기 문구는 같은 묶음의 `registration_pending`, `min_score=80`(80점 미만 자격증 대안은 같은 묶음의 `other`), "born after January 1, 1992"에서 `born_from=1992-01-02`(DT-010-15), "born by December 31, 2006"에서 `born_to=2006-12-31`(DT-010-17), `deadline_may_change=true`, `source_kind=snapshot`, `snapshot_at`=`meta.json`의 `fetched_at`이다. 전체 값은 T-07의 `fixtures/expected/229236.extraction.json`과 같다
- **AC-010-2** 업종 전환 공지(231352)는 명단 파일 없이 조건만 넘긴다
  - Given `fixtures/notices/real/231352/`(게시일 2026-10-08, 본문에 명단 PDF 링크가 있음)과 녹화 `llm.json`이 있다
  - When `pipeline --mode snapshot --llm recorded`를 돌린다
  - Then 판은 `passed`이고 "by 18 October"에서 `deadline=2026-10-18`(DT-010-8·17), `open_on=null`, `published_on=2026-10-08`이다. 조건은 `on_list`, `industry`(`industries=[manufacturing]`), `expiring_within_months`(`anchor_date=null`, `months=null`)이고, `body_text`에 PDF 링크가 없으며 그 링크로 요청을 보내지 않았다
- **AC-010-3** LLM이 지어낸 날짜는 나가지 않는다
  - Given `govuz:231352`의 1판이 유효 판(`deadline=2026-10-18`)이고, 원문이 바뀌어 새 해시가 됐으며, LLM이 본문에 없는 `window_quote` "by 25 October"를 낸다
  - When `pipeline`을 돌린다
  - Then 2판은 `held`(`window`, `quote_not_found`)이고 `NoticeEvent`가 생기지 않으며, `current_version=1`이고 `NoticeForRules`와 `GET /notices/govuz:231352`는 1판 값을 준다
- **AC-010-4** 개별 페이지가 막혀도 스냅샷으로 이어 가고, 복구되면 `live`로 돌아온다
  - Given `govuz:231352`의 스냅샷과 유효 판이 저장돼 있고, gov.uz 목록 페이지는 받히며 그 목록에 231352가 있지만 231352 개별 페이지 요청은 시간을 넘긴다
  - When `pipeline --mode live`를 돌리고, 개별 페이지가 같은 본문으로 복구된 뒤 한 번 더 돌린다
  - Then 첫 실행에서 그 공지는 `source_kind=snapshot`, `snapshot_at`=스냅샷 `fetched_at`(`[CACHED]`, DT-000-13)이고 LLM은 불리지 않으며 CLI 종료 코드는 0이다. 두 번째 실행에서는 `source_kind=live`, `snapshot_at=null`이고 새 판이 없다(DT-010-29)
- **AC-010-5** 마감 변경은 유효 판에 반영되고 이력은 한 번만 남는다
  - Given 1판이 유효 판(`deadline=2026-10-18`)이고, 원문이 "by 25 October"로 실제로 바뀌었다
  - When `pipeline`을 두 번 돌린다
  - Then 첫 실행에서 2판이 `passed`·유효 판이 되어 `NoticeForRules.deadline=2026-10-25`이고, `NoticeEvent` `deadline_changed`(2026-10-18 → 2026-10-25)가 1건 생긴다. 두 번째 실행은 새 판·새 이벤트를 만들지 않는다

## 6. 테스트 매핑
| ID | 테스트 |
|---|---|
| DT-010-1~6 | `backend/tests/ingest/test_quote_verify.py::test_quote_verify` (parametrize) |
| DT-010-7~14 | `backend/tests/ingest/test_date_parse.py::test_parse_quote_date` (parametrize) |
| DT-010-15~19 | `backend/tests/ingest/test_date_parse.py::test_bound_words` (parametrize) |
| DT-010-20~27 | `backend/tests/ingest/test_version_status.py::test_kind_and_verification` (parametrize) |
| DT-010-28~32 | `backend/tests/ingest/test_collect.py::test_collect_fallback` (parametrize) |
| AC-010-1 | `backend/tests/replay/test_real_notices.py::test_shipbuilding_229236` |
| AC-010-2 | `backend/tests/replay/test_real_notices.py::test_sector_switch_231352` |
| AC-010-3 | `backend/tests/jobs/test_pipeline.py::test_fabricated_date_held` |
| AC-010-4 | `backend/tests/jobs/test_pipeline.py::test_fetch_fail_uses_snapshot_then_recovers` |
| AC-010-5 | `backend/tests/jobs/test_pipeline.py::test_deadline_changed_once` |
| REQ-010-3·7 | `backend/tests/ingest/test_body_text.py::test_attachment_links_removed`, `backend/tests/llm/test_extract_input.py::test_only_body_sent` |
| REQ-010-11·14 | `backend/tests/api/test_admin_jobs.py::test_pipeline_request_validation`, `backend/tests/schemas/test_extraction_schema.py::test_no_date_fields` |
| REQ-010-16 | `backend/tests/schemas/test_rules_contract.py::test_notice_for_rules_matches_020` (020 입력 모델과 같은 필드) |
| REQ-010-23 | `backend/tests/ingest/test_reextract.py` |
| REQ-010-21 | `backend/tests/ingest/test_summary.py::test_summary_rejects_long_digits_and_cyrillic` |

## 7. 열린 질문
*(2026-12-13 확정으로 닫힌 항목: Q3 P0 영어 파싱 한정·비영어 `tme:` held 유지, Q4 229236 ②=`registration_pending`·④=`other`, Q5 `born_from=1992-01-02`, Q9 `held` 수동 승인 API P1 보류, Q15 000 역반영, Q16 `docs/glossary.md` 반영.)*
- [Q1] gov.uz 영어 뉴스 목록 URL과 `t.me/s/uzmigration` HTML 선택자는 수집 구현 때 확인한다(개별 페이지 DOM은 `fixtures/README.md §1.3`에서 확인됨).
- [Q2] GitHub Actions 러너(미국 IP)에서 gov.uz 접속 가능 여부는 배포 세팅 때 확인한다([ADR-0001](../decisions/0001-tech-stack.md)).
- [Q6] `Industry`에 `shipbuilding`을 두지 않았다(020 Q5와 연계). 바뀌면 같이 고친다.
- [Q8] 조건 0개 기회 공지(`no_conditions` → `held`)와 `is_opportunity=false`(`info`) 대시보드 표시(Q10)는 운영 중 필요하면 P1 수동 승인 API와 함께 연다.
- [Q11] 영어 숫자 단어(`"six months"`)와 한 인용 두 출생 경계(`"born between 1992 and 2006"`, Q12)는 실제 공지 사례가 늘면 확장한다.
- [Q13] 제안 상수값(목록 20개, 1초/15초, LLM 60초/재시도 1회, 20,000자, 인용 10자/서류 3자, 30일, 요약 280자)과 Qwen `response_format=json_schema` 지원 여부(Q14)는 구현·세팅 때 확인한다.

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
| 2026-12-12 | Draft | 본문 작성 (coder(Claude)): 수집·폴백, LLM 출력 스키마, 근거 인용 대조, 인용구 날짜·경계 해석, 판 상태·이벤트, 020 전달 계약, `GET /notices/{key}` | REQ-010-1~22, DT-010-1~32, AC-010-1~5 |
| 2026-12-13 | Draft | r1 리뷰 반영 (coder(Claude)): 020 §3.3에 맞춰 `NoticeForRules`·`Condition`으로 계약 통일(`id`·`open_on`·`deadline`·`kind`/`verification`·`snapshot_at`·`group`·`params`·`industries`·`Condition.id`), 기회 공지 게시일 필수(R1), 출생 경계를 포함 날짜 `born_from`·`born_to`로 넘기고 숫자 범위 추가(R2), 접수 장소 인용 검증(R3), 개별 페이지 폴백·복구 시 `source_kind` 규칙(R4), 두 날짜 범위·'효력 기준일' 용어(R5), `NoticeEvent`를 050 이력용으로 한정, 윤년·경로 제한·`html_title`·uz/ru 링크·서류 인용 길이(S1~S4) | REQ-010-2·4·9·11·13·15~18·21, DT-010-2·10·11·13·14·15~18·20~32, AC-010-1~5 |
| 2026-12-13 | Approved | 사용자 결정 반영(`registration_pending` 8번째 조건 추가, `body_text` 추출·`Condition.id` 직렬화·`NoticeDetail.calendar_url`·`extraction_runs.run_id`/`version`·`hold_reason`·`path` 단일 디렉터리·`AC-010-1` 오타 수정) 및 승인 (agy) | REQ-010-3·8, §3.1~3.5, AC-010-1 |
| 2026-12-22 | Approved | T-28 구현 사후 동기화: 검증 피드백 재추출(복구 가능 오류 최대 2회, 실패 항목 선택 병합, 재추출 후 캐시, `recorded`·캐시 제외, 최종 `held`) 추가. 사용자 승인 (Claude) | REQ-010-7·23, §4·6 |
| 2026-12-22 | Approved | polish r1 R2 반영: `window_missing`을 둘로 나눔(인용이 없으면 재추출 안 함, 인용은 있으나 마감일이 없으면 최대 2회 재추출). 코드 동작은 그대로. 사용자 지시 (Claude) | REQ-010-23 |
