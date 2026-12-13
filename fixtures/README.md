# fixtures

리플레이·CI·시연 폴백용 입력과 기대값이다. 형식은 [010 §3.1](../docs/specs/010-ingestion-extraction.md), 쓰임은 [000 §3.6](../docs/specs/000-overview.md)을 따른다.

| 경로 | 내용 | 만든 작업 |
|---|---|---|
| `notices/real/<번호>/` | 실제 gov.uz 공지 원문 스냅샷(`page.html`, `meta.json`, `llm.json`) | T-07 |
| `notices/demo/` | `[DEMO]` 가상 공지 | T-06 이후 |
| `expected/` | 실제 공지 2건의 추출 기대값과 2026 리플레이 판정 기대값([expected/README.md](expected/README.md)) | T-07 |
| `.gitattributes` | `page.html`을 줄바꿈 변환 없이 바이트 그대로 보관 | T-07 |

## 1. 실제 공지 스냅샷 (T-07)
### 1.1 받은 방법
- 2026-12-13 07:44 UTC에 `curl`로 `https://gov.uz/en/migration/news/view/<번호>` 두 쪽만 받았다. 일반 User-Agent(`Mozilla/5.0 (Windows NT 10.0; Win64; x64)`), 1초 간격, 둘 다 HTTP 200. gov.uz 접속은 막히지 않았다(이 PC 기준. GitHub Actions 러너에서 되는지는 010 Q2로 남는다).
- 본문의 첨부 링크(명단 PDF, 예상 문제 PDF)는 요청하지 않았고 저장하지 않았다([constitution](../docs/constitution.md) 3). `page.html` 안에는 링크 주소 글자만 원문 그대로 남아 있다.
- 원문 의도를 확인하려고 같은 공지의 러시아어·우즈벡어 판(`/ru/`·`/uz/`, 4쪽)을 읽기만 했고 저장하지 않았다. §3에서 그 내용을 인용한다. 이 4번의 요청이 허용 범위 밖이라고 보면 T07-Q14를 보라.

### 1.2 파일
| 공지 | 제목(`<title>`) | 게시일(`published_on`) | `fetched_at` | 원문 '최종 수정' 표시 | `page.html` SHA-256 |
|---|---|---|---|---|---|
| `govuz:229236` | LONG-AWAITED SELECTION: A NEW OPPORTUNITY IN THE SHIPBUILDING SECTOR WITH HD HYUNDAI! | 2026-10-06 (`2026-10-06 12:00:00`) | 2026-12-13T07:44:53Z | 2026-10-07 11:41:05 | `3db3de01db304d8653d22a5a5bfea76ddf19efa527868feb4485eba5556d0795` |
| `govuz:231352` | ATTENTION: CANDIDATES IN KOREA’S SPAS DATABASE! | 2026-10-08 (`2026-10-08 21:25:00`) | 2026-12-13T07:44:55Z | 2026-10-12 12:29:56 | `566ae908c812354d4883ec86608c95726a5f325c1e8a69cf33233eb396b3e83a` |

- `page.html`: 응답 본문 그대로다(줄바꿈 CR/LF 섞임 포함). 고치지 않는다.
- `meta.json`: 010 §3.1의 다섯 필드만 둔다. `fetched_at`은 응답 `Date` 헤더(UTC)이고, `published_on`은 게시 시각 표시의 날짜 부분이다. 공지 날짜는 원문 그대로이며 바꾸지 않았다([constitution](../docs/constitution.md) 5).
- `llm.json`: 녹화한 `LlmExtraction`(010 §3.2). Qwen을 실제로 부른 결과가 아니라 coder(Claude)가 원문을 보고 '이 스키마에 맞는 올바른 출력'으로 손으로 쓴 것이다. 모든 인용은 §1.4 기준으로 만든 본문 글에 글자 그대로 있다(스크립트로 확인). 날짜 필드는 없다.

### 1.3 HTML 구조 (010 Q1 답)
gov.uz는 Next.js 서버 렌더링 쪽이다. 같은 본문이 DOM과 `self.__next_f.push(...)` 스크립트(JSON 이스케이프)에 두 번 들어 있으므로, 수집 코드는 문자열 검색이 아니라 DOM에서 읽어야 한다.

| 항목 | 위치 | 예 |
|---|---|---|
| 본문 | `div.body_body__zxQsX` 안 | `<p>`, `<blockquote>`, `<br />`, `<strong>`, `<em>`, `<a>` |
| 제목 | `<title>`, `h2.content_title__25MTu` (둘이 같음) | |
| 게시 시각 | `h3.view_date__meolw`의 첫 글 | `2026-10-06 12:00:00` (시간대 표시 없음) |
| 최종 수정 | `p.content_updatedAt__k0eTE` | `Latest update: 2026-10-07 11:41:05` |

클래스 이름 뒤의 해시(`__zxQsX` 등)는 사이트를 다시 배포하면 바뀔 수 있다. 접두어(`body_body__`, `view_date__`)로 찾는 것을 제안한다.

### 1.4 기대값을 만들 때 쓴 본문 글 기준 (가정)
010은 `body_text`를 "원문 HTML에서 공지 본문만 꺼낸 글"이라고만 한다. 기대값은 아래 기준으로 만들었다(T07-Q5·Q6).
- `div.body_body__*` 안의 글만 쓴다. HTML 엔티티는 풀고, 인라인 태그(`strong`, `em`, `a`, `span`)는 구분자 없이 이어 붙인다. `<br>`과 블록 태그(`p`, `blockquote`, `div`, `li`)는 줄바꿈으로 바꾼다.
- 첨부 링크(REQ-010-3)는 `<a>` 요소를 글째 지운다. 229236의 `View the sample questions`(예상 문제 PDF), 231352의 `Check the list`(명단 PDF)가 지워져 `👉 👈`만 남는다.
- `docs.google.com` 링크(`Application form`, `Undertaking`)와 gov.uz 지부 주소 링크는 첨부가 아니므로 글이 남는다.

## 2. 기대값 요약
자세한 내용은 [expected/README.md](expected/README.md).
- 229236: `opportunity`·`passed`, `open_on=2026-10-06`, `deadline=2026-10-23`, `deadline_may_change=true`, 조건 6개·묶음 4개(효력 OR 승인 대기, 점수 OR 자격증, 출생 하한, 출생 상한).
- 231352: `opportunity`·`passed`, `open_on=null`, `deadline=2026-10-18`, `deadline_may_change=false`, 조건 3개·묶음 3개(`on_list`, `expiring_within_months`(추정), `industry`).

## 3. 원문에서 확인한 것
- **229236 대상 목록의 구조(010 Q4, 020 Q3).** "Who can participate?" 아래 ▪️ 네 줄이 있다: ① 효력이 2027-02-05 뒤 6개월 이상, ② 2026 EPS-TOPIK 합격 후 SPAS 등록 승인 중, ③ 제조업 EPS-TOPIK 80점 이상, ④ "Those who scored less than 80 points but have a TOPIK or “King Sejong” certificate". 'or'라는 말은 없지만 ①과 ②는 이미 등록된 사람과 아직 등록 승인 중인 사람이라 함께 맞을 수 없고, ③과 ④는 80점 이상과 80점 미만이라 함께 맞을 수 없다. 러시아어("в случае получения менее 80 баллов имеют сертификат…")와 우즈벡어 판도 같은 네 줄 구조다. 그래서 ①·② 한 묶음, ③·④ 한 묶음(묶음 안 OR)으로 뽑았다(T07-Q1·Q2).
- **④ 자격증 대안은 v4·spec에 없던 내용이다.** v4 출처 4 인용에서 빠져 있었다.
- **"born after January 1, 1992"(010 Q5, 020 Q2).** 영어 "Those born after January 1, 1992", 러시아어 "родившиеся после 1 января 1992 года"(1992년 1월 1일 이후에 태어난), 우즈벡어 "1992 йил 1 январдан кейин"(1992년 1월 1일 뒤) 모두 '뒤'다. 러시아어 상한은 "до 31 декабря 2006 года включительно"(2006년 12월 31일까지 포함)라고 '포함'을 적었는데 하한에는 그런 말이 없다. 글자로는 1월 1일 미포함이 맞지만, 이주청이 1992년생 전체를 뜻했는지는 원문만으로 알 수 없다(T07-Q3).
- **효력 조건의 경계(020 Q2 앞부분).** 러시아어 "истекает не ранее чем через 6 месяцев после 5 февраля 2027 года"(2027-02-05 뒤 6개월보다 이르지 않게 만료)는 `만료 ≥ 2027-08-05`(포함) 해석과 맞는다.
- **AC-010-1의 인용 글자.** 원문 HTML은 `…after February 5, 2027</strong>, meaning…`이라 본문 글은 "February 5, 2027, meaning"이다. AC-010-1의 "February 5, 2027 , meaning"(쉼표 앞 공백)은 원문에 없다. 태그 경계에 공백을 넣어 글을 뽑은 흔적(v4 인용)으로 보인다(T07-Q5).
- **231352의 마감 문구는 두 곳이다.** "contact the Migration Agency branch in your area of residence by 18 October"와 "Applications will be accepted until 18 October 2026!". 날짜가 같으므로 AC-010-2대로 앞의 것을 `window_quote`로 썼다. 본문의 "19–23 October — manufacturing and mining", "26–30 October — services and other sectors"는 사용자 선발 기간이지 접수 기간이 아니다(T07-Q11).
- **231352에는 일정 변경 문구와 서류 목록이 없다.** `deadline_may_change_quote=null`, `documents=[]`.

## 4. 열린 질문
T-07이 정하지 못했거나, 정했지만 사용자 확인이 필요한 것이다. 각 항목의 '바꾸면'은 다른 쪽을 고르면 [expected/](expected/) 값이 어떻게 바뀌는지다.

**원문 해석 (사용자 결정)**
- [T07-Q1] **229236 ① 효력 OR ② 승인 대기.** 010 Q4 제안대로 ②를 ①과 같은 `alt_group`의 `other`로 뽑았다(§3 구조 근거). 그래서 효력이 모자란 A는 `not_eligible`이 아니라 `needs_check`(`unsupported_condition`, `validity_too_short`)가 된다(DT-020-41). 손으로 쓴 AC-020-1·2와 v4 시연 서술("2026-12·2027-02 묶음은 조건 불충족")과 다르다. 바꾸면(②를 빼면): A `not_eligible`(`validity_too_short`), C `needs_check`(`validity_boundary_month`), C 정확한 만료일 2027-08-01 `not_eligible`(`validity_too_short`)로 AC-020-1·2와 같아진다. 020 Q3의 `registration_pending` type을 더하면 우리 사용자(이미 등록됨)는 그 조건이 `fail`이 되어 A가 `not_eligible`로 돌아간다. 어느 쪽인지 사용자가 정하고, 정해지면 010·020(필요하면 type 추가)과 이 기대값을 같이 고친다.
- [T07-Q2] **229236 ③ 80점 이상 OR ④ 80점 미만 + TOPIK·세종 자격증.** ④를 ③과 같은 `alt_group`의 `other`로 뽑았다. 75점 사용자(S75)는 `needs_check`(`unsupported_condition`, `score_below_min`)다. 바꾸면(④를 빼면): S75 `not_eligible`(`score_below_min`). 프로필에 자격증 항목이 없어 규칙으로는 풀 수 없다.
- [T07-Q3] **"born after January 1, 1992".** 기대값은 지금 010 DT-010-15대로 `born_from=1992-01-02`다. 그래서 1992년생(Y1992)은 `needs_check`(`birth_boundary_year`, DT-020-23)다. 020 Q2·AC-020-1(손 픽스처)의 `1992-01-01`(포함)을 고르면 Y1992는 `eligible`이 된다. 세 언어 원문 모두 '뒤'라서 원문으로는 결론이 나지 않는다(§3). 010 Q5와 같은 질문이다.
- [T07-Q4] **229236 '🚫 Note'의 결격 사유를 조건으로 뽑지 않았다.** "Those who have previously violated the law in Korea, been fined, worked illegally, or been denied a visa due to forged documents cannot submit their applications!"는 신청 자격을 막는 문장이지만, "Who can participate?"·"Age limit" 밖의 안내이고 020에 '해당하지 않아야 함' type이 없다. `other`(AND)로 뽑으면 229236에서 `eligible`인 사람이 없어지고 모두 `needs_check`가 된다. "Candidates who do not meet the minimum assessment criteria will be excluded…"는 선발 뒤 평가 이야기라 조건이 아니라고 봤다. 결격 사유를 화면에만 보일지(조건 아님), 부정 조건 type을 둘지 사용자가 정한다.

**spec과 원문이 어긋난 점 (spec 담당자가 고칠 것, 이 작업은 spec을 고치지 않음)**
- [T07-Q5] **AC-010-1의 인용 "February 5, 2027 , meaning"은 원문 글과 다르다**(§3). `llm.json`은 실제 글 "…February 5, 2027, meaning they are valid until August 2027"을 쓴다. 010이 본문 글을 만들 때 인라인 태그 경계에 공백을 넣으면 `<strong>`을 가로지르는 인용(효력·점수 조건)이 `quote_not_found`가 된다. 010 §1.1이나 REQ-010-3에 §1.4 같은 본문 글 규칙(인라인은 붙이고 블록·`<br>`은 줄바꿈)을 적고, AC-010-1 인용 글자를 고칠 것을 제안한다.
- [T07-Q6] **본문 글 규칙이 정해지지 않아 `content_hash`를 기대값에 넣지 않았다.** 첨부 링크를 지울 때 링크 글도 지우는지, 블록 경계를 무엇으로 바꾸는지에 따라 해시가 달라진다. 규칙이 정해지면 기대값에 더한다.
- [T07-Q7] **`Condition.id` 직렬화를 가정했다.** 010 §3.3은 "키 순서로 직렬화한 `params`"라고만 한다. 기대값은 `type + "|" + json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "|" + 정규화한 evidence_quote`의 UTF-8 SHA-256 앞 10자리 16진수에 `c`를 붙였다. `params`가 없는 type은 `{}`, 날짜는 ISO 문자열이다. 구현이 다르게 직렬화하면 id가 바뀌고, 020 `codes`가 (`group`, `condition_id`) 순서라 같은 묶음 안 코드 순서도 바뀔 수 있다(A의 `unsupported_condition`이 `validity_too_short`보다 앞인 것은 id 순서 때문이다). 010에 직렬화 방식을 적을 것을 제안한다.
- [T07-Q8] **`ConditionResult.threshold`·`user_value` 문자열 형식을 가정했다.** 020은 "ISO 날짜·구간·숫자"라고만 한다. AC-020-1 예(기준값 `2027-08-05`, 사용자 값 `2027-02-01~2027-02-28`)를 따라 구간은 `lo~hi`, 하루면 날짜 하나, 출생 기준값은 `born_from~born_to`(없는 쪽은 빈 문자열), 만료 임박 기준값은 `anchor~T`, 업종 기준값은 쉼표 목록으로 했다. `pass` 조건은 `code`·`threshold`·`user_value`를 `null`로 뒀다. 형식이 정해지기 전까지 테스트는 `status`·`codes`·조건별 `result`·`code`·`inferred`를 먼저 비교할 것을 제안한다.

**출처·시점**
- [T07-Q9] **스냅샷은 2026-12-13 판이다.** 두 공지 모두 게시 뒤 고쳐졌다('최종 수정' 2026-10-07, 2026-10-12). 후보자가 10-06·10-08에 본 글과 다를 수 있으나 이전 판은 구할 수 없다. 리플레이 기준일(2026-10-08)보다 `snapshot_at`(2026-12-13)이 늦어 `[CACHED]` 표시 시각이 어색할 수 있다. 표시 방법은 000·050이 정한다.
- [T07-Q10] **게시 시각의 시간대가 원문에 없다**(`2026-10-08 21:25:00`). 타슈켄트 시각으로 보이지만 확인하지 못했다. 날짜 부분만 쓰므로 지금은 영향이 없다.
- [T07-Q11] **231352에서 LLM이 사용자 선발 기간("19–23 October")을 접수 기간으로 잘못 고르면** 인용 대조와 날짜 해석은 통과해 버린다(범위 형식이 맞음). 녹화 `llm.json`은 올바른 문구를 쓰지만, 실제 Qwen 출력에서 이런 오선택을 막는 장치(프롬프트 지시, 또는 '마감 단어가 있는 문구 우선')가 010에 필요한지 정한다.
- [T07-Q12] **229236 점수 조건의 "for the manufacturing sector"를 업종 조건으로 뽑지 않았다.** 시험 분야를 말한 것으로 보고 `min_score` 인용 안에만 두었다. 조선 훈련 대상이 제조업 등록자로 한정되는지 확인이 필요하다(010 Q6, 020 Q5).
- [T07-Q13] **`fetched_at`은 응답 `Date` 헤더 값이다.** 수집 코드는 `RealClock`으로 잰다(REQ-010-2). 두 값의 차이는 몇 초 안이다.
- [T07-Q14] **러시아어·우즈벡어 판 4쪽을 읽기만 했다**(§1.1). 지시는 "229236·231352 공지 원문 HTML 받기"였고 같은 공지의 다른 언어 판이라 범위 안으로 봤다. 범위 밖이라면 §3의 러시아어·우즈벡어 인용을 지우면 되고, 기대값은 그 인용에 기대지 않는다.

## 5. 리뷰 반영 기록
| 리뷰 | 지적 | 처리 |
|---|---|---|
| | | |
