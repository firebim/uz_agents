# ADR-0006 사전 토론 정리: 워크플로우 → tool calling 에이전트

> 2026-12-14. Claude Opus 5.5 × Gemini 4 Neon xhigh(agy, 읽기 전용 plan 모드)가 2라운드 토론했다. 이 문서는 다음 에이전트 세션에 넘기는 인수인계 문서다. 사용자는 결정 A(RAG 빼기)와 B(Playground 라이브 공개 방식)만 정했다. 나머지 합의 내용은 ADR-0006을 쓸 때 승인받는다. ADR-0006과 spec은 이 문서를 바탕으로 낮 세션에서 사용자 승인을 받아 가며 쓴다(D19).

## 읽는 순서
1. 이 문서
2. `r1-claude.md` → `r1-agy.md` → `r2-claude.md` → `r2-agy.md`(근거와 반론 전체)
3. `C:\Users\guszh\uzbek\agent_job_requirements.md`: 국내 에이전트 엔지니어 공고 요구사항. 사용자의 최우선 기준이다. 이 파일은 uz_agents에 복사하지 않는다(사용자 지시).
4. `tool_probe.py`: 2026-12-14 Qwen tool calling 시험 스크립트. T-20의 출발점이다. 사용자가 `.env`를 직접 보관하므로 사용자가 실행한다.

## 왜 하나
Phase 1(T-10~T-17, pytest 863개)은 `collect → extract → verify → store → evaluate → notify`로 고정된 워크플로우다. LLM이 다음 행동을 고르는 곳이 없다. 사용자 목표는 에이전트 엔지니어 채용 공고에 맞는 포트폴리오다. 공고 6건 기준으로 eval이 6/6, tool calling이 5/6, RAG가 5/6에 나오고, 그 밖에 LangGraph, tracing, MCP, guardrail, prompt injection이 나온다. RAG는 사용자의 다른 포트폴리오가 이미 채우고 있어 이 프로젝트에서는 뺀다(결정 A). 주제는 그대로 두고 리팩토링한다.

## 확인된 사실 (2026-12-14)
- 랩실 Qwen `qwen4-35b-a3b`(`https://api.kislab.link/v1`, OpenAI 호환): `tool_choice` auto, 특정 함수 강제, required가 모두 정상이다. 도구 결과를 돌려준 뒤 최종 답까지 동작한다. 응답은 1.5~4초이고 `reasoning_content`는 분리돼 나온다.
- Cloudflare가 기본 Python-urllib User-Agent를 막는다(error 1010). User-Agent를 직접 지정해야 한다.
- 사이트 권장 샘플링 값: temp 1, top_k 20, top_p 0.95, min_p 0. 키 환경변수 이름은 사이트 예시에서 `API_KEY`다.
- 시험에서 본 결함:
  - (a) 도구가 `user_id`를 인자로 받아 모델이 직접 채웠다.
  - (b) "6개월 **이상**"을 우즈벡어 "6 oydan ko'p"(**초과**)로 바꿔 말했다. 판정은 맞았지만 설명이 틀렸다.

## 합의한 결정
1. **pull은 에이전트, push는 워크플로우(D17).** 사용자가 먼저 묻는 일(텔레그램 자유 대화, Web Playground)은 LangGraph tool calling 에이전트가 한다. 선제 알림(`pipeline`, `remind`)은 결정론 워크플로우로 둔다. 010의 재추출은 evaluator-optimizer 워크플로우로 분류한다. 멀티 에이전트와 RAG는 채택하지 않고 그 근거를 ADR에 남긴다.
2. **에이전트의 대표 시나리오는 여러 단계가 필요한 일이다.** 여러 공지 비교, 미충족 원인 진단과 대안 공지, what-if 시뮬레이션 후 `.ics` 발송이다. 미등록 사용자에게서 여러 턴에 걸쳐 빠진 사실을 모으는 `simulate_eligibility`가 "왜 에이전트인가"에 대한 핵심 답이다.
3. **그래프:** LangGraph `StateGraph`를 `input_guard → agent ⇄ tools(MAX_TOOL_STEPS) → output_guard → respond` 순환으로 짠다. T-20 결과에 따라 `synthesize` 노드를 따로 둘 수 있다. prebuilt 그래프는 쓰지 않는다.
4. **LLM 경계:** `langchain_openai`를 쓰지 않는다. `app/llm/client.py`에 `chat_with_tools()`를 더한다(`extra_body`, User-Agent, 카세트 녹화). `test_forbidden_calls.py`의 `LLM_SDK`에 `langchain_openai`와 `langchain_core.language_models`를 더한다.
5. **대화 기억:** checkpointer는 쓰지 않는다. SQLModel `agent_turns` 테이블에 마스킹된 본문, 턴별 구조화 도구 요약(참조 `notice_id`, 시뮬레이션 인자), `business_date`, TTL을 저장하고 `demo_reset` 대상에 넣는다. checkpointer는 P2 HITL `interrupt()`를 넣을 때 도입한다.
6. **원칙 개정:**
   - 원칙 1번: 판정은 규칙 엔진이 하고, LLM은 추출, 도구 선택, 설명을 한다.
   - 원칙 3번: 사용자 자신의 메시지는 마스킹한 뒤 LLM에 보낼 수 있다. 식별자는 보내지 않는다.
   - 원칙 11번 신설: 최소 권한, 서버 신원 바인딩.
   - REQ-000-28, REQ-030-4, REQ-050-11 경계를 함께 고친다.
7. **도구 레지스트리:**
   - 비상태 공용 도구: `list_opportunities`, `get_notice_detail`, `simulate_eligibility`, `get_fraud_guidance`. LangGraph와 MCP가 같이 쓴다.
   - 사용자 바인딩 도구: `get_my_profile`, `get_my_opportunities`, `send_my_calendar`. `user_id` 인자가 없고, 60초 제한과 `dm_status`를 지키며, 암묵적 DB 쓰기를 하지 않는다.
8. **결정론 카드와 가드레일:**
   - `app/agent/cards.py`가 판정, 조건, 원문 인용, 출처, 비알선 문구, `[DEMO]`/`[OFFLINE]`을 `ko`/`uz`/`ru`/`en`로 만든다. 030 푸시 템플릿 계약은 건드리지 않는다.
   - LLM은 구조화 `commentary`만 쓴다. 조건과 날짜를 다시 말하지 못하게 금지한다.
   - 시스템 프롬프트, 도구 스키마, 도구 반환값은 영어로 하고 최종 문장만 사용자 언어로 쓴다.
   - 입력 PII 마스킹(여권, PINFL, `+998`, 이메일), 공지 본문 비신뢰 래핑, `uz` 라틴 검사, 알선과 한국 체류·노동 상담 거절을 적용한다. 첨부는 계속 전면 금지한다(REQ-010-3).
9. **Eval(eval이 이끄는 순서, 레지스트리 바로 다음):**
   - Tier 1 Golden 약 60건: 멀티스텝, 멀티턴, 교차 언어, 거절, 간접 injection, IDOR, (a)/(b) 재현
   - Tier 2 오라클 매트릭스: recorded는 CI 회귀이고 eval 성과로 내세우지 않는다. live는 층화 약 30건이다.
   - 지표: `pass@1`, `pass^k`, tool-call accuracy, 평균 스텝, p95 지연. 베이스라인 JSON을 커밋하고 v0 → 가드레일 → 튜닝 개선을 수치로 보여 준다.
10. **웹훅과 폴백:**
    - `update_id` 중복을 거른 뒤 바로 `200 {}`를 돌려주고, 에이전트는 백그라운드에서 돌린다. `sendChatAction("typing")`을 보낸다.
    - 사용자별 직렬화는 프로세스 안 잠금으로 한다(Render 인스턴스 1개라는 가정을 spec에 적는다). 턴 제한, 길이 제한, 30초 타임아웃을 둔다.
    - Qwen 장애 시 카세트 재생이나 규칙 엔진 요약 카드로 강등하고 `[OFFLINE]`으로 표시한다. `[CACHED]`와 분리한다.
11. **Trace:** `agent_runs`·`agent_steps`에는 운영에서 비식별 텔레메트리만 남긴다. 전체 trace는 demo, eval, Playground에서만 남기고 마스킹·절단해서 `demo_reset` 대상에 넣는다.
12. **Playground:** 서버에 고정한 합성 페르소나 전용이다. trace를 공개하고, PII 마스킹과 IP·세션 제한을 적용한다. 라이브 개방 정책은 아래 결정 B를 따른다.
13. **시계:** 매 턴 `BusinessClock.today()`를 주입한다. 시연 기준일이 바뀌면 시연 스레드를 격리하거나 초기화한다.
14. **작업 방식:** spec 작성과 승인은 낮 세션에서 한다. 야간 자동 실행은 Approved spec 구현과 횟수를 제한한 eval에만 쓴다.

## 우선순위
- **P0**
  - T-20 Qwen 능력 확인(spec 승인 전에): `enable_thinking=false`와 그때 지연, `max_tokens`가 추론에 소진돼 `content`가 비는지, 병렬·스트리밍 tool calls, openai SDK User-Agent 통과, `json_schema`+`tools` 동시 사용, 다국어 도구 호출과 거절
  - 문서 개정: ADR-0006, constitution, intent §4·§6, 000, 030, 050, 시연 시나리오, 새 060-agent-chat, 070-agent-eval, tasks
  - 도구 레지스트리 → LLM 어댑터와 CI 경계 → eval 뼈대와 v0 기준선 → 에이전트와 `agent_turns` → 카드와 가드레일 → 비동기 웹훅과 폴백 → Playground와 trace
- **P1:** 조건 의미 보존 LLM-as-Judge(심어 둔 왜곡 fixture로 심판 자체부터 검증) → FastMCP와 클라이언트 통합 테스트 → 010 bounded 재추출 → dev Langfuse와 temp × thinking 비교 리포트
- **P2:** 언어 품질 judge 확장, 정정 공지 URL 연결, HITL 프로필 수정(checkpointer + `interrupt()`). 멀티 에이전트는 채택하지 않는다.
- **채택 안 함:** RAG(결정 A)

## 사용자 결정 (2026-12-14)
**A. RAG를 뺀다.**
- 사용자의 다른 포트폴리오에 RAG가 이미 있다. 공고가 보는 것은 지원자 전체 포트폴리오다.
- 이 프로젝트는 검색할 문서(`info` 공지와 절차 FAQ)가 적어서 넣으면 억지로 보인다. 임베딩 서버와 Render 512MB 위험도 함께 사라진다.
- 비채택 근거를 ADR-0006에 적는다. `info` 공지는 지금처럼 404로 둔다.
- 토론 기록에 남은 RAG 논의(D8, R2-3)는 참고용이다.

**B. 공개 Playground는 인증 없이 라이브로 연다.**
- 합성 페르소나 전용이고, IP·세션별 제한과 전역 일일 라이브 호출 상한을 둔다.
- 상한을 넘으면 녹화 프리셋(또는 `[OFFLINE]`)으로 폴백한다. 패스코드는 두지 않는다.
- 입력에도 PII 마스킹을 적용한다.

## 다음 세션이 할 일
1. T-20: `tool_probe.py`를 확장하고 사용자가 실행한다. 결과를 이 폴더에 기록한다.
2. ADR-0006 초안을 쓴다(이 문서 "합의한 결정"을 근거로) → 사용자 승인
3. constitution, intent, 000, 030, 050 개정, 060, 070 신규 spec, tasks 갱신 → 사용자 승인
4. Approved가 나면 구현한다(eval이 이끄는 순서).
