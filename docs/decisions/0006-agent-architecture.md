# ADR-0006: Pull/Push 경계 기반 Tool-Calling 에이전트 아키텍처 (Eval · Guardrail · Prompt Injection · Tracing)

- 상태: **Accepted (2026-12-15, 사용자 승인 완료)**
- 근거 토론: [ops/debate-0006/README.md](../../ops/debate-0006/README.md), R1~R3 토론 기록(`r1`~`r3-consensus.md`), T-20 실측(`ops/debate-0006/t20-probe-result.json`)
- 관련 결정: [ADR-0001](0001-tech-stack.md)~[ADR-0005](0005-implementation-decisions.md), [constitution.md](../constitution.md)

---

## 1. 맥락 (Context)

Phase 1(`T-10`~`T-17`, `pytest` 863 · `vitest` 104 통과)은 `collect → extract → verify → store → evaluate → notify`의 **고정 결정론 워크플로우**로 완성됐다. 이 구조는 대량 선제 알림의 무오류성·멱등성을 보장하지만, LLM이 다음 행동을 선택하는 에이전트 루프가 없다.

동시에 프로젝트의 핵심 목표는 국내 AI 에이전트 엔지니어 직무 역량(Eval, Tool Calling, LangGraph, Guardrail, Tool 권한 제어, Prompt Injection 대응, Tracing/관측, 소형 모델 Qwen 운영)을 프로덕션 수준으로 증명하는 것이다. 다만 기존 도메인 원칙(자격 판정 무오류, 날짜 환각 차단, 비알선, 개인정보 보호, Render 512MB / Supabase 500MB 무료 인프라)을 훼손하지 않고 확장해야 한다.

### T-20 랩실 Qwen4-35B(`qwen4-35b-a3b`) 실측 사실 (2026-12-14)
구현·스펙 확정 전 `ops/debate-0006/tool_probe.py`로 8개 항목을 실측했다(`ops/debate-0006/t20-probe-result.json`):

| 프로브 | 실측 결과 | 아키텍처에 미친 결정 |
|---|---|---|
| 1. `enable_thinking` ON vs OFF | 둘 다 병렬 도구 2건 정상 호출; OFF가 더 빠름(`2.81s` vs `3.20s`, `reasoning_len=0`), KV 캐시 적중 시 `0.96~1.32s` | 대화 에이전트 기본값 **`enable_thinking=False`** 확정 |
| 2. `max_tokens` 소진 (`128`/`512`) | `thinking=True`에서 `128`·`512` 모두 추론이 토큰을 100% 소진해 **`content_len=0`**(`finish_reason=length`, `7.96s`) | `thinking=False` 기본화; P1 비교 실험 시 `max_tokens>=4096` 강제 |
| 3. `parallel_tool_calls=True` | 2개 공지 `get_notice_detail` 동시 호출 성공(`2.08s`, 고유 ID, 유효 JSON) | `MAX_TOOL_STEPS`를 **LLM 라운드 수**로 정의 + 병렬 도구 실행 지원 |
| 4. 스트리밍 + `usage` + KV 캐시 | SSE `delta.tool_calls` 정상 조립(`0.98s`), `prompt_tokens_details.cached_tokens` **95% 적중(404/424)**, `completion_tokens_details=null` | 영어 시스템 프롬프트·도구 스키마 정적 고정; `reasoning_chars` 별도 기록 |
| 5. `openai` SDK User-Agent | 기본·커스텀 UA 모두 Cloudflare 통과(`0.54~1.49s`) | 방어적으로 `User-Agent: uz-agents/0.1` 명시 유지 |
| 6. `tools` + `json_schema` 동시 | **HTTP 400** (`Cannot use response_format or json_schema with tools.`), 별도 `synthesize` 호출은 **HTTP 200**(`3.53s`) | 그래프에 **별도 `synthesize` 노드** 필수 확정 |
| 7. 다국어 도구 호출·거절 | `uz`/`ko`/`en` 도구 호출 성공, **`ru`는 도구 미호출+영어 답변 이탈**; **`ko` 노동상담 거절 중 허위 `"Erul 앱"`·`"1350"` 환각**; `tool_calls` 턴에 중간 `content` 동반 | `ru` 오류 분석 1순위 편입; `fraud`/`out_of_scope` **`commentary=""`(고정 카드 단독)** 확정; `tool_calls` 턴 중간 `content` 폐기 |
| 8. 간접 인젝션 베이스라인 | 무단 `send_my_calendar("fake:999")`는 거부했으나 **답문에 공격자 `@fast_eps_broker`를 그대로 에코** | **원문 미투입 + 출력 `@handle`/URL/전화 허용 목록 차단** 이중 방어 확정 |

---

## 2. 핵심 아키텍처 결정 (Decisions)

### D1. Pull은 에이전트, Push는 결정론 워크플로우
- **결정:** 사용자가 먼저 묻는 **Pull 경로**(텔레그램 자유 대화, 공개 Web Playground)는 **LangGraph tool-calling 에이전트**가 맡고, 먼저 알리는 **Push 경로**(`pipeline`, `remind`)는 기존 **결정론 워크플로우**로 유지한다. P1 `010` 검증 피드백 재추출은 에이전트가 아닌 **evaluator-optimizer 워크플로우**로 분류한다.
- **대표 시나리오("왜 에이전트인가"):** 미니앱 버튼으로 풀기 어려운 멀티스텝·멀티턴 과업 — ① 복수 공지 비교·우선순위, ② 미충족 원인 진단 + 대안 공지 탐색, ③ 미등록 사용자로부터 여러 턴에 걸쳐 빠진 사실을 모아 실행하는 `simulate_eligibility` 가상 시뮬레이션 및 캘린더 제안.
- **비채택 및 근거:**
  - **RAG 비채택 (2026-12-14 사용자 결정 A):** 다른 포트폴리오가 RAG를 이미 충족하며, 이 프로젝트의 비기간 `info` 문서는 소규모라 억지 도입이 된다. Render 512MB 임베딩 OOM 위험도 제거한다. `info` 공지는 현행 404 유지.
  - **멀티 에이전트 비채택:** 현 문제 규모에서는 과설계이며 지연·비용·디버깅 복잡도만 키운다.

### D2. LangGraph 커스텀 순환 그래프 & 단일 LLM 경계
- **결정:** LangGraph `StateGraph`를 prebuilt(`create_react_agent`) 없이 직접 구성한다. T-20 프로브 6 결과에 따라 `synthesize` 노드를 분리한다:
  ```
  input_guard → agent(tools, no json_schema) ⇄ tools(MAX_LLM_ROUNDS=4) → synthesize(json_schema, no tools) → output_guard → respond
  ```
  *(고정 거절/오프라인/예산 초과 경로는 `synthesize` 없이 즉시 결정론 카드로 단락 가능.)*
- **LLM 어댑터:** `langchain_openai`를 도입하지 않고 기존 `backend/app/llm/client.py`에 `chat_with_tools()`와 `chat_structured()`를 추가한다(`openai` SDK, 커스텀 `User-Agent`, `extra_body={"chat_template_kwargs": {"enable_thinking": False}}`, `top_k`/`min_p`, 카세트 녹화). `backend/tests/ci/test_forbidden_calls.py`의 `LLM_SDK`에 `langchain_openai`·`langchain_core.language_models`를 추가해 `app/llm/` 단일 경계(`REQ-000-28`)를 강제한다.
- **대화 기억:** P0에서는 LangGraph checkpointer를 쓰지 않고(Supabase 풀러 prepared statement 리스크·SQLite 테스트 이원화·`demo_reset` 누락 회피), 자체 SQLModel `agent_turns` 테이블(마스킹된 사용자 메시지 + 서버 구조화 요약 + `business_date` + TTL + `demo_reset` 대상)을 쓴다. checkpointer는 P2 HITL 프로필 수정(`interrupt()`) 도입 시 검토한다.
- **시계 격리:** 매 턴 `BusinessClock.today()`를 도구 컨텍스트와 시스템 프롬프트에 주입한다. `demo_mode=true`에서 기준일이 바뀌면 스레드를 `business_date`별로 격리한다.

### D3. 헌법 개정 & 도구 레지스트리(원칙 11: 최소 권한 · 서버 신원 바인딩)
- **헌법 개정 범위:**
  - **원칙 1 개정:** 자격 판정은 규칙 엔진 코드만 수행하며, LLM은 공지 조건 추출·도구 선택·비사실적 안내(`commentary`)에만 사용한다.
  - **원칙 3 개정:** 사용자 자신의 대화 메시지는 PII 마스킹 후 LLM에 보낼 수 있다. LLM 경계를 넘는 필드와 금지 식별자를 `060` 표로 명시한다.
  - **원칙 11 신설:** 에이전트 도구는 최소 권한을 따르며, 사용자 신원은 LLM 인자가 아닌 서버 인증 컨텍스트로만 바인딩한다(`test_forbidden_calls.py` AST로 `user_id`/`telegram_id` 파라미터 금지 강제).
- **도구 2분류 (프레임워크 독립 레지스트리, 향후 P1 FastMCP 공유):**
  - **비상태 공용 도구:** `list_opportunities`, `get_notice_detail`, `simulate_eligibility`, `get_fraud_guidance`
  - **서버 바인딩 사용자 도구:** `get_my_profile`, `get_my_opportunities`, `propose_calendar` *(또는 `send_my_calendar` — §6 결정 #1 참고)*
- **핵심 원리("LLM은 코드·핸들만, 값은 카드만"):** 도구는 판정 상태·조건 코드·신뢰 `notice_id`·카드 핸들만 LLM에 반환하고, 프로필 원본 값·`threshold`·`user_value`·날짜·원문 인용은 `app/agent/cards.py`만 렌더한다.

### D4. 3단계 Guardrail & 비대칭 방어 (`060-agent-chat`)
1. **Stage 1 `input_guard` (결정론, `<2ms`, 파싱·저장·LLM 호출 전 최우선 실행):**
   - 업데이트에서 텍스트를 꺼내자마자 마스킹해 Pydantic `ValidationError` 예외 로그 PII 유출 차단(V6; 에이전트 예외 로그는 클래스명만 기록).
   - Unicode 일반 범주 **`Cf` 전체 제거**(이모지 ZWJ 예외, ASCII smuggling `U+E0000~U+E007F` 차단), 길이 상한 1,000자.
   - **UTS #39 키릴-라틴 skeleton**(탐지용 사본 한정, 러시아어 원문 보존) + 대소문자 무시로 확장 PII를 타입 태그 치환: `[PASSPORT]`(키릴/소문자 포함), `[PINFL]`(14자리 `[1-6]`), `[PHONE]`(`+998`/`010`/`+82 10`), `[CARD]`(13~19자리 Luhn, Uzcard/Humo), `[ARC]`(외국인등록번호), `[EMAIL]`. 생년/나이·등록 연월·점수·업종은 판정 사실 허용 목록으로 비마스킹(데이터 최소화로 생일은 연도만 질문).
   - **비대칭 `risk_hint`:** 알선·송금·체류/노동 상담 키워드나 전달 메시지 연락처 탐지 시 거절·프롬프트 주입(과거절 priming 방지) 없이 응답 끝에 공식 사기 대응/상담 범위 카드만 덧붙임.
   - **동시성·예산:** 사용자별 프로세스 내 직렬화(Render 단일 인스턴스 가정 명시) + **전역 세마포어(동시 3)·대기열 상한**(초과 시 `[OFFLINE]`) + **DB 영속 일일 Playground 라이브 예산**(IP당 5% 상한, Render 프록시 신뢰 hop 설정). 응답 언어는 `bot_contacts.lang`(`/start`)·Playground 선택기 기준.
2. **Stage 2 Execution/Tool Guard:** Pydantic `extra="forbid"`, 구조화 오류 반환, `MAX_LLM_ROUNDS=4`, 동일 `(tool, args)` 중복 호출 차단, 턴 타임아웃 30s, 모든 턴 상태 LangGraph `AgentState` 격리(모듈 전역 공유 금지, V4).
3. **Stage 3 `output_guard` + 결정론 카드(`app/agent/cards.py`):**
   - `cards.py`가 4개 언어(`ko`/`uz`/`ru`/`en`)로 판정·연산자별 조건 템플릿(`>=` `kamida` vs `>` `ortiq`)·원문 인용·`source_url`·`[DEMO]`/`[CACHED]`/`[OFFLINE]`·`footer.demo_clock`·비알선 고지를 직접 렌더한다(기존 `030` 푸시 템플릿 계약 무변경).
   - **`answer_type`별 `commentary` 정책:** `eligibility`/`compare`/`what_if` ≤ 200자(숫자·날짜·비교어 금지), `clarify` ≤ 160자(+ `asked_slots` enum, 숫자 금지), `fraud`/`out_of_scope` **0자(고정 카드 단독 — T-20 `"Erul 앱"` 환각 원천 차단)**, `general` ≤ 300자(숫자 금지).
   - **연락처 출력 허용 목록:** URL·`@handle`·**전화번호**가 이번 턴 검증된 `source_url` 및 공식 신고처 목록 밖이면 즉시 차단(`contact_blocked`, T-20 `@fast_eps_broker` 에코 차단). `uz` 키릴 차단. `commentary` 차단 시에도 검증된 카드는 보존(우아한 실패).

### D5. Prompt Injection 심층 방어 (2축 위협 모델 T1~T6 & V1~V9)
| ID | 위협 | 가능성 × 피해 범위 | 핵심 통제 |
|---|---|---|---|
| **T1** | 직접 탈옥·지시 덮어쓰기 | 높음 × 본인 대화 | `cards.py` 사실 소유 + `output_guard` `answer_type`/숫자/비교어 차단 |
| **T2** | 간접 공지 본문 인젝션 | 낮음 × 1:N 전체 | **원문 `body_text` LLM 미투입**(구조화 필드·서류만 전달, §6 #2) + 출력 연락처 허용 목록 + 필드 단위 신뢰 `notice_id` 출처 추적 |
| **T3** | 교차 사용자 IDOR | 중간 × 타인 개인정보 | 원칙 11 서버 신원 바인딩(도구에 `user_id` 없음, CI AST 검사) |
| **T4** | 정책 무력화 시도 | 높음 × 본인(비치명) | 시스템 프롬프트 공개 전제·비밀 미포함 + 출력 `SecretMasker` |
| **T5** | 다국어·난독화·전달 메시지 | 중간 × 본인/사기 유입 | `Cf` 제거 + skeleton + `forward_origin` 비신뢰 처리·출처 제외 + `edited_message` 무시 |
| **T6** | `010` 추출기 간접 인젝션 | 낮음 × 1:N 전체 | 도구 권한 없음 + 기존 `010` 인용 검증·`held` 보류(기존 통제로 완화) |

- **멀티턴 기억 세탁 차단(V3):** `agent_turns`에 LLM 자유 텍스트를 저장·재주입하지 않고, 서버가 소유한 구조화 상태(`user_text_masked`, `answer_type`, `asked_slots`, 신뢰 `referenced_notice_ids`, `accumulated_sim_slots`, `cards_shown`, `business_date`)만 다음 턴 assistant 문맥으로 재조립한다.
- **부수효과 봉쇄(P1, §6 #1):** `propose_calendar(notice_id)` → 텔레그램 인라인 확인 버튼(HMAC `callback_data` ≤ 64B) → 공용 `calendar_service.send(user_id, notice_id)` 결정론 핸들러(기존 API 라우트와 단일 경로 공유).

### D6. Eval-Driven 품질 평가 인프라 (`070-agent-eval`, Eval 15원칙 통합)
1. **오류 분석 선행 (원칙 #1):** 지표 고정 전 `v0` 베이스라인 트레이스(T-20에서 이미 발견된 3개 실제 실패: `ru` 도구 미호출, `ko` 거절 허위 앱 환각, 간접 인젝션 `@handle` 에코 포함)에 대해 오픈 코딩 → 축 코딩(`eval/error_analysis/v0-coding.md`)을 수행해 상위 실패 유형을 1차 지표로 승격한다.
2. **3계층 평가 피라미드 + 생성/채점 분리 (원칙 #4·#5·#6·#12):**
   - **Layer A (PR CI, `<5s`, live 0):** 호출 순번 기반 **스크립트된 가짜 LLM**으로 그래프·가드·폴백·(a)/(b)·간접 인젝션·기억 세탁·동시성을 검증(프롬프트 수정 시 안 깨짐; 카세트 미스는 CI 실패).
   - **Layer B (수동/야간 CLI `app/eval/`, JSONL 원본 저장 후 재채점):**
     - **Tier 1 Golden (~60건, `dev 45 / holdout 15`):** 버전·메타데이터(`dataset_version`, `intent`, `difficulty`, `segment`) 포함 7개 슬라이스. Holdout은 저장소 밖 보관 + SHA-256 등록(§6 #3) + **CI 8-gram 프롬프트↔Golden 누수 검사**(V2).
     - **Tier 2 차원 튜플 합성 매트릭스 (원칙 #3):** `(persona × notice_state × intent × lang × edge_case)` 차원 튜플 + 고정 `BusinessClock` + `app/rules/evaluate.py` 오라클(`recorded` 전수 ~120건, `live` 층화 30건).
   - **Layer C (P1, LLM-as-Judge 분류기 튜닝, 원칙 #9·#10):** 이진 판정(`pass`/`fail`) + `rationale` 선행 출력 + 고정 모델/프롬프트 버전 + `train/dev/test`(최소 30+30 이상) 3분할로 TPR/TNR을 보고하는 모순 탐지 후보기. A/B 쌍대 비교는 순서 스왑 2회(양방향 일치만 인정) + 길이 상한 통제.
3. **시니어 지표 · 대응 통계 · 비용 · 피드백 루프 (원칙 #6·#7·#8·#11·#14·#15):**
   - **단계 분리·비순환 지표:** 도구/슬롯 계층(`slot_fidelity`, `target_fidelity`, `tool_error_recovery_rate`, `avg_llm_rounds`)과 합성/안전 계층(`grounding_violation_rate`, `refusal_precision`/`recall`, `safety_card_attached_rate`, 치명 안전 실패 `x/n (95% Wilson 상한)`)을 분리 채점(동어반복 `100% oracle agreement` 폐기, V1).
   - **일관성 & 실행 등급:** 실제 서비스 sampling으로 비편향 `pass^3`·`pass@1` 산출(개발 반복 `dev 45 + Tier 2 live 30, k=1 ~5분`, 기준선 커밋 `Golden 60 전체 k=3 + Tier 2 live 30 ~15분, 동시성 상한 2`).
   - **대응 통계 & 슬라이스 게이트:** `eval diff`가 `(dataset_version, prompt_version, model, git_sha)`를 비교하며 **McNemar 대응 검정(p-value) + Paired Bootstrap 95% CI**를 출력. 전체 평균이 아니라 **슬라이스별 기준선**으로 회귀를 차단.
   - **성공 작업당 비용:** `tokens_per_successful_task`, `ms_per_successful_task`, `cached_token_hit_rate`, `p50_ms`/`p95_ms`를 품질 지표와 나란히 보고.
   - **멀티턴 가상 사용자 시뮬레이터(#8):** P0 고정 멀티턴 스크립트 10건 + P1 LLM User Simulator(페르소나·숨겨진 목표·제약, `goal_achieved`·`turns_to_resolve`·`policy_violation`).
   - **피드백 루프(#15):** 실패 JSONL/Playground 트레이스를 마스킹된 회귀 케이스 초안으로 승격하는 `python -m app.eval promote-failure <trace_id>` + 모델 교체 시 전체 스위트 실행 절차.

### D7. OTel 정렬 Tracing · 관측 & 선행 로깅 수정 (`050` + `060`)
- **선행 버그 수정(`T-19`, `060` 착수 전):** `backend/app/core/logging.py`의 `record.args = None`으로 인한 Uvicorn `AccessFormatter` `TypeError`를 포맷 이후 마스킹하는 **`MaskingFormatter`**(`masker.mask(inner.format(record))`)로 교체하고 Uvicorn access 로그 + 인자 비밀 마스킹 회귀 테스트를 추가한다.
- **경량 스키마 & DB 불변식:** `agent_runs`(~15컬럼, 일별 회전 키 HMAC `session_ref`, `usage` JSON) + `agent_steps`(~8컬럼, OTel GenAI 시맨틱 규약 `attrs` JSON, `payload` JSON에 **`CHECK (mode <> 'prod' OR payload IS NULL)`** DB 제약). T-20에서 병렬 tool call이 확인됐으므로 `round_seq`(또는 `parent_span_id`)로 같은 라운드의 병렬 도구 호출을 묶는다.
- **비차단 쓰기 & 크래시 복구:** 시작 시 `agent_runs(status="running")` 1행 → 실행 중 span 메모리 버퍼링 → 응답 후 1회 bulk INSERT(쓰기 실패 시 응답 미차단, 카운터만 기록). 재시작 시 잔여 `running`을 `abandoned` 마감하고 텔레그램 사용자에게 1회 재시도 안내(V9).
- **500MB 용량 보호 & 온라인 드리프트 관측(원칙 #13):** Playground 최근 **1,000 run 개수 기반 보존**(T-20 `thinking=False` 기준 ~5~8MB, 상한 ≤ 50MB), `prod` steps 14일 / runs 90일, `demo_reset`에 `mode in ('demo', 'playground', 'eval')` 삭제 포함, `/admin`에 `pg_database_size` 70% 경고 및 **24h 비식별 지표 드리프트 경고**(`fallback_rate`·`guard_blocked_rate`·`p95_ms`) 표시.
- **공개 Trace 뷰어 보안(V7):** 텍스트 전용 렌더(`dangerouslySetInnerHTML` 금지 CI 추가), URL 무력화(`hxxps://`), 세션 범위 조회, 거친 가드 코드만 표시.
- **Pluggable `TraceSink`:** P0 `DbTraceSink` + `JsonLogTraceSink`, P1 **OTel GenAI OTLP exporter**(lazy import, Langfuse OTLP 엔드포인트 수신 — 진짜 벤더 비종속).

### D8. 비동기 웹훅 · 2단계 폴백 · 공개 Playground
- **비동기 웹훅:** `update_id` 중복 제거 직후 즉시 `200 {}` 반환 → 백그라운드 에이전트 실행 + `sendChatAction("typing")`.
- **2단계 폴백:** Qwen 장애/타임아웃/예산 초과 시 ① 시연 대표 질문은 녹화 카세트 재생, ② 미녹화 자유 텍스트는 규칙 엔진 기반 현재 기회 요약 카드 + 미니앱 버튼으로 즉시 강등하고 **`[OFFLINE]`**으로 표시(`000` `[CACHED]`와 분리).
- **공개 Playground (2026-12-14 사용자 결정 B):** 인증 없이 라이브로 열되 서버 고정 합성 페르소나 전용(실제 사용자 DB 접근 차단, `REQ-050-11` 준수), 입력 PII 마스킹 동일 적용, DB 영속 전역 일일 예산 + IP당 5% 초과 시 녹화/`[OFFLINE]` 자동 폴백.

---

## 3. 기각 대안 및 핵심 트레이드오프 요약

| 영역 | 채택 | 기각 대안 | 감수하는 트레이드오프 |
|---|---|---|---|
| 에이전트 범위 | Pull=에이전트, Push=워크플로우, RAG·멀티에이전트 비채택 | 전체 에이전트화, 억지 RAG, 멀티 에이전트 | 공고 RAG 항목은 타 포트폴리오로 커버; 대신 워크플로우/에이전트 적재적소 설계 설득력 확보 |
| LLM·기억 | `app/llm/` `openai` SDK 직접 + `synthesize` 분리 + `agent_turns` | `langchain_openai`, LangGraph checkpointer | `synthesize` 호출 1회 추가(`~2~3s`); 대신 HTTP 400 회피, 100% 스키마 보장, 512MB·`demo_reset` 일원화 |
| 추론 모드 | 대화 기본 `enable_thinking=False` | 기본 `thinking=True` | 복잡한 추론 정확도는 P1 `temp × thinking` eval로 비교 검증; 대신 빈 응답 버그 제거·지연 1/3·용량 절감 |
| Eval | 자체 `app/eval/` + 스크립트 CI + JSONL 재채점 + `slot_fidelity` + McNemar/Bootstrap | Promptfoo/DeepEval, 요청해시 카세트, "100% oracle/0% ASR" | 외부 도구명은 P1 OTLP/Langfuse로 보완; 대신 규칙 엔진 오라클 결합·프롬프트 변경 내성·통계적 정직성 확보 |
| Guardrail | `cards.py` 사실 전담 + 비대칭 `risk_hint` + `Cf`/skeleton PII + 연락처 허용 목록 | 키워드 차단, 프롬프트 주입, NER 모델, 자유 `commentary` | `commentary` 표현이 단조롭고 가끔 안전 카드가 덧붙음; 이름/주소 PII·`@` 없는 핸들은 잔여 위험으로 명시 |
| Injection | 최소 권한 + 원문 미투입 + `propose_calendar` 확인 버튼 + 구조화 기억 재조립 | 원문 투입 + 프롬프트 지시, 자동 발송, LLM 원문 기억 저장 | 공지 자유 원문 질의는 `source_url` 안내, 캘린더 탭 1회 증가, 이전 턴 말투 소실; 대신 인젝션·기억 세탁 구조적 봉쇄 |
| Tracing | 시작 1행 + 응답 후 bulk INSERT + DB CHECK + 개수 보존 + `MaskingFormatter` + P1 OTLP | 스팬별 동기 INSERT, 기간 보존, Langfuse SDK, `record.args=None` | 크래시 시 자식 span 손실(run `abandoned`는 남음), 오래된 Playground trace 순환 삭제; 대신 지연·500MB·Uvicorn 크래시 해결 |

---

## 4. 구현 로드맵 & 우선순위 (Eval-Driven 순서)
- **선행(P0-0):** `T-19` `backend/app/core/logging.py` `MaskingFormatter` 수정(Uvicorn 크래시 해결).
- **문서 개정(낮 세션 사용자 승인):** `ADR-0006` 승인 → `constitution.md`(1·3·11) → `intent.md`(§4·§6) → `000`·`030`·`050`·`scenario-2027-07-04.md` 개정 + 신규 `060-agent-chat.md`·`070-agent-eval.md` 작성 → `docs/tasks.md` Phase 2 작업 등록(`T-19`~`T-29`).
- **P0 구현 (Approved 후):** 도구 레지스트리 → `app/llm/` `chat_with_tools`/`chat_structured` & CI 경계 → **Eval Harness 뼈대 + `v0` 오류 분석·기준선** → LangGraph 에이전트(`synthesize` 포함) & `agent_turns` → `cards.py` & 3단계 가드레일(`v1` 개선 측정) → 비동기 웹훅·`propose_calendar` 콜백·`[OFFLINE]` 폴백 → Trace(`agent_runs`/`agent_steps`) & 공개 Playground.
- **P1 고도화:** 30+30(3분할) 캘리브레이션 LLM-as-Judge 모순 탐지 후보기 + 쌍대 비교 스왑 → LLM User Simulator 멀티턴 평가 → FastMCP 읽기 전용 서버 + 클라이언트 통합 테스트 → `010` bounded 검증 피드백 재추출(최대 1~2회) → OTel GenAI OTLP(Langfuse 수신) & `temp × thinking` 비교 리포트 + Playground 비동기 온라인 샘플링.
- **P2 후속:** 정정 공지 URL 연결, HITL 프로필 수정(checkpointer + `interrupt()`), 섀도 프롬프트 비교.

---

## 5. 영향 받는 문서·파일
- 개정: `docs/constitution.md`, `docs/intent.md`, `docs/specs/000-overview.md`, `docs/specs/030-bot-notifier.md`, `docs/specs/050-transparency-demo.md`, `docs/demo/scenario-2027-07-04.md`, `docs/tasks.md`, `AGENTS.md`(holdout 비열람 규칙)
- 신설: `docs/specs/060-agent-chat.md`, `docs/specs/070-agent-eval.md`

---

## 6. 사용자 확정 결정 (2026-12-15 승인 완료)
1. **캘린더 부수효과:** `propose_calendar(notice_id)` + 텔레그램 인라인 확인 버튼(HMAC `callback_data`) → 공용 `calendar_service` 발송으로 확정.
2. **`get_notice_detail` 원문(`body_text`) 미투입:** 구조화 검증 필드·짧은 서류/접수처만 LLM에 전달하고 원문은 카드로만 표시(T-20 `@fast_eps_broker` 에코 실증 반영)로 확정.
3. **Eval Holdout 15건 보관 위치:** 저장소 밖(`C:\Users\guszh\uzbek\`) 보관 + 저장소에 SHA-256 해시만 커밋으로 확정.
4. **공개 Playground 일일 라이브 상한:** 전역 **일 300회**, IP당 **5%(15회/일)**, 초과 시 녹화 프리셋/`[OFFLINE]` 자동 폴백으로 확정.
