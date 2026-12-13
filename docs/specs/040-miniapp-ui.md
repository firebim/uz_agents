# 040: 미니앱 화면

## 메타
| 항목 | 값 |
|---|---|
| ID | 040 |
| 상태 | Draft |
| Intent | [intent.md §4 범위 '텔레그램 미니앱', §3 '사용자가 이해한다'](../intent.md) |
| ADR | [ADR-0001](../decisions/0001-tech-stack.md)(프론트·캘린더·인증), [ADR-0002](../decisions/0002-direct-bot-privacy-deferred.md)(프로필 서버 저장), [ADR-0003](../decisions/0003-demo-clock.md)(기준일) |
| 코드 SSOT | `web/src/telegram/`, `web/src/pages/`, `web/src/lib/`, `web/src/i18n/` (구현 후). 백엔드 계약은 010 §3.5·020 §3.2·030 §3.1을 그대로 쓰고 040은 새 모델을 두지 않는다 |
| 의존 | 000(인증·Clock·i18n·출처 표시), 020(`MeResponse`·`Opportunity`·자기 신고), 010(`NoticeDetail`), 030(`calendar_url`·.ics·봇 `sendDocument`·`NotifyStatus`·공지 열기 인자) |

## 1. 목적과 범위
- 목적: 대기자가 텔레그램 안에서 자기 효력 만료 월과 D-day를 알고, 공지마다 "왜 해당/비해당/확인 필요인지"를 원문 인용과 함께 이해하고, 마감을 캘린더에 넣게 한다(intent §3 '사용자가 이해한다'). 화면은 서버가 낸 판정을 보여 주기만 하고 스스로 판정하거나 날짜를 계산하지 않는다([constitution](../constitution.md) 1·6).
- 포함:
  - 공식 `telegram-web-app.js` 위 자체 래퍼(`TelegramPort`)와 `MockWebApp`, 인증 헤더, `themeParams` 테마
  - 온보딩·내 정보(등록 연·월, 정확한 만료일, 업종, 점수, 출생 연도, 선발됨, 언어)
  - 내 기회(만료 카드 + 공지 카드), 공지 상세(조건별 이유·원문 인용, 마감, 서류, 캘린더, 원문 링크, 명단 자기 신고)
  - 사기 제안 대응(정적 화면), 시연 기준일 배너, `[DEMO]`·`[CACHED]` 표시, 봇 알림에서 공지 상세로 바로 열기
  - 040이 쓰는 UI 키 목록(000의 50개 한도 안)
- 제외:
  - 판단 과정 화면·이주청 대시보드(050), 판정 규칙(020), .ics 내용·봇 발송·알림 문구(030), 공지 요약·서류 추출(010)
  - 우즈벡어·러시아어 번역문 자체(키와 뜻만 정한다, [Q5](#7-열린-질문)), 접수 대행·선발 개입(intent §4 비범위)

### 1.1 이 spec에서 쓰는 말
- **래퍼(`TelegramPort`):** `window.Telegram.WebApp`을 감싼 얇은 인터페이스. 화면 코드는 이것만 쓴다. 구현은 `RealWebApp`(텔레그램 안)과 `MockWebApp`(브라우저 시연·개발) 둘이다.
- **공지 지정(deep link):** 봇이 미니앱을 특정 공지로 여는 인자. DM `web_app` 버튼은 URL 쿼리 `?notice={url 인코딩한 notice_id}`, 채널 t.me 링크는 `start_param` `n-{base64url(notice_id), 패딩 없음}`이다(030 §3.1). 공지 id는 010 §1.1의 `govuz:<번호>`·`tme:<번호>`·`demo:<slug>`다.
- **조건 줄(condition row):** 공지 상세와 카드에서 `ConditionResult` 하나를 보여 주는 줄. 아이콘(✓·✗·?), 이름, 기준값·내 값, 도움말, 원문 인용으로 이뤄진다.
- **언어 중립 표시(token):** 번역하지 않는 짧은 표시. `[DEMO]`, `[CACHED]`, `[MOCK]`, `D-7`·`D-day`·`D+3`, ISO 날짜, 언어 이름(자기 언어로 쓴 `O‘zbekcha`·`Русский`·`한국어`·`English`). 문장이 아니라서 UI 키로 두지 않는다([Q10](#7-열린-질문)).
- **쓰기 권한(write access):** 봇이 사용자에게 먼저 메시지를 보낼 수 있는 상태. 미니앱은 `requestWriteAccess`로 요청한다.

## 2. 동작 규칙
### 2.1 시스템 동작 (EARS)
**래퍼·인증·시작**
- **REQ-040-1** THE SYSTEM SHALL `window.Telegram`을 `web/src/telegram/` 밖에서 읽지 않고, 화면 코드는 §3.3의 `TelegramPort`만 쓴다. 이 규칙은 CI 검사(`window.Telegram` 문자열 검색)로 확인한다.
- **REQ-040-2** WHEN 미니앱이 열리면 THE SYSTEM SHALL DT-040-1~4로 래퍼와 인증 방식을 고르고, 래퍼가 있으면 `ready()`와 `expand()`를 부른 뒤 `GET /config` → `GET /me` 순서로 부르고, DT-040-38~40으로 공지 지정을 읽어 DT-040-5~8로 첫 화면을 정한다.
- **REQ-040-3** THE SYSTEM SHALL 인증이 필요한 모든 요청(000 §3.3 '인증' 열이 `initData`)에 래퍼의 `authHeader()` 값을 `Authorization` 헤더로 붙이고, 사용자 id를 본문·경로·쿼리에 넣지 않는다. `initDataUnsafe`의 값은 언어 고르기(REQ-000-21)와 공지 지정 읽기에만 쓴다.
- **REQ-040-4** IF API가 401을 돌려주면 THEN THE SYSTEM SHALL 다시 시도하지 않고 안내 화면(`gate.open_in_telegram`)을 보인다.
- **REQ-040-5** THE SYSTEM SHALL '오늘'과 D-day를 브라우저 시계로 구하지 않고, 기준일은 `ConfigResponse.today`, 남은 일수는 서버의 `days_left`·`days_to_expiry`만 쓴다. 날짜는 서버가 준 ISO 문자열을 그대로 보이고, `snapshot_at`만 `Asia/Tashkent` 기준 `YYYY-MM-DD HH:mm`으로 바꿔 보인다(REQ-000-6·7).
- **REQ-040-6** THE SYSTEM SHALL 색을 `themeParams`에서 나온 CSS 변수(`--tg-theme-*`)로만 칠하고, `themeChanged` 이벤트에 다시 칠한다. `MockWebApp`은 밝은 기본 팔레트를 같은 변수 이름으로 넣는다. 판정 상태는 색만이 아니라 아이콘(✓·?·✗)과 글자로도 구분한다.
- **REQ-040-7** WHEN 텔레그램 안에서 공지 상세·내 정보·사기 대응 화면에 있으면 THE SYSTEM SHALL 텔레그램 `BackButton`을 보이고 누르면 앞 화면으로 돌아가며, 내 기회 화면에서는 숨긴다. `MockWebApp`은 화면 위 '←' 버튼으로 대신한다.

**언어**
- **REQ-040-8** THE SYSTEM SHALL 첫 언어를 REQ-000-21로 고르고, `GET /me`의 `profile.lang`이 있으면 그 값으로 바꾼다. WHEN 사용자가 언어를 바꾸면 THE SYSTEM SHALL 프로필이 있으면 `PUT /me/profile`(나머지 값은 그대로)로 저장하고(이후 REQ-040-13의 다시 읽기), 없으면 기억해 두었다가 온보딩 저장 때 `lang`으로 보낸다.

**온보딩·내 정보**
- **REQ-040-9** WHEN `GET /me`의 `profile`이 `null`이면 THE SYSTEM SHALL 온보딩 화면을 보인다. 입력은 등록 연·월(필수), 정확한 만료일(선택), 업종(필수), EPS-TOPIK 점수(선택), 출생 연도(선택), 언어이고, 이름·여권번호·전화번호·구직번호는 받지 않는다([constitution](../constitution.md) 3).
- **REQ-040-10** THE SYSTEM SHALL 등록 연·월을 연도·월 선택 두 개로 받고, 선택지는 `today` 연도 − 4년 1월부터 `today`의 달까지로 한다([Q8](#7-열린-질문)). 점수는 0~200, 출생 연도는 1900~`today` 연도 정수만 받고, 범위를 벗어나면 보내지 않고 그 칸에 `error.invalid_input`을 보인다.
- **REQ-040-11** IF `PUT /me/profile`이 422를 주면 THEN THE SYSTEM SHALL `registration_in_future`는 등록 연·월 칸에, `expiry_before_registration`은 정확한 만료일 칸에, 그 밖의 422는 폼 위에 `error.invalid_input`을 보이고 입력값을 지우지 않는다.
- **REQ-040-12** WHEN 온보딩 저장이 성공하면 THE SYSTEM SHALL 응답 `MeResponse`로 만료 카드를 그리고, DT-040-30~32로 알림 쓰기 권한을 한 번 요청한 뒤, 공지 지정이 있으면 그 상세로, 없으면 내 기회로 간다.
- **REQ-040-13** WHEN 내 정보에서 `PUT /me/profile`(언어 바꾸기 포함)이 성공하면 THE SYSTEM SHALL 응답 `MeResponse`로 만료 카드를 바꾸고, 가지고 있던 `Opportunity`·`NoticeDetail`을 버린 뒤 `GET /opportunities`와 열려 있던 공지 상세를 다시 읽는다(판정·제목이 바로 바뀜, AC-020-2). `selected`를 켰으면 내 기회 맨 위에 `profile.selected`를 보이고, 판정이 `already_selected`이므로 공지 상세에 캘린더 버튼을 보이지 않는다(DT-040-13).

**내 기회·공지 상세**
- **REQ-040-14** THE SYSTEM SHALL 내 기회 화면에 만료 카드(`label.expiry`, `expiry_month` 또는 `exact=true`이면 `expiry_earliest`, `days_to_expiry`로 `D-n`·`D-day`, 음수면 `D+n`)와 `GET /opportunities`(기본 `include_closed=false`)의 카드를 서버가 준 순서대로 보이고, 카드가 없으면 `home.empty`를 보인다. 같은 때 `GET /me/notify`를 읽어 DT-040-33에 쓴다. 사기 대응 입구(`fraud.entry`)는 카드 유무와 상관없이 늘 보인다.
- **REQ-040-15** THE SYSTEM SHALL 카드와 상세의 상태 배지·날짜 줄·캘린더 버튼을 DT-040-10~18로, 조건 줄을 DT-040-20~29로 그린다. 카드에는 `codes`의 첫 코드를 가진 조건 줄 하나만(`eligible`이면 없음, [Q4](#7-열린-질문)), 상세에는 모든 조건 줄을 보인다.
- **REQ-040-16** WHEN 공지 상세가 열리면 THE SYSTEM SHALL `GET /notices/{id}`(010 `NoticeDetail`)와 그 공지의 `Opportunity`(020)를 함께 쓴다. `Opportunity`는 내 기회에서 받은 목록에 그 id가 있으면 그것을, 없으면(공지 지정으로 바로 연 경우 등) `GET /opportunities?include_closed=true`를 `GET /notices/{id}`와 함께 불러 id로 찾는다. 제목(`title`)·출처 표시·`submit_where`·서류·`calendar_url`·원문 링크는 `NoticeDetail`에서, 배지·날짜 줄(`phase`·`days_left`)·조건 줄·자기 신고 값은 `Opportunity`에서 그린다. `deadline_may_change=true`면 날짜 줄 아래 `notice.may_change`를 보인다. `Opportunity`를 찾지 못하면 배지·조건 줄·캘린더를 숨기고 날짜 줄은 `notice.deadline`(`D` 없음)만 보인다.
- **REQ-040-17** THE SYSTEM SHALL 조건 줄의 `evidence_quote`, `NoticeDetail.documents`의 각 문자열, `submit_where`를 서버가 준 원문 그대로(번역·요약·잘라 내기 없이) 인용 모양으로 보인다. `documents`가 빈 목록이고 `submit_where`가 `null`이면 서류 칸에 `notice.documents` 제목과 원문 링크만 보인다([constitution](../constitution.md) 2, [Q7](#7-열린-질문)).
- **REQ-040-18** WHEN 사용자가 `on_list` 조건 줄의 자기 신고(`selfreport.yes`·`no`·`unknown`)를 고르면 THE SYSTEM SHALL 요청 중에는 세 버튼을 막고 `PUT /me/notices/{id}/self-report`를 보내, 200이면 응답 `Opportunity`로 상세와 내 기회 카드를 바꾼다. 실패하면 이전 선택으로 되돌리고 `error.generic`을 보인다. 409(`profile_required`)면 온보딩으로 간다.
- **REQ-040-19** IF `GET /notices/{id}`가 404(`notice_not_found`: 없음·유효 판 없음·`kind=info`, 010 §3.5)를 주거나 공지 지정이 형식에 맞지 않으면 THEN THE SYSTEM SHALL 내 기회 화면으로 가고, 404일 때만 `error.generic`을 잠깐 보인다.

**캘린더·알림 권한** (030 §3.1 연동 계약, [Q1](#7-열린-질문)·[Q2](#7-열린-질문))
- **REQ-040-20** WHEN 사용자가 캘린더 버튼(`notice.calendar`)을 누르면 THE SYSTEM SHALL DT-040-30~37로 `downloadFile` → 봇 `sendDocument` 폴백 순서를 따르고, 같은 공지에 요청이 진행 중이면 버튼을 막는다.

**출처·시연 표시·대기**
- **REQ-040-21** THE SYSTEM SHALL 공지를 보이는 모든 카드와 상세에 DT-000-12~15의 출처 표시와 원문 링크(`common.source_link`)를 붙인다. 링크가 `https://t.me/`로 시작하면 `openTelegramLink`, 아니면 `openLink`로 연다(REQ-000-30).
- **REQ-040-22** WHILE `ConfigResponse.demo_mode`가 `true`이면 THE SYSTEM SHALL 모든 화면(안내 화면 포함) 맨 위에 `demo.clock_banner`(`{date}` = `today`)를 보이고, WHILE `MockWebApp`을 쓰면 같은 자리에 `[MOCK]`을 보인다. 둘 다면 둘 다 보인다(REQ-000-5, [constitution](../constitution.md) 5).
- **REQ-040-23** THE SYSTEM SHALL REQ-000-15(10초 `common.waking`, 90초 `common.retry`)를 모든 API 요청에 한 곳(`web/src/lib/api.ts`)에서 적용한다. `GET /config`가 실패하면 기준일이 없으므로 다른 요청을 하지 않고 `common.retry`만 보인다.

**사기 대응·원칙 경계**
- **REQ-040-24** THE SYSTEM SHALL 사기 대응 화면을 상수(`web/src/content/fraud.ts`)와 UI 키 `fraud.body`로만 그리고, 입력 칸을 두지 않으며, 이 화면을 열거나 링크를 누른 사실을 서버나 분석 도구로 보내지 않는다. 보이는 것은 이주청 공식 입장 원문 인용과 링크, 반부패 신고 경로, 콜센터 1282, 허가 사설 고용기관 명부 링크다(§3.5, [Q6](#7-열린-질문)).
- **REQ-040-25** THE SYSTEM SHALL 프로필·판정 결과를 `localStorage`·`sessionStorage`·`CloudStorage`에 저장하지 않고 메모리에만 둔다. 저장하는 것은 없다.
- **REQ-040-26** THE SYSTEM SHALL 화면 문구에 접수를 대신하거나 선발을 돕는다는 표현을 쓰지 않고, `status.eligible`은 "공지에 적힌 조건에 맞음"만 뜻하게 쓴다. 공지 상세의 서류 제목(`notice.documents`)에 "접수는 본인이 공지에 적힌 곳에 직접 낸다"를 담는다([constitution](../constitution.md) 4) `[manual]`.

### 2.2 결정표
**래퍼 고르기** (REQ-040-2·3). '텔레그램 안' = `window.Telegram?.WebApp?.initData`가 빈 문자열이 아님. 스크립트를 못 불러온 경우도 '밖'이다.

| ID | 텔레그램 안 | `VITE_ALLOW_MOCK_WEBAPP` | 래퍼 | `Authorization` | 결과 |
|---|---|---|---|---|---|
| DT-040-1 | 예 | 상관없음 | `RealWebApp` | `tma <initData>` | 시작 |
| DT-040-2 | 아니오 | `true` | `MockWebApp` | `mock <id>` (`id` = URL `?mock_user=` 양의 정수, 없거나 틀리면 `1`) | 시작, `[MOCK]` 표시 |
| DT-040-3 | 아니오 | `false`·없음 | 없음 | - | `gate.open_in_telegram`만 보이고 API를 부르지 않음 |
| DT-040-4 | 아니오 | `true`, 서버가 401(`auth_mock_disabled`) | `MockWebApp` | `mock <id>` | REQ-040-4로 안내 화면 |

**공지 지정 읽기** (REQ-040-2, 030 §3.1). '형식에 맞는 id' = `^(govuz|tme):[0-9]{1,20}$` 또는 `^demo:[A-Za-z0-9_-]{1,40}$`([Q1](#7-열린-질문)). `?notice=`는 `URLSearchParams`로 URL 디코딩해 읽고(두 래퍼 모두 `location.search`), `start_param`은 래퍼의 `startParam()`으로 읽는다. 앞 행이 먼저다.

| ID | `?notice=` | `start_param` | 공지 지정 |
|---|---|---|---|
| DT-040-38 | 형식에 맞는 id | 상관없음 | 그 id |
| DT-040-39 | 없음·빈 값·형식 틀림 | `n-` 뒤가 패딩 없는 base64url이고, UTF-8로 디코딩한 값이 형식에 맞는 id | 그 id (예: `n-Z292dXo6MjMxMzUy` → `govuz:231352`) |
| DT-040-40 | 없음·빈 값·형식 틀림 | 없음, `n-`로 시작하지 않음, base64url이 아님(`=`·`+`·`/` 포함), 빈 값, 디코딩한 값이 형식 틀림 | 없음 (DT-040-8) |

**첫 화면** (REQ-040-2·12·19).

| ID | `GET /config` | `GET /me`의 `profile` | 공지 지정 | 첫 화면 |
|---|---|---|---|---|
| DT-040-5 | 실패 | - | 상관없음 | `common.retry`만 (REQ-040-23) |
| DT-040-6 | 성공 | `null` | 상관없음 | 온보딩. 저장 뒤 공지 지정이면 그 상세 |
| DT-040-7 | 성공 | 있음 | 공지 지정 | 그 공지 상세(뒤로 가면 내 기회) |
| DT-040-8 | 성공 | 있음 | 없음 | 내 기회 |

**카드·상세 표시** (REQ-040-15). 배지는 판정으로, 날짜 줄은 단계로 따로 정한다. `D` = `days_left`가 0이면 `D-day`, 양수 n이면 `D-n`, `null`이면 표시 없음. 캘린더 버튼은 상세에만 있고, 배지 행의 '캘린더'가 `가능`이고 `NoticeDetail.calendar_url`이 있을 때만 보인다(030 §3.1: `closed`이거나 `deadline=null`이면 `calendar_url=null`).

| ID | `status` | `codes` | 배지 | 캘린더 |
|---|---|---|---|---|
| DT-040-10 | `eligible` | 상관없음 | ✓ `status.eligible` | 가능 |
| DT-040-11 | `needs_check` | 상관없음 | ? `status.needs_check` | 가능 |
| DT-040-12 | `not_eligible` | `already_selected` 없음 | ✗ `status.not_eligible` | 불가 |
| DT-040-13 | `not_eligible` | `already_selected` 있음 | ✗ `status.not_eligible` + `profile.selected` | 불가 |

| ID | `phase` | `open_on` | `deadline` | 날짜 줄 |
|---|---|---|---|---|
| DT-040-14 | `open` | 상관없음 | 있음 | `notice.deadline`(`{date}`=`deadline`) + `D` |
| DT-040-15 | `upcoming` | 있음 | 있음 | `notice.upcoming`(`{date}`=`open_on`) + `notice.deadline` + `D` |
| DT-040-16 | `upcoming` | 있음 | `null` | `notice.upcoming`만 |
| DT-040-17 | `open` | 상관없음 | `null` | 날짜 줄 없음 |
| DT-040-18 | `closed` | 상관없음 | 상관없음 | `notice.closed` |

**조건 줄** (REQ-040-15·17). 이름은 type으로 고른다: `validity_after`·`expiring_within_months` → `label.expiry`, `birth_year_range` → `profile.birth_year`, `min_score` → `profile.score`, `industry` → `profile.industry`, `on_list` → `selfreport.question`, `other` → 이름 없음. 기준값·내 값은 `cond.row`(`{threshold}`, `{user_value}`)로 넣고, 업종 코드는 `industry.*`, 신고 값은 `selfreport.*`로 바꿔 보인다. 모든 줄 아래에 `evidence_quote`를 붙인다. 표에 없는 새 코드는 결과 아이콘과 `cond.row`만 보인다. 행이 겹치면 DT-040-22~27·29가 DT-040-20·21보다 앞서고, DT-040-28은 다른 행에 더해 적용한다.

| ID | `result` | `code`·플래그 | 아이콘 | 덧붙이는 것 |
|---|---|---|---|---|
| DT-040-20 | `pass` | - | ✓ | `cond.row` |
| DT-040-21 | `fail` | 아무 코드 | ✗ | `cond.row` |
| DT-040-22 | `unknown` | `validity_boundary_month`, `expiry_window_boundary_month` | ? | `cond.row` + `hint.add_field`(`{field}`=`profile.expiry_exact`) + 내 정보 열기 |
| DT-040-23 | `unknown` | `birth_year_missing` | ? | `hint.add_field`(`profile.birth_year`) + 내 정보 열기 |
| DT-040-24 | `unknown` | `score_missing` | ? | `hint.add_field`(`profile.score`) + 내 정보 열기 |
| DT-040-25 | `unknown` | `birth_boundary_year` | ? | `cond.row`만(정확한 생일은 받지 않음, [Q8](#7-열린-질문)) |
| DT-040-26 | 상관없음 | type `on_list` | 결과대로 | `cond.row` 없이, 상세에서만 자기 신고 버튼 3개와 지금 값(`Opportunity.on_list`) 선택 표시 (`closed`면 버튼 숨김) |
| DT-040-27 | `unknown` | `unsupported_condition` 또는 type `other` | ? | `cond.row` 없이 `evidence_quote` + 원문 링크 |
| DT-040-28 | 상관없음 | `inferred=true` | 결과대로 | `hint.inferred` 한 줄 더 |
| DT-040-29 | 상관없음 | `code`가 `already_selected` | - | 조건 줄이 아니라 배지 쪽에 표시(DT-040-13) |

**캘린더·쓰기 권한** (REQ-040-12·20). '지원' = `RealWebApp.isVersionAtLeast("8.0")`이고 `downloadFile`이 함수다. '봇 보내기' = `POST /me/notices/{id}/calendar/send`(030 DT-030-43~46). '2초 뒤 한 번 더'는 `requestWriteAccess`가 `true`여도 웹훅 `write_access_allowed`가 늦게 반영될 수 있어서다(030 Q7).

| ID | 래퍼 | 상황 | 동작 | 결과 표시 |
|---|---|---|---|---|
| DT-040-30 | `RealWebApp` | 온보딩 저장 성공, `isVersionAtLeast("6.9")`, `GET /me/notify`의 `dm_allowed`가 `true`가 아님 | `requestWriteAccess` 한 번 → 결과와 상관없이 다음 화면 | 없음 |
| DT-040-31 | `RealWebApp` | 온보딩 저장 성공, 6.9 미만 또는 `dm_allowed=true` | 요청 안 함 | 없음 |
| DT-040-32 | `MockWebApp` | 온보딩 저장 성공 | 요청 안 함 | 없음 |
| DT-040-33 | `RealWebApp`, `isVersionAtLeast("6.9")` | 내 기회에서 `dm_allowed`가 `true`가 아님(`false`·`null`, 온보딩에서 거절한 사람 포함) | `notify.enable` 버튼 → 누르면 `requestWriteAccess` → `true`면 `GET /me/notify` 다시 읽고, 아직 `true`가 아니면 2초 뒤 한 번 더 읽음 | `dm_allowed=true`면 버튼이 사라짐. 6.9 미만·`MockWebApp`은 버튼을 보이지 않음 |
| DT-040-34 | `RealWebApp` | 캘린더, 지원 | `downloadFile({url: calendar_url, file_name: "{notice_id의 영숫자·-만}.ics"})`(030 DT-030-42와 같음, 예: `govuz231352.ics`), 콜백 `true`·`false`(사용자가 거절) 모두 끝 | 없음 |
| DT-040-35 | `RealWebApp` | 캘린더, 미지원 또는 `downloadFile`이 예외를 던짐 | 봇 보내기 | 200이면 `notice.calendar_sent`, 409 `write_access_required`는 DT-040-36, 그 밖(404·429 `calendar_send_too_often`·502 `telegram_send_failed`)은 `error.generic` |
| DT-040-36 | `RealWebApp` | 봇 보내기가 409 `write_access_required` | 6.9 이상이면 `requestWriteAccess` → `true`면 봇 보내기 다시, 또 409면 2초 뒤 한 번 더. `false`·6.9 미만이면 끝 | 200이면 `notice.calendar_sent`, 끝내 409이거나 `false`·6.9 미만이면 `error.generic` |
| DT-040-37 | `MockWebApp` | 캘린더 | `openLink(calendar_url)` | 없음 |

## 3. 인터페이스와 데이터 계약
### 3.1 미니앱이 부르는 API
| 메서드·경로 | 담당 | 040이 쓰는 것 |
|---|---|---|
| `GET /config` | 000 | `today`, `demo_mode` (인증 없음) |
| `GET /me`, `PUT /me/profile` | 020 | `MeResponse`(`profile`, `expiry`), 422 이유 코드 |
| `GET /opportunities` | 020 | `list[Opportunity]`, 서버 정렬 그대로. 공지 상세에서 목록에 없으면 `include_closed=true` |
| `PUT /me/notices/{id}/self-report` | 020 | `SelfReportInput` → `Opportunity` |
| `GET /notices/{id}` | 010 | `NoticeDetail`(010 §3.5) + `calendar_url`(030 §3.1) / 404 `notice_not_found` |
| `GET /notices/{id}/calendar.ics?lang=` | 030 | `downloadFile`의 `url` = `calendar_url` 그대로(인증 없음) |
| `POST /me/notices/{id}/calendar/send` | 030 | 200 `{"sent": true}` / 404 / 409 `write_access_required` / 429 `calendar_send_too_often` / 502 `telegram_send_failed` |
| `GET /me/notify` | 030 | `NotifyStatus.dm_allowed`(`allowed`→`true`, `blocked`→`false`, `not_allowed`→`null`, 030 REQ-030-7) |

오류 표시: 401은 REQ-040-4, 409는 `code`로 나눠 `profile_required`는 온보딩·`write_access_required`는 DT-040-36, 422는 REQ-040-11을 따른다. 그 밖에는 `ErrorResponse.message_key`가 §3.4 키이면 그 키를, 아니면 `error.generic`을 보인다.

### 3.2 쓰는 계약과 불변식
040은 새 백엔드 모델을 두지 않는다([constitution](../constitution.md) 7). 쓰는 것: `ConfigResponse`(000 §3.4), `MeResponse`·`Opportunity`·`NoticeBrief`·`ConditionResult`(020 §3.2), `NoticeDetail`(010 §3.5, `documents: list[str]`·`submit_where`·`deadline_may_change` 포함), `calendar_url`·`NotifyStatus`(030 §3.1·§3.2). 웹 쪽 타입은 OpenAPI에서 생성한 것만 쓴다.
- 미니앱은 이 응답들을 보이기만 하고 판정·날짜를 다시 계산하지 않는다(REQ-040-5).
- 상세에 쓰는 `Opportunity`는 `opportunity.notice.id == NoticeDetail.id`인 것이다.
- `source_kind=snapshot`이면 `snapshot_at`이 있고 `source_url`은 비어 있지 않다(010 §3.5 불변식, REQ-020-15).

### 3.3 `TelegramPort` (`web/src/telegram/port.ts`)
| 멤버 | `RealWebApp` | `MockWebApp` |
|---|---|---|
| `kind` | `"real"` | `"mock"` |
| `authHeader()` | `tma ${WebApp.initData}` | `mock ${id}` (DT-040-2) |
| `languageCode()`, `startParam()` | `initDataUnsafe.user.language_code`, `initDataUnsafe.start_param` | `navigator.language`, URL `?start=` (`?notice=`는 두 래퍼 모두 `location.search`에서, DT-040-38) |
| `ready()`, `expand()` | 그대로 부름 | 아무것도 안 함 |
| `theme()`, `onThemeChanged(cb)` | `themeParams`, `colorScheme`, `themeChanged` 이벤트 | 기본 밝은 팔레트, 바뀌지 않음 |
| `backButton.show/hide/onClick/offClick` | `BackButton` | 화면 위 '←' 버튼 |
| `openLink(url)`, `openTelegramLink(url)` | 그대로 부름 | `window.open(url, "_blank", "noopener")` |
| `isVersionAtLeast(v)` | 그대로 부름 | `false` |
| `downloadFile(p, cb)` | `WebApp.downloadFile(p, cb)` (8.0+) | 없음(DT-040-37) |
| `requestWriteAccess(cb)` | `WebApp.requestWriteAccess(cb)` (6.9+) | `cb(true)` |

- `web/index.html`은 공식 `https://telegram.org/js/telegram-web-app.js`를 `<head>`에서 불러온다. 텔레그램 SDK 패키지(`@telegram-apps/*`)는 쓰지 않는다([ADR-0001](../decisions/0001-tech-stack.md)).
- `MockWebApp`은 `import.meta.env.VITE_ALLOW_MOCK_WEBAPP === "true"`일 때만 번들에 들어가는 동적 import로 둔다.

### 3.4 UI 키 (43개, 000의 50개 한도 중 040 몫)
뜻은 한국어로만 적는다. 네 언어 문장은 구현 때 쓰고 우즈벡어·러시아어는 현지 팀원이 검수한다([Q5](#7-열린-질문)). `{…}`는 끼워 넣는 값이다.

| 키 | 뜻 |
|---|---|
| `common.waking`, `common.retry` | 000이 정함(REQ-000-15) |
| `common.save`, `common.source_link` | 저장 / 이주청 원문 보기 |
| `demo.clock_banner` | 000이 정함. "시연 기준일 {date}" |
| `gate.open_in_telegram` | 텔레그램 봇의 메뉴 버튼으로 다시 열어 주세요 |
| `error.generic`, `error.invalid_input` | 잠시 뒤 다시 해 주세요 / 입력값을 확인해 주세요 |
| `nav.profile` | 내 정보 |
| `profile.registered_ym`, `profile.expiry_exact` | 명부 등록 연·월 / 정확한 만료일(알면) |
| `profile.industry`, `profile.score`, `profile.birth_year` | 업종 / EPS-TOPIK 점수(알면) / 출생 연도(알면) |
| `profile.selected`, `profile.lang` | 근로계약을 받았음(선발됨). 알림을 멈춥니다 / 언어 |
| `industry.manufacturing`, `.construction`, `.agriculture`, `.fishery`, `.service` | 제조업 / 건설업 / 농축산업 / 어업 / 서비스업 (020 `Industry`) |
| `label.expiry` | 명부 효력 만료 |
| `home.empty` | 지금 열린 공지가 없습니다. 새 공지가 뜨면 봇이 알려 드립니다 |
| `status.eligible`, `status.not_eligible`, `status.needs_check` | 공지 조건에 맞음 / 공지 조건에 맞지 않음 / 확인이 필요함 |
| `notice.deadline`, `notice.upcoming`, `notice.closed` | 마감 {date} / {date}부터 접수 / 마감됨 |
| `notice.may_change` | 공지에 일정이 바뀔 수 있다고 적혀 있습니다 |
| `notice.documents` | 필요 서류(접수는 본인이 공지에 적힌 곳에 직접 냅니다) |
| `notice.calendar`, `notice.calendar_sent` | 마감을 캘린더에 넣기 / 봇 대화로 캘린더 파일을 보냈습니다 |
| `cond.row` | 기준 {threshold} · 내 값 {user_value} |
| `hint.add_field`, `hint.inferred` | 내 정보에 '{field}'를 넣으면 확정됩니다 / 공지에 기준이 없어 추정한 조건입니다 |
| `selfreport.question`, `.yes`, `.no`, `.unknown` | 이 공지의 명단에 내 이름이 있나요? / 있음 / 없음 / 모름 |
| `notify.enable` | 봇 알림 받기 |
| `fraud.entry`, `fraud.body` | 선발을 돕겠다며 돈을 요구받았나요? / 이주청은 선발에 제3자가 끼지 않으며 돈을 요구하는 사람은 사기라고 밝혔습니다. 아래 경로로 신고하세요 |

### 3.5 사기 대응 상수 (`web/src/content/fraud.ts`, v4 [13]·[16]·[23]에서 2026-12-04 확인)
| 항목 | 값 |
|---|---|
| 공식 입장 인용(영어 원문 그대로) | "No third parties are involved in this process." / "Individuals who demand money and promise to assist with selection are fraudsters." |
| 출처 | `https://gov.uz/en/migration/news/view/121707` |
| 반부패 신고 | 텔레그램 `@anticor_migrationbot`(`https://t.me/anticor_migrationbot`), 메일 `anticorruption@migration.uz` |
| 콜센터 | 1282 (월~금 9:00~13:00, 14:00~18:00), `https://gov.uz/en/migration/contacts` |
| 허가 사설 고용기관 명부 | `https://gov.uz/en/migration/activity_page/xususiy-bandlik-agentliklari_` |

## 4. 예외·폴백·보안 경계
| 상황 | 처리 | 관련 |
|---|---|---|
| Render 잠듦·느린 응답 | 10초 `common.waking`, 90초 `common.retry` | REQ-040-23, REQ-000-15 |
| `GET /config` 실패 | 기준일 없이는 아무것도 보이지 않고 `common.retry`만 | DT-040-5 |
| 401(서명 틀림·만료·mock 거절) | 다시 시도하지 않고 안내 화면 | REQ-040-4, DT-040-4 |
| `downloadFile` 미지원·예외 | 봇 `sendDocument`로 받기 | DT-040-35, 000 §4 |
| 봇이 보낼 수 없음(409 `write_access_required`) | `requestWriteAccess` 뒤 다시, 웹훅이 늦으면 2초 뒤 한 번 더 | DT-040-33·36 |
| 공지 404·틀린 공지 지정 | 내 기회로 | REQ-040-19, DT-040-40 |
| 모르는 이유 코드·조건 type | 결과 아이콘 + `cond.row`(+`other`면 인용만) | DT-040-20~29 |
| 번역 키 빠짐 | 000 대체 순서(uz → ko → 키 이름) | REQ-000-22 |
| `themeParams` 값 빠짐 | 그 변수만 기본 팔레트 값 | REQ-040-6 |

보안·원칙 경계:
- 사용자 식별은 서버가 검증한 initData로만 한다(000 §4). `initDataUnsafe`와 `?notice=`는 언어 고르기와 공지 지정에만 쓴다.
- `MockWebApp`은 빌드 변수가 켜진 번들에만 들어가고, production 서버는 `mock` 인증을 받지 않는다(REQ-000-11, DT-000-7).
- 밖에서 불러오는 스크립트는 `telegram-web-app.js` 하나뿐이고, 분석 도구·외부 글꼴을 넣지 않는다. 링크는 `https://`로 시작할 때만 그린다.
- 화면은 선발·접수를 대신하지 않는다. 버튼은 원문 보기, 캘린더 넣기, 자기 신고, 내 정보 저장뿐이다([constitution](../constitution.md) 4).

## 5. 수락 기준
아래 판정 값은 020 AC-020-1의 사용자 A와 공지를 쓴다. 서버 응답은 고정한 픽스처다.
- **AC-040-1** 처음 연 사용자가 온보딩 뒤 이유가 붙은 판정을 본다
  - Given 기준일 2026-10-08(`clock_source=admin`), 텔레그램 안, `language_code=uz`, 프로필 없음. 조선 훈련·업종 전환 공지는 `snapshot`이다
  - When 등록 연·월 2025-02, 제조업, 85점, 1996년을 넣고 저장한다
  - Then 모든 화면 위에 `demo.clock_banner`(2026-10-08)가 있고, 만료 카드는 `2027-02`와 `D-116`이다. 조선 훈련 카드는 ✗ `status.not_eligible`과 `cond.row`(기준 2027-08-05 · 내 값 2027-02-01~2027-02-28)를, 업종 전환 카드는 ? `status.needs_check`를 보이고, 두 카드 모두 `[CACHED]`와 스냅샷 시각, 원문 링크가 있다. 화면은 `Date.now()`·인자 없는 `new Date()`를 부르지 않는다
- **AC-040-2** 자기 신고가 판정과 캘린더 버튼을 바꾼다
  - Given AC-040-1 뒤 업종 전환 상세, 텔레그램 버전 8.0
  - When `selfreport.yes`를 누른다
  - Then `PUT /me/notices/{id}/self-report {"on_list":"yes"}`가 가고, 응답 뒤 배지가 ✓ `status.eligible`로 바뀌며 캘린더 버튼이 보인다. 누르면 `downloadFile`이 `url`=`calendar_url`, `file_name`=`govuz231352.ics`로 불린다. 내 기회로 돌아가도 카드가 `eligible`이다
- **AC-040-3** 캘린더는 봇으로 대신 받는다
  - Given AC-040-2와 같지만 텔레그램 버전이 7.10이고, 봇 보내기가 처음 두 번은 409 `write_access_required`(웹훅 반영 전), 세 번째는 200을 준다
  - When 캘린더 버튼을 누르고 `requestWriteAccess`에서 허용한다
  - Then `downloadFile`은 불리지 않고, 봇 보내기가 처음·허용 직후·2초 뒤 세 번 가며 세 번째 200 뒤 `notice.calendar_sent`가 보인다. 처음 응답이 429 `calendar_send_too_often`이면 `requestWriteAccess` 없이 `error.generic`만 보인다
- **AC-040-4** 텔레그램 밖에서는 빌드 설정대로만 연다
  - Given 일반 브라우저(텔레그램 밖)
  - When `VITE_ALLOW_MOCK_WEBAPP`가 없는 빌드로 열고, 다음에 `true`인 빌드를 `?mock_user=7`로 연다
  - Then 앞은 `gate.open_in_telegram`만 보이고 네트워크 요청이 0건이다. 뒤는 `[MOCK]`이 보이고 모든 인증 요청에 `Authorization: mock 7`이 붙는다. 서버가 401 `auth_mock_disabled`를 주면 안내 화면으로 간다
- **AC-040-5** 봇 알림에서 공지 상세로 바로 간다
  - Given 기준일 2027-07-04, 프로필 `lang=ko`, `language_code=en`, `[DEMO]` 공지 `demo:<slug>`(`deadline` 2027-07-14, 판정 `eligible`), 미니앱이 아직 `Opportunity` 목록을 받지 않았다
  - When DM 버튼처럼 `?notice=demo%3A<slug>`로 연다. 다른 경우로 채널 링크처럼 `start_param=n-Z292dXo6MjMxMzUy`로, 또 `start_param=n-Z292dXo6MjMx==`로 연다
  - Then 첫 경우는 `GET /notices/demo:<slug>`와 `GET /opportunities?include_closed=true`가 함께 불리고, 내 기회를 거치지 않고 그 상세가 한국어로 열리며, `[DEMO]`, `notice.deadline`(2027-07-14)과 `D-10`, 조건 줄마다 원문 인용, 캘린더 버튼, 원문 링크(이주청 뉴스 목록 URL, `openLink`)가 보인다. `BackButton`을 누르면 내 기회로 간다. 둘째 경우는 `govuz:231352` 상세가 `[CACHED]`·`notice.closed`로 열리고, 셋째(`=` 패딩)는 형식 틀림이라 내 기회가 열린다

## 6. 테스트 매핑
040은 코어 spec이 아니라 테스트 연결이 CI 필수는 아니지만 DT·AC는 모두 연결한다(vitest는 테스트 이름에 ID).
| ID | 테스트 |
|---|---|
| DT-040-1~4 | vitest `web/src/telegram/select.test.ts` `DT-040-1..4 select wrapper` |
| DT-040-5~8·38~40 | vitest `web/src/app/startRoute.test.ts` `DT-040-5..8 start route`, `DT-040-38..40 notice deep link` |
| DT-040-10~18 | vitest `web/src/components/OpportunityCard.test.tsx` `DT-040-10..18 badge and date line` |
| DT-040-20~29 | vitest `web/src/components/ConditionRow.test.tsx` `DT-040-20..29 condition row` |
| DT-040-30~37 | vitest `web/src/lib/calendar.test.ts` `DT-040-30..37 calendar and write access` |
| AC-040-1~5 | vitest `web/src/app/flows.test.tsx` `AC-040-1` … `AC-040-5` (API는 픽스처로 대신) |
| REQ-040-1 | `backend/tests/ci/test_forbidden_calls.py::test_window_telegram_only_in_wrapper` |
| REQ-040-24·25 | vitest `REQ-040-24 fraud page sends no request`, `REQ-040-25 no web storage` |
| REQ-040-26 | `[manual]` i18n 파일 검토 |

## 7. 열린 질문
- [Q1] r1 R2~R4로 030 §3.1 '040 연동 계약'(T-04 브랜치, 아직 Draft)에 1:1로 맞췄다: `?notice=`·`n-{base64url}`, 409 `write_access_required`·429·502, `dm_allowed`(`null`=`not_allowed`), 2초 재확인, `.ics` 파일 이름. 030이 바뀌면 같이 고친다. 000 §3.3 표에 `GET /me/notify`·`calendar/send`를 더하는 일은 030 Q5로 넘긴다. `demo:<slug>`의 허용 문자를 010이 정하지 않아 DT-040-38~40의 id 정규식(`[A-Za-z0-9_-]{1,40}`)은 제안값이다. `start_param` 64자 한도 때문에 base64url로 넣을 수 있는 id는 46바이트까지다.
- [Q2] 텔레그램 `downloadFile`(8.0+)의 콜백 의미(사용자 거절이 `false`인지), 실패 때 예외·이벤트 이름, .ics 응답에 필요한 헤더(`Content-Type: text/calendar`, `Content-Disposition`)와 `requestWriteAccess`(6.9+)가 이미 허용된 사용자에게 창 없이 `true`를 주는지 확인하지 못했다. 공식 문서(core.telegram.org/bots/webapps)로 구현 전에 확인한다.
- [Q3] UI 키 50개 중 040이 43개(r1에서 `notice.may_change` 추가)를 쓰면 050(판단 과정·대시보드)에는 7개가 남는다. 한도를 올리거나(000 수정), 관리자 대시보드를 한국어 전용으로 두어 한도에서 뺄지 사용자가 정한다.
- [Q4] 카드에 보이는 '첫 조건 줄'은 `codes`의 첫 코드를 가진 조건 줄이다(020 REQ-020-8의 순서). `eligible`이면 카드에 조건 줄이 없다. 이 요약 방식이 현장 사용자에게 충분한지 5일차 피드백으로 본다.
- [Q5] §3.4는 한국어 뜻만 적었다. 우즈벡어(라틴)·러시아어 문장은 지어내지 않고 구현 때 현지 팀원이 쓰거나 검수한다. `industry.*` 이름과 `fraud.body`는 이주청 공식 표현을 따를지 확인한다.
- [Q6] 사기 대응 상수(§3.5)는 v4가 2026-12-04에 확인한 값이다. 구현 때 링크와 연락처, 1282 운영 시간을 다시 확인한다. 공식 입장 인용을 영어 원문으로 둘지, 이주청 우즈벡어·러시아어 원문을 찾아 언어별로 둘지 정한다.
- [Q7] r1 R1로 010 §3.5 `NoticeDetail`을 그대로 쓴다(`summary`·`DocumentItem`·`opportunity` 필드 삭제, 404 규칙도 010을 따름). 남은 것: ① `calendar_url`은 030이 정했지만 010 §3.5 필드 목록에 아직 없어 010 담당자가 더해야 한다(030 Q7 ④). ② `documents`·`submit_where`는 원문 인용(대개 영어)이라 우즈벡어 사용자가 못 읽을 수 있다. 번역을 보일지는 인용 검증 원칙과 부딪치므로 현장 피드백 뒤 정한다.
- [Q8] 등록 연·월 선택지(기준일 연도 − 4년부터)는 제안값이다. `birth_boundary_year`는 정확한 생일을 받지 않아 화면에서 풀 수 없다(DT-040-25). 생일 입력을 더할지 정한다.
- [Q9] 공개 Pages 배포에서 `VITE_ALLOW_MOCK_WEBAPP`을 켜도 production 서버는 mock 인증을 거절하므로, 포트폴리오 방문자가 브라우저로 열면 안내 화면만 본다. 브라우저용 시연 배포(별도 API, `APP_ENV=development`)를 둘지, 녹화 영상으로 대신할지 정한다.
- [Q10] 언어 중립 표시(§1.1: `[DEMO]`·`[CACHED]`·`[MOCK]`·`D-n`·언어 이름)를 UI 키 밖 상수로 둔 것이 REQ-000-20('문장을 직접 쓰지 않는다')에 맞는지 000 담당자가 확인한다.
- [Q11] 마감된 공지 목록(`include_closed=true`)은 이번에 보이지 않는다(P1).
- [Q12] 용어집에 넣을 말(우즈벡어·러시아어는 모름): 미니앱 `mini_app`, 래퍼 `telegram_port`, 공지 지정 `deep_link`(`?notice=`·`start_param`), 쓰기 권한 `write_access`, 조건 줄 `condition_row`, 캘린더 파일 `calendar_ics`, 사기 의심 제안 `fraud_offer`, 시연 배너 `clock_banner`.

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
| 2026-12-13 | Draft | 본문 작성: 래퍼·Mock·인증, 온보딩, 내 기회·공지 상세, 조건 줄, 캘린더·쓰기 권한 폴백, 출처·시연 표시, 사기 대응, UI 키 42개, 030·010 가정 (coder(Claude)) | REQ-040-1~26, DT-040-1~8·10~18·20~37, AC-040-1~5 |
| 2026-12-13 | Draft | r1 리뷰 반영 (coder(Claude)): `NoticeDetail`을 010 §3.5 모델로 바꾸고 상세의 판정·단계는 `Opportunity`에서 읽음, `notice.may_change` 키 추가(R1), 공지 지정을 `?notice=`·`n-{base64url}`로 읽는 DT-040-38~40과 .ics 파일 이름(R2), 409 `write_access_required`·429·502와 2초 재확인(R3), 알림 켜기 버튼을 6.9 이상·`dm_allowed`가 `true`가 아닐 때로(R4), 조건 줄 우선순위·프로필 저장 뒤 다시 읽기·계약 표 중복 삭제(S1~S3) | REQ-040-2·3·8·12·13·16·17·19, DT-040-5~8·33~36·38~40, AC-040-2·3·5 |
