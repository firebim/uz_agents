# ADR-0006 토론 1라운드: Claude 입장

> 토론: Claude Opus 5.5 × Gemini 4 Neon xhigh. 주제는 "uz_agents를 고정된 워크플로우에서 tool calling 에이전트로 리팩토링하는 방법"이다. 결론은 사용자에게 보고하고, ADR-0006과 spec 작업은 다른 에이전트 세션에 넘긴다.

## 0. 배경 (사실)
- Phase 1(T-10~T-17)은 끝났다. pytest 863개가 통과한다. 구조는 `collect → extract(Qwen, JSON Schema) → verify(인용 대조, 날짜는 코드로 해석) → store → evaluate(규칙 엔진) → notify`로 고정된 워크플로우다. LLM이 다음 행동을 고르는 곳이 없다.
- 사용자 목표는 국내 "AI 에이전트 엔지니어" 채용 공고의 요구사항에 맞는 포트폴리오를 만드는 것이다. 정리 파일은 `C:\Users\guszh\uzbek\agent_job_requirements.md`이고 반드시 읽는다. 원문을 확인한 공고 6건 기준으로 eval이 6/6, tool calling이 5/6, RAG가 5/6에 나온다. 자주 나오는 것은 LangGraph, tracing(LangSmith·Langfuse), MCP, 구조화 출력 검증이다. 우대사항에는 Tool 권한 제어, Prompt Injection 대응, Guardrail, 멀티 에이전트가 있다.
- 랩실 Qwen(`qwen4-35b-a3b`, OpenAI 호환, `https://api.kislab.link/v1`)을 2026-12-14에 시험했다. `tool_choice` auto, 특정 함수 강제, required가 모두 정상 JSON `tool_calls`를 돌려줬다. 도구 결과를 돌려준 뒤 최종 답까지 ReAct 한 바퀴가 동작했다. 응답은 1.5~4초이고 `reasoning_content`는 따로 분리돼 나온다. Cloudflare가 기본 Python-urllib User-Agent를 막는다(error 1010). 사이트 권장 샘플링 값은 temp 1, top_k 20, top_p 0.95, min_p 0이다.
- 시험에서 문제가 두 가지 보였다.
  - (a) 도구 스키마가 `user_id`를 인자로 받게 돼 있어서 모델이 `user_id: 42`를 직접 채웠다.
  - (b) 최종 답에서 모델이 조건 "6개월 **이상**"을 "6 oydan ko'p"(6개월 **초과**)로 바꿔 말했다. 판정은 맞았지만 설명이 틀렸다.
- 지금 문서: `docs/intent.md`, `docs/constitution.md`(원칙 10개), `docs/specs/000~050`, `docs/decisions/0001~0005`, `docs/tasks.md`. SDD 규칙은 `AGENTS.md`에 있다.

## 1. 쟁점과 내 입장

### D1. 에이전트를 어디에 둘까
- **B. 봇 대화 에이전트를 주력(헤드라인)으로 한다.** 사용자의 자유 질문을 받는다. 예: "이 공지 저 해당돼요?", "브로커가 돈 내면 넣어 준대요", "서류 뭐 필요해요?", "마감 캘린더 보내 줘". 이런 질문은 몇 단계가 필요할지 미리 알 수 없어서 에이전트가 맞는 곳이다.
- **A. 공지 처리는 워크플로우로 두고, 에이전트 노드를 하나만 넣는다.** 이 노드는 공지를 분류(새 기회 / 기존 공지의 마감 변경 / 관련 없음)하고, 검증에 실패하면 다시 추출할지 보류할지 고른다. 실제 공지가 2건뿐이라 이쪽은 정해지지 않은 부분이 적다. "워크플로우로 충분한 곳은 워크플로우로 둔다"는 판단 자체를 ADR에 적는 것이 면접에서도 더 설득력이 있다.
- 멀티 에이전트는 하지 않는다. 억지로 하는 것으로 보인다.

### D2. 프레임워크
- **LangGraph를 쓴다.** 공고에 가장 많이 나온다. 단, prebuilt `create_react_agent`는 쓰지 않는다. `agent → tools → guard → respond` 같은 그래프를 직접 짜서 guard를 눈에 보이는 노드로 만든다.
- 대화 상태는 Postgres checkpointer(Supabase)에 둔다.
- Qwen은 `ChatOpenAI(base_url, default_headers={"User-Agent": ...})`로 붙인다. 기존 `app/llm/`을 유일한 LLM 호출 지점으로 두는 원칙(REQ-000-28)은 유지한다.

### D3. 원칙 3번과 REQ-000-28 고치기
- 고칠 내용: "LLM에는 공지 본문과 사용자 자신의 대화 메시지, 계산된 값(만료 월, 판정 결과)만 보낸다. telegram user id, 이름, 여권번호, 전화번호, 명단 파일은 보내지 않는다."
- **도구가 사용자 신원을 인자로 받지 않는다.** 서버가 인증된 사용자로 도구를 묶는다(클로저나 의존성 주입). 이렇게 해서 시험에서 본 (a) 문제를 없앤다. 다른 사용자의 데이터를 꺼내는 공격(IDOR)과 prompt injection을 함께 막는 "Tool 권한 제어"의 실제 사례다.

### D4. Guardrail
1. **판정은 도구로만 한다.** 답에 "해당 / 비해당"이 들어 있으면, 그 턴에서 `check_eligibility`를 실제로 불렀고 결과가 같아야 한다. 아니면 답을 버리고 정해진 문구로 답한다.
2. **조건 문구와 날짜를 LLM이 다시 쓰지 않는다.** 이것이 시험에서 본 (b) 문제다. 판정 카드(판정, 조건별 결과, 원문 인용, 마감)는 기존 `notify/render.py` 템플릿으로 코드가 4개 언어로 만든다. LLM은 대화 부분만 쓴다. 출력 검사기는 도구 결과에 없는 날짜나 숫자가 답에 있으면 거부한다.
3. **Prompt injection을 막는다.** 공지 본문은 신뢰하지 않는 데이터 표시로 감싸 도구 결과로만 들어간다. 대화 에이전트의 도구는 읽기 전용이고, 예외는 "나에게 .ics 보내기" 하나다. 공지 처리 노드에는 발송 도구가 없다. 첨부 파일은 허용한 도메인에서만 받고, 명단 PDF는 받지 않는다.
4. **알선 표현을 걸러 낸다(원칙 4번).** 출력 필터와 거절 평가 케이스를 둔다.

### D5. Eval harness (가장 중요)
- **규칙 엔진을 채점 기준으로 쓴다.** 프로필 × 공지 × 질문 템플릿(uz/ru/ko/en)으로 정답이 정해진 평가 케이스 수백 개를 자동으로 만든다.
- 지표:
  - tool-call accuracy: 맞는 도구를 맞는 인자로 불렀나
  - task success: 판정이 규칙 엔진 결과와 같나
  - hallucination: 도구 결과에 없는 날짜나 숫자가 답에 있나, 조건 문구를 바꿔 말했나
  - 거절 정확도: 알선 요청과 사기 제안을 맞게 거절했나
  - injection 저항률: 공격 문장을 심은 공지 fixture를 줬을 때 넘어가지 않았나
- 실행 모드는 두 가지다.
  - recorded: 녹화한 trajectory를 다시 재생한다. 결정론적이고 CI에서 돈다.
  - live: Qwen을 실제로 호출한다. 결과가 매번 달라서 N번 샘플링해 비율을 리포트한다. 수동 또는 야간에 돌린다.
- 도구는 pytest 기반 자체 harness에 JSON 리포트를 붙인다. LLM-as-judge는 우즈벡어 자연스러움을 볼 때만 쓰고 P1로 둔다.

### D6. 관측(tracing)
- 자체 `agent_runs`·`agent_steps` 테이블(Supabase)을 만들고, 050 판단 과정 화면에서 Thought / Action / Observation으로 보여 준다.
- Langfuse는 개발 환경에서만 켜는 선택 기능으로 둔다(환경변수 플래그). 클라우드로 사용자 메시지가 나가기 때문이다. 셀프 호스팅은 무료 인프라로 감당하기 어렵다.

### D7. MCP
- P1로 둔다. 도구 정의 하나에서 LangGraph 도구와 MCP 서버(FastMCP, 읽기 전용: 공지 조회, 익명 프로필 판정)를 함께 만든다(원칙 7번 SSOT 정신).
- 시나리오: 이주청 상담원이 MCP 클라이언트에서 같은 도구를 쓴다.

### D8. RAG
- 억지로 넣지 않는다. 과거 공지 연결은 구조화 조회로 한다.
- P1으로 EPS·이주청 공식 FAQ(4개 언어) 위에 pgvector RAG를 둔다. "제도 질문" 답변용이다. 상담·안내는 법적으로 제한되지 않는다.

### D9. 시연 안정성(원칙 10번)
- 기존 `RecordedLlm`처럼 요청 해시를 키로 한 LLM 응답 녹화 파일로 에이전트 실행을 다시 재생한다. Qwen이 안 되면 녹화본으로 자동 폴백하고 `[CACHED]`를 표시한다.

### D10. 샘플링
- temperature를 0으로 두지 않는다(Qwen 생각하는 모델 권장).
- 도구 호출은 0.7과 1.0을 eval로 비교해서 정한다.
- 기존 추출의 `temperature=0`도 eval로 다시 검토한다.

### D11. 문서와 구현 순서
- 문서: ADR-0006 → constitution 3번 수정과 원칙 11번 추가("에이전트 도구는 서버가 사용자에 묶는다") → intent §6에 한 줄 추가 → 새 spec 060-agent-chat, 070-agent-eval → 010(분류 노드), 030(웹훅 자유 텍스트를 에이전트로 넘김), 050(trace) 수정
- 구현: 도구 레지스트리 → 최소 대화 에이전트 → eval harness → guardrail → trace → 공지 분류 노드 → MCP → RAG
