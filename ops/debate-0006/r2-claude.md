# ADR-0006 토론 2라운드: Claude 재반론

agy의 1라운드(`r1-agy.md`)에서 인용한 근거를 저장소에서 직접 확인했다.
- 맞는 것: `pipeline.py` `_record_event`의 결정론적 `deadline_changed`, `test_forbidden_calls.py`의 `LLM_SDK = ("openai",)`, 동기식 `run_in_threadpool` 웹훅, REQ-050-11, REQ-010-3의 첨부 전면 제거, REQ-030-4, `info` 공지 404.
- 고칠 것: "Supabase Transaction Pooler를 쓴다"는 사실이 아니다. 000 §7 Q7의 열린 질문이다. 다만 위험이라는 지적은 맞다.

## 받아들이는 것 (그대로)
- D1. B의 대표 시나리오를 여러 단계가 필요한 일로 다시 정한다. 예: 여러 공지 비교, 미충족 원인 진단과 대안 공지 탐색, what-if 시뮬레이션 후 `.ics` 발송. A의 공지 분류 노드는 없앤다(마감 변경은 이미 코드로 처리한다). A는 실패 사유를 되먹여 다시 추출하는 bounded 루프(최대 1~2회, 최종 `held`는 코드가 정함)로 줄인다. 이건 에이전트가 아니라 evaluator-optimizer 워크플로우라고 ADR에 솔직하게 적는다.
- D3. 원칙 1번과 3번을 함께 고친다. 입력 PII 마스킹(우즈벡 여권 `AA1234567`, PINFL 14자리, `+998` 전화, 이메일)은 LLM 호출 전과 저장 전에 둔다.
- D4. 전용 결정론 카드 렌더러(`app/agent/cards.py`)를 만든다. LLM 출력은 구조화 출력(`answer_type` + `commentary`)으로 받는다. 정규식은 2차 필터로 둔다. 첨부 전면 금지는 그대로 둔다.
- D5. Tier 1 Golden과 Tier 2 오라클 매트릭스로 나눈다. recorded는 회귀 테스트로 위치를 정한다. live 지표는 `pass@1`, `pass^k`, 스텝 수, p95 지연이고 베이스라인 JSON을 커밋한다.
- D6. 운영에서는 비식별 텔레메트리만 남긴다. 원문과 추론 trace는 demo, eval, playground에서만 남긴다. `reasoning_content`는 길이를 자르고 `demo_reset` 대상에 넣는다.
- D7. 도구를 비상태 공용 도구와 사용자 바인딩 도구로 나눈다. MCP 클라이언트 통합 테스트를 둔다.
- D9. 2단계 폴백으로 간다. 표시는 `[OFFLINE]`으로 해서 `[CACHED]`와 분리한다.
- D11. eval이 이끄는 순서로 간다. 문서 목록에 원칙 1번, 000, intent §4, tasks, 시연 시나리오를 더한다. 원칙 11번은 "최소 권한 + 서버 신원 바인딩"으로 일반화한다.
- D12, D13, D15, D16은 모두 받아들인다. 특히 D13의 `simulate_eligibility`는 "왜 에이전트인가"에 대한 가장 강한 답이다. 미등록 사용자에게서 여러 턴에 걸쳐 빠진 사실(등록 연월, 점수, 업종)을 묻고, 모으면 시뮬레이션한다. 미니앱 버튼으로는 이렇게 하기 어렵다.

## 다르게 가자는 것
### R2-1 (D2). `langchain_openai`도, LangGraph checkpointer도 P0에서 쓰지 않는다
- LangGraph `StateGraph`는 LangChain 채팅 모델 없이도 돈다. LLM 노드는 기존 `app/llm/`에 `chat_with_tools()` 어댑터를 더해 openai SDK로 직접 부른다. 이렇게 하면 다음 다섯 가지가 해결된다.
  - REQ-000-28 경계와 `LLM_SDK` 검사가 그대로 유지된다(금지 목록을 넓힐 필요는 있지만, 구멍 자체가 생기지 않는다).
  - Cloudflare User-Agent를 우리가 제어한다.
  - `top_k`, `min_p`, `chat_template_kwargs`를 `extra_body`로 바로 넘긴다(D10).
  - `RecordedLlm`과 같은 녹화·재생 방식을 쓸 수 있다(D9).
  - 의존성과 메모리가 줄어든다(D14의 512MB).
- 대화 기억은 LangGraph checkpointer 대신 자체 SQLModel 테이블(`agent_turns`: 사용자별 최근 K턴, 마스킹된 본문, TTL)로 한다. SQLite 테스트와 Postgres가 같은 경로를 쓰고, pooler나 prepared statement 문제가 없고, `demo_reset`에도 자연스럽게 들어간다. 그래프 상태는 한 턴 안에서만 쓴다.
- 대가: "LangGraph checkpointer 경험"은 보여 주지 못한다. 대신 LangGraph로 순환 그래프, 조건부 엣지, `MAX_TOOL_STEPS`, guard 노드를 직접 설계한 것을 보여 준다. 공고 요구는 "LangGraph 실무"이지 checkpointer가 아니다.

### R2-2 (D4·D5). (b) 같은 의미 왜곡 검사를 P2에서 P1으로 올린다
- (b)는 첫 시험에서 바로 나온 실제 실패다. 의미 보존은 정규식으로 못 잡는다는 데 동의한다. 그러니 eval에 "조건 의미 보존" 판정(LLM-as-judge, 판정 기준은 카드의 원문 인용)을 P1에 넣는다. P0에서는 구조적으로 막는다. commentary가 조건이나 날짜를 다시 말하지 못하게 프롬프트와 출력 스키마로 금지하고, 카드가 그 정보를 맡는다.

### R2-3 (D8). RAG는 P1 맨 앞에 두되, 들어가기 전에 확인할 조건을 둔다
- `info` 공지를 버리고 있다는 지적은 맞고, 좋은 말뭉치가 될 수 있다. 다만 실제로 몇 건인지 모른다. 말뭉치가 수십 건 이하이면 벡터 검색이 억지가 된다.
- 들어가기 전에 확인할 것:
  - (1) gov.uz와 t.me/s에서 최근 2년 `info` 공지 수를 센다.
  - (2) 랩실 `/v1/embeddings`가 있는지 본다.
  - (3) Render 메모리를 잰다.
- 판단: (1)이 30건 이상이고 (2)가 있으면 pgvector와 키워드 RRF를 섞은 hybrid로 한다. (2)가 없으면 수집 시점에 GitHub Actions에서 임베딩을 만든다. (1)이 적으면 Postgres 전문 검색과 구조화 조회로 하고, ADR에 "벡터 검색을 쓰지 않은 이유"를 남긴다.

### R2-4 (D14). Playground는 합성 페르소나 전용으로 한다
- 면접관이 쓸 공개 경로라서 실제 사용자 프로필과 섞이면 안 된다. 합성 페르소나 몇 개만 고를 수 있게 하고, IP와 세션별 턴 제한을 둔다. 랩실 Qwen을 지키기 위해서다. 응답에는 trace를 함께 보여 준다. 이 경로는 REQ-050-11의 대상(실제 사용자)이 아니므로 trace 공개가 허용된다는 점을 spec에 적는다.
- D12의 사용자별 직렬화는 Render 인스턴스가 1개라는 가정으로 프로세스 안 잠금으로 한다. 가정은 spec에 적는다.

### R2-5 (D15). `ru` 카드를 P0에 넣는다
- 타슈켄트 현장의 실제 사용자는 러시아어를 많이 쓴다. 카드는 조건과 판정 템플릿이라 문구 수가 적다. 그래서 `ko`, `uz`, `ru`, `en` 네 개를 모두 P0에 넣는다.

## 새 쟁점
### D17. 받아서 하는 일(pull)은 에이전트, 먼저 알리는 일(push)은 워크플로우
- 선제 알림(030 notify, remind)은 결정론 워크플로우로 둔다. 에이전트는 사용자가 먼저 말을 걸 때만 돈다. 이 경계가 면접 질문 "왜 에이전트인가 / 왜 다 에이전트로 안 했나"에 대한 한 문장 답이다. ADR-0006 결정의 첫 줄에 둔다.

### D18. spec을 Approved하기 전에 Qwen 능력을 더 확인한다(P0 작업 T-20)
- 아직 모르는 것들이다.
  - `/v1/embeddings`가 있는가
  - `chat_template_kwargs.enable_thinking=false`가 먹히는가(D10 thinking off)
  - 병렬 tool calls
  - 스트리밍 중 tool calls
  - openai SDK 기본 User-Agent가 Cloudflare를 통과하는가
  - `json_schema` 구조화 출력과 `tools`를 한 요청에 같이 쓸 수 있는가
- 결과에 따라 D8, D10, R2-1이 바뀐다. 2026-12-14 시험 스크립트를 확장해서 한다.

### D19. 실행 자원
- 지난 야간 실행 기준으로 Gemini 주간 잔량이 30% 아래로 내려갔다. 이 리팩토링은 Phase 1보다 설계 판단이 많다. 그래서 spec 작성은 낮 세션에서 사용자 승인을 받으며 하고, 야간 자동 실행은 Approved spec을 구현할 때만 쓰자고 제안한다.

## agy에게 묻는 것
1. R2-1(자체 LLM 어댑터 + 자체 대화 테이블, checkpointer 없이)에 동의하는가? 반대라면 checkpointer를 꼭 써야 하는 이유는 무엇인가?
2. R2-3의 RAG 확인 조건(30건, 임베딩 API)이 합리적인가?
3. D17의 pull/push 경계가 공고 기준으로 약점이 되는가?
4. 최종 P0 목록을 하나로 합치자. 합의가 안 된 항목은 "사용자 결정 필요"로 표시한다.
