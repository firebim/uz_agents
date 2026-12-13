# 030: 봇과 알림 발송

## 메타
| 항목 | 값 |
|---|---|
| ID | 030 |
| 상태 | Draft |
| Intent | [intent.md §4 범위 '1:1 봇의 선제 알림', §3 '해당자가 공지를 늦지 않게 안다'](../intent.md) |
| ADR | [ADR-0001](../decisions/0001-tech-stack.md)(봇·캘린더), [ADR-0002](../decisions/0002-direct-bot-privacy-deferred.md)(1:1 알림·`Notifier`), [ADR-0003](../decisions/0003-demo-clock.md)(시연 기준일) |
| 코드 SSOT | `backend/app/notify/`, `backend/app/api/telegram.py`, `backend/app/schemas/notify.py` (구현 후) |
| 의존 | 000(인증·Clock·출처 표시·i18n), 020(`AlertIntent`·보낸 기록), 010(공지 제목·날짜·`source_*`) |

## 1. 목적과 범위
- 목적: 020이 낸 알림 의도(`AlertIntent`)를 사용자 언어 문구로 바꿔 `Notifier`로 보내고, 발송 기록을 남겨 같은 알림을 두 번 보내지 않는다. 봇 웹훅(`/start`·메뉴 버튼·차단 감지)과 마감 캘린더(.ics)도 맡는다.
- 포함:
  - 봇 웹훅 `POST /telegram/webhook`: `/start`, 차단·해제(`my_chat_member`), 그 밖 메시지 안내
  - 봇 설정 CLI(웹훅·메뉴 버튼·명령 등록)
  - DM 허용 상태(`dm_status`)와 미니앱 `requestWriteAccess` 결과 기록
  - `Notifier` 인터페이스와 구현 3개: `TelegramDM`(기본), `TelegramChannel`(만료 월 묶음 채널), `LogNotifier`(개발·시험)
  - 발송 기록(`SentAlert`)·멱등·실패 처리, 알림 문구 템플릿(uz·ru·ko·en)
  - .ics 생성(`GET /notices/{id}/calendar.ics`)과 `downloadFile` 실패 시 봇 `sendDocument`
- 제외:
  - 알림 시점·알림 의도 계산(020), 공지 수집·요약·제목(010)
  - 미니앱 화면과 `requestWriteAccess`·`downloadFile` 호출 자체(040), 대시보드 도달 수 화면(050)
  - 대화형 챗봇. 봇은 LLM을 부르지 않고 사용자가 보낸 글을 저장하지 않는다

### 1.1 이 spec에서 쓰는 말
- **DM 허용 상태(`dm_status`):** `allowed`(봇이 먼저 보낼 수 있음), `not_allowed`(`/start`나 쓰기 허용이 아직 없음), `blocked`(사용자가 봇을 막음). 행이 없으면 `not_allowed`다.
- **받는 곳(`recipient`):** `dm:{user_id}`(개인 대화, chat id = telegram user id) 또는 `channel:{chat_id}`(묶음 채널) 또는 `log`.
- **발송 묶음(`Delivery`):** 메시지 1개와 그 메시지가 처리하는 알림 의도 목록. DM은 의도 1개, 채널은 여러 개다.
- **선점(claim):** 보내기 전에 `SentAlert` 행을 `pending`으로 먼저 커밋해, 다른 실행이 같은 알림을 보내지 못하게 하는 것.
- **보낸 기록:** `SentAlert` 중 `status`가 `sent`·`unknown`인 행. 020이 알림 시점 계산에 `sent_at` 순서로 읽는다(REQ-020-11).
- **비알선 문구:** "이 봇은 선발·접수를 대신하지 않는다"는 고정 문구(`footer.no_brokerage`, [constitution](../constitution.md) 4).

## 2. 동작 규칙
### 2.1 시스템 동작 (EARS)
**웹훅·봇 설정**
- **REQ-030-1** WHEN 웹훅 비밀 검사(REQ-000-9)를 통과한 업데이트가 오면 THE SYSTEM SHALL `update_id`를 `telegram_updates`에 넣어 처음 본 것만 처리하고, 이미 본 것이나 처리 중 예외가 난 것도 200을 돌려준다(예외는 로그만 남긴다). 텔레그램이 같은 업데이트를 다시 보내도 한 번만 처리한다.
- **REQ-030-2** WHEN 개인 대화(`chat.type=private`)에서 `/start`(뒤 인자는 무시)가 오면 THE SYSTEM SHALL DT-030-1을 적용하고, `lang_hint`를 `from.language_code`로 REQ-000-21처럼 정해 저장한 뒤, 사용자 언어(REQ-030-14)로 `start.welcome`과 미니앱을 여는 `web_app` 인라인 버튼(`MINIAPP_URL`) 하나를 보낸다.
- **REQ-030-3** WHEN 개인 대화의 `my_chat_member` 업데이트나, `write_access_allowed`가 있는 서비스 메시지(미니앱 `requestWriteAccess` 허용)가 오면 THE SYSTEM SHALL DT-030-2~4를 적용하고 답장하지 않는다.
- **REQ-030-4** WHEN 개인 대화에서 `text`가 있고 `/start`가 아닌 사용자 메시지가 오면 THE SYSTEM SHALL LLM을 부르지 않고 `help.only_alerts`와 미니앱 버튼을 보내되, 같은 사용자에게 `RealClock` 60초 안에 다시 보내지 않는다(`last_help_at`). `text`가 없는 메시지(서비스 메시지·사진 등)에는 답장하지 않는다.
- **REQ-030-5** IF 업데이트가 개인 대화가 아니거나(그룹·채널) `message`·`my_chat_member`가 아니면 THEN THE SYSTEM SHALL 아무것도 보내거나 저장하지 않고(`update_id` 제외) 200을 돌려준다.
- **REQ-030-6** WHEN 봇 설정 CLI(`python -m app.jobs.bot_setup`)가 실행되면 THE SYSTEM SHALL `setWebhook`(URL `{API_BASE_URL}/telegram/webhook`, `secret_token`=`TELEGRAM_WEBHOOK_SECRET`, `allowed_updates`=[`message`, `my_chat_member`]), `setChatMenuButton`(기본 메뉴 버튼, `web_app` = `MINIAPP_URL`), `setMyCommands`(`/start`)를 차례로 부르고, 하나라도 실패하면 종료 코드 1로 끝낸다. 같은 설정으로 다시 실행해도 결과가 같다.

**DM 허용**
- **REQ-030-7** WHEN 미니앱이 `GET /me/notify`를 부르면 THE SYSTEM SHALL `NotifyStatus`(`dm_status`와, 그것을 `allowed`→`true`·`blocked`→`false`·`not_allowed`→`null`로 바꾼 `dm_allowed`)를 돌려준다. 쓰기 허용 결과는 미니앱이 보고하지 않고 웹훅(REQ-030-3)으로만 받는다(서버가 검증할 수 없는 값을 믿지 않음).
- **REQ-030-8** WHEN 인증을 통과한 미니앱 요청(REQ-000-8)의 initData `user.allows_write_to_pm`이 `true`이면 THE SYSTEM SHALL DT-030-5·6을 적용한다([Q1](#7-열린-질문)).

**발송**
- **REQ-030-9** WHEN `pipeline` notify 단계나 `remind`가 020에서 알림 의도를 받으면 THE SYSTEM SHALL 설정된 `Notifier`의 `plan`으로 발송 묶음을 만들고, 묶음의 의도마다 DT-030-10~16으로 선점하고, 선점된 의도가 1개 이상인 묶음만 `deliver`로 보내 결과를 선점된 행에만 DT-030-20~26대로 기록하며, 실행 끝에 `NotifyReport`를 로그와 작업 기록에 남긴다. 선점은 `INSERT … ON CONFLICT (dedupe_key) DO NOTHING`과 조건부 `UPDATE`의 영향 행 수로 판단해, 동시에 도는 `pipeline`·`remind` 중 하나만 이긴다.
- **REQ-030-10** THE SYSTEM SHALL 알림을 `Notifier` 인터페이스(§3.2)로만 보내고, 구현은 환경변수 `NOTIFIER_MODE`(`dm`·`channel`·`log`)만 바꿔 코드 수정 없이 고르게 한다(REQ-000-29, [constitution](../constitution.md) 8).
- **REQ-030-11** WHEN 공지가 있는 의도를 보내기 직전이면 THE SYSTEM SHALL 공지를 다시 읽어 `kind=opportunity`·`verification=passed`·`source_url` 있음과 `source_kind=snapshot`이면 `snapshot_at` 있음(DT-000-13·14)을 확인하고, 아니면 선점·발송 없이 리포트의 `notice_not_sendable`로 센다([constitution](../constitution.md) 2).
- **REQ-030-12** THE SYSTEM SHALL `claimed_at`·`sent_at`을 `RealClock`(UTC)으로, `business_date`를 그 실행의 `BusinessClock.today()`로 기록한다(REQ-000-1·3).
- **REQ-030-13** THE SYSTEM SHALL 한 실행에서 텔레그램 발송을 전체 초당 25건, 같은 chat에 초당 1건 이하로 보내고, 같은 사용자의 공지 알림은 `deadline` 오름차순(`null`은 뒤)으로, `expiry_90d`는 그 뒤에 보낸다([Q3](#7-열린-질문)).

**문구**
- **REQ-030-14** THE SYSTEM SHALL 메시지 언어를 프로필 `lang` → `bot_contacts.lang_hint` → `uz` 순서로 정하고, 그 언어 템플릿에 키가 없거나 값이 비면 `uz` → `ko` 순서로 대신한다(REQ-000-22와 같은 순서).
- **REQ-030-15** THE SYSTEM SHALL 공지 알림을 출처 표시 → 제목줄 → 공지 제목 → 판정 줄 → 날짜 줄 → 원문 링크 → 비알선 문구 → 시연 기준일 문구 순서로 이어 만들고(빈 블록은 뺀다), 블록 내용은 DT-030-30~34를 따른다. 공지 제목은 010의 사용자 언어 요약 제목, 없으면 `html_title`이다.
- **REQ-030-16** THE SYSTEM SHALL 출처 표시를 DT-000-12~15대로 붙이고(`[DEMO]`, 또는 `[CACHED] `+`snapshot_at`을 `Asia/Tashkent` `YYYY-MM-DD HH:mm`으로), WHILE `clock_source`가 `system`이 아니면 모든 봇 메시지 끝에 `footer.demo_clock`(기준일 값 포함)을 붙인다(REQ-000-5). `[DEMO]`·`[CACHED]`는 번역하지 않는다.
- **REQ-030-17** THE SYSTEM SHALL 메시지를 `parse_mode=HTML`, 링크 미리보기 끔으로 보내고, 공지 제목·URL 등 바깥 값은 모두 HTML 이스케이프하며, 4096자를 넘으면 공지 제목만 줄여(끝 `…`) 맞춘다. 날짜는 `YYYY-MM-DD`로 넣는다([Q4](#7-열린-질문)).
- **REQ-030-18** THE SYSTEM SHALL 템플릿을 `backend/app/notify/messages/{uz,ru,ko,en}.json`(§3.4 키)에 두고, `uz`·`ko`에 없거나 빈 키가 있거나 `uz` 값에 키릴 문자(U+0400~U+04FF)가 있으면 CI를 실패시킨다. `ru`·`en`의 빈 키는 리포트만 한다. 이 키는 미니앱 UI 키 50개 한도(REQ-000-23)에 세지 않는다(REQ-000-20).

**캘린더**
- **REQ-030-19** WHEN `GET /notices/{id}/calendar.ics?lang=`이 불리면 THE SYSTEM SHALL 인증 없이 DT-030-40~42대로 응답하고, 문구 언어는 `lang` 쿼리(없거나 모르는 값이면 `uz`)로 정하며, 파일에 사용자·판정 정보를 넣지 않는다.
- **REQ-030-20** THE SYSTEM SHALL .ics를 RFC 5545로 만든다: `VERSION:2.0`, `PRODID:-//uz_agents//030//EN`, `VEVENT` 1개, 마감일 종일 일정(`DTSTART;VALUE=DATE`=`deadline`, `DTEND;VALUE=DATE`=`deadline`+1일), `UID:{notice_id}@uz-agents`, `SEQUENCE`=공지 유효 판 번호(010 `current_version`), `DTSTAMP`=`RealClock` UTC, `SUMMARY`=출처 표시+공지 제목, `DESCRIPTION`=원문 URL+비알선 문구, `URL`=원문 URL, `VALARM` 2개(`ACTION:DISPLAY`, `DESCRIPTION`=공지 제목, `TRIGGER:-P6DT15H`·`-P1DT15H`, 곧 D-7·D-2 09:00). 줄 끝 CRLF, 75옥텟 줄 접기, `\`·`;`·`,`·줄바꿈 이스케이프를 지킨다.
- **REQ-030-21** WHEN 미니앱이 `downloadFile`을 쓸 수 없거나 실패해 `POST /me/notices/{id}/calendar/send`를 부르면 THE SYSTEM SHALL DT-030-43~46대로 REQ-030-20과 같은 파일을 봇 `sendDocument`(multipart 업로드, 캡션 `calendar.caption`)로 그 사용자 DM에 보낸다. 파일 문구와 캡션 언어는 그 사용자의 REQ-030-14 언어다. 이 발송은 알림이 아니라 `SentAlert`를 만들지 않는다.

**설정**
- **REQ-030-22** IF `NOTIFIER_MODE`가 `dm`·`channel`·`log`가 아니거나, `channel`인데 `TELEGRAM_CHANNEL_MAP`(JSON `{"YYYY-MM": chat_id}`)·`TELEGRAM_MINIAPP_LINK`가 없거나 형식이 틀리거나, `APP_ENV=production`인데 `log`이면 THEN THE SYSTEM SHALL REQ-000-27처럼 변수 이름만 로그에 적고 시작하지 않는다.

### 2.2 결정표
**DM 허용 상태** (REQ-030-2·3·8, DT-030-21). 바뀔 때마다 `dm_status_at`을 `RealClock`으로 적는다.

| ID | 사건 | 지금 상태 | 새 상태 |
|---|---|---|---|
| DT-030-1 | 개인 대화 `/start` | 아무것 | `allowed` |
| DT-030-2 | `my_chat_member` → `kicked` | 아무것 | `blocked` |
| DT-030-3 | `my_chat_member` → `member` | 아무것 | `allowed` |
| DT-030-4 | `write_access_allowed` 서비스 메시지 | 아무것 | `allowed` |
| DT-030-5 | initData `allows_write_to_pm=true` | `not_allowed` | `allowed` |
| DT-030-6 | initData `allows_write_to_pm=true` | `blocked`·`allowed` | 그대로(initData만으로 차단을 풀지 않음) |
| DT-030-7 | DM 발송에 403 | 아무것 | `blocked` |

**선점** (REQ-030-9). '신선'은 `claimed_at`이 `RealClock`으로 10분 안이다. 받는 곳 상태는 DM이면 `dm_status`, 채널·log면 늘 `allowed`다. 채널 글 키(`post_key`, §3.3)도 같은 표로 선점한다.

| ID | 같은 `dedupe_key` 행 | 받는 곳 상태 | 동작 | 리포트 |
|---|---|---|---|---|
| DT-030-10 | 없음 | `allowed` | `pending`(`attempts`=1)으로 넣고 보냄 | - |
| DT-030-11 | 없음, `blocked`, 또는 `failed`이고 `attempts` < 3 | `not_allowed`·`blocked` | 행을 넣거나 바꾸지 않고 보내지 않음 | `skipped_no_dm` |
| DT-030-12 | `sent`·`unknown` | 상관없음 | 보내지 않음 | `skipped_duplicate` |
| DT-030-13 | `pending`, 신선 | 상관없음 | 보내지 않음(다른 실행이 보내는 중) | `skipped_duplicate` |
| DT-030-14 | `pending`, 10분 지남 | 상관없음 | `unknown`(`sent_at`=`claimed_at`)으로 바꾸고 보내지 않음 | `unknown` |
| DT-030-15 | `blocked`(DM 행만 생김), 또는 `failed`이고 `attempts` < 3 | `allowed`(DM이면 차단이 풀림) | `pending`, `attempts`+1, `claimed_at` 갱신 후 다시 보냄 | - |
| DT-030-16 | `failed`이고 `attempts` ≥ 3, 또는 `failed_permanent` | 상관없음 | 보내지 않음 | `skipped_failed` |

**텔레그램 응답** (REQ-030-9). 요청 시간 한도는 10초다.

| ID | 응답 | 행 `status` | `sent_at` | 그 밖 | 리포트 |
|---|---|---|---|---|---|
| DT-030-20 | 200 `ok=true` | `sent` | 요청 시각 | `telegram_message_id` 저장 | `sent` |
| DT-030-21 | 403, 받는 곳이 DM | `blocked` | `null` | DT-030-7 | `blocked` |
| DT-030-26 | 403, 받는 곳이 채널(봇이 채널에 못 씀) | `failed_permanent` | `null` | `error_code=channel_forbidden`. DT-030-16에서 멈춰 다시 보내지 않음 | `failed` |
| DT-030-22 | 429, `retry_after` ≤ 30초, 이 묶음 첫 429 | (판단 보류) | - | `retry_after`만큼 기다려 같은 실행에서 한 번 더 보내고 그 응답에 이 표를 다시 적용 | - |
| DT-030-23 | 429(30초 초과, 두 번째, `retry_after`가 없거나 양의 정수가 아님), 5xx, 요청을 보내기 전 연결 실패 | `failed` | `null` | 다음 실행이 DT-030-15로 다시 보냄 | `failed` |
| DT-030-24 | 시간 초과, 요청을 보낸 뒤 연결 끊김 | `unknown` | 요청 시각 | 이미 갔을 수 있어 다시 보내지 않음 | `unknown` |
| DT-030-25 | 400 등 그 밖 4xx | `failed_permanent` | `null` | 텔레그램 `description`을 `error_code`로 저장 | `failed` |

**문구 블록** (REQ-030-15). 판정 줄은 공지 알림이면 `status.eligible` 또는 `status.needs_check`다. `D-n`의 n은 `days_left`, 0이면 `D-day`다. 출처 표시·공지 제목·원문 링크는 공지 알림에만 붙는다.

| ID | `kind` | 제목줄 | 날짜 줄 | 버튼 |
|---|---|---|---|---|
| DT-030-30 | `new_notice` | `alert.new_notice` | `open_on` > 기준일이면 `line.opens_on`. 그리고 `line.deadline`(`deadline`, `D-n`), `deadline`이 `null`이면 `line.deadline_unknown` | `button.open_notice` |
| DT-030-31 | `deadline_d7` | `alert.deadline_d7` | `line.deadline` | `button.open_notice` |
| DT-030-32 | `deadline_d2` | `alert.deadline_d2` | `line.deadline` | `button.open_notice` |
| DT-030-33 | `deadline_changed` | `alert.deadline_changed` | `line.deadline_changed`(`previous_deadline` → `deadline`, `null` 쪽은 `word.none`) | `button.open_notice` |
| DT-030-34 | `expiry_90d` | `alert.expiry_90d` | `line.expiry`(정확한 만료일을 넣었으면 그 날짜, 아니면 `expiry_earliest`의 `YYYY-MM`, 남은 일수) | `button.open_app` |

**캘린더 파일** (REQ-030-19)

| ID | 공지 | `deadline` | 응답 |
|---|---|---|---|
| DT-030-40 | 없음, `kind≠opportunity`, 또는 `verification≠passed` | - | 404 `notice_not_found` |
| DT-030-41 | 판정 대상 | `null` | 404 `calendar_unavailable` |
| DT-030-42 | 판정 대상 | 날짜(단계 상관없음, `closed` 포함) | 200 `text/calendar; charset=utf-8`, `Content-Disposition: attachment; filename="{notice_id의 영숫자·-만}.ics"` |

**sendDocument 대체** (REQ-030-21, 인증 initData). '최근 요청'은 같은 (사용자, 공지)의 성공한 요청이 `RealClock` 60초 안에 있었는지다(프로세스 메모리).

| ID | 공지(DT-030-40~42) | `dm_status` | 최근 요청 | 응답 |
|---|---|---|---|---|
| DT-030-43 | 404 경우 | - | - | 같은 404 |
| DT-030-44 | 200 경우 | `not_allowed`·`blocked` | - | 409 `write_access_required`(미니앱이 `requestWriteAccess` 뒤 다시 부름) |
| DT-030-45 | 200 경우 | `allowed` | 있음 | 429 `calendar_send_too_often` |
| DT-030-46 | 200 경우 | `allowed` | 없음 | `sendDocument` 성공 → 200 `{"sent": true}`. 403 → DT-030-7 후 409 `write_access_required`. 그 밖 실패 → 502 `telegram_send_failed` |

## 3. 인터페이스와 데이터 계약
### 3.1 API
| 메서드·경로 | 인증 | 요청 | 응답 |
|---|---|---|---|
| `POST /telegram/webhook` | 웹훅 비밀(REQ-000-9) | 텔레그램 `Update` | 200 `{}` / 401 `webhook_unauthorized` |
| `GET /me/notify` | initData | - | 200 `NotifyStatus` |
| `GET /notices/{id}/calendar.ics?lang=` | 없음 | - | DT-030-40~42 |
| `POST /me/notices/{id}/calendar/send` | initData | - | 200 `{"sent": true}` / 404 / 409 / 429 / 502 (DT-030-43~46) |

`GET /me/notify`·`calendar/send`는 프로필이 없어도 된다. 000 §3.3 표에 아직 없다([Q5](#7-열린-질문)). 030이 백엔드 쪽으로 정하는 040 연동 계약([Q7](#7-열린-질문)):
- **공지 열기:** DM 알림의 `web_app` 버튼은 `start_param`을 넘기지 않으므로 `{MINIAPP_URL}?notice={url 인코딩한 notice_id}` 쿼리로 연다. 채널의 t.me 링크는 `startapp=n-{base64url(notice_id), 패딩 없음}`이다(`:`가 든 `govuz:231352`도 `[A-Za-z0-9_-]`로 바뀜). 040은 둘 다 읽는다.
- **쓰기 허용:** `PUT /me/write-access`는 두지 않는다. 미니앱은 `requestWriteAccess` 뒤 `GET /me/notify`를 다시 읽고, 서버는 웹훅 `write_access_allowed`로 상태를 바꾼다(REQ-030-3·7). `NotifyStatus.dm_allowed`는 040이 기대한 `bool | null` 그대로다.
- **캘린더:** `calendar/send` 성공은 200, 쓰기 허용 없음은 409 `write_access_required`다(403은 000에서 권한 거절에 쓰므로 040의 `403 bot_cannot_write`를 바꿈).
- **`calendar_url`:** `NoticeDetail.calendar_url`(010 응답 모델)은 030 규칙으로 채운다: `deadline`이 있고 단계가 `closed`가 아니면 `{API_BASE_URL}/notices/{url 인코딩한 id}/calendar.ics?lang={사용자 lang}`, 아니면 `null`. `closed` 공지도 .ics 경로 자체는 200이다(DT-030-42).

### 3.2 `Notifier` 인터페이스
```python
class Notifier(Protocol):
    mode: Literal["dm", "channel", "log"]
    def plan(self, intents: list[AlertIntent], ctx: RenderContext) -> list[Delivery]: ...
    def deliver(self, delivery: Delivery) -> DeliveryResult: ...  # 텔레그램 응답 → DT-030-20~26
```
선점·기록(DT-030-10~26)은 `Notifier` 밖의 `notify/dispatcher.py`가 모든 모드에 똑같이 한다. `RenderContext`는 기준일, `clock_source`, 공지·프로필 읽기 함수를 담는다.
- **`TelegramDM`**(`dm`, 기본): 의도 1개 = 묶음 1개, 받는 곳 `dm:{user_id}`, `sendMessage`. 버튼은 `web_app` 인라인 버튼이고 공지 알림이면 `{MINIAPP_URL}?notice={url 인코딩한 notice_id}`, 아니면 `MINIAPP_URL`이다.
- **`TelegramChannel`**(`channel`): (`notice_id`, `kind`, `deadline`, `previous_deadline`, 사용자 만료 월)이 같은 의도를 묶어 `TELEGRAM_CHANNEL_MAP[만료 월]` 채널에 1개 보낸다. 만료 월이 지도에 없으면 보내지 않고 `skipped_channel_unmapped`로 센다. 언어는 `uz`, 버튼은 `url` 버튼이다(공지 알림은 `{TELEGRAM_MINIAPP_LINK}?startapp=n-…`, 만료 알림은 `TELEGRAM_MINIAPP_LINK`).
  - 공지 알림: 판정 줄을 빼고(묶음 안 사람마다 다름) 제목줄 앞에 `channel.intro`를 넣는다. 만료 알림(`expiry_90d`): 만료 월(`expiry_earliest`의 `YYYY-MM`)로 묶고 본문은 `channel.expiry_intro`만 쓴다. 정확한 만료일·남은 일수 같은 개인 값은 넣지 않는다.
  - 같은 글을 두 번 올리지 않도록, 선점된 사용자 의도가 1개 이상이면 채널 글 키 `post_key`(§3.3)를 DT-030-10~16으로 선점한다. 선점 결과에 따라 이번에 선점한 사용자 행(`pending`)을 이렇게 마감한다. ⓐ 글을 새로 선점함(DT-030-10·15): 올리고 그 결과(DT-030-20~26)를 글 행과 사용자 행에 같이 적는다. ⓑ 글이 이미 `sent`: 올리지 않고 사용자 행을 `sent`(`telegram_message_id` 복사, `sent_at`=이번 실행 시각)로. ⓒ 글이 이미 `unknown`이거나 이번 선점에서 DT-030-14로 `unknown`이 됨: 올리지 않고 사용자 행을 `unknown`(`telegram_message_id=null`, `sent_at`=이번 실행 시각)으로(보낸 기록이라 020이 다시 내지 않음). ⓓ 글이 신선한 `pending`: 사용자 행을 지워 다음 실행에 맡긴다. ⓔ 글이 DT-030-16 상태: 사용자 행을 `failed_permanent`(글의 `error_code` 복사)로.
  - `NotifyReport`는 사용자 행(의도) 단위로 센다: ⓐ는 DT-030-20~26의 리포트 열, ⓑ는 `sent`, ⓒ는 `unknown`, ⓓ는 `skipped_duplicate`, ⓔ는 `skipped_failed`다. ⓑ·ⓒ처럼 텔레그램 호출 없이 기존 글로 기록한 행은 `reused_channel_post`에도 센다.
- **`LogNotifier`**(`log`): 보내지 않고 만든 메시지를 로그에 남기며 DT-030-20처럼 `sent`로 기록한다(`telegram_message_id=null`). 개발·시험 전용(REQ-030-22).

### 3.3 데이터 계약 (Draft 동안 이 표가 계약)
| 모델 | 필드 | 타입·값 |
|---|---|---|
| `DmStatus` / `NotifierMode` | - | `allowed`\|`not_allowed`\|`blocked` / `dm`\|`channel`\|`log` |
| `NotifyStatus` | `dm_status`, `dm_allowed`, `notifier_mode` | `DmStatus`, `bool \| null`(REQ-030-7), `NotifierMode` |
| `BotContact` (DB `bot_contacts`) | `user_id`, `dm_status`, `dm_status_at` | `int`(PK, telegram user id = 개인 chat id), `DmStatus`, `datetime`(`RealClock`) |
| | `lang_hint`, `last_help_at` | `Lang \| null`, `datetime \| null` |
| `SentAlert` (DB `sent_alerts`) | `id`, `dedupe_key` | `int`, `str`(유일) |
| | `user_id`, `kind`, `notice_id`, `deadline`, `previous_deadline`, `expiry_earliest` | `AlertIntent` 값 그대로 |
| | `business_date`, `channel`, `recipient`, `lang` | `date`, `NotifierMode`, `str`, `Lang` |
| | `status`, `attempts` | `pending`\|`sent`\|`unknown`\|`failed`\|`failed_permanent`\|`blocked`, `int` |
| | `claimed_at`, `sent_at`, `telegram_message_id`, `error_code` | `datetime`, `datetime \| null`, `int \| null`, `str \| null` |
| `NotifyReport` | `run_id`, `business_date`, `notifier_mode` | `str`, `date`, `NotifierMode` |
| | `sent`, `unknown`, `failed`, `blocked`, `skipped_duplicate`, `skipped_no_dm`, `skipped_failed`, `skipped_channel_unmapped`, `notice_not_sendable`, `reused_channel_post` | `int` |
| `ChannelPost` (DB `channel_posts`) | `post_key`(유일), `chat_id`, `business_date` | `str`, `int`, `date` |
| | `status`, `attempts`, `claimed_at`, `sent_at`, `telegram_message_id`, `error_code` | `SentAlert`와 같음(채널 403은 `blocked`가 아니라 `failed_permanent`, DT-030-26) |
| `TelegramUpdateSeen` (DB `telegram_updates`) | `update_id`, `received_at` | `int`(PK), `datetime` |

`dedupe_key`: 공지 알림은 `n:{user_id}:{notice_id}:{kind}:{deadline 또는 -}:{business_date}`, 만료 알림은 `e:{user_id}:{expiry_earliest}`다. 공지 알림 키에 `business_date`를 넣어 같은 날 동시 실행은 하나로 막고, 다른 날 마감이 되돌아가 다시 바뀌는 경우(AC-020-4)는 막지 않는다([Q10](#7-열린-질문)). `post_key`: 공지 알림은 `c:{chat_id}:{notice_id}:{kind}:{deadline 또는 -}`, 만료 알림은 `c:{chat_id}:expiry_90d:{만료 월}`다(날짜가 없어 나중에 온보딩한 사용자 때문에 같은 글을 다시 올리지 않음).

불변식:
- 보낸 기록(`sent`·`unknown`)은 `sent_at`이 있다. 020은 이 두 상태만 읽는다. `failed`·`blocked`는 보낸 기록이 아니라서 020이 다음 실행에 다시 의도를 내고, `blocked` 행은 차단이 풀리면 다시 보낸다(DT-030-15).
- 같은 `dedupe_key`·`post_key`로 텔레그램이 성공한 발송은 많아야 1번이다(다시 보내는 것은 `failed`·`blocked`뿐, `unknown`은 다시 보내지 않음).
- DM 메시지에는 받는 사람 자신의 판정만, 채널 메시지·.ics에는 어떤 사용자 정보·판정도 없다.
- 공지 알림 메시지와 .ics는 늘 원문 URL과 비알선 문구를 담는다([constitution](../constitution.md) 4).

환경변수(이름만, 000 §3.5에 더할 것, [Q5](#7-열린-질문)): `NOTIFIER_MODE`(API·CLI ○, 기본 `dm`), `TELEGRAM_CHANNEL_MAP`·`TELEGRAM_MINIAPP_LINK`(`channel`일 때 ●), `API_BASE_URL`(API ●: `calendar_url`, 봇 설정 CLI ●). 봇 설정 CLI는 `TELEGRAM_BOT_TOKEN`·`TELEGRAM_WEBHOOK_SECRET`·`MINIAPP_URL`도 ●다.

### 3.4 문구 템플릿 키
`{}`는 자리표시다. 한국어는 예시이고, uz·ru·en 문장은 구현 때 쓰고 현지 팀원이 검수한다([Q4](#7-열린-질문)).

| 키 | 자리표시 | ko 예시 |
|---|---|---|
| `start.welcome` | - | 이주청 공지 중 내 명부 효력에 맞는 것과 마감을 먼저 알려 드립니다. 아래 버튼으로 만료 월을 등록하세요. |
| `help.only_alerts` | - | 이 봇은 알림만 보냅니다. 자세한 내용은 미니앱에서 확인하세요. |
| `alert.new_notice` | - | 확인해 볼 새 이주청 공지가 있습니다. |
| `alert.deadline_d7` / `alert.deadline_d2` | - | 접수 마감이 다가옵니다. / 접수 마감이 곧입니다. |
| `alert.deadline_changed` | - | 공지의 접수 마감일이 바뀌었습니다. |
| `alert.expiry_90d` | - | 명부 효력 만료가 가까워졌습니다. |
| `status.eligible` | - | 공지에 적힌 조건에 맞습니다(선발을 뜻하지 않습니다). |
| `status.needs_check` | - | 확인이 필요한 조건이 있습니다. 미니앱에서 이유를 보세요. |
| `line.opens_on` / `line.deadline` / `line.deadline_unknown` | `{open_on}` / `{deadline}`, `{d}` / - | 접수 시작: {open_on} / 마감: {deadline} ({d}) / 마감: 공지에 없음 |
| `line.deadline_changed` / `word.none` | `{previous}`, `{deadline}` / - | 마감: {previous} → {deadline} / 공지에 없음 |
| `line.expiry` | `{expiry}`, `{days}` | 효력 만료: {expiry} (약 {days}일 남음) |
| `line.source` | `{url}` | 이주청 원문: {url} |
| `footer.no_brokerage` | - | 이 봇은 선발·접수를 대신하지 않습니다. 서류는 본인이 이주청 지부에 직접 냅니다. |
| `footer.demo_clock` | `{date}` | 시연 기준일: {date} |
| `channel.intro` | `{month}` | 효력 만료 {month} 묶음에 해당할 수 있는 공지입니다. 개인 판정은 미니앱에서 보세요. |
| `channel.expiry_intro` | `{month}` | 효력 만료가 {month}인 분은 만료가 약 90일 남았습니다. 미니앱에서 내 만료일을 확인하세요. |
| `button.open_notice` / `button.open_app` | - | 공지 보기 / 미니앱 열기 |
| `calendar.caption` | - | 마감 캘린더 파일입니다. 열어서 캘린더에 추가하세요. |

## 4. 예외·폴백·보안 경계
| 상황 | 처리 | 관련 |
|---|---|---|
| 텔레그램 5xx·연결 실패 | `failed`, 다음 실행에서 3번까지 다시 | DT-030-23·15 |
| 응답 시간 초과 | `unknown`, 다시 보내지 않음(중복보다 누락을 택함) | DT-030-24 |
| 발송 중 작업 프로세스가 죽음 | 남은 `pending`은 10분 뒤 `unknown` | DT-030-14 |
| `pipeline`·`remind`가 같은 의도를 동시에 처리 | `dedupe_key`·`post_key` 유일 제약으로 한 실행만 보냄 | REQ-030-9, §3.2 |
| Render가 잠든 사이 웹훅 | 텔레그램이 다시 보냄, `update_id`로 한 번만 처리 | REQ-030-1 |
| `downloadFile` 없음(8.0 미만)·실패 | `POST /me/notices/{id}/calendar/send` → `sendDocument` | REQ-030-21, 040 |
| 시연장에서 텔레그램 발송 불가 | 녹화 영상과 대시보드의 `SentAlert`로 이어 감(050). 운영에서 `log` 모드로 바꾸지 않음 | REQ-030-22 |

보안·원칙 경계:
- 웹훅은 비밀 헤더를 통과한 요청만 처리한다. 업데이트의 사용자 id는 `bot_contacts`에만 쓰고 프로필·판정을 바꾸지 않는다. 업데이트 본문(사용자가 쓴 글)은 저장하지 않는다.
- 봇 토큰으로 보내는 코드는 `backend/app/notify/`에만 둔다(REQ-000-29). 토큰이 든 요청 URL(`/bot<token>/…`)을 로그·예외 메시지에 남기지 않는다(REQ-000-26). HTTP 클라이언트의 요청 로그를 끄고 오류는 메서드 이름만 적는다.
- 봇은 LLM을 부르지 않는다(REQ-000-28). 문구에 선발·접수 대행, 합격 보장, 돈을 받는 안내를 쓰지 않는다. 템플릿 검토로 확인한다 `[manual]`([constitution](../constitution.md) 4).
- .ics는 인증 없는 공지 공통 파일이라 사용자 id·판정·만료 월을 넣지 않는다. `calendar/send`는 검증된 initData의 `user.id`에게만 보낸다(000 §4).
- 공지 제목은 바깥 글이라 HTML 이스케이프한 뒤에만 넣는다(REQ-030-17). 링크는 `source_url`·`MINIAPP_URL`만 쓴다.
- `[DEMO]`·`snapshot` 공지도 같은 경로로 보내고 날짜를 바꾸지 않는다([constitution](../constitution.md) 5).

## 5. 수락 기준
텔레그램은 가짜 HTTP 서버, `RealClock`은 고정 시각으로 시험한다.
- **AC-030-1** 시연 새 공지 알림이 해당자에게 출처와 함께 간다
  - Given 기준일 2027-07-04(`clock_source=admin`), `NOTIFIER_MODE=dm`, 사용자 D(`lang=ko`, `dm_status=allowed`), `[DEMO]` 공지(`deadline` 2027-07-14, `source_kind=demo_fixture`)에 대한 D의 `new_notice` 의도(`status=eligible`)
  - When `pipeline` notify가 의도를 처리한다
  - Then `sendMessage`가 1번 간다: `chat_id`=D, `parse_mode=HTML`, 본문은 `[DEMO]`, `alert.new_notice`, 공지 제목, `status.eligible`, "마감: 2027-07-14 (D-10)", 이주청 뉴스 목록 URL, `footer.no_brokerage`, "시연 기준일: 2027-07-04" 순서이고, 버튼은 `web_app` `{MINIAPP_URL}?notice={id}`다. `SentAlert` 1행이 `status=sent`, `business_date=2027-07-04`, `sent_at`=고정 시각이다. 같은 공지가 `snapshot`(`snapshot_at` 2026-10-08T03:05Z)이면 첫 줄은 `[CACHED] 2026-10-08 08:05`다
- **AC-030-2** 동시에 돌거나 중간에 죽어도 두 번 보내지 않는다
  - Given AC-030-1의 사용자·의도, 보낸 기록 없음
  - When ① 같은 기준일에 `pipeline` notify와 `remind`가 같은 의도를 동시에 처리한다. ② 다른 경우로, 선점 뒤 보내기 전에 프로세스가 죽고 11분 뒤 `remind`가 같은 의도를 처리한다
  - Then ①은 `sendMessage` 1번, 다른 실행의 리포트는 `skipped_duplicate=1`이다. ②는 그 행이 `unknown`(`sent_at`=`claimed_at`)이 되고 `sendMessage`는 0번이며, 020이 그 행을 보낸 기록으로 읽어 다음 실행에서 `new_notice`를 내지 않는다
- **AC-030-3** 차단하면 멈추고, 같은 날 차단을 풀어도 따라잡는다
  - Given D가 `allowed`이고 새 공지 P의 `new_notice` 의도가 있다
  - When 08시 `pipeline`에서 텔레그램이 403을 준다. 09시 `remind`가 돈다. 그 뒤 D가 `/start`를 보내고, 같은 기준일에 `remind`가 다시 돈다
  - Then 첫 행은 `blocked`, D는 `dm_status=blocked`다. 09시는 텔레그램 호출 0번, `skipped_no_dm=1`이고 행은 `blocked` 그대로다. `/start` 뒤 D는 `allowed`이고 `start.welcome`을 1번 받으며, 다시 돈 `remind`에서 같은 행이 DT-030-15로 `sent`가 되어 P 알림을 1번 받는다. `/start` 대신 `write_access_allowed` 서비스 메시지가 와도 D는 `allowed`가 되고 봇은 답장하지 않는다
- **AC-030-4** 캘린더 파일과 `sendDocument` 대체
  - Given AC-030-1의 공지(유효 판 1), D `allowed`, 사용자 E `not_allowed`
  - When `GET /notices/{id}/calendar.ics?lang=ko`를 부르고, D가 `POST /me/notices/{id}/calendar/send`를 두 번 연달아, E가 한 번 부른다
  - Then .ics는 200 `text/calendar`이고 `DTSTART;VALUE=DATE:20270714`, `DTEND;VALUE=DATE:20270715`, `UID:{id}@uz-agents`, `SEQUENCE:1`, `TRIGGER:-P6DT15H`·`-P1DT15H`, `[DEMO]`로 시작하는 `SUMMARY`를 담고 줄 끝이 모두 CRLF이며 사용자 id가 없다. D의 첫 요청은 200과 같은 파일(`lang=ko`)의 `sendDocument` 1번, 두 번째는 429 `calendar_send_too_often`이다. E는 409 `write_access_required`이다
- **AC-030-5** 설정만 바꿔 묶음 채널로 보낸다
  - Given 같은 코드, `NOTIFIER_MODE=channel`, `TELEGRAM_CHANNEL_MAP={"2027-02": -1001}`, 같은 공지에 대한 `new_notice` 의도 3개(만료 월 2027-02인 사용자 2명 `eligible`·`needs_check`, 2027-03인 사용자 1명)
  - When notify가 돈다
  - Then `sendMessage`는 chat -1001에 1번이고, 본문에 `channel.intro`(2027-02)와 원문 링크가 있고 판정 줄·사용자 정보가 없으며 버튼은 `url` 버튼이다. `SentAlert` 2행이 같은 `telegram_message_id`를 갖고, 2027-03 사용자는 `skipped_channel_unmapped=1`이다. 그 뒤 만료 월 2027-02인 사용자가 새로 온보딩해 같은 의도가 생기면 `sendMessage`는 0번이고 그 사용자 행은 기존 글의 `telegram_message_id`로 `sent`(리포트 `sent=1`, `reused_channel_post=1`)다. 기존 글이 `unknown`이었다면 그 행도 `unknown`이다. 다른 경우로, 채널이 403을 주면 글과 사용자 행이 `failed_permanent`(`channel_forbidden`)가 되고, 다음 실행에서 텔레그램 호출은 0번이다

## 6. 테스트 매핑
| ID | 테스트 |
|---|---|
| DT-030-1~7 | `backend/tests/notify/test_dm_status.py::test_dm_status_transitions` (parametrize) |
| DT-030-10~16 | `backend/tests/notify/test_claim.py::test_claim` (parametrize) |
| DT-030-20~26 | `backend/tests/notify/test_delivery.py::test_telegram_response` (parametrize) |
| DT-030-30~34 | `backend/tests/notify/test_render.py::test_blocks_by_kind` (parametrize) |
| DT-030-40~46 | `backend/tests/api/test_calendar.py::test_calendar_ics`, `::test_calendar_send` (parametrize) |
| AC-030-1 | `backend/tests/notify/test_dispatch.py::test_demo_new_notice_message` |
| AC-030-2 | `backend/tests/notify/test_dispatch.py::test_concurrent_and_crash_idempotent` |
| AC-030-3 | `backend/tests/api/test_webhook.py::test_block_then_restart_catch_up` |
| AC-030-4 | `backend/tests/api/test_calendar.py::test_ics_and_send_document_fallback` |
| AC-030-5 | `backend/tests/notify/test_channel.py::test_channel_mode_by_config` |
| REQ-030-1·5·17·18·22 | `test_webhook.py::test_update_dedupe_and_ignore`, `test_render.py::test_html_escape_and_length`, `backend/tests/ci/test_bot_messages.py::test_uz_ko_complete_latin`, `backend/tests/core/test_settings.py::test_notifier_config` |
| REQ-030-6 | `[manual]` 배포 뒤 `getWebhookInfo`·메뉴 버튼 확인 |

## 7. 열린 질문
- [Q1] initData `user.allows_write_to_pm`(DT-030-5·6)과 `requestWriteAccess` 허용 때 오는 `write_access_allowed` 서비스 메시지(DT-030-4, r1 R3)는 기억과 리뷰에 기댄 것이다. 세팅할 때 Bot API 문서로 확인하고, 없는 필드의 행은 지운다. 403의 `description`("bot was blocked by the user", "bot can't initiate conversation" 등)을 모두 `blocked`로 보는데, 한 번도 허용하지 않은 경우를 `not_allowed`로 남길지도 정한다.
- [Q2] `WebApp.downloadFile`(Bot API 8.0+)이 서버 응답에 요구하는 조건(HTTPS 외에 헤더·CORS 등)을 공식 문서로 확인한다. 버전 검사와 대체 호출 시점은 040이 정한다.
- [Q3] 발송 속도 한도(전체 초당 약 30건, 같은 chat 초당 1건)는 알려진 값이라 25·1로 잡았다(REQ-030-13). 공식 문서로 확인한다.
- [Q4] uz·ru·en 템플릿 문장은 이 spec에 쓰지 않았다(지어내지 않음). 현지 팀원이 쓰고 검수해야 한다. 날짜를 모든 언어에서 `YYYY-MM-DD`로 쓸지, 메뉴 버튼 글자(전역 1개)를 무엇으로 할지도 정한다.
- [Q5] 000 담당자가 고칠 것: §3.3 API 표에 `GET /me/notify`·`POST /me/notices/{id}/calendar/send`, 오류 코드 `calendar_unavailable`·`write_access_required`·`calendar_send_too_often`·`telegram_send_failed`, §3.5에 `NOTIFIER_MODE`·`TELEGRAM_CHANNEL_MAP`·`TELEGRAM_MINIAPP_LINK`와 API·봇 설정 CLI의 `API_BASE_URL`, 봇 설정 CLI의 `TELEGRAM_BOT_TOKEN`·`TELEGRAM_WEBHOOK_SECRET`·`MINIAPP_URL`.
- [Q6] 020 [Q9]에 대한 답: 030은 (사용자, 공지, kind, 그때의 `deadline`, `business_date`, `sent_at`)을 저장하고, 보낸 기록은 `sent`·`unknown`뿐이다. 그래서 차단·실패한 알림은 020이 다음 실행에 다시 낸다(AC-030-3). 차단을 며칠 뒤 풀면 그동안의 공지 알림이 그때 가는 이 정책을 사용자가 확인한다. 020이 `SentAlert`와 이 정의를 참조하도록 020 담당자가 맞춘다.
- [Q7] 040(T-05)에 맞춰 달라고 할 것(r1 R4, 030이 §3.1에 정한 계약): ① 공지 열기는 DM `?notice=` 쿼리와 채널 `start_param` `n-{base64url(id)}`를 둘 다 읽는다(040의 `n-<id>` 그대로는 `govuz:231352`의 `:` 때문에 못 씀). ② `NotifyStatus.dm_allowed`는 040 기대대로 두고 `PUT /me/write-access`는 만들지 않는다. `requestWriteAccess` 직후 `GET /me/notify`가 웹훅보다 먼저 읽힐 수 있으니 `true` 콜백이면 2초 뒤 한 번 더 읽는다. ③ `calendar/send` 성공 200 `{"sent": true}`, 쓰기 허용 없음 409 `write_access_required`(040의 403 `bot_cannot_write`를 바꿈). ④ `NoticeDetail.calendar_url`은 §3.1 규칙으로 채운다. `NoticeDetail`은 010 모델이라 010 담당자도 필드를 더한다.
- [Q8] `TelegramChannel`은 발송 경로만 바꾼다. 묶음은 여전히 서버 프로필의 만료 월로 정하므로 ADR-0002가 말하는 개인정보 전환(v4 방식, 프로필 없음)과 같지 않다. 채널 언어 `uz` 하나, `TELEGRAM_MINIAPP_LINK`(t.me 미니앱 직접 링크)와 `startapp` 인자 규칙(64자·`[A-Za-z0-9_-]`로 알고 있음), 채널에서 `web_app` 버튼을 못 쓰는지 확인한다. `post_key`에 날짜가 없어 채널은 같은 마감으로 되돌아간 `deadline_changed`를 다시 올리지 않는다.
- [Q9] 제안값: `pending` 10분, 재시도 3번, 요청 한도 10초, 429 대기 30초, 안내·캘린더 재요청 60초, 캘린더 알림 D-7·D-2 09:00(기기 시간대). 사용자가 정한다.
- [Q10] `dedupe_key`에 `business_date`가 있어 같은 기준일에 마감이 A→B→A→B로 두 번 바뀌면 두 번째 A→B 알림이 막힌다. 드문 경우라 받아들이는지 정한다.
- [Q11] `expiry_90d`는 공지 안내가 아니라 원문 링크를 붙이지 않았고, 다음 EPS-TOPIK 일정 같은 다음 단계는 근거가 없어 넣지 않았다. 이주청 뉴스 목록 링크를 붙일지 정한다.
- [Q12] 용어집에 넣을 말(우즈벡어·러시아어는 모름): DM 허용 상태 `dm_status`(`allowed`·`not_allowed`·`blocked`), 발송 기록 `sent_alert`, 멱등 키 `dedupe_key`, 선점 `claim`, 받는 곳 `recipient`, 발송 묶음 `delivery`, 묶음 채널 `bucket_channel`, 비알선 문구 `no_brokerage_notice`, 캘린더 파일 `ics`.

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
| 2026-12-13 | Draft | 본문 작성: 웹훅·봇 설정, DM 허용 상태, `Notifier`(DM·채널·log), 선점·멱등·응답 처리, 문구 템플릿, .ics와 `sendDocument` 대체 (coder(Claude)) | REQ-030-1~22, DT-030-1~8·10~16·20~25·30~34·40~46, AC-030-1~5 |
| 2026-12-13 | Draft | r1 리뷰 반영 (coder(Claude)): `blocked` 행을 차단이 풀리면 다시 보냄(R1), 채널 선점 0건·`post_key` 중복 게시 방지·채널 만료 알림 문구(R2), `write_access_allowed` 처리·안내 답장 한정, `PUT /me/write-access` 삭제(R3), 캘린더 언어·040 연동 계약(`?notice=`·`start_param`·`dm_allowed`·200/409·`calendar_url`)(R4), `word.none`, CLI 환경변수·.ics 필수 속성·429 경계, `snapshot_at` 확인(S1~S3) | REQ-030-3·4·7~9·11·20·21, DT-030-4~7·11·15·16·23·33·46, AC-030-3~5 |
| 2026-12-13 | Draft | r2 리뷰 반영 (coder(Claude)): 채널 403을 `blocked`가 아닌 `failed_permanent`로 나눠 무한 재시도를 막음(R1), 채널 글 상태별 사용자 행 마감(`sent`·`unknown`·DT-030-14·`pending`·실패)을 정함(R2), 기존 글 재사용 리포트 `reused_channel_post`(S1) | REQ-030-9, DT-030-15·21·26, AC-030-5 |
