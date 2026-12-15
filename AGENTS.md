# uz_agents — 에이전트 공통 작업 절차

Claude Code와 agy(Gemini)가 함께 쓰는 지침이다. 두 도구 모두 이 파일을 자동으로 읽으므로(2026-12-12 확인) `CLAUDE.md`·`GEMINI.md`는 두지 않는다. 규칙은 여기만 고친다.

이 저장소는 SDD(intent → spec → 구현)로 개발한다. 형식의 근거는 [docs/decisions/0004-sdd-format.md](docs/decisions/0004-sdd-format.md).

## 먼저 읽을 것
1. [docs/constitution.md](docs/constitution.md): 어길 수 없는 원칙 11개
2. [docs/intent.md](docs/intent.md): 왜·무엇을
3. 작업할 spec: `docs/specs/NNN-*.md`
4. [docs/tasks.md](docs/tasks.md): 지금 할 일과 의존성

`docs/research/problem-definition-v4.md`는 근거 자료다. 지금 설계와 다른 결정(휴대폰 내 처리, 묶음 채널, 2026-10-08, Claude API)이 들어 있으니 구현 지시로 읽지 않는다. 달라진 점은 intent §6에 있다.

## 규칙
- `Approved`가 아닌 spec으로는 구현하지 않는다. 필요하면 spec부터 고쳐 사용자 승인을 받는다.
- 동작을 바꾸면 spec(변경 이력 포함) → 테스트 → 코드 순서로 바꾼다.
- 테스트에는 spec ID를 단다: pytest `@pytest.mark.spec("DT-020-07")`, vitest는 테스트 이름에 ID를 넣는다.
- 코어 spec(010~030, 060, 070)의 DT·AC는 테스트가 있어야 한다. 없는 ID를 참조하면 안 된다.
- 프롬프트·에이전트 튜닝 작업은 저장소 밖 eval holdout 원본을 읽지 않는다(해시 검증과 최종 채점에만 사용한다, ADR-0006).
- 데이터 계약을 고치면 `backend/app/schemas/`를 고치고 `docs/contracts/`를 다시 생성한다.
- 날짜는 `Clock`으로만 다룬다.
- 비밀값(Qwen 키, 봇 토큰, DB URL)은 코드·문서·커밋에 넣지 않는다. 이름만 `.env.example`에 적는다.
- `docs/research/`는 고치지 않는다.

## 여러 에이전트가 함께 작업할 때
- 작업을 시작하기 전에 `docs/tasks.md`에서 그 작업의 상태를 `진행 중 (Claude)` 또는 `진행 중 (agy)`로 바꾼다. 다른 에이전트가 진행 중인 작업과 그 작업의 파일은 건드리지 않는다.
- 한 spec 파일은 한 번에 한 에이전트만 고친다.
- 다른 에이전트의 결과를 검토할 때는 파일을 직접 고치지 말고, 의견을 spec의 '열린 질문'에 적거나 사용자에게 보고한다.
- 작업을 끝내면 tasks.md 상태를 고치고, spec을 바꿨다면 변경 이력에 누가 바꿨는지(Claude / agy) 적는다.

## 언어
문서 본문은 한국어로 쓴다. 코드·ID·스키마·커밋 메시지는 영어로 쓴다.
