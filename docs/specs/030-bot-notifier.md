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
- **REQ-030-3** WHEN 개인 대화의 `my_chat_member` 업데이트가 오면 THE SYSTEM SHALL `new_chat_member.status`로 DT-030-2·3을 적용한다.
- **REQ-030-4** WHEN 개인 대화에서 `/start`가 아닌 메시지가 오면 THE SYSTEM SHALL LLM을 부르지 않고 `help.only_alerts`와 미니앱 버튼을 보내되, 같은 사용자에게 `RealClock` 60초 안에 다시 보내지 않는다(`last_help_at`).
- **REQ-030-5** IF 업데이트가 개인 대화가 아니거나(그룹·채널) `message`·`my_chat_member`가 아니면 THEN THE SYSTEM SHALL 아무것도 보내거나 저장하지 않고(`update_id` 제외) 200을 돌려준다.
- **REQ-030-6** WHEN 봇 설정 CLI(`python -m app.jobs.bot_setup`)가 실행되면 THE SYSTEM SHALL `setWebhook`(URL `{API_BASE_URL}/telegram/webhook`, `secret_token`=`TELEGRAM_WEBHOOK_SECRET`, `allowed_updates`=[`message`, `my_chat_member`]), `setChatMenuButton`(기본 메뉴 버튼, `web_app` = `MINIAPP_URL`), `setMyCommands`(`/start`)를 차례로 부르고, 하나라도 실패하면 종료 코드 1로 끝낸다. 같은 설정으로 다시 실행해도 결과가 같다.

**DM 허용**
- **REQ-030-7** WHEN 미니앱이 `PUT /me/write-access`로 `requestWriteAccess` 결과를 보내면 THE SYSTEM SHALL DT-030-6·7로 `dm_status`를 바꾸고 `NotifyStatus`를 돌려준다.
- **REQ-030-8** WHEN 인증을 통과한 미니앱 요청(REQ-000-8)의 initData `user.allows_write_to_pm`이 `true`이면 THE SYSTEM SHALL DT-030-4·5를 적용한다([Q1](#7-열린-질문)).

**발송**
- **REQ-030-9** WHEN `pipeline` notify 단계나 `remind`가 020에서 알림 의도를 받으면 THE SYSTEM SHALL 설정된 `Notifier`의 `plan`으로 발송 묶음을 만들고, 묶음의 의도마다 DT-030-10~16으로 선점한 뒤 `deliver`로 보내고, 결과를 DT-030-20~25대로 기록하며, 실행 끝에 `NotifyReport`를 로그와 작업 기록에 남긴다. 선점은 `INSERT … ON CONFLICT (dedupe_key) DO NOTHING`과 조건부 `UPDATE`의 영향 행 수로 판단해, 동시에 도는 `pipeline`·`remind` 중 하나만 이긴다.
- **REQ-030-10** THE SYSTEM SHALL 알림을 `Notifier` 인터페이스(§3.2)로만 보내고, 구현은 환경변수 `NOTIFIER_MODE`(`dm`·`channel`·`log`)만 바꿔 코드 수정 없이 고르게 한다(REQ-000-29, [constitution](../constitution.md) 8).
- **REQ-030-11** WHEN 공지가 있는 의도를 보내기 직전이면 THE SYSTEM SHALL 공지를 다시 읽어 `kind=opportunity`·`verification=passed`·`source_url` 있음을 확인하고, 아니면 선점·발송 없이 리포트의 `notice_not_sendable`로 센다([constitution](../constitution.md) 2).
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
- **REQ-030-20** THE SYSTEM SHALL .ics를 RFC 5545로 만든다: `VEVENT` 1개, 마감일 종일 일정(`DTSTART;VALUE=DATE`=`deadline`, `DTEND;VALUE=DATE`=`deadline`+1일), `UID:{notice_id}@uz-agents`, `SEQUENCE`=공지 유효 판 번호(010 `current_version`), `DTSTAMP`=`RealClock` UTC, `SUMMARY`=출처 표시+공지 제목, `DESCRIPTION`=원문 URL+비알선 문구, `URL`=원문 URL, `VALARM` 2개(`TRIGGER:-P6DT15H`·`-P1DT15H`, 곧 D-7·D-2 09:00). 줄 끝 CRLF, 75옥텟 줄 접기, `\`·`;`·`,`·줄바꿈 이스케이프를 지킨다.
- **REQ-030-21** WHEN 미니앱이 `downloadFile`을 쓸 수 없거나 실패해 `POST /me/notices/{id}/calendar/send`를 부르면 THE SYSTEM SHALL DT-030-43~46대로 REQ-030-20과 같은 파일을 봇 `sendDocument`(multipart 업로드, 캡션 `calendar.caption`)로 그 사용자 DM에 보낸다. 이 발송은 알림이 아니라 `SentAlert`를 만들지 않는다.

**설정**
- **REQ-030-22** IF `NOTIFIER_MODE`가 `dm`·`channel`·`log`가 아니거나, `channel`인데 `TELEGRAM_CHANNEL_MAP`(JSON `{"YYYY-MM": chat_id}`)·`TELEGRAM_MINIAPP_LINK`가 없거나 형식이 틀리거나, `APP_ENV=production`인데 `log`이면 THEN THE SYSTEM SHALL REQ-000-27처럼 변수 이름만 로그에 적고 시작하지 않는다.

### 2.2 결정표
**DM 허용 상태** (REQ-030-2·3·7·8, DT-030-21). 바뀔 때마다 `dm_status_at`을 `RealClock`으로 적는다.

| ID | 사건 | 지금 상태 | 새 상태 |
|---|---|---|---|
| DT-030-1 | 개인 대화 `/start` | 아무것 | `allowed` |
| DT-030-2 | `my_chat_member` → `kicked` | 아무것 | `blocked` |
| DT-030-3 | `my_chat_member` → `member` | 아무것 | `allowed` |
| DT-030-4 | initData `allows_write_to_pm=true` | `not_allowed` | `allowed` |
| DT-030-5 | initData `allows_write_to_pm=true` | `blocked`·`allowed` | 그대로(initData만으로 차단을 풀지 않음) |
| DT-030-6 | `PUT /me/write-access {granted: true}` | 아무것 | `allowed` |
| DT-030-7 | `PUT /me/write-access {granted: false}` | 아무것 | 그대로 |
| DT-030-8 | DM 발송에 403 | 아무것 | `blocked` |

**선점** (REQ-030-9). '신선'은 `claimed_at`이 `RealClock`으로 10분 안이다. 받는 곳 상태는 DM이면 `dm_status`, 채널·log면 늘 `allowed`다.

| ID | 같은 `dedupe_key` 행 | 받는 곳 상태 | 동작 | 리포트 |
|---|---|---|---|---|
| DT-030-10 | 없음 | `allowed` | `pending`(`attempts`=1)으로 넣고 보냄 | - |
| DT-030-11 | 없음, 또는 `failed`이고 `attempts` < 3 | `not_allowed`·`blocked` | 넣지 않고 보내지 않음 | `skipped_no_dm` |
| DT-030-12 | `sent`·`unknown` | 상관없음 | 보내지 않음 | `skipped_duplicate` |
| DT-030-13 | `pending`, 신선 | 상관없음 | 보내지 않음(다른 실행이 보내는 중) | `skipped_duplicate` |
| DT-030-14 | `pending`, 10분 지남 | 상관없음 | `unknown`(`sent_at`=`claimed_at`)으로 바꾸고 보내지 않음 | `unknown` |
| DT-030-15 | `failed`, `attempts` < 3 | `allowed` | `pending`, `attempts`+1, `claimed_at` 갱신 후 다시 보냄 | - |
| DT-030-16 | `failed`이고 `attempts` ≥ 3, 또는 `failed_permanent`·`blocked` | 상관없음 | 보내지 않음 | `skipped_failed` |

**텔레그램 응답** (REQ-030-9). 요청 시간 한도는 10초다.

| ID | 응답 | 행 `status` | `sent_at` | 그 밖 | 리포트 |
|---|---|---|---|---|---|
| DT-030-20 | 200 `ok=true` | `sent` | 요청 시각 | `telegram_message_id` 저장 | `sent` |
| DT-030-21 | 403 | `blocked` | `null` | DM이면 DT-030-8. 채널이면 `error_code=channel_forbidden` 로그 | `blocked` |
| DT-030-22 | 429, `retry_after` ≤ 30초, 이 묶음 첫 429 | (판단 보류) | - | `retry_after`만큼 기다려 같은 실행에서 한 번 더 보내고 그 응답에 이 표를 다시 적용 | - |
| DT-030-23 | 429(30초 초과 또는 두 번째), 5xx, 요청을 보내기 전 연결 실패 | `failed` | `null` | 다음 실행이 DT-030-15로 다시 보냄 | `failed` |
| DT-030-24 | 시간 초과, 요청을 보낸 뒤 연결 끊김 | `unknown` | 요청 시각 | 이미 갔을 수 있어 다시 보내지 않음 | `unknown` |
| DT-030-25 | 400 등 그 밖 4xx | `failed_permanent` | `null` | 텔레그램 `description`을 `error_code`로 저장 | `failed` |

**문구 블록** (REQ-030-15). 판정 줄은 공지 알림이면 `status.eligible` 또는 `status.needs_check`다. `D-n`의 n은 `days_left`, 0이면 `D-day`다. 출처 표시·공지 제목·원문 링크는 공지 알림에만 붙는다.

| ID | `kind` | 제목줄 | 날짜 줄 | 버튼 |
|---|---|---|---|---|
| DT-030-30 | `new_notice` | `alert.new_notice` | `open_on` > 기준일이면 `line.opens_on`. 그리고 `line.deadline`(`deadline`, `D-n`), `deadline`이 `null`이면 `line.deadline_unknown` | `button.open_notice` |
| DT-030-31 | `deadline_d7` | `alert.deadline_d7` | `line.deadline` | `button.open_notice` |
| DT-030-32 | `deadline_d2` | `alert.deadline_d2` | `line.deadline` | `button.open_notice` |
| DT-030-33 | `deadline_changed` | `alert.deadline_changed` | `line.deadline_changed`(`previous_deadline` → `deadline`, `null` 쪽은 `line.deadline_unknown`의 말) | `button.open_notice` |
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
| DT-030-46 | 200 경우 | `allowed` | 없음 | `sendDocument` 성공 → 204. 403 → DT-030-8 후 409 `write_access_required`. 그 밖 실패 → 502 `telegram_send_failed` |

## 3. 인터페이스와 데이터 계약

## 4. 예외·폴백·보안 경계

## 5. 수락 기준

## 6. 테스트 매핑

## 7. 열린 질문

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
