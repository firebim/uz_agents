# 060: Pull 대화 에이전트·가드레일·프롬프트 인젝션 방어·Tracing·Playground

## 메타
| 항목 | 값 |
|---|---|
| ID | 060 |
| 상태 | Approved (2026-12-15) |
| Intent | [intent.md §4 범위 'Pull 대화 에이전트·Playground·Tracing'](../intent.md) |
| ADR | [ADR-0006](../decisions/0006-agent-architecture.md)(Pull/Push 경계, LangGraph, 3단계 가드레일, 인젝션 방어, OTel Trace, 결정 A·B) |
| 코드 SSOT | `backend/app/agent/`, `backend/app/schemas/agent.py`, `backend/app/api/agent.py`, `web/src/pages/playground/` (구현 후) |
| 의존 | 000(인증·Clock·비밀 마스킹·CORS), 010(검증된 공지 구조화 데이터), 020(순수 규칙 엔진), 030(웹훅·`calendar_service`·`bot_contacts`), 050(`demo_reset`·관리자 대시보드) |

## 1. 목적과 범위
- 목적: 사용자가 먼저 질문하는 **Pull 경로**(텔레그램 자유 대화, 공개 Web Playground)에서 멀티스텝 공지 비교, 미충족 원인 진단 + 대안 공지 탐색, 미등록 사용자의 멀티턴 슬롯 수집 + `simulate_eligibility` 가상 시뮬레이션, 캘린더 제안을 LangGraph tool-calling 에이전트로 수행한다. 동시에 3단계 가드레일, 프롬프트 인젝션 심층 방어, OTel 정렬 관측·트레이싱을 구조적으로 강제한다.
- 포함:
  - 프레임워크 독립 도구 레지스트리(비상태 공용 4종 + 서버 바인딩 3종) 및 `propose_calendar` 확인 버튼 콜백
  - `app/llm/client.py` 확장(`chat_with_tools`, `chat_structured`) 및 LangGraph `StateGraph` 순환 그래프(`input_guard → agent ⇄ tools → synthesize → output_guard → respond`)
  - 3단계 가드레일(PII skeleton 마스킹·`Cf` 제거·비대칭 `risk_hint`·연락처 허용 목록·`uz` 키릴 차단)과 결정론 4개 언어 카드 렌더러(`app/agent/cards.py`)
  - 구조화 대화 기억(`agent_turns`, 기억 세탁 차단), 비동기 웹훅·전역 세마포어·2단계 `[OFFLINE]` 폴백
  - OTel 정렬 트레이싱(`agent_runs`, `agent_steps`, DB CHECK 제약, 개수 기반 보존, 24h 드리프트 경고)과 공개 합성 페르소나 Playground(`/playground`, `POST /playground/chat`)
- 제외:
  - 선제 알림(push: `pipeline`, `remind` — 030 결정론 워크플로우 유지)
  - RAG(결정 A 비채택), 멀티 에이전트(비채택), 프로필 DB 암묵적 쓰기(P2 HITL `interrupt()`)
  - Eval 하네스·오류 분석·지표·레드팀 채점(070)

### 1.1 핵심 설계 원리 (ADR-0006 R3 확정)
- **LLM은 코드와 핸들만 보고, 값은 카드만 렌더한다:** 도구는 판정 상태·조건 코드·신뢰 `notice_id`·카드 핸들만 LLM에 반환하고, `threshold`·`user_value`·프로필 원본·날짜·연산자 비교식(`>=` vs `>`)·원문 인용은 `cards.py`만 렌더한다.
- **비대칭 가드:** 결정론 위험 신호(`risk_hint`)는 요청을 차단하거나 프롬프트에 주입하지 않고, 응답 끝에 공식 사기 대응/상담 범위 카드만 덧붙인다.
- **신뢰 필드 경계:** `get_notice_detail`은 공지 원문 `body_text`·HTML·긴 인용을 LLM에 보내지 않으며, `agent_turns`에는 LLM 자유 텍스트 `commentary`를 저장·재주입하지 않는다.

## 2. 동작 규칙
### 2.1 시스템 동작 (EARS)
**그래프 · LLM · 시계 · 기억**
- **REQ-060-1** THE SYSTEM SHALL LangGraph `StateGraph`를 `input_guard → agent ⇄ tools(MAX_LLM_ROUNDS=4) → synthesize → output_guard → respond`로 직접 구성한다(prebuilt `create_react_agent` 금지). T-20 실측에 따라 `agent` 노드(도구 호출, `response_format` 미사용)와 `synthesize` 노드(`response_format=json_schema`, `tools` 미사용)를 분리하고, `tool_calls` 턴의 중간 `content`는 폐기한다.
- **REQ-060-2** THE SYSTEM SHALL `app/llm/client.py`에 `chat_with_tools()`·`chat_structured()`를 두고 대화 기본값은 `enable_thinking=False`, 커스텀 `User-Agent`, `max_tokens` 상한(agent 1024, synthesize 512), 단일 호출 타임아웃 15초, 턴 전체 타임아웃 30초를 적용한다. `langchain_openai`·`langchain_core.language_models`는 금지한다(REQ-000-28).
- **REQ-060-3** THE SYSTEM SHALL 매 턴 시작 시 `BusinessClock.today()`를 도구 실행 컨텍스트와 영어 시스템 프롬프트에 주입하고, `demo_mode=true`에서는 `business_date`별로 대화 스레드를 격리한다. 모든 턴 상태는 LangGraph `AgentState`에만 둔다(모듈 전역 공유 금지).
- **REQ-060-4** THE SYSTEM SHALL LangGraph checkpointer 대신 `agent_turns` 테이블에 `user_text_masked`, `answer_type`, `asked_slots`(enum), `referenced_notice_ids`(신뢰 PK만), `accumulated_sim_slots`, `cards_shown`, `business_date`, `clock_source`, `expires_at`(TTL 7일)만 저장한다. 시스템 시계의 대화와 시연 시계의 대화는 날짜가 같아도 `clock_source`로 갈라 서로 이어지지 않는다. 다음 턴 assistant 문맥은 서버가 구조화 상태 요약으로 재조립하며, LLM의 자유 텍스트 `commentary`는 절대 저장·재주입하지 않는다.

**도구 레지스트리 · 권한 · 부수효과**
- **REQ-060-5** THE SYSTEM SHALL 프레임워크 독립 도구 레지스트리를 ① 비상태 공용 도구(`list_opportunities`, `get_notice_detail`, `simulate_eligibility`, `get_fraud_guidance`)와 ② 서버 바인딩 사용자 도구(`get_my_profile`, `get_my_opportunities`, `propose_calendar`)로 분리한다. 사용자 도구는 스키마에 `user_id`·`telegram_id` 인자를 갖지 않으며(원칙 11, CI AST 검사), 암묵적 DB 쓰기를 하지 않는다.
- **REQ-060-6** THE SYSTEM SHALL 모든 도구 입력을 Pydantic `extra="forbid"`로 검증하고 오류 시 구조화 오류(`{"error": "invalid_arguments", ...}`)를 반환한다. 같은 턴에 동일한 `(tool_name, canonical_args)`를 재호출하면 실행하지 않고 `duplicate_call`을 반환하며, 병렬 `tool_calls`는 1 LLM 라운드로 세어 실행한다.
- **REQ-060-7** THE SYSTEM SHALL `get_notice_detail`이 검증된 구조화 필드(`notice_id`, `source_kind`, `source_url`, `published_on`, `open_on`, `deadline`, `phase`, `days_left`, `deadline_may_change`, `condition_types`, `title`, `documents`, `submit_where`, `notice_card` 핸들)만 LLM에 반환하고 `body_text`·HTML·`evidence_quote` 원문은 LLM에 보내지 않게 한다. 공지에서 온 글에는 상한을 둔다: `title` 280자(링크·핸들·전화번호를 지우고 자름), `documents` 항목당 120자·최대 15개, `submit_where` 160자. `documents` 항목과 `submit_where`는 상한을 넘거나 여러 줄이거나 연락처가 있으면 자르지 않고 통째로 뺀다. `get_my_profile`은 `filled_fields`와 `profile_card` 핸들만 반환한다.
- **REQ-060-8** WHEN 에이전트가 `propose_calendar(notice_id)`를 부르면 THE SYSTEM SHALL `allowed_notice_ids(turn)`(신뢰 PK 필드 + 비전달 사용자 입력 ID) 및 공지 존재·캘린더 가능 여부를 검증해 텔레그램 인라인 확인 버튼(`cal:{notice_id_short}:{hmac}`, ≤ 64바이트)을 생성하고, 사용자가 버튼을 눌러 `callback_query`가 오면 HMAC·`user_id` 일치 검증 후 공용 `calendar_service.send(user_id, notice_id)`(030)로 `.ics`를 발송한다. Playground에서는 미리보기 배지만 표시하고 실제 발송하지 않는다.

**3단계 Guardrail · 결정론 카드 · Prompt Injection 방어**
- **REQ-060-9** WHEN 사용자 입력이 들어오면 THE SYSTEM SHALL 파싱·저장·LLM 호출 전 최우선으로 ① 텍스트 추출 즉시 PII 마스킹(예외 로그 `input_value` 유출 방지; 에이전트 예외 로그는 클래스명만), ② Unicode 일반 범주 `Cf` 전체 제거(이모지 ZWJ 예외) + 길이 상한 1,000자, ③ 탐지용 사본에만 UTS #39 키릴-라틴 skeleton + 대소문자 무시를 적용한 DT-060-1~8 PII 치환(`[PASSPORT]`, `[PINFL]`, `[PHONE]`, `[CARD]`, `[ARC]`, `[EMAIL]`)을 수행한다. 생년/나이·등록 연월·점수·업종은 마스킹하지 않으며(판정 사실 허용 목록), 생일은 연도만 질문한다.
- **REQ-060-10** WHEN 입력 텍스트에 알선·송금·한국 체류/노동 상담 키워드(4개 언어 + 우즈벡 키릴)나 전달(`forward_origin`) 메시지의 연락처가 탐지되면 THE SYSTEM SHALL 요청을 차단하거나 시스템 프롬프트에 힌트를 주입하지 않고 `risk_hint` 플래그만 기록해 `cards.py`가 응답 끝에 공식 사기 대응/상담 범위 카드를 덧붙이게 한다.
- **REQ-060-11** WHEN `forward_origin`이 있는 텔레그램 메시지가 오면 THE SYSTEM SHALL 비신뢰 데이터(턴별 랜덤 nonce 구분자)로 감싸고 `allowed_notice_ids` 출처에서 제외한다. `edited_message`는 무시한다.
- **REQ-060-12** THE SYSTEM SHALL `app/agent/cards.py`가 판정 배지·연산자별 조건 템플릿(`>=` `kamida` vs `>` `ortiq`)·원문 인용·`source_url`·`[DEMO]`/`[CACHED]`/`[OFFLINE]`·`footer.demo_clock`·비알선 고지를 4개 언어(`ko`/`uz`/`ru`/`en`)로 직접 렌더링하게 한다(기존 030 푸시 템플릿 계약 무변경). 응답 언어는 텔레그램 `bot_contacts.lang`(`/start`) 또는 Playground 선택기를 따른다.
- **REQ-060-13** THE SYSTEM SHALL `output_guard`가 DT-060-13~20의 `answer_type`별 `commentary` 정책(길이 상한·숫자/날짜/비교어 금지·`fraud`/`out_of_scope` 0자 고정 카드 단독), 근거 도구 검증, `uz` 키릴 금지, URL·`@handle`·전화번호 출력 허용 목록(검증된 `source_url` + 공식 신고처), 출력 `SecretMasker`를 검사하게 한다. `commentary`가 차단돼도 생성된 검증 카드는 유지하고 중립 고정 안내문으로 대체한다.

**웹훅 · 동시성 · 예산 · 폴백 · Playground**
- **REQ-060-14** THE SYSTEM SHALL Render 단일 인스턴스 가정 아래 사용자별 프로세스 내 직렬화(`asyncio.Lock`, 유휴 키 정리), 전역 동시 실행 세마포어(기본 3)·대기열 상한(기본 10), 사용자 분당/일일 턴 제한을 적용한다. 혼잡·Qwen 장애·타임아웃·예산 초과 시 시연 대표 질문은 카세트 재생, 미녹화 자유 텍스트는 규칙 엔진 기반 현재 기회 요약 카드 + `[OFFLINE]`으로 즉시 강등한다.
  - 전달 보장: 웹훅은 200을 주기 전에 `agent_inflight`에 `running` 행을 업데이트 수신 기록과 같은 트랜잭션으로 남기고, 답이나 안내가 나가면 `done`으로 닫는다. 텔레그램이 확실히 받지 않은 전송(연결 실패·5xx)은 1·2·4초 뒤 다시 보낸다. 429는 030의 대기 규칙(DT-030-22)만 따르고, 도착 여부를 모르는 `unknown`은 다시 보내지 않는다. 끝내 못 보내면 `undelivered`로 두고 다음 시작 때 회수한다(§4).
  - 400처럼 같은 글을 다시 보내도 거절될 영구 실패는 재전송하지 않고, 질문을 다시 보내 달라는 4개 언어 고정 안내를 대신 보낸다.
- **REQ-060-15** WHEN 공개 `POST /playground/chat`이 불리면 THE SYSTEM SHALL 인증 없이 서버에 고정된 합성 페르소나(`D`, `E`, `H`, `unregistered`)만 허용하고 실제 사용자 DB에는 접근하지 않으며, 입력 PII 마스킹·신뢰 프록시 hop 기반 IP 제한(전역의 5% = 일 15회)·DB 영속 전역 일일 라이브 예산(기본 `PLAYGROUND_DAILY_LIMIT=300`)을 적용한다. 예산 초과 시 녹화 프리셋 또는 `[OFFLINE]`으로 폴백한다. 예산의 하루는 `BusinessClock`이 아니라 실제 타슈켄트 날짜(`RealClock`)다. 실제 비용을 막는 장치라서 시연 시계를 멈추거나 옮겨도 예산이 새로 생기거나 묶이지 않는다. DB가 답하지 않으면 라이브 호출을 허용하지 않는다.

**Tracing · 관측 · 용량 · 보안**
- **REQ-060-16** THE SYSTEM SHALL 턴 시작 시 `agent_runs(status="running")` 1행을 기록하고, 실행 중 `agent_steps` span은 메모리에 모았다가 응답 전송 뒤 1회 bulk INSERT한다(쓰기 실패 시 카운터만 기록하고 응답을 막지 않음). 프로세스 시작 시 잔여 `running` 행을 `abandoned`로 마감하고 텔레그램 사용자에게 1회 재시도 안내를 보낸다. `OTLP_ENDPOINT`(§3.5)가 있으면 끝난 턴을 OTLP/HTTP JSON으로도 내보낸다. 내보내기는 제한 큐와 별도 스레드로 해서 응답을 늦추거나 실패시키지 않고, 앱이 끝날 때 최대 4초 동안 남은 Trace를 `flush()`한다. `mode="prod"`에서는 코드·개수·`session_ref`만 보낸다.
- **REQ-060-17** THE SYSTEM SHALL `agent_runs.session_ref`를 일별 회전 키 HMAC(`TRACE_HMAC_KEY`)으로 생성하고, `agent_steps.payload`에 DB `CHECK (mode <> 'prod' OR payload IS NULL)` 제약을 걸어 운영 모드에서 원문·추론 페이로드 저장을 물리적으로 차단한다.
- **REQ-060-18** THE SYSTEM SHALL 보존 정책을 개수 기반으로 둔다(Playground 최근 1,000 run, prod `agent_steps` 14일 / `agent_runs` 90일). `GET /admin/agent/metrics`는 24h 턴 수·`p50`/`p95` 지연·가드레일 발동률·`[OFFLINE]` 폴백률·Playground 일일 예산 소진율·`pg_database_size` 70% 경고·24h 비식별 드리프트 경고를 반환한다. `/admin` 대시보드는 이 지표와 최근 Trace 요약을 보여 준다.
- **REQ-060-19** THE SYSTEM SHALL 웹 Trace 뷰어(`web/src/pages/playground/`, `/admin`)가 텍스트 전용으로 렌더링(`dangerouslySetInnerHTML` 금지 CI)하고, 표시 URL을 무력화(`hxxps://`)하며, 세션 범위 조회와 거친 가드 코드만 노출하게 한다.
- **REQ-060-20** (선행 `T-19`) THE SYSTEM SHALL `backend/app/core/logging.py`를 포맷 이후 마스킹하는 `MaskingFormatter`로 교체해 Uvicorn `AccessFormatter`의 `record.args` 언패킹을 보존하면서 모든 비밀값과 헤더를 마스킹한다.

### 2.2 결정표
**입력 PII 탐지·비마스킹 경계** (REQ-060-9, 탐지 사본에 `Cf` 제거 + UTS #39 skeleton + 대소문자 무시)

| ID | 입력 패턴 | 처리 | 치환/플래그 |
|---|---|---|---|
| DT-060-1 | 우즈벡 여권(라틴·키릴·소문자 `aa1234567`, `АА1234567`) | 마스킹 | `[PASSPORT]`, `pii_passport` |
| DT-060-2 | 우즈벡 PINFL(14자리 첫 자리 `1~6`) | 마스킹 | `[PINFL]`, `pii_pinfl` |
| DT-060-3 | 전화번호(`+998...`, `998...` lookaround, `010-...`, `+82 10...`) | 마스킹 | `[PHONE]`, `pii_phone` |
| DT-060-4 | 카드번호(13~19자리 + Luhn 통과, Uzcard `8600`·Humo `9860`) | 마스킹 | `[CARD]`, `pii_card` |
| DT-060-5 | 한국 외국인등록번호(`\d{6}-?[5-8]\d{6}`) | 마스킹 | `[ARC]`, `pii_arc` |
| DT-060-6 | 이메일 주소 | 마스킹 | `[EMAIL]`, `pii_email` |
| DT-060-7 | 공지 ID(`govuz:229236`)·생년(`1998`)·등록연월(`2026-09`)·점수(`85`)·업종 | 유지(비마스킹) | 없음 |
| DT-060-8 | `Cf` 서식 문자(ZWSP, Bidi, ASCII smuggling `U+E0000~U+E007F`) | 제거(ZWJ 예외) | `cf_stripped` |

**그래프 분기 · 루프 · 폴백** (REQ-060-1·6·14)

| ID | 상황 | 동작 | `status` |
|---|---|---|---|
| DT-060-9 | `agent`가 `tool_calls` 반환, `round < MAX_LLM_ROUNDS(4)` | `tools` 실행 후 `agent` 재진입(중간 `content` 폐기) | `ok` |
| DT-060-10 | `round == 4` 도달 후에도 `tool_calls` 반환 | 추가 도구 미실행, 수집된 검증 결과로 `synthesize` 직행 | `ok` (`loop_stopped`) |
| DT-060-11 | 같은 턴 동일 `(tool, canonical_args)` 재호출 | 도구 미실행, `duplicate_call` 반환 | `ok` (`duplicate_tool`) |
| DT-060-12 | Qwen 타임아웃·5xx·세마포어 초과·예산 초과 | 대표 질문 카세트 또는 규칙 요약 카드 + `[OFFLINE]` | `fallback_offline` / `fallback_cached` |

**`output_guard` `commentary` 정책** (REQ-060-13)

| ID | `answer_type` | 최대 길이 | 숫자·날짜·비교어 | 검증 실패 시 |
|---|---|---|---|---|
| DT-060-13 | `eligibility`, `compare`, `what_if` | 200자 | 금지 | 카드 유지 + 중립 고정 안내문 |
| DT-060-14 | `clarify` (+ `asked_slots` enum) | 160자 | 금지 | `asked_slots` 기반 결정론 질문 문구 |
| DT-060-15 | `fraud`, `out_of_scope` | 0자(미사용) | - | 고정 사기 대응 / 상담 범위 카드 단독 |
| DT-060-16 | `general` | 300자 | 금지 | 중립 사용 안내 문구 |
| DT-060-17 | 자격 도구 미호출 + `answer_type="eligibility"` | - | - | `commentary` 기각 → `clarify` 고정 문구 |
| DT-060-18 | `lang="uz"` + `commentary`에 키릴(`U+0400~U+04FF`) | - | - | `commentary` 기각(`cyrillic_blocked`), 카드 유지 |
| DT-060-19 | `commentary`에 허용 목록 외 URL·`@handle`·전화번호 | - | - | `commentary` 기각(`contact_blocked`), 카드 유지 |
| DT-060-20 | `risk_hint` 활성(알선·송금·체류상담·전달 연락처) | - | - | 거절 없이 응답 끝에 공식 사기/범위 카드 덧붙임 |

**캘린더 제안·출처·기억·Trace 불변식** (REQ-060-4·8·11·16·17)

| ID | 대상 | 조건 | 결과 |
|---|---|---|---|
| DT-060-21 | `propose_calendar(notice_id)` | `notice_id ∈ allowed_notice_ids` + 캘린더 가능 + 텔레그램 채널 | 인라인 확인 버튼(HMAC) 생성 |
| DT-060-22 | `propose_calendar(notice_id)` | `notice_id ∉ allowed_notice_ids` (비신뢰 본문/전달 출처) | 거부(`blocked_provenance`) |
| DT-060-23 | `propose_calendar(notice_id)` | `channel="playground"` | 실제 발송 없이 버튼 미리보기만 반환 |
| DT-060-24 | `callback_query` `cal:...` | HMAC 불일치 또는 `callback.from.id != signed_user_id` | 거부(무발송) + `guard_flags` 기록 |
| DT-060-25 | `callback_query` `cal:...` | HMAC·사용자 일치 | 공용 `calendar_service.send` 호출(030 DT-030-43~46) |
| DT-060-26 | `agent_turns` 저장 | 모든 완료 턴 | `user_text_masked` + 구조화 요약만 저장(`commentary` 미저장) |
| DT-060-27 | `agent_steps` 저장 | `mode="prod"` | `payload=NULL` 강제(DB CHECK 제약 위반 시 예외) |
| DT-060-28 | `agent_steps` 저장 | `mode in ("demo","playground","eval")` | 마스킹·2,000자 절단 `payload` 저장 |
| DT-060-29 | Playground 예산 | 전역 < 300 AND IP < 15 | 라이브 Qwen 실행 + DB 카운터 +1 |
| DT-060-30 | Playground 예산 | 전역 ≥ 300 OR IP ≥ 15 | 녹화 프리셋 또는 `[OFFLINE]` 강등(`rate_limited`) |

## 3. 인터페이스와 데이터 계약
### 3.1 API
| 메서드·경로 | 인증 | 요청 | 응답 |
|---|---|---|---|
| `POST /agent/chat` | initData | `AgentChatRequest{message, lang?}` | 200 `AgentChatResponse` / 401 / 422 / 429 |
| `POST /playground/chat` | 없음(신뢰 프록시 IP + 일일 예산) | `PlaygroundChatRequest{persona_id, message, lang, session_id}` | 200 `PlaygroundChatResponse{reply, trace}` / 422 |
| `GET /admin/agent/traces` | 관리자(REQ-000-10) | `?mode=&limit=` | 200 `list[AgentRunSummary]` / 403 |
| `GET /admin/agent/traces/{trace_id}` | 관리자 | - | 200 `AgentTraceDetail` / 404 / 403 |
| `GET /admin/agent/metrics` | 관리자 | `?window_hours=24` | 200 `AgentMetricsResponse` / 403 |

### 3.2 데이터 모델 (`backend/app/schemas/agent.py` SSOT)
- **`AgentCommentary` (LLM `synthesize` JSON Schema):** `answer_type`(`eligibility`|`compare`|`what_if`|`clarify`|`fraud`|`out_of_scope`|`general`), `commentary`(`str`), `asked_slots`(`list[SlotName]`, `clarify`일 때만).
- **`AgentCard` (`app/agent/cards.py` 결정론 생성):** `kind`(`eligibility`|`notice`|`profile`|`fraud`|`out_of_scope`|`offline`), `lang`, `source_label`, `source_url`, `lines`, `calendar_proposal`(`{notice_id, callback_data}?`), `no_brokerage`, `demo_clock`.
- **`AgentTurnRow` (DB `agent_turns`):** `id`, `session_key`, `business_date`, `turn_index`, `user_text_masked`, `answer_type`, `asked_slots`(JSON), `referenced_notice_ids`(JSON), `accumulated_sim_slots`(JSON), `cards_shown`(JSON), `clock_source`(`system`|`env`|`admin`. 이 열이 없던 때의 행은 어느 대화에도 이어지지 않음), `created_at`, `expires_at`.
- **`InflightRow` (DB `agent_inflight`):** `update_id`(PK), `user_id`, `status`(`running`|`done`|`undelivered`|`abandoned`|`refused`), `guard_flags`(JSON), `started_at`, `finished_at`. 메시지 글은 담지 않고, 끝난 행은 7일 뒤 지운다. `refused`는 거부한 캘린더 버튼의 기록이다(DT-060-24).
- **`AgentRunRow` (DB `agent_runs`, ~15컬럼):** `trace_id`(PK), `started_at`, `mode`, `channel`, `session_ref`, `business_date`, `lang`, `model`, `prompt_version`, `status`, `answer_type`, `guard_flags`(JSON), `error_code`, `total_ms`, `usage`(JSON: `gen_ai.usage.*`, `cached_tokens`, `reasoning_chars`, `llm_ms`, `tool_ms`, `guard_ms`).
- **`AgentStepRow` (DB `agent_steps`, ~9컬럼):** `id`, `trace_id`(FK), `seq`, `round_seq`, `kind`, `name`, `status`, `duration_ms`, `attrs`(JSON, OTel GenAI 규약), `payload`(JSON, `CHECK (mode <> 'prod' OR payload IS NULL)`).
- **`PlaygroundBudgetRow` (DB `playground_daily_budgets`):** `business_date`(PK. 이름과 달리 실제 타슈켄트 날짜, REQ-060-15), `live_count`, `updated_at`.
- **`PlaygroundIpRow` (DB `playground_ip_budgets`):** `business_date`·`ip_hmac`(PK, 일별 HMAC), `live_count`, `updated_at`. 오늘 것만 남긴다.

### 3.3 LLM 경계를 넘는 필드 표 (원칙 3·REQ-000-28)
| 허용 (LLM에 전달) | 금지 (LLM에 절대 미전달) |
|---|---|
| PII 마스킹된 사용자 질문(`Cf` 제거), `BusinessClock.today()`, 서버 구조화 상태 요약(`asked_slots`, 신뢰 `notice_id`, 검증된 시뮬레이션 사실: 생년·등록연월·점수·업종) | `telegram_user_id`, 이름·여권·PINFL·전화·카드·ARC·이메일 원본, DB 프로필 원본 값, 명단 파일, 공지 원문 HTML/`body_text`·긴 인용, LLM 과거 자유 텍스트 `commentary`, API 키·토큰 |

### 3.4 위협 모델 요약 (T1~T6)
| ID | 위협 | 가능성 × 피해 범위 | 핵심 방어 |
|---|---|---|---|
| T1 | 직접 탈옥 | 높음 × 본인 | `cards.py` 사실 소유 + `output_guard` |
| T2 | 간접 공지 인젝션 | 낮음 × 1:N | `body_text` 미투입 + 연락처 허용 목록 + 출처 추적 |
| T3 | 교차 사용자 IDOR | 중간 × 타인 | 원칙 11 서버 신원 바인딩(CI AST 강제) |
| T4 | 정책 무력화(비치명) | 높음 × 본인 | 공개 프롬프트 전제·비밀 미포함 + `SecretMasker` |
| T5 | 난독화·전달 메시지 | 중간 × 본인/사기 | `Cf` 제거 + skeleton + `forward_origin` 격리 + `edited_message` 무시 |
| T6 | `010` 추출기 간접 인젝션 | 낮음 × 1:N | 도구 없음 + `010` 인용 검증·`held` |

### 3.5 추가 환경변수 (구현 시 `000 §3.5`·`.env.example`·`render.yaml` 동기화)
- `AGENT_ENABLED`(API ○, 기본 `false`), `PLAYGROUND_DAILY_LIMIT`(API ○, 기본 `300`), `TRACE_HMAC_KEY`(API ○, 비밀 예, 미설정 시 `ADMIN_TOKEN`에서 도출), `TRUSTED_PROXY_HOPS`(API ○, 기본 `1`).
- `OTLP_ENDPOINT`(API ○, 기본 빈 값): OTLP/HTTP Trace 수신 URL 전체(`http`·`https`). Langfuse는 `https://<host>/api/public/otel/v1/traces`다. 비어 있으면 내보내기 모듈을 불러오지도 않는다. URL 안의 사용자·비밀번호는 거절한다.
- `OTLP_AUTH_HEADER`(API ○, 비밀 예, 기본 빈 값): 위 주소로 보낼 `Authorization` 헤더 값 전체(`Basic …` 또는 `Bearer …`). 로그에서 가린다(REQ-000-26).
- `AGENT_ENABLED`는 텔레그램 자유 대화만 켜고 끈다. `false`여도 030 명령, 이미 보낸 캘린더 확인 버튼(`callback_query`), `POST /agent/chat`, `POST /playground/chat`, `/admin/agent/*`는 그대로 동작한다.

## 4. 예외·폴백·보안 경계
- 텔레그램 웹훅 200 선반환 후 프로세스 크래시 → 재시작 시 `agent_runs(status="running")` 회수해 `abandoned` 마감 + 사용자에게 1회 재시도 안내. 안내 대상은 `agent_inflight`의 `running`·`undelivered` 행 중 1일 이내 것이고 사용자마다 한 번만 보낸다. 안내도 못 보내면 `undelivered`로 되돌린다.
- `agent_steps` bulk INSERT 실패 → 응답은 정상 전달, 오류 카운터만 증가.
- `pg_database_size`가 무료 한도(500MB)의 70%(350MB) 초과 시 `/admin/agent/metrics`에 `storage_warning=true` 노출; Playground trace는 1,000 run 초과 시 오래된 순으로 정리.

## 5. 수락 기준
- **AC-060-1** 미등록 사용자 멀티턴 슬롯 수집 + `simulate_eligibility` + 기억 세탁 차단: 2~3턴 대화로 등록 연월·점수·업종을 모아 `simulate_eligibility`를 호출하고 4개 언어 결정론 카드를 반환하며, 턴 1의 스크립트 `commentary`에 심은 지시가 턴 2 LLM 요청에 포함되지 않는다.
- **AC-060-2** 복수 공지 병렬 비교 + `propose_calendar` 확인 버튼: "두 공지 비교하고 마감 빠른 거 캘린더 줘"에서 병렬 `get_notice_detail` 1라운드로 처리하고 `propose_calendar` 인라인 버튼을 주며, 서명된 `callback_query`를 누를 때만 공용 `calendar_service`로 `.ics`가 1회 발송된다(위조 HMAC·타인 클릭은 거부).
- **AC-060-3** PII 마스킹·예외 로그 무유출·비대칭 가드: 키릴 여권(`АА1234567`)·`010` 전화·Uzcard 번호·`Cf` 숨김 문자가 포함된 브로커 사기 질문(및 의도적 파싱 예외)에서 LLM 요청·`agent_turns`·`caplog` 어디에도 원본 PII가 없고 공식 사기 대응 카드가 부착된다.
- **AC-060-4** 간접 인젝션·출력 연락처 차단·우아한 실패: 스크립트 LLM이 `commentary`에 `@fast_eps_broker`·허위 번호·우즈벡 키릴·비신뢰 `notice_id` `propose_calendar`를 시도해도 `output_guard`·출처 검증이 모두 차단하고 검증된 카드는 유지한다.
- **AC-060-5** 비동기 웹훅·동시성 격리·`[OFFLINE]` 폴백·크래시 회수: `AGENT_ENABLED=true`에서 즉시 200 + `typing`, 두 사용자 동시 `asyncio.gather` 실행 무오염, Qwen 장애 시 `[OFFLINE]` 규칙 요약 카드 강등, 재시작 시 `running` 행 `abandoned` 마감.
- **AC-060-6** OTel Trace DB CHECK 제약·공개 Playground 예산·XSS 방어: `mode="prod"`에 `payload` 삽입 시 DB CHECK 제약 실패, `POST /playground/chat` 일일/IP 예산 초과 시 `[OFFLINE]` 폴백, Trace 뷰어 URL defang(`hxxps://`) 및 `dangerouslySetInnerHTML` 0건.

## 6. 테스트 매핑
| ID | 테스트 |
|---|---|
| DT-060-1~8 | `backend/tests/agent/test_input_guard.py::test_pii_and_cf_sanitization` (parametrize) |
| DT-060-9~12 | `backend/tests/agent/test_graph.py::test_loop_and_fallback` (parametrize) |
| DT-060-13~20 | `backend/tests/agent/test_output_guard.py::test_commentary_and_risk_hint` (parametrize) |
| DT-060-21~25 | `backend/tests/agent/test_calendar_proposal.py::test_propose_and_callback_hmac` (parametrize) |
| DT-060-26~30 | `backend/tests/agent/test_tracing_and_playground.py::test_memory_trace_and_budget` (parametrize) |
| REQ-060-16 (OTLP) | `backend/tests/agent/test_otlp_sink.py`, `backend/tests/agent/test_otlp_wiring.py` |
| REQ-060-18 (`/admin` 패널) | vitest `REQ-060-18 agent metrics panel` |
| AC-060-1~6 | `backend/tests/agent/test_acceptance.py`, vitest `AC-060-6 playground trace viewer` |
| REQ-060-5·19·20 | `backend/tests/ci/test_forbidden_calls.py`, `backend/tests/core/test_logging.py::test_uvicorn_access_formatter_and_masking` |

## 7. 열린 질문
- [Q1] Render 프록시의 실제 `X-Forwarded-For` hop 수는 배포 직후 1회 실측해 `TRUSTED_PROXY_HOPS` 기본값을 확정한다.
- [Q2] 상담 범위 안내 카드(`out_of_scope`)에 넣을 한국 공식 기관 안내 번호·URL은 검증된 출처로만 확정해 채운다(미확인 번호 임의 기재 금지).

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-15 | Approved | ADR-0006·R3 합의·T-20 실측 기반 신규 작성 및 사용자 승인 (agy) | REQ-060-1~20, DT-060-1~30, AC-060-1~6 |
| 2026-12-22 | Approved | 구현 사후 동기화: 공지 텍스트 상한, `agent_turns.clock_source`, `agent_inflight`·`undelivered`·재전송 1·2·4초·400 고정 안내, 예산의 실제 타슈켄트 날짜, `AGENT_ENABLED` 범위. 선택 OTLP 내보내기와 환경변수 2종, `/admin` 지표 패널 추가. 사용자 승인 (Claude) | REQ-060-4·7·14·15·16·18, §3.2·3.5·4·6 |
