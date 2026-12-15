## 쟁점별 판정

### D1. 에이전트를 어디에 둘까 — `수정 제안`
대화 에이전트(B)를 주력으로 두고 멀티 에이전트를 제외한 판단은 타당하다. 그러나 B의 예시("서류 뭐 필요해요?", "마감 캘린더 보내 줘")는 1-step 조회라 이미 미니앱([040-miniapp-ui.md](file:///C:/Users/guszh/uz_agents/docs/specs/040-miniapp-ui.md))이 푸는 일과 겹치고, 면접관의 "의도 분류기면 되지 왜 에이전트인가?" 질문에 취약하다([problem-definition-v4.md](file:///C:/Users/guszh/uz_agents/docs/research/problem-definition-v4.md)도 범용 챗봇의 한계를 지적했다). 또한 A의 "기존 공지 마감 변경 분류"는 [pipeline.py](file:///C:/Users/guszh/uz_agents/backend/app/jobs/pipeline.py#L405-L439)가 이미 결정론적으로 처리 중이며, "보류 여부 선택"을 LLM에 맡기면 [constitution.md](file:///C:/Users/guszh/uz_agents/docs/constitution.md) 원칙 2번과 충돌한다.
**대안:** B의 대표 시나리오를 미니앱 버튼으로 풀기 어려운 **복합 추론·가상 시뮬레이션**(예: 복수 공지 비교, 미충족 원인 진단 + 대안 공지 탐색, "정확한 만료일이 X면 달라져?" 시뮬레이션 후 `.ics` 발송)으로 재정의해 네이버 공고의 `multi-step reasoning`([agent_job_requirements.md](file:///C:/Users/guszh/uzbek/agent_job_requirements.md#L9))을 증명한다. A는 LLM에 보류 재량을 주지 말고 `verify_version` 실패 사유(`quote_elided` 등)를 피드백해 최대 1~2회 재추출하는 **bounded 자가교정 루프**(최종 `held` 판정은 코드 고정)로 한정한다.

### D2. 프레임워크 — `수정 제안`
LangGraph 커스텀 그래프 채택은 공고 수요(네이버·딥오토·현대캐피탈 필수, [agent_job_requirements.md](file:///C:/Users/guszh/uzbek/agent_job_requirements.md#L14))에 부합한다. 다만 ① `agent → tools → guard → respond`는 단방향이라 multi-step 도구 연쇄 루프가 성립하지 않고, ② `langgraph-checkpoint-postgres`는 Supabase 무료 Transaction Pooler([000-overview.md](file:///C:/Users/guszh/uz_agents/docs/specs/000-overview.md#L272))에서 prepared statement 충돌 위험이 크며 SQLite 기반 테스트([db.py](file:///C:/Users/guszh/uz_agents/backend/app/core/db.py#L3-L4))와 경로가 갈라지고 `POST /admin/demo/reset`([admin_store.py](file:///C:/Users/guszh/uz_agents/backend/app/api/admin_store.py#L512-L573))에서도 누락된다. ③ `ChatOpenAI`를 도입하면 [test_forbidden_calls.py](file:///C:/Users/guszh/uz_agents/backend/tests/ci/test_forbidden_calls.py#L54-L55)의 `LLM_SDK = ("openai",)` AST 검사를 우회할 구멍이 생긴다.
**대안:** 그래프를 `input_guard → agent ⇄ tools(MAX_TOOL_STEPS) → output_guard → respond` 순환 구조로 설계하고, checkpointer는 SQLite/Postgres 공용 팩토리(Postgres는 `prepare_threshold=None` + 짧은 TTL + `demo_reset` 삭제 대상 포함)로 감싼다. `test_forbidden_calls.py`의 `LLM_SDK`에 `langchain_openai`·`langchain_core.language_models`를 추가해 `app/llm/` 단일 경계를 강제한다.

### D3. 원칙 3번과 REQ-000-28 고치기 — `수정 제안`
도구 스키마에서 `user_id`를 제거하고 서버가 인증 사용자를 바인딩하는 설계는 시험 (a) 결함과 IDOR을 동시에 막는 모범적인 `Tool 권한 제어`([agent_job_requirements.md](file:///C:/Users/guszh/uzbek/agent_job_requirements.md#L21))다. 그러나 두 가지가 빠졌다. ① [constitution.md](file:///C:/Users/guszh/uz_agents/docs/constitution.md#L5) **원칙 1번**("LLM(Qwen)은 공지에서 조건을 추출만 하고")을 함께 고치지 않으면 대화 에이전트 자체가 원칙 1번 위반이 된다. ② "사용자 대화 메시지는 보내되 이름·여권번호·전화번호는 보내지 않는다"는 말은 모순이다—실제 대기자가 채팅창에 여권번호(`AA1234567`)나 전화번호(`+998...`)를 직접 쳐서 보낼 가능성이 매우 높다.
**대안:** 원칙 1번("판정은 규칙 엔진, LLM은 추출·도구 선택·설명")과 3번을 함께 개정하고, LLM·DB 저장 직전 단계에 **입력 PII 마스킹 가드**(여권번호·전화번호·PINFL·이메일 정규식 치환, SKT `Sensitive Data Handling` 대응)를 둔다. 또한 LLM 관찰값에 허용되는 비식별 값(`ConditionResult`의 만료 구간·점수·출생연도·판정 코드)과 금지 식별자를 명시한다.

### D4. Guardrail — `수정 제안`
핵심 취지는 옳지만 구현 전제에 오류가 셋 있다. ① [render.py](file:///C:/Users/guszh/uz_agents/backend/app/notify/render.py#L250-L277)와 [ko.json](file:///C:/Users/guszh/uz_agents/backend/app/notify/messages/ko.json)은 푸시 알림 전용이라 `not_eligible`·조건별 결과(`ConditionResult`)·`evidence_quote`·서류 목록 렌더링 기능이 아예 없고 `ru`/`en` 문구도 미완성이다([030-bot-notifier.md](file:///C:/Users/guszh/uz_agents/docs/specs/030-bot-notifier.md#L279)). ② "해당/비해당" 문자열 검사와 "도구 결과에 없는 숫자 거부"는 4개 언어(특히 교착어인 우즈벡어)에서 오탐(번호 목록 `1. 2.`, 콜센터 `1282`)·미탐이 심하고, 정작 Claude가 발견한 **(b) 오류(`6개월 이상`→`6 oydan ko'p`, 숫자 `6`은 동일)**를 잡지 못한다. ③ "첨부 파일 허용 도메인 다운로드"는 모든 첨부를 차단하는 [REQ-010-3](file:///C:/Users/guszh/uz_agents/docs/specs/010-ingestion-extraction.md#L41)([body_text.py](file:///C:/Users/guszh/uz_agents/backend/app/ingest/body_text.py#L71-L78))보다 오히려 후퇴다.
**대안:** 전용 결정론 카드 렌더러(`app/agent/cards.py`)를 신설해 `check_eligibility`·`get_notice_detail`·`get_fraud_guidance` 호출 시 **코드가 카드(판정·조건 비교식·원문 인용·원문 링크·비알선 문구·`[DEMO]`/`[CACHED]`·`demo_clock`)를 자동 부착**하고, LLM은 짧은 안내 문장만 구조화 출력(`answer_type` + `commentary`)으로 생성하게 분리한다. 키워드·숫자 정규식은 2차 보조 필터(목록 번호 제외)로 낮추고, 첨부 파일 전면 금지 규칙은 그대로 유지한다.

### D5. Eval harness (가장 중요) — `수정 제안`
결정론적 규칙 엔진([backend/app/rules/](file:///C:/Users/guszh/uz_agents/backend/app/rules/evaluate.py))을 자동 채점 오라클로 쓰는 전략은 공고 **6/6** 필수 요건([agent_job_requirements.md](file:///C:/Users/guszh/uzbek/agent_job_requirements.md#L8))을 정면 돌파하는 가장 강한 무기다. 다만 ① "프로필×공지×질문 템플릿 수백 개 × live N회 샘플링"은 랩실 Qwen(ReAct 1턴 6~12초)에서 수 시간이 걸려 반복 실험이 불가능하고, 템플릿 반복은 실제 멀티턴·모호한 표현을 놓친다. ② `recorded` CI를 eval 통과로 내세우면 면접에서 "목업 테스트 아니냐"는 반격을 받기 쉽고, ③ 스텝 효율·지연(p95)·멀티턴 일관성·연산자 의미 보존((b) 재발 방지) 지표가 빠져 있다.
**대안:** 평가 세트를 **Tier 1 큐레이션 Golden(~60건: 멀티스텝·멀티턴·우즈벡/러시아 혼용·사기 거절·간접 인젝션·IDOR)**과 **Tier 2 오라클 매트릭스(recorded 전수 + live 층화 30건)**로 나눈다. `recorded`는 그래프·가드레일 회귀((a)/(b) 실패 응답 녹화 픽스처 포함)로 명확히 포지셔닝하고, `live`는 `pass@1`, `pass^k`, 평균 스텝 수, p95 지연을 버전별 베이스라인 JSON 리포트로 커밋해 개선 전후 비교표로 제시한다.

### D6. 관측(tracing) — `수정 제안`
자체 `agent_runs`·`agent_steps` 테이블과 개발 전용 선택 Langfuse 플래그는 무료 인프라 제약([intent.md](file:///C:/Users/guszh/uz_agents/docs/intent.md#L42))에 맞는다. 하지만 050 관리자 화면에 대화의 Thought/Action/Observation을 그대로 보여 주면 **[050-transparency-demo.md](file:///C:/Users/guszh/uz_agents/docs/specs/050-transparency-demo.md#L50) `REQ-050-11`("관리자 응답에 사용자 id·프로필 값·메시지 본문을 넣지 않는다")과 정면 충돌**한다. 또한 Qwen의 장문 `reasoning_content`를 무제한 저장하면 Supabase 무료 500MB 용량과 `demo_reset` 범위([admin_store.py](file:///C:/Users/guszh/uz_agents/backend/app/api/admin_store.py#L512))에 문제가 생긴다.
**대안:** 운영 모드에서는 `agent_runs`·`agent_steps`에 **비식별 텔레메트리(도구명·단계 수·지연·가드레일 판정·토큰 수)**만 남기고, 원문·추론 trace 전체 조회는 `demo_mode`·eval·합성 플레이그라운드 실행으로 한정한다(PII 마스킹 + `reasoning_content` 길이 절단 + `demo_reset` 포함). Langfuse는 공통 콜백 인터페이스로 붙여 dev/eval 실행에서 얻은 trace 캡처를 포트폴리오 근거로 쓴다.

### D7. MCP — `수정 제안`
단일 도구 정의에서 LangGraph 도구와 읽기 전용 FastMCP 서버를 함께 생성하는 접근은 [constitution.md](file:///C:/Users/guszh/uz_agents/docs/constitution.md#L11) 원칙 7(SSOT)과 MCP 공고 4건([agent_job_requirements.md](file:///C:/Users/guszh/uzbek/agent_job_requirements.md#L16))에 잘 맞는다. 다만 **D3와 인터페이스 충돌**이 있다: D3의 봇 도구는 인증 사용자를 서버가 바인딩해 프로필 인자가 없지만, D7의 이주청 상담원 MCP 도구는 익명 프로필 값을 인자로 받아야 한다.
**대안:** 1일 차 도구 레지스트리 설계 때부터 도구를 **① 비상태 공용 도구**(공지 조회·상세, `evaluate_anonymous_profile`, 사기/FAQ 조회 → LangGraph와 FastMCP가 100% 공유)와 **② 사용자 바인딩 도구**(`get_my_profile`, `get_my_opportunities`, `send_my_calendar` → 텔레그램 봇 전용)로 명확히 분리한다. P1에서 FastMCP 구현 시 단순 데코레이터 노출에 그치지 않고, 실제 MCP 클라이언트 `list_tools`/`call_tool` 통합 검증 테스트를 넣어 딥오토의 `"MCP Tool 통합 및 검증"` 요건을 채운다.

### D8. RAG — `반대`
RAG를 P1 맨 뒤로 미루는 스코핑과 "상담·안내는 법적으로 제한되지 않는다"는 전제에 반대한다. ① RAG·벡터 DB(pgvector·Supabase)는 공고 **5/6 핵심 요건**([agent_job_requirements.md](file:///C:/Users/guszh/uzbek/agent_job_requirements.md#L10))인데 현재 구현 순서(D11) 최하단에 두면 시간 부족 시 포트폴리오에 가장 큰 빈칸이 남는다. ② 현재 파이프라인([010-ingestion-extraction.md](file:///C:/Users/guszh/uz_agents/docs/specs/010-ingestion-extraction.md#L190))은 신청 기간 없는 공식 안내(`kind=info`: 2년 효력 비연장, 송출 요금 10 BCA, 사기 경고 `121707`, 지부 주소 등)를 404로 버리고 있어, 이를 검색 대상으로 삼으면 도메인에서 억지가 아니다. ③ [problem-definition-v4.md](file:///C:/Users/guszh/uz_agents/docs/research/problem-definition-v4.md#L81)(우즈벡 ЗРУ-501 제13조)와 [intent.md](file:///C:/Users/guszh/uz_agents/docs/intent.md#L37)상 **한국 체류·노동조건 안내**는 비범위·허가 이슈이므로 일반 "제도 상담"으로 넓히면 위험하고, ④ **임베딩 모델 실행 환경**(랩실 서버의 `/embeddings` 지원 여부, Render 무료 512MB RAM OOM 위험, SQLite 테스트 호환)이 전혀 검토되지 않았다.
**대안:** 범위를 **이주청·HRDK 공식 `info` 공지 + SPAS/EPS 절차 FAQ**(한국 체류·노동 상담 제외 + 출처 URL 인용 강제)로 엄격히 좁힌 **Hybrid RAG(pgvector + 키워드 RRF)**를 공지 분류 노드·MCP보다 앞선 **P1 최우선**으로 끌어올린다. 구현 전 랩실 임베딩 API 유무를 확인하고, 미지원 시 GitHub Actions 수집 시점 임베딩 + 경량 쿼리 전략 및 `Retriever` Protocol(SQLite 테스트용 인메모리 구현)을 설계한다.

### D9. 시연 안정성(원칙 10번) — `수정 제안`
요청 해시 기반 녹화 재생은 CI와 고정 입력에는 유효하지만, **자유 텍스트 대화 시연에서는 치명적 허점**이 있다: 발표자나 청중이 공백·어미 한 글자만 다르게 쳐도 해시가 100% 빗나간다([client.py](file:///C:/Users/guszh/uz_agents/backend/app/llm/client.py#L153-L174)의 `RecordedLlm`은 고정 HTML 픽스처라서 동작했던 것이다). 또한 LLM 폴백에 `[CACHED]`를 그대로 쓰면 공지 스냅샷 폴백 표기(`[CACHED] YYYY-MM-DD HH:mm`, [000-overview.md](file:///C:/Users/guszh/uz_agents/docs/specs/000-overview.md#L97-L104) `DT-000-13`)와 의미·계약이 충돌한다.
**대안:** 2단계 폴백으로 설계한다. ① 시연용 대표 질문 버튼(정해진 입력)과 CI는 요청 해시 기반 trajectory 카세트로 재생하고, ② Qwen 장애 시 미녹화 자유 텍스트가 오면 크래시 대신 **규칙 엔진 기반 현재 기회 요약 카드 + 미니앱 버튼**으로 즉시 강등(degraded) 응답한다. 표시 태그는 공지 캐시와 분리된 `[CACHED-REPLY]`(또는 `[OFFLINE]`)로 명세화한다.

### D10. 샘플링 — `수정 제안`
Qwen 추론 모델의 권장 샘플링(`temp 1, top_k 20, top_p 0.95, min_p 0`)을 감안해 `temperature=0` 고정을 의심하고 eval로 비교하는 태도는 훌륭하다. 그러나 ① OpenAI SDK/`ChatOpenAI`에서 `top_k`·`min_p`는 `extra_body`로 넘겨야 하고, ② `010` 추출은 이미 [REQ-010-7](file:///C:/Users/guszh/uz_agents/docs/specs/010-ingestion-extraction.md#L47)과 `extraction_cache` 키 `(content_hash, prompt_version, LLM_MODEL)`([REQ-010-10](file:///C:/Users/guszh/uz_agents/docs/specs/010-ingestion-extraction.md#L50))에 묶여 있어 성급히 건드리면 기존 캐시·계약이 깨진다. ③ 텔레그램 대화에서는 온도보다 **thinking 모드 ON/OFF 또는 추론 토큰 상한에 따른 지연 폭증**이 훨씬 큰 변수다.
**대안:** eval 비교 축을 `temp(0.2 / 0.7 / 1.0)` × `thinking(on / off 또는 예산 제한)`으로 넓혀 정확도·환각률·p95 지연을 함께 측정한다. 기존 `010` 추출의 `temperature=0`은 P0에서 건드리지 않고 실험 데이터로 이득이 증명될 때만 `PROMPT_VERSION`을 올려 변경한다.

### D11. 문서와 구현 순서 — `수정 제안`
SDD 순서는 맞지만 문서 목록과 구현 순서에 빠진 고리가 있다. ① 문서 목록에 **[constitution.md](file:///C:/Users/guszh/uz_agents/docs/constitution.md) 원칙 1번**, **[000-overview.md](file:///C:/Users/guszh/uz_agents/docs/specs/000-overview.md)**(`REQ-000-28`·§3 구성요소·API·환경변수·CI), **[intent.md](file:///C:/Users/guszh/uz_agents/docs/intent.md) §4 범위**, **[tasks.md](file:///C:/Users/guszh/uz_agents/docs/tasks.md)**, **[scenario-2027-07-04.md](file:///C:/Users/guszh/uz_agents/docs/demo/scenario-2027-07-04.md)**(대화 에이전트 시연 장면)가 빠져 있고, 원칙 11번도 "사용자 바인딩"만이 아니라 "최소 권한·서버 신원 바인딩"으로 일반화해야 한다. ② `030`의 `REQ-030-4`(자유 텍스트 `help.only_alerts`) 변경 시 기존 863개 테스트가 깨지지 않게 폴백/플래그 경계를 정의해야 한다. ③ 구현 순서에서 `eval harness`가 에이전트 뒤에 있고 `RAG`가 맨 뒤에 있다.
**대안:** 위 문서를 ADR-0006 일괄 개정 범위에 넣고, 구현은 **Eval-Driven 순서**로 재배치한다: `도구 레지스트리 → eval harness 뼈대 + 최소 에이전트(v0 기준선 측정) → 가드레일·결정론 카드(개선 수치 비교) → 비동기 웹훅·플레이그라운드 → trace → RAG → MCP → 010 재추출 루프`.

---

## Claude가 빠뜨린 쟁점

### D12. 텔레그램 웹훅 비동기화·동시성 직렬화·속도 제한
현재 [telegram.py](file:///C:/Users/guszh/uz_agents/backend/app/api/telegram.py#L180-L200)는 `await run_in_threadpool(handle_update, ...)`로 처리를 끝낸 뒤 HTTP 200을 반환한다. 5~20초가 걸리는 ReAct 에이전트를 여기에 그대로 연결하면 텔레그램 웹훅 타임아웃·재전송과 동일 사용자의 연속 메시지 동시 실행(checkpointer 상태 경합)이 터지고, 60초 쿨다운([HELP_COOLDOWN](file:///C:/Users/guszh/uz_agents/backend/app/api/telegram.py#L64))을 풀면 랩실 Qwen 서버와 Render 무료 인스턴스가 즉시 포화된다.
**입장:** `update_id` 중복 제거 직후 즉시 `200 {}`을 응답하고 에이전트는 백그라운드 태스크로 실행하며, `app/notify/`에 `sendChatAction("typing")`을 추가한다. 사용자별 인플라이트 직렬화(동시 턴 방지), 분당/일일 턴 제한, 입력 최대 길이(예: 1,000자), 턴 전체 타임아웃(예: 30초)을 `060` spec의 필수 요구사항으로 못 박는다.

### D13. 미등록 사용자 대응과 상태 변경(Write) 도구의 HITL 경계
현재 [020-eligibility-engine.md](file:///C:/Users/guszh/uz_agents/docs/specs/020-eligibility-engine.md#L47)는 프로필이 없으면 `409 profile_required`를 낸다. 봇에 처음 말을 건 대기자가 "2025년 2월 등록 85점 제조업인데 조선 훈련 돼요?"라고 물을 때, DB 프로필 조회 도구만 있으면 온보딩하라는 막다른 답밖에 못 한다. 또한 유일한 쓰기/부수효과 도구인 `.ics` 발송도 [calendar.py](file:///C:/Users/guszh/uz_agents/backend/app/api/calendar.py#L106-L113)의 `dm_status=allowed`·60초 재발송 제한을 지켜야 한다.
**입장:** DB를 읽거나 쓰지 않는 순수 시뮬레이션 도구 `simulate_eligibility`를 P0 핵심 도구로 둔다(미등록 사용자 즉시 체험 + 등록 사용자 what-if 질문 + D7 MCP 공용). 프로필 저장·명단 자기 신고는 미니앱 전용(암묵적 LLM DB 쓰기 금지)으로 두고, 향후 채팅 내 상태 변경을 넣더라도 LangGraph `interrupt()` + 텔레그램 인라인 확인 버튼(HITL)을 필수로 한다.

### D14. 텔레그램 밖 면접관 체험 경로(Web Agent Playground)와 Render 512MB 메모리 예산
사용자 최우선 목표는 국내 채용 포트폴리오([agent_job_requirements.md](file:///C:/Users/guszh/uzbek/agent_job_requirements.md))인데, 에이전트가 텔레그램 웹훅 뒤에만 숨어 있으면 면접관이 브라우저에서 30초 만에 동작·도구 호출·가드레일을 확인하기 어렵다. 동시에 `langgraph`·`langchain-openai`·`psycopg`·`fastmcp`를 한 Render 무료 컨테이너(512MB RAM, [ADR-0001](file:///C:/Users/guszh/uz_agents/docs/decisions/0001-tech-stack.md))에 얹으면 콜드스타트 지연과 OOM 위험이 커진다.
**입장:** 동일한 에이전트 서비스를 텔레그램 웹훅과 `POST /agent/chat`(initData/`ALLOW_MOCK_AUTH` 개발·데모용) 양쪽에 연결하고, 관리자/데모 UI(`web/src/pages/admin/`, `040` 50키 한도 밖)에 페르소나 선택 + 실시간 Thought/Tool/Guard/Card trace를 보는 **경량 Agent Playground**를 둔다. 배포 전 메모리 상주량(< 350MB 목표)을 측정하고 `fastmcp`·`langfuse`는 lazy import로 격리한다.

### D15. 다국어 비대칭(특히 우즈벡어 라틴/키릴)과 프롬프트·도구 언어 전략
공지 원문은 영어 위주([010-ingestion-extraction.md](file:///C:/Users/guszh/uz_agents/docs/specs/010-ingestion-extraction.md#L253)), 질문은 우즈벡어·러시아어·한국어·영어이고, 시험 (b)의 오역(`6 oydan ko'p`)도 우즈벡어에서 발생했다. 게다가 [backend/app/notify/messages/](file:///C:/Users/guszh/uz_agents/backend/app/notify/messages/uz.json)는 `ko`·`uz`만 채워져 있고 `ru`·`en`은 키 위주다([030-bot-notifier.md](file:///C:/Users/guszh/uz_agents/docs/specs/030-bot-notifier.md#L279)).
**입장:** 시스템 프롬프트·도구 스키마·도구 반환값은 Qwen4-35B 정확도가 가장 높은 **영어**로 통일하고 최종 안내문만 `response_language`로 생성한다. [summary.py](file:///C:/Users/guszh/uz_agents/backend/app/ingest/summary.py#L29)의 `_CYRILLIC` 검사를 우즈벡어 에이전트 응답 가드레일에도 재사용하며, P0 결정론 카드는 `ko`·`uz`·`en` 3개 언어를 우선 완성하고 eval에 교차 언어 슬라이스(`uz`/`ru`/`ko` 질문 → 영어 공지)를 명시적으로 넣는다.

### D16. 에이전트 루프·체크포인트의 `BusinessClock` 주입과 시연 기준일 전환 격리
[constitution.md](file:///C:/Users/guszh/uz_agents/docs/constitution.md#L10) 원칙 6번과 [REQ-000-1·7](file:///C:/Users/guszh/uz_agents/docs/specs/000-overview.md#L29-L35)에 따라 모든 "오늘/마감/D-day" 계산은 `BusinessClock`만 써야 하는데, D1~D11 어디에도 에이전트 시계 주입이 없다. 시연에서 `2026-10-08`(장면 1)과 `2027-07-04`(장면 2)를 오갈 때 시스템 프롬프트에 `BusinessClock.today()`가 없거나 이전 기준일의 대화 체크포인트가 남아 있으면 에이전트가 날짜와 마감 여부를 틀리게 답한다.
**입장:** 매 턴 시작 시 `BusinessClock.today()`를 도구 실행 컨텍스트와 시스템 프롬프트에 주입하고(로그·체크포인트 메타 시각은 `RealClock`), `demo_mode=true`일 때는 체크포인트 `thread_id`에 `business_date`를 포함하거나 `PUT /admin/clock`·`POST /admin/demo/reset` 시 시연 스레드를 격리·초기화한다.

---

## 가장 큰 위험 3개

1. **"미니앱 버튼이면 될 걸 억지로 에이전트로 포장했다"는 면접 반격 위험**
   [problem-definition-v4.md](file:///C:/Users/guszh/uz_agents/docs/research/problem-definition-v4.md#L64-L70) 자체가 챗봇의 한계를 논증했고, 기존 [040-miniapp-ui.md](file:///C:/Users/guszh/uz_agents/docs/specs/040-miniapp-ui.md)가 공지·이유·캘린더를 이미 제공한다. 봇 에이전트가 단순 1-step FAQ 응답에 그치거나 `010`에 불필요한 분류 노드를 얹으면 "왜 에이전트인가?" 질문에 무너진다. 멀티스텝 비교·`simulate_eligibility` 가상 시뮬레이션·미충족 진단·`kind=info` 근거 RAG·검증 피드백 재추출처럼 워크플로우가 못 푸는 지점으로 초점을 좁혀야 한다.
2. **동기 웹훅·무료 인프라(Render 512MB / Supabase 무료)·랩실 Qwen 병목으로 인한 시연/운영 붕괴**
   현재 동기식 [telegram.py](file:///C:/Users/guszh/uz_agents/backend/app/api/telegram.py#L199)에 5~20초짜리 ReAct 루프를 얹으면 웹훅 재시도 폭주와 checkpointer 경합이 발생한다. 여기에 Supabase Transaction Pooler의 `PostgresSaver` 오류, LangGraph+임베딩의 Render 512MB OOM, 랩실 Qwen 장애 시 자유 텍스트 해시 미스까지 겹치면 현장 시연이 멈춘다. 비동기 웹훅+per-user 직렬화+결정론 강등 폴백+메모리/임베딩 사전 검증이 필수다.
3. **우즈벡어 의미 왜곡(b)과 자유 텍스트 입력을 통한 민감정보·법적 경계 침범**
   `6개월 이상 → 6 oydan ko'p` 같은 조건 왜곡은 단순 숫자 정규식으로 막히지 않고, 자유 텍스트 대화를 여는 순간 사용자가 여권번호·전화번호를 입력하거나(원칙 3·`REQ-050-11` 충돌) 한국 체류·노동 상담([intent.md](file:///C:/Users/guszh/uz_agents/docs/intent.md#L37), `v4` ЗРУ-501 제13조)으로 대화가 흐를 수 있다. 결정론 카드 분리 + 입력 PII 마스킹 + 한국 체류/알선 거절 eval로 구조적 방벽을 쳐야 한다.

---

## 네가 생각하는 우선순위

- **P0**
  - **문서·원칙 정합성 개정**(ADR-0006, 헌법 1·3·11, 000·030·050·060·070, 시연 시나리오): 기존 863개 테스트·CI 경계([test_forbidden_calls.py](file:///C:/Users/guszh/uz_agents/backend/tests/ci/test_forbidden_calls.py))를 깨지 않고 SDD 원칙(헌법 9)을 지킨다.
  - **프레임워크 독립 도구 레지스트리**(비상태 공용 도구 + 서버 바인딩 사용자 도구, `simulate_eligibility` 포함): `Tool 권한 제어`와 멀티스텝 시뮬레이션·향후 MCP 재사용의 공통 뼈대다.
  - **Eval Harness**(Tier 1 Golden ~60건 + Tier 2 오라클 매트릭스, `recorded` 회귀 + `live` 베이스라인 JSON): 공고 **6/6** 필수 요건이자 v0→가드레일→튜닝 개선을 숫자로 증명한다.
  - **LangGraph 대화 에이전트**(`input_guard → agent ⇄ tools → output_guard → respond`) + **비동기 웹훅·Web Playground API**(`POST /agent/chat`): 공고 최다 프레임워크(LangGraph)와 면접관 즉시 체험 경로를 동시에 확보한다.
  - **결정론 카드 렌더러(`ko`/`uz`/`en`) + 하이브리드 가드레일(PII 마스킹·grounding·비알선·`uz` 라틴·`BusinessClock`·출처/시연 표기) + 경량 Trace·강등 폴백**: (a)/(b) 결함, 개인정보 경계(`REQ-050-11`), 시연 안정성(원칙 10)을 한 번에 닫는다.
- **P1**
  - **Scoped Hybrid RAG**(`pgvector` + 키워드 RRF, `kind=info` 공식 공지 + EPS/SPAS 공식 FAQ, 임베딩 런타임 사전 검증): 공고 **5/6** 핵심 요건을 도메인 억지 없이 채우고 현재 버려지는 `info` 공지를 살린다.
  - **FastMCP 서버 + MCP 클라이언트 통합 검증 테스트**: 공고 4건(딥오토 "MCP Tool 통합 및 검증")과 원칙 7(SSOT)을 적은 비용으로 증명한다.
  - **`010` 검증 피드백 기반 bounded 재추출 루프**(최대 1~2회, 최종 `held`는 코드 고정): 이우소프트 "Structured Output 검증·재시도"의 실전 사례가 되며 기존 `AC-050-5`를 보존한다.
  - **Langfuse 선택 콜백(dev/eval 전용) + 샘플링/thinking-mode 비교 실험 리포트**: 관측 생태계 경험과 데이터 기반 소형 LLM(Qwen) 튜닝 역량을 수치로 남긴다.
- **P2**
  - **LLM-as-Judge**(우즈벡어 자연스러움·조건 의미 보존 자동 평가): 규칙 엔진 오라클이 못 잡는 언어 품질 평가로 확장하되 비용·신뢰성 검증 뒤 붙인다.
  - **별도 URL 정정 공지 연결 도구 및 텔레그램 인라인 버튼 HITL 프로필 수정(`interrupt()`)**: 실제 운영 공지와 사용자 데이터가 늘어난 뒤 도입해야 억지가 아니다.
  - **멀티 에이전트**(비채택 유지): 현재 문제 규모에서는 과설계이며, ADR-0006에 비채택 근거를 남기는 편이 면접 설득력이 높다.
