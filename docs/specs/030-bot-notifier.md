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

### 2.2 결정표

## 3. 인터페이스와 데이터 계약

## 4. 예외·폴백·보안 경계

## 5. 수락 기준

## 6. 테스트 매핑

## 7. 열린 질문

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
