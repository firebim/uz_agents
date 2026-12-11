# NNN: <기능명>

## 메타
| 항목 | 값 |
|---|---|
| ID | NNN |
| 상태 | Draft / Approved / Implemented / Changed |
| Intent | [intent.md §…](../intent.md) |
| ADR | [ADR-000k](../decisions/…) |
| 코드 SSOT | `backend/app/schemas/…` (구현 후) |
| 의존 | 다른 spec ID |

## 1. 목적과 범위
- 목적: 한두 문장
- 포함:
- 제외:

## 2. 동작 규칙
### 2.1 시스템 동작 (EARS)
- **REQ-NNN-1** WHEN <트리거> THE SYSTEM SHALL <반응>.
- **REQ-NNN-2** IF <예외 조건> THEN THE SYSTEM SHALL <반응>.

### 2.2 결정표 (조건 조합 규칙일 때만)
| ID | 조건 A | 조건 B | … | 결과 | 이유 코드 |
|---|---|---|---|---|---|
| DT-NNN-1 | | | | | |

## 3. 인터페이스와 데이터 계약
- API: `METHOD /path` → 요청·응답
- 데이터: Draft일 때는 여기 표가 계약. 구현 후에는 불변식 3~5줄 + SSOT 경로 + `docs/contracts/…` 링크만 남긴다.
- 불변식:

## 4. 예외·폴백·보안 경계
- 

## 5. 수락 기준 (핵심 시나리오 3~5개)
- **AC-NNN-1**
  - Given
  - When
  - Then

## 6. 테스트 매핑
| ID | 테스트 |
|---|---|
| DT-NNN-1 | `backend/tests/…::test_…` |
| AC-NNN-1 | |

## 7. 열린 질문
- 

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| YYYY-MM-DD | Draft | 처음 작성 | |
