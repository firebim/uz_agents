# 000: 전체 구조

## 메타
| 항목 | 값 |
|---|---|
| ID | 000 |
| 상태 | Draft (뼈대만, 내용 미작성) |
| Intent | [intent.md §4 범위, §5 제약](../intent.md) |
| ADR | ADR-0001, ADR-0003 |
| 코드 SSOT | (구현 후) |
| 의존 | - |

## 1. 목적과 범위
- 목적:
- 포함(합의된 범위 초안):
  - 구성요소(미니앱·API·봇 웹훅·수집 CLI·DB·cron)와 데이터 흐름
  - Clock 주입, initData 인증, `/health` 깨우기(Render·Supabase), CORS
  - i18n 규칙(uz·ru·ko·en, UI 키 50개 이하), 비밀값 관리
  - 배포 환경(Cloudflare Pages, Render, Supabase, GitHub Actions)
- 제외:
  - 각 기능의 세부 동작(해당 spec에서)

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
