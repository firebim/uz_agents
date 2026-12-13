# 040: 미니앱 화면

## 메타
| 항목 | 값 |
|---|---|
| ID | 040 |
| 상태 | Draft |
| Intent | [intent.md §4 범위 '텔레그램 미니앱', §3 '사용자가 이해한다'](../intent.md) |
| ADR | [ADR-0001](../decisions/0001-tech-stack.md)(프론트·캘린더·인증), [ADR-0002](../decisions/0002-direct-bot-privacy-deferred.md)(프로필 서버 저장), [ADR-0003](../decisions/0003-demo-clock.md)(기준일) |
| 코드 SSOT | `web/src/telegram/`, `web/src/pages/`, `web/src/i18n/`, `backend/app/schemas/notice_detail.py` (구현 후) |
| 의존 | 000(인증·Clock·i18n·출처 표시), 020(`MeResponse`·`Opportunity`·자기 신고), 010(공지 요약·서류), 030(.ics·봇 `sendDocument`·쓰기 권한) |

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
- **시작 매개변수(`start_param`):** 봇 알림 버튼이 미니앱을 열 때 넘기는 값. 040은 `n-<notice_id>`만 알아듣는다(030 가정, [Q1](#7-열린-질문)).
- **조건 줄(condition row):** 공지 상세와 카드에서 `ConditionResult` 하나를 보여 주는 줄. 아이콘(✓·✗·?), 이름, 기준값·내 값, 도움말, 원문 인용으로 이뤄진다.
- **언어 중립 표시(token):** 번역하지 않는 짧은 표시. `[DEMO]`, `[CACHED]`, `[MOCK]`, `D-7`·`D-day`·`D+3`, ISO 날짜, 언어 이름(자기 언어로 쓴 `O‘zbekcha`·`Русский`·`한국어`·`English`). 문장이 아니라서 UI 키로 두지 않는다([Q11](#7-열린-질문)).
- **쓰기 권한(write access):** 봇이 사용자에게 먼저 메시지를 보낼 수 있는 상태. 미니앱은 `requestWriteAccess`로 요청한다.

## 2. 동작 규칙
### 2.1 시스템 동작 (EARS)
**래퍼·인증·시작**
- **REQ-040-1** THE SYSTEM SHALL `window.Telegram`을 `web/src/telegram/` 밖에서 읽지 않고, 화면 코드는 §3.3의 `TelegramPort`만 쓴다. 이 규칙은 CI 검사(`window.Telegram` 문자열 검색)로 확인한다.
- **REQ-040-2** WHEN 미니앱이 열리면 THE SYSTEM SHALL DT-040-1~4로 래퍼와 인증 방식을 고르고, 래퍼가 있으면 `ready()`와 `expand()`를 부른 뒤 `GET /config` → `GET /me` 순서로 부르고 DT-040-5~8로 첫 화면을 정한다.
- **REQ-040-3** THE SYSTEM SHALL 인증이 필요한 모든 요청(000 §3.3 '인증' 열이 `initData`)에 래퍼의 `authHeader()` 값을 `Authorization` 헤더로 붙이고, 사용자 id를 본문·경로·쿼리에 넣지 않는다. `initDataUnsafe`의 값은 언어 고르기(REQ-000-21)에만 쓴다.
- **REQ-040-4** IF API가 401을 돌려주면 THEN THE SYSTEM SHALL 다시 시도하지 않고 안내 화면(`gate.open_in_telegram`)을 보인다.
- **REQ-040-5** THE SYSTEM SHALL '오늘'과 D-day를 브라우저 시계로 구하지 않고, 기준일은 `ConfigResponse.today`, 남은 일수는 서버의 `days_left`·`days_to_expiry`만 쓴다. 날짜는 서버가 준 ISO 문자열을 그대로 보이고, `snapshot_at`만 `Asia/Tashkent` 기준 `YYYY-MM-DD HH:mm`으로 바꿔 보인다(REQ-000-6·7).
- **REQ-040-6** THE SYSTEM SHALL 색을 `themeParams`에서 나온 CSS 변수(`--tg-theme-*`)로만 칠하고, `themeChanged` 이벤트에 다시 칠한다. `MockWebApp`은 밝은 기본 팔레트를 같은 변수 이름으로 넣는다. 판정 상태는 색만이 아니라 아이콘(✓·?·✗)과 글자로도 구분한다.
- **REQ-040-7** WHEN 텔레그램 안에서 공지 상세·내 정보·사기 대응 화면에 있으면 THE SYSTEM SHALL 텔레그램 `BackButton`을 보이고 누르면 앞 화면으로 돌아가며, 내 기회 화면에서는 숨긴다. `MockWebApp`은 화면 위 '←' 버튼으로 대신한다.

**언어**
- **REQ-040-8** THE SYSTEM SHALL 첫 언어를 REQ-000-21로 고르고, `GET /me`의 `profile.lang`이 있으면 그 값으로 바꾼다. WHEN 사용자가 언어를 바꾸면 THE SYSTEM SHALL 프로필이 있으면 `PUT /me/profile`(나머지 값은 그대로)로 저장하고, 없으면 기억해 두었다가 온보딩 저장 때 `lang`으로 보낸다.

**온보딩·내 정보**
- **REQ-040-9** WHEN `GET /me`의 `profile`이 `null`이면 THE SYSTEM SHALL 온보딩 화면을 보인다. 입력은 등록 연·월(필수), 정확한 만료일(선택), 업종(필수), EPS-TOPIK 점수(선택), 출생 연도(선택), 언어이고, 이름·여권번호·전화번호·구직번호는 받지 않는다([constitution](../constitution.md) 3).
- **REQ-040-10** THE SYSTEM SHALL 등록 연·월을 연도·월 선택 두 개로 받고, 선택지는 `today` 연도 − 4년 1월부터 `today`의 달까지로 한다([Q9](#7-열린-질문)). 점수는 0~200, 출생 연도는 1900~`today` 연도 정수만 받고, 범위를 벗어나면 보내지 않고 그 칸에 `error.invalid_input`을 보인다.
- **REQ-040-11** IF `PUT /me/profile`이 422를 주면 THEN THE SYSTEM SHALL `registration_in_future`는 등록 연·월 칸에, `expiry_before_registration`은 정확한 만료일 칸에, 그 밖의 422는 폼 위에 `error.invalid_input`을 보이고 입력값을 지우지 않는다.
- **REQ-040-12** WHEN 온보딩 저장이 성공하면 THE SYSTEM SHALL 응답 `MeResponse`로 만료 카드를 그리고, DT-040-30~33으로 알림 쓰기 권한을 한 번 요청한 뒤, 시작 매개변수가 가리킨 공지가 있으면 그 상세로, 없으면 내 기회로 간다.
- **REQ-040-13** WHEN 사용자가 내 정보에서 `selected`(근로계약을 받음)를 켜고 저장하면 THE SYSTEM SHALL 내 기회 맨 위에 `profile.selected` 문구를 보이고 카드에 캘린더 버튼을 보이지 않는다(서버 판정이 `already_selected`이므로 DT-040-13).

**내 기회·공지 상세**
- **REQ-040-14** THE SYSTEM SHALL 내 기회 화면에 만료 카드(`label.expiry`, `expiry_month` 또는 `exact=true`이면 `expiry_earliest`, D-day 표시)와 `GET /opportunities`(기본 `include_closed=false`)의 카드를 서버가 준 순서대로 보이고, 카드가 없으면 `home.empty`를 보인다. 사기 대응 입구(`fraud.entry`)는 카드 유무와 상관없이 늘 보인다.
- **REQ-040-15** THE SYSTEM SHALL 카드와 상세의 상태 배지·날짜 줄·캘린더 버튼을 DT-040-10~18로, 조건 줄을 DT-040-20~29로 그린다. 카드에는 `eligibility.codes`에 든 조건 줄 중 첫 줄만, 상세에는 모든 조건 줄을 보인다.
- **REQ-040-16** WHEN 공지 상세가 열리면 THE SYSTEM SHALL `GET /notices/{id}`의 `NoticeDetail`로 제목·출처 표시·요약·단계·마감·조건 줄·서류·캘린더 버튼·원문 링크를 보인다. `opportunity`가 `null`이면 상태 배지·조건 줄·캘린더를 숨긴다.
- **REQ-040-17** THE SYSTEM SHALL `evidence_quote`를 서버가 준 원문 그대로(번역·요약·잘라 내기 없이) 인용 모양으로 보이고, 조건 줄과 서류 항목마다 붙인다([constitution](../constitution.md) 2).
- **REQ-040-18** WHEN 사용자가 `on_list` 조건 줄의 자기 신고(`selfreport.yes`·`no`·`unknown`)를 고르면 THE SYSTEM SHALL 요청 중에는 세 버튼을 막고 `PUT /me/notices/{id}/self-report`를 보내, 200이면 응답 `Opportunity`로 상세와 내 기회 카드를 바꾼다. 실패하면 이전 선택으로 되돌리고 `error.generic`을 보인다. 409(`profile_required`)면 온보딩으로 간다.
- **REQ-040-19** IF `GET /notices/{id}`가 404를 주거나 시작 매개변수가 형식에 맞지 않으면 THEN THE SYSTEM SHALL 내 기회 화면으로 가고, 404일 때만 `error.generic`을 잠깐 보인다.

**캘린더·알림 권한** (030 가정, [Q1](#7-열린-질문)·[Q2](#7-열린-질문))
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

**첫 화면** (REQ-040-2·12·19). `start_param`이 `^n-[A-Za-z0-9_-]{1,60}$`에 맞으면 '공지 지정'이다.

| ID | `GET /config` | `GET /me`의 `profile` | `start_param` | 첫 화면 |
|---|---|---|---|---|
| DT-040-5 | 실패 | - | 상관없음 | `common.retry`만 (REQ-040-23) |
| DT-040-6 | 성공 | `null` | 상관없음 | 온보딩. 저장 뒤 공지 지정이면 그 상세 |
| DT-040-7 | 성공 | 있음 | 공지 지정 | 그 공지 상세(뒤로 가면 내 기회) |
| DT-040-8 | 성공 | 있음 | 없음·형식 틀림 | 내 기회 |

**카드·상세 표시** (REQ-040-15). 배지는 판정으로, 날짜 줄은 단계로 따로 정한다. `D` = `days_left`가 0이면 `D-day`, 양수 n이면 `D-n`, `null`이면 표시 없음. 캘린더 버튼은 상세에만 있고, 배지 행의 '캘린더'가 `가능`이고 `NoticeDetail.calendar_url`이 있을 때만 보인다(030은 `closed`이거나 `deadline=null`이면 `calendar_url=null`을 준다고 가정).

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

**조건 줄** (REQ-040-15·17). 이름은 type으로 고른다: `validity_after`·`expiring_within_months` → `label.expiry`, `birth_year_range` → `profile.birth_year`, `min_score` → `profile.score`, `industry` → `profile.industry`, `on_list` → `selfreport.question`, `other` → 이름 없음. 기준값·내 값은 `cond.row`(`{threshold}`, `{user_value}`)로 넣고, 업종 코드는 `industry.*`, 신고 값은 `selfreport.*`로 바꿔 보인다. 모든 줄 아래에 `evidence_quote`를 붙인다. 표에 없는 새 코드는 결과 아이콘과 `cond.row`만 보인다.

| ID | `result` | `code`·플래그 | 아이콘 | 덧붙이는 것 |
|---|---|---|---|---|
| DT-040-20 | `pass` | - | ✓ | `cond.row` |
| DT-040-21 | `fail` | 아무 코드 | ✗ | `cond.row` |
| DT-040-22 | `unknown` | `validity_boundary_month`, `expiry_window_boundary_month` | ? | `cond.row` + `hint.add_field`(`{field}`=`profile.expiry_exact`) + 내 정보 열기 |
| DT-040-23 | `unknown` | `birth_year_missing` | ? | `hint.add_field`(`profile.birth_year`) + 내 정보 열기 |
| DT-040-24 | `unknown` | `score_missing` | ? | `hint.add_field`(`profile.score`) + 내 정보 열기 |
| DT-040-25 | `unknown` | `birth_boundary_year` | ? | `cond.row`만(정확한 생일은 받지 않음, [Q9](#7-열린-질문)) |
| DT-040-26 | 상관없음 | type `on_list` | 결과대로 | 자기 신고 버튼 3개, 지금 값(`Opportunity.on_list`)을 선택 상태로 (`closed`면 숨김) |
| DT-040-27 | `unknown` | `unsupported_condition` 또는 type `other` | ? | `cond.row` 없이 `evidence_quote` + 원문 링크 |
| DT-040-28 | 상관없음 | `inferred=true` | 결과대로 | `hint.inferred` 한 줄 더 |
| DT-040-29 | 상관없음 | `code`가 `already_selected` | - | 조건 줄이 아니라 배지 쪽에 표시(DT-040-13) |

**캘린더·쓰기 권한** (REQ-040-12·20). '지원' = `RealWebApp.isVersionAtLeast("8.0")`이고 `downloadFile`이 함수다. '봇 보내기' = `POST /me/notices/{id}/calendar/send`(030 가정).

| ID | 래퍼 | 상황 | 동작 | 결과 표시 |
|---|---|---|---|---|
| DT-040-30 | `RealWebApp` | 온보딩 저장 성공, `isVersionAtLeast("6.9")`, `notify.dm_allowed`가 `true`가 아님 | `requestWriteAccess` 한 번 → 결과와 상관없이 다음 화면 | 없음 |
| DT-040-31 | `RealWebApp` | 온보딩 저장 성공, 6.9 미만 또는 `dm_allowed=true` | 요청 안 함 | 없음 |
| DT-040-32 | `MockWebApp` | 온보딩 저장 성공 | 요청 안 함 | 없음 |
| DT-040-33 | 상관없음 | 내 기회에서 `dm_allowed=false` | `notify.enable` 버튼 → 누르면 `requestWriteAccess` 후 `GET /me/notify` 다시 읽기 | 버튼은 `true`가 되면 사라짐 |
| DT-040-34 | `RealWebApp` | 캘린더, 지원 | `downloadFile({url: calendar_url, file_name})`, 콜백 `true`·`false`(사용자가 거절) 모두 끝 | 없음 |
| DT-040-35 | `RealWebApp` | 캘린더, 미지원 또는 `downloadFile`이 예외를 던짐 | 봇 보내기 | 200이면 `notice.calendar_sent` |
| DT-040-36 | `RealWebApp` | 봇 보내기가 403(`bot_cannot_write`) | `requestWriteAccess` → `true`면 봇 보내기 한 번 더, `false`면 끝 | 다시 403이거나 `false`면 `error.generic` |
| DT-040-37 | `MockWebApp` | 캘린더 | `openLink(calendar_url)` | 없음 |

## 3. 인터페이스와 데이터 계약
### 3.1 미니앱이 부르는 API
| 메서드·경로 | 담당 | 040이 쓰는 것 |
|---|---|---|
| `GET /config` | 000 | `today`, `demo_mode` (인증 없음) |
| `GET /me`, `PUT /me/profile` | 020 | `MeResponse`(`profile`, `expiry`), 422 이유 코드 |
| `GET /opportunities` | 020 | `list[Opportunity]`, 서버 정렬 그대로 |
| `PUT /me/notices/{id}/self-report` | 020 | `SelfReportInput` → `Opportunity` |
| `GET /notices/{id}` | 010·040 | `NoticeDetail`(§3.2) / 404 `notice_not_found` |
| `GET /notices/{id}/calendar.ics` | 030 | `downloadFile`의 `url`(인증 없음, HTTPS) |
| `POST /me/notices/{id}/calendar/send` | 030 (가정) | 봇이 그 사용자에게 .ics를 `sendDocument`. 200 / 403 `bot_cannot_write` / 404 |
| `GET /me/notify` | 030 (가정) | `NotifyStatus`(§3.2) |

오류 표시: 401은 REQ-040-4, 409 `profile_required`는 온보딩, 422는 REQ-040-11을 따른다. 그 밖에는 `ErrorResponse.message_key`가 §3.4 키이면 그 키를, 아니면 `error.generic`을 보인다.

### 3.2 데이터 계약 (Draft 동안 이 표가 계약)
| 모델 | 필드 | 타입·값 |
|---|---|---|
| `NoticeDetail` | `notice` | `NoticeBrief`(020) |
| | `summary` | `str` (사용자 언어 요약, 010) |
| | `documents` | `list[DocumentItem]` (없으면 빈 목록, 010) |
| | `opportunity` | `Opportunity \| null` (020. 프로필이 없거나 판정 대상이 아니면 `null`) |
| | `calendar_url` | `str \| null` (030. `GET /notices/{id}/calendar.ics`의 절대 HTTPS URL. `closed`이거나 `deadline=null`이면 `null`) |
| `DocumentItem` | `text`, `evidence_quote` | `str`(사용자 언어, 010), `str`(원문 그대로) |
| `NotifyStatus` | `dm_allowed` | `bool \| null` (030. 봇이 보낼 수 있으면 `true`, 403을 받았으면 `false`, 모르면 `null`) |

불변식:
- `NoticeDetail.notice.source_url`은 비어 있지 않고, `source_kind=snapshot`이면 `snapshot_at`이 있다(REQ-020-15).
- `opportunity`가 있으면 `opportunity.notice.id == notice.id`다.
- `documents`의 항목은 010의 인용 검증을 통과한 것만 온다. 빈 목록이면 서류 칸에 `notice.documents` 제목과 원문 링크만 보인다([Q7](#7-열린-질문)).
- 미니앱은 이 응답들을 화면에 보이기만 하고 판정·날짜를 다시 계산하지 않는다.

### 3.3 `TelegramPort` (`web/src/telegram/port.ts`)
| 멤버 | `RealWebApp` | `MockWebApp` |
|---|---|---|
| `kind` | `"real"` | `"mock"` |
| `authHeader()` | `tma ${WebApp.initData}` | `mock ${id}` (DT-040-2) |
| `languageCode()`, `startParam()` | `initDataUnsafe.user.language_code`, `initDataUnsafe.start_param` | `navigator.language`, URL `?start=` |
| `ready()`, `expand()` | 그대로 부름 | 아무것도 안 함 |
| `theme()`, `onThemeChanged(cb)` | `themeParams`, `colorScheme`, `themeChanged` 이벤트 | 기본 밝은 팔레트, 바뀌지 않음 |
| `backButton.show/hide/onClick/offClick` | `BackButton` | 화면 위 '←' 버튼 |
| `openLink(url)`, `openTelegramLink(url)` | 그대로 부름 | `window.open(url, "_blank", "noopener")` |
| `isVersionAtLeast(v)` | 그대로 부름 | `false` |
| `downloadFile(p, cb)` | `WebApp.downloadFile(p, cb)` (8.0+) | 없음(DT-040-37) |
| `requestWriteAccess(cb)` | `WebApp.requestWriteAccess(cb)` (6.9+) | `cb(true)` |

- `web/index.html`은 공식 `https://telegram.org/js/telegram-web-app.js`를 `<head>`에서 불러온다. 텔레그램 SDK 패키지(`@telegram-apps/*`)는 쓰지 않는다([ADR-0001](../decisions/0001-tech-stack.md)).
- `MockWebApp`은 `import.meta.env.VITE_ALLOW_MOCK_WEBAPP === "true"`일 때만 번들에 들어가는 동적 import로 둔다.

### 3.4 UI 키 (42개, 000의 50개 한도 중 040 몫)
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

## 5. 수락 기준

## 6. 테스트 매핑

## 7. 열린 질문

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
