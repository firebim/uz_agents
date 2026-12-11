# 000: 전체 구조

## 메타
| 항목 | 값 |
|---|---|
| ID | 000 |
| 상태 | Draft |
| Intent | [intent.md §4 범위, §5 제약, §6 v4와 달라진 결정](../intent.md) |
| ADR | [ADR-0001](../decisions/0001-tech-stack.md), [ADR-0002](../decisions/0002-direct-bot-privacy-deferred.md), [ADR-0003](../decisions/0003-demo-clock.md), [ADR-0004](../decisions/0004-sdd-format.md) |
| 코드 SSOT | `backend/app/core/`(Clock·인증·설정), `backend/app/schemas/common.py` (구현 후) |
| 의존 | - (010~050이 이 spec을 참조한다) |

## 1. 목적과 범위
- 목적: 기능 spec(010~050)이 함께 쓰는 구성요소, 데이터 흐름, 공통 규칙(Clock·인증·깨우기·CORS·i18n·비밀값·출처 표시)을 한곳에 정한다. 기능 spec은 이 규칙을 다시 쓰지 않고 ID로 참조한다.
- 포함:
  - 구성요소(미니앱·API·봇 웹훅·작업 CLI·DB·cron·LLM)와 그 사이 데이터 흐름
  - `Clock` 주입과 기준일 결정(시연 2027-07-04, 리플레이 2026-10-08)
  - 미니앱 요청 인증(initData), 봇 웹훅 인증, 관리자 API 인증
  - `/health` 깨우기(Render·Supabase), CORS
  - i18n 규칙(uz·ru·ko·en, UI 키 50개 이하)
  - 비밀값·환경변수 관리, 배포 환경, CI 공통 검사
  - `[DEMO]`·`[CACHED]` 출처 표시의 공통 규칙
- 제외:
  - 공지 수집·추출·검증의 세부(010), 판정 결정표(020), 알림 시점·발송·.ics(030), 화면(040), 판단 과정·대시보드·시연 시나리오(050)
  - 개인정보 법 대응([ADR-0002](../decisions/0002-direct-bot-privacy-deferred.md)에서 뒤로 미룸)
  - 접수 대행·선발 개입(intent §4 비범위)

### 1.1 이 spec에서 쓰는 말
- **기준일(business date):** 서비스가 '오늘'로 보는 날짜. 공지 열림·마감, D-day, 효력 만료, 알림 시점 계산에 쓴다. 시연에서는 고정한다. 코드에서는 `BusinessClock`.
- **실제 시각(real time):** 실제 시스템 시각. 인증 만료, 로그, 발송 기록 시각처럼 보안·운영에만 쓴다. 코드에서는 `RealClock`.
- **작업(job):** 정해진 순서로 돌리는 배치. `pipeline`(collect → extract → verify → store → evaluate → notify)과 `remind`(D-7·D-2·마감 변경·만료 90일 전) 둘이다.
- **출처 종류(`source_kind`):** `live`(이번 실행에서 받은 실제 원문), `snapshot`(저장해 둔 실제 원문), `demo_fixture`(실제 공지 형식을 본뜬 가상 공지).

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
