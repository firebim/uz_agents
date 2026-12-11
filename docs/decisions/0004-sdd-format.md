# ADR-0004: SDD 문서 형식

- 상태: Accepted (2026-12-12)
- 결정 방식: Claude Opus 5.5 × Gemini 4 Neon xhigh 토론. 사용자는 형식 결정을 위임함

## 맥락
사용자는 늘 intent → spec → 구현 순서로 개발한다. 구현 대부분은 Claude Code가 spec을 읽고 생성하고, 팀은 혼성일 수 있으며, 포트폴리오에서 intent → spec → 테스트 추적성을 보여 주고 싶다.

## 검토한 방식
- **GitHub spec-kit**(constitution / spec / plan / tasks): constitution이 에이전트 가드레일로 좋다. 다만 기능마다 파일이 4개씩 늘어 하루 해커톤에서는 문서끼리 어긋날 위험이 크다.
- **AWS Kiro**(EARS 요구 / design / tasks): EARS는 에이전트가 엣지케이스를 놓치지 않게 해 준다. 다만 3파일 분할은 무겁다.
- **ADR + Living spec**: 결정 이력과 현재 명세를 분리해 추적성에 강하다.

## 결정
섞는다.
- `docs/intent.md`: 1~2쪽. 문제, 사용자, 결과·지표, 범위, 제약, v4와 달라진 점. 문제정의서 v4는 `docs/research/`에 수정하지 않고 보존한다. v4를 그대로 intent로 쓰지 않는 이유는 루브릭 채점용 논증 문서라 길고, 지금은 뒤집은 제약이 본문에 박혀 있어 에이전트가 그대로 따를 위험이 있기 때문이다.
- `docs/constitution.md`: 불변 원칙 10줄(spec-kit에서 가져옴).
- `docs/specs/NNN-*.md`: 기능마다 파일 1개인 Living spec, 150~300줄. 틀은 [specs/_template.md](../specs/_template.md).
- 표기 역할 분담(같은 규칙을 두 번 쓰지 않음):
  - EARS(`WHEN/IF … THE SYSTEM SHALL …`) → 시스템 동작. ID `REQ-NNN-k`
  - 결정표 → 판정 엔진·검증기처럼 조건 조합인 규칙. 행 ID `DT-NNN-k`. `pytest.mark.parametrize`로 바로 옮긴다.
  - Given/When/Then → spec마다 핵심 시나리오 3~5개. ID `AC-NNN-k`
- 데이터 계약: spec이 Draft일 때는 spec 안 표가 계약이다. 구현한 뒤에는 Pydantic이 원본이 되고, spec에는 불변식 3~5줄과 SSOT 경로, `docs/contracts/` 생성 파일 링크만 남긴다.
- 상태 수명: `Draft → Approved → Implemented → Changed`. Approved는 PM(사용자) 1명이 준다. Approved 전에는 구현하지 않는다. 예외로 해커톤 막판 긴급 수정은 구현 직후 spec에 `Changed`로 역반영한다.
- `docs/tasks.md`: 전역 실행 보드 1개. 의존성, 백·프론트 병렬 트랙, P0/P1 절단선을 적고 ID로 spec과 연결한다.
- `docs/glossary.md`: 도메인 용어 ko/uz/ru/en.
- `docs/decisions/`: ADR.
- 추적성 CI:
  - 테스트는 `@pytest.mark.spec("DT-020-07")`처럼 ID를 단다(vitest는 테스트 이름에 ID).
  - 없는 ID를 참조하면 실패한다.
  - 코어 spec(010~030)의 DT·AC가 테스트에 연결되지 않으면 실패한다.
  - REQ는 리포트만 한다. 수동 확인 항목은 `[manual]`로 표시한다.
- 문서 언어: 본문은 한국어로 쓰고 intent·README에는 영어 요약을 둔다. 코드·ID·스키마는 영어다. 우즈벡 팀원과 공동 코딩이 확정되면 specs·tasks·constitution만 영어로 바꾼다(두 언어로 함께 유지하지 않음).
