## R2 항목별 응답

### R2-1 (D2) — `조건부 동의`
- 1라운드에서 Supabase Transaction Pooler를 확정 사실로 전제한 오류를 인정한다([000-overview.md](file:///C:/Users/guszh/uz_agents/docs/specs/000-overview.md#L272) Q7의 열린 질문이며, 풀러 충돌은 잠재 리스크다).
- `langchain_openai` 없이 [client.py](file:///C:/Users/guszh/uz_agents/backend/app/llm/client.py#L89-L108)에 `chat_with_tools()`를 추가해 LangGraph `StateGraph` 노드에서 부르는 쪽이 `REQ-000-28`, Cloudflare UA, `extra_body`(D10), 녹화 재생(D9), Render 512MB 예산 모두에서 명확히 낫다.
- P0에는 `interrupt()` 같은 턴 중간 일시정지가 없으므로 SQLModel `agent_turns` 테이블이 SQLite/Postgres 단일 경로([db.py](file:///C:/Users/guszh/uz_agents/backend/app/core/db.py#L3-L4))·`demo_reset`([050-transparency-demo.md](file:///C:/Users/guszh/uz_agents/docs/specs/050-transparency-demo.md#L63))·PII 마스킹 보관에 더 적합하다.
- **조건:** ① `agent_turns`가 마스킹 본문만 저장하면 "방금 그 공지 캘린더 보내 줘" 같은 후속 턴이 깨지므로, 턴별 **구조화된 도구 요약(참조 `notice_id`, 시뮬레이션 파라미터)과 `business_date`**(D16)를 함께 저장한다. ② [test_forbidden_calls.py](file:///C:/Users/guszh/uz_agents/backend/tests/ci/test_forbidden_calls.py#L55)의 `LLM_SDK`에 `langchain_openai`·`langchain_core.language_models`를 추가해 우회를 막고, ADR에 checkpointer 보류(P2 HITL 시 도입) 근거를 적는다.

### R2-2 (D4·D5) — `조건부 동의`
- 첫 시험에서 바로 드러난 실제 실패((b) `6개월 이상` → `6 oydan ko'p`)를 막고, 공고 6/6 핵심인 SKT의 `LLM-as-Judge`([agent_job_requirements.md](file:///C:/Users/guszh/uzbek/agent_job_requirements.md#L8))까지 채우려면 조건 의미 보존 판정을 P1으로 올리는 것이 맞다.
- P0에서는 `cards.py`가 조건·날짜·원문 인용을 전담하고 LLM `commentary`의 조건/날짜 재진술을 프롬프트·출력 스키마로 금지하는 구조적 방어를 1차선으로 둔다.
- **조건:** ① 같은 모델(`qwen4-35b-a3b`)이 자기 우즈벡어 오역을 못 잡는 self-bias 위험이 크므로, 심판 프롬프트는 `evidence_quote`·`ConditionResult` 대비 연산자(`>=` vs `>`) 비교에 집중시키고 **심어진 왜곡 픽스처(실제 `6 oydan ko'p` 포함)로 심판 자체의 탐지율을 먼저 검증(캘리브레이션)**한다. ② LLM-as-Judge는 `live`/수동 eval에만 두고 결정론 `recorded` CI를 막지 않는다.

### R2-3 (D8) — `조건부 동의`
- RAG를 P1 최우선으로 올리되 착수 전 데이터·인프라 게이트를 두는 원칙에 동의한다.
- 다만 두 가지 기술적 빈틈이 있다. 첫째, `info` 공지 단독 30건 기준은 너무 좁다—우리 도메인에서 벡터 검색이 정당화되는 핵심 이유는 **교차 언어 격차(우즈벡·한국어 질문 ↔ 영어·러시아어 원문)**이며, `info` 공지와 출처가 검증된 **공식 EPS·SPAS 절차 FAQ**(한국 체류·노동 제외, [intent.md](file:///C:/Users/guszh/uz_agents/docs/intent.md#L37))를 합쳐 평가해야 공고 5/6 요건([agent_job_requirements.md](file:///C:/Users/guszh/uzbek/agent_job_requirements.md#L10))을 억지 없이 채울 수 있다.
- 둘째, `/v1/embeddings`가 없을 때 "GitHub Actions에서 수집 시점 임베딩"만으로는 **런타임 사용자 쿼리 임베딩**이 해결되지 않는다(Render 512MB에서 대형 다국어 임베딩 모델 구동은 OOM 위험).
- **조건:** 게이트 항목에 ① `info` 공지 + 공식 SPAS/EPS 절차 FAQ 합산 청크 수와 교차 언어 검색 필요성 평가, ② `/v1/embeddings` 부재 시 **쿼리 임베딩 전략(512MB 내 경량 ONNX 실측 vs 무료 외부 임베딩 API 허용 여부 vs Qwen 질의 영문 정규화 + Postgres FTS/`pg_trgm`)** 확정을 포함한다.

### R2-4 (D14) — `조건부 동의`
- Playground를 서버에 고정된 합성 페르소나 전용으로 격리하면 실제 사용자 데이터 노출을 원천 차단해 `REQ-050-11`([050-transparency-demo.md](file:///C:/Users/guszh/uz_agents/docs/specs/050-transparency-demo.md#L50))과 충돌하지 않고 전체 trace를 안전하게 공개할 수 있다.
- D12의 사용자별 직렬화도 Render 무료 단일 인스턴스 제약([000-overview.md](file:///C:/Users/guszh/uz_agents/docs/specs/000-overview.md#L118))을 `060` spec에 명시하는 조건으로 프로세스 내 잠금(`asyncio.Lock`, 유휴 키 정리 포함)이 가장 합리적이다.
- **조건:** ① 공개 경로 특성상 IP/세션 제한만으로는 분산 요청·프록시 헤더 변조로 랩실 Qwen이 소진될 수 있으므로 **전역 일일 라이브 호출 예산 상한**(초과 시 녹화 프리셋/[OFFLINE] 폴백)을 필수 추가한다. ② 방문자가 채팅창에 실제 전화번호 등을 입력할 수 있으므로 Playground 입력에도 D3의 **PII 마스킹 가드**를 동일하게 적용한다.

### R2-5 (D15) — `동의`
- 타슈켄트 현장 수요뿐 아니라 우리 자체 시연 시나리오([scenario-2027-07-04.md](file:///C:/Users/guszh/uz_agents/docs/demo/scenario-2027-07-04.md#L26))에서도 무대 페르소나 H의 언어가 `ru`다.
- `app/agent/cards.py`는 판정·조건·마감·서류·비알선·출처 라벨 위주라 문구 수가 적어 `ko`/`uz`(라틴)/`ru`/`en` 4개 언어를 모두 P0에 넣어도 비용이 작다.
- 단, 기존 `030` 푸시 알림 템플릿([test_bot_messages.py](file:///C:/Users/guszh/uz_agents/backend/tests/ci/test_bot_messages.py#L17), `ru`/`en` 빈 키 허용) 계약은 건드리지 않고 새 `060` 카드 템플릿에만 4개 언어 완결 검사를 건다.

### D17 — `동의`
- "먼저 알리는 일(push)은 결정론 워크플로우, 받아서 하는 일(pull)은 tool-calling 에이전트" 경계는 [intent.md](file:///C:/Users/guszh/uz_agents/docs/intent.md#L6)의 핵심 가치(같은 날 무오류 선제 알림)와 [constitution.md](file:///C:/Users/guszh/uz_agents/docs/constitution.md#L5-L6) 원칙 1·2를 해치지 않으면서 에이전트 도입 이유를 한 문장으로 설명한다.
- 대량 발송(push)은 폭발 반경이 커 100% 결정론·멱등성이 필수이고, 1:1 자유 질의(pull)는 슬롯 수집·비교·가상 시뮬레이션처럼 실행 경로가 입력에 따라 갈려 에이전트가 적합하다.
- `010`의 검증 피드백 재추출(P1)을 evaluator-optimizer 워크플로우로 솔직하게 구분하는 점도 ADR-0006의 설득력을 크게 높인다.

### D18 — `조건부 동의`
- `060`/`070` spec을 `Approved`로 확정하기 전에 T-20 탐색 작업으로 Qwen4-35B의 미확인 기능 6가지를 실측하는 것은 SDD 재작업을 막는 필수 선행 단계다(제품 코드 구현이 아닌 읽기 전용 능력 검증).
- 특히 `json_schema` 구조화 출력과 `tools` 동시 지원 여부는 `060` 그래프에서 최종 응답 노드를 `agent`에 합칠지 별도 `synthesize` 노드로 분리할지를 결정짓는 핵심 분기다.
- **조건:** T-20 프로브에 ① **`enable_thinking` ON/OFF별 지연 시간 및 `max_tokens`가 `reasoning_content`로 소진돼 `content`가 비는 현상 여부**(D10·D12 30초 타임아웃 근거)와 ② **다국어(`uz`/`ru`/`ko`/`en`) 도구 미호출(사기 거절·인사) vs 도구 호출 정확도** 확인을 추가한다.

### D19 — `동의`
- Phase 2 리팩토링은 헌법 개정, 보안 경계, eval 설계처럼 판단 비중이 커서 비대화형 야간 실행으로 Draft spec을 쓰면 할당량 낭비와 재작업 위험이 크다.
- spec 작성·검토·사용자 승인은 낮 세션에서 진행하고, 야간 자동 실행은 `Approved`된 spec(`REQ`/`DT`/`AC` 확정)의 구현과 횟수가 제한된 eval 실행에만 쓰는 것이 [AGENTS.md](file:///C:/Users/guszh/uz_agents/AGENTS.md) 규칙과 자원 제약 모두에 맞는다.

---

## Claude 질문 1~4에 대한 답

1. **R2-1(자체 LLM 어댑터 + 자체 `agent_turns` 테이블, checkpointer 미사용)에 동의하는가?**
   - **조건부 동의한다.** `000 §7 Q7`이 열린 질문이라는 사실 정정을 반영하더라도, `langchain_openai` 제거는 `REQ-000-28`·`extra_body`·`RecordedLlm`·512MB RAM 면에서 명백한 개선이며, P0에는 `interrupt()` 기반 턴 재개가 없으므로 checkpointer를 억지로 도입할 이유가 없다. 대신 `agent_turns`에 **마스킹 본문 + 턴별 구조화 도구 요약(참조 `notice_id`, 시뮬레이션 인자) + `business_date`**를 함께 저장해 멀티턴 후속 질의를 보장하고, checkpointer는 P2 HITL `interrupt()` 도입 시점으로 미룬다는 근거를 ADR-0006에 적는다.

2. **R2-3의 RAG 확인 조건(30건, 임베딩 API)이 합리적인가?**
   - **게이트 접근은 합리적이지만 기준 보완이 필요하다.** 첫째, `info` 공지 단독 30건이 아니라 `info` 공지 + 공식 EPS·SPAS 절차 FAQ(한국 체류·노동 제외) 합산 청크 수(≥30~50청크)와 **교차 언어 검색 격차(우즈벡·한국어 질의 ↔ 영어·러시아어 문서)**를 함께 봐야 한다. 둘째, `/v1/embeddings`가 없을 때 GitHub Actions 수집 시점 임베딩만으로는 **Render 512MB 런타임의 사용자 쿼리 임베딩** 문제가 풀리지 않으므로, 쿼리 임베딩 대안(경량 ONNX 실측 vs 외부 무료 임베딩 API 허용 vs Qwen 질의 정규화 + Postgres FTS/`pg_trgm`)까지 게이트에서 결정해야 한다.

3. **D17의 pull/push 경계가 공고 기준으로 약점이 되는가?**
   - **약점이 아니라 강점이다.** [agent_job_requirements.md](file:///C:/Users/guszh/uzbek/agent_job_requirements.md)의 핵심 요구사항(eval 6/6, tool calling·multi-step reasoning 5/6, RAG 5/6, LangGraph, Guardrail·Tool 권한 제어·Prompt Injection, MCP)은 모두 pull 에이전트와 eval/MCP에서 정면으로 증명된다. 면접에서 "단순 반응형 챗봇 아니냐"는 질문에는 ① 수천 명 대상 대량 발송(push)의 폭발 반경을 결정론 워크플로우로 통제하고 ② 1:1 탐색·가상 시뮬레이션(pull)만 에이전트로 열어 두며 ③ push 측 `010`에도 evaluator-optimizer 워크플로우를 적용했다는 **워크플로우 vs 에이전트 적재적소 설계**로 답하면 오히려 차별화 포인트가 된다.

4. **최종 P0 목록 통합 및 미합의 항목 정리**
   - 아래 **최종 합의안**에 P0/P1/P2로 통합했고, 실제 정책 선택이 필요한 2건(RAG 말뭉치·임베딩 폴백 정책, 공개 Playground 라이브 개방 방식)을 `[사용자 결정 필요]`로 분리했다.

---

## 최종 합의안

### P0 (핵심 리팩토링·시연·포트폴리오 필수)
- **T-20 Qwen4-35B 능력 프로브(spec 승인 선행):** `/v1/embeddings`, `enable_thinking=false` 지연·`max_tokens` 소진, 병렬·스트리밍 tool calls, `openai` SDK UA·Cloudflare, `json_schema`+`tools` 동시성, 다국어 도구/거절 동작을 실측해 `060`/`070` 설계를 확정한다.
- **문서·헌법·SDD 정합성 개정(낮 세션 사용자 승인):** ADR-0006, [constitution.md](file:///C:/Users/guszh/uz_agents/docs/constitution.md)(원칙 1·3 개정, 원칙 11 최소 권한·서버 신원 바인딩 추가), [intent.md](file:///C:/Users/guszh/uz_agents/docs/intent.md)(§4·§6), `000`·`030`·`050`·시연 시나리오, 신규 `060-agent-chat`·`070-agent-eval`·[tasks.md](file:///C:/Users/guszh/uz_agents/docs/tasks.md)를 개정한다(기존 863개 테스트·CI 경계 보존).
- **프레임워크 독립 도구 레지스트리:** 비상태 공용 도구(`list_opportunities`, `get_notice_detail`, `simulate_eligibility`, `get_fraud_guidance`)와 서버 신원 바인딩 사용자 도구(`get_my_profile`, `get_my_opportunities`, `send_my_calendar` — `user_id` 인자 없음, 60초·`dm_status` 준수, 암묵적 DB 쓰기 금지)로 분리 구현한다.
- **`app/llm/` 도구 호출 어댑터 & CI 경계 강화:** `langchain_openai` 없이 [client.py](file:///C:/Users/guszh/uz_agents/backend/app/llm/client.py)에 `chat_with_tools()`(`extra_body`·UA·카세트 녹화 지원)를 추가하고 [test_forbidden_calls.py](file:///C:/Users/guszh/uz_agents/backend/tests/ci/test_forbidden_calls.py#L55)의 `LLM_SDK`를 확장한다.
- **Eval Harness 뼈대 + v0 기준선(Eval-Driven 순서):** 규칙 엔진 오라클 기반 Tier 1 큐레이션 Golden(~60건: 멀티스텝·멀티턴·교차언어·사기/체류상담 거절·간접 인젝션·IDOR) + Tier 2 오라클 매트릭스(`recorded` 회귀 + `live` 층화 ~30건, `pass@1`·`pass^k`·평균 스텝·p95 지연 베이스라인 JSON 커밋)를 구축한다.
- **LangGraph 대화 에이전트 & 자체 기억 테이블:** `input_guard → agent ⇄ tools(MAX_TOOL_STEPS) → output_guard → respond`(T-20 결과에 따라 `synthesize` 분리 가능) 순환 그래프를 구현하고, checkpointer 대신 SQLModel `agent_turns`(마스킹 본문 + 구조화 도구 요약 + `business_date` + TTL + `demo_reset` 대상)와 매 턴 `BusinessClock` 주입을 적용한다.
- **결정론 카드 렌더러(`ko`/`uz`/`ru`/`en`) & 하이브리드 가드레일:** `app/agent/cards.py`가 판정·조건·원문 인용·출처·비알선·시연 표기를 4개 언어로 직접 렌더링하고, LLM은 영어 시스템/도구 컨텍스트 위에서 구조화 `commentary`(조건·날짜 재진술 금지)만 생성하며, 입력 PII 마스킹·비신뢰 데이터 래핑·`uz` 라틴·알선/체류상담 거절·첨부 전면 금지(`REQ-010-3`)를 적용한다.
- **비동기 텔레그램 웹훅 & 2단계 폴백:** `update_id` 중복 제거 후 즉시 `200 {}` 반환 + 백그라운드 실행 + `sendChatAction("typing")` + 단일 인스턴스 프로세스 내 사용자 직렬화·속도 제한·길이/30초 제한을 두고, Qwen 장애 시 카세트 재생 또는 규칙 엔진 요약 카드(`[OFFLINE]` 표기, `[CACHED]`와 분리)로 강등한다.
- **합성 페르소나 전용 Web Playground & 경량 Trace:** `agent_runs`/`agent_steps`(운영은 비식별 텔레메트리만, `demo`/eval/Playground만 마스킹·절단 trace 저장 및 `demo_reset` 포함)와 합성 페르소나 전용 Playground API·화면을 구축해 `REQ-050-11` 경계를 지킨다.

### P1 (포트폴리오 차별화·고도화)
- **Scoped Hybrid RAG(P1 최우선, 게이트 통과 조건부):** T-20과 말뭉치·512MB 메모리 실측 후 pgvector + 키워드 RRF(또는 불가 시 Qwen 질의 정규화 + Postgres FTS/`pg_trgm` + ADR 근거 기록)로 버려지던 `info` 공지·공식 절차 안내 검색 도구를 추가한다.
- **조건 의미 보존 LLM-as-Judge:** 카드 원문 인용·`ConditionResult`를 기준으로 우즈벡어 등 연산자 의미 왜곡((b) 재발)을 점검하는 `live`/수동 eval 심판을 추가한다(심어진 왜곡 픽스처 캘리브레이션 필수).
- **FastMCP 읽기 전용 서버 + MCP 클라이언트 통합 테스트:** P0 비상태 공용 도구를 그대로 노출하는 FastMCP 서버(lazy import)와 실제 클라이언트 `list_tools`/`call_tool` 검증 테스트를 구현한다.
- **`010` 검증 피드백 bounded 재추출 루프:** `verify_version` 실패 사유를 피드백해 최대 1~2회 재추출하는 evaluator-optimizer 워크플로우를 넣는다(최종 `held` 판정은 코드 고정).
- **선택적 Langfuse 콜백(dev/eval 전용) & 샘플링/thinking 비교 리포트:** 환경변수 플래그 기반 관측 연동과 `temp` × `enable_thinking` eval 비교 수치를 남긴다.

### P2 (후속 확장 / 비채택 기록)
- **확장 LLM-as-Judge:** 우즈벡어 자연스러움·어조 등 언어 품질 평가로 확장한다.
- **정정 공지 URL 연결 도구 & HITL 프로필 수정:** 운영 데이터 확보 후 별도 URL 정정 연결과 LangGraph checkpointer + `interrupt()` + 텔레그램 인라인 확인 버튼 기반 쓰기 흐름을 도입한다.
- **멀티 에이전트(비채택 유지):** 현재 문제 규모에서는 과설계이므로 구현하지 않고 ADR-0006에 비채택 근거를 남긴다.

### `[사용자 결정 필요]` 항목
- **`[사용자 결정 필요]` P1 RAG 말뭉치 범위 및 `/v1/embeddings` 부재 시 쿼리 임베딩 정책 (R2-3)**
  - Claude 입장: gov.uz·t.me/s 최근 2년 `info` 공지 단독 30건 이상을 기준으로 삼고, `/v1/embeddings`가 없으면 수집 시점(GitHub Actions) 임베딩으로 대응하며, 건수가 적으면 FTS·구조화 조회로 가고 ADR에 사유를 남긴다.
  - agy 입장: `info` 공지 + 공식 EPS·SPAS 절차 FAQ(한국 체류·노동 제외) 합산 청크(≥30~50)와 교차 언어 검색 격차를 기준으로 보고, `/v1/embeddings` 부재 시 Render 512MB 런타임 쿼리 임베딩이 불가능하면 무료 외부 임베딩 API 허용 여부(또는 Qwen 질의 정규화 + Postgres FTS/`pg_trgm` 전환)를 사전에 결정한다.
- **`[사용자 결정 필요]` 공개 Web Agent Playground의 라이브 Qwen 개방 정책 (R2-4)**
  - Claude 입장: 합성 페르소나 전용 공개 경로에 IP·세션별 턴 제한을 두어 면접관이 별도 인증 없이 라이브 에이전트와 trace를 체험하게 한다.
  - agy 입장: IP·세션 제한에 더해 전역 일일 라이브 호출 예산 상한(초과 시 녹화 프리셋/[OFFLINE] 자동 폴백)을 필수 적용하거나, 기본은 녹화 프리셋으로 두고 라이브 Qwen만 데모 패스코드로 보호해 랩실 서버 소진을 원천 차단한다.

---

## ADR-0006 결정 요약 초안
이 시스템에서 **사용자가 먼저 묻는 일(pull: 텔레그램 자유 대화·Web Playground)은 LangGraph tool-calling 에이전트**, **공지를 수집·검증·판정해 먼저 알리는 일(push: `pipeline`·`remind`)은 결정론 워크플로우**(P1 `010`은 검증 피드백 bounded 재추출의 evaluator-optimizer 워크플로우)로 분리한다.
- **그래프와 LLM 경계:** LangGraph `StateGraph`(`input_guard → agent ⇄ tools(MAX_TOOL_STEPS) → output_guard → respond`)를 직접 구성하되 `langchain_openai`는 쓰지 않고 `app/llm/`의 `openai` SDK 어댑터(`chat_with_tools()`)로 `REQ-000-28`·`extra_body`·녹화 재생·512MB 예산을 지키며, P0 대화 기억은 checkpointer 대신 SQLModel `agent_turns`(마스킹 본문·도구 요약·`business_date`·TTL)로 관리한다.
- **권한·보안·헌법 개정:** [constitution.md](file:///C:/Users/guszh/uz_agents/docs/constitution.md) 원칙 1·3을 개정하고 원칙 11(최소 권한·서버 신원 바인딩)을 신설한다. 도구는 비상태 공용 도구(`simulate_eligibility` 포함)와 서버 바인딩 사용자 도구(`user_id` 인자 없음)로 나누며, LLM·DB 저장 전 입력 PII 마스킹과 공지 본문 비신뢰 래핑·첨부 전면 금지를 강제한다.
- **결정론 카드와 가드레일:** 판정·조건·원문 인용·출처·비알선·시연 표기는 `app/agent/cards.py`가 4개 언어(`ko`/`uz`/`ru`/`en`)로 직접 렌더링하고, LLM은 조건·날짜 재진술이 금지된 짧은 `commentary`만 생성한다.
- **Eval·관측·시연 안정성:** 규칙 엔진 오라클 기반 Golden+매트릭스 eval(`recorded` CI 회귀 + `live` 베이스라인 JSON, P1 조건 의미 보존 LLM-as-Judge)을 구축하고, 운영은 비식별 텔레메트리만 남기며 전체 trace는 `demo`·eval·합성 페르소나 전용 Playground로 한정한다. Qwen 장애 시 카세트 재생 또는 규칙 엔진 요약(`[OFFLINE]`)으로 강등한다.
- **선행 검증·확장·비채택:** spec 승인 전 T-20으로 Qwen 기능을 실측하고, P1에 게이트 통과 조건부 Hybrid RAG·FastMCP·`010` bounded 재추출·dev Langfuse를 두며, 멀티 에이전트는 현 규모에서 과설계로 비채택한다. spec 승인은 낮 세션에서, 야간 실행은 `Approved` spec 구현에만 사용한다.
