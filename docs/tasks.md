# Tasks

전역 실행 보드. 작업은 spec의 ID(REQ/DT/AC)를 참조한다. spec이 `Approved`가 되기 전에는 구현 작업을 열지 않는다.

- 우선순위: **P0** = 시연에 꼭 필요, **P1** = 시간이 남으면
- 트랙: **B** 백엔드, **F** 프론트, **D** 문서·데이터, **O** 운영(배포·CI)

## 0단계: 문서 (완료 · Approved 2026-12-13)
| ID | 작업 | 트랙 | 우선 | 의존 | 상태 |
|---|---|---|---|---|---|
| T-00 | intent.md 검토·Approved | D | P0 | - | 완료 (2026-12-12) |
| T-01 | 000-overview 작성 | D | P0 | T-00 | 완료 (Approved 2026-12-13) |
| T-02 | 020-eligibility-engine 작성(결정표) | D | P0 | T-01 | 완료 (Approved 2026-12-13) |
| T-03 | 010-ingestion-extraction 작성 | D | P0 | T-01 | 완료 (Approved 2026-12-13) |
| T-04 | 030-bot-notifier 작성 | D | P0 | T-02 | 완료 (Approved 2026-12-13) |
| T-05 | 040-miniapp-ui 작성 | D | P0 | T-02 | 완료 (Approved 2026-12-13) |
| T-06 | 050-transparency-demo + 시연 시나리오 작성 | D | P1 | T-03, T-04 | 완료 (Approved 2026-12-13) |
| T-07 | 실제 공지 원문 스냅샷(229236, 231352) 저장, 기대 판정값 작성 | D | P0 | T-02 | 완료 (Approved 2026-12-13) |

## 1단계 이후: 구현 (열림 · 2026-12-13)
| ID | 작업 | 트랙 | 우선 | 의존 | 상태 |
|---|---|---|---|---|---|
| T-10 | 백엔드·프론트 뼈대 + `backend/app/schemas/` SSOT + `docs/contracts/` 생성 + `.env.example` 갱신 (`000`~`050` §3) | B | P0 | T-01~T-07 | 완료 (리뷰 PASS) |
| T-11 | 코어 인프라(`backend/app/core/`: Clock, 인증, 설정, DB·잠금, `/health`, `/config`, `/admin/clock`, CORS) + 테스트 (`000` DT-000-1~16, AC-000-1~4) | B | P0 | T-10 | 완료 (리뷰 PASS) |
| T-12 | 규칙 엔진(`backend/app/rules/`: 만료·조건 8종·조합·단계·알림 의도) + 프로필·기회·자기신고 API + 2026 리플레이 테스트 (`020` DT-020-1~66, AC-020-1~5) | B | P0 | T-10 | 완료 (리뷰 PASS) |
| T-13 | 공지 수집·추출·검증(`backend/app/ingest/`, `backend/app/llm/`: gov.uz·t.me/s, Qwen, 인용·날짜·경계 검증, `GET /notices/{id}`, `pipeline` CLI) + 테스트 (`010` DT-010-1~32, AC-010-1~5) | B | P0 | T-11, T-12 | 완료 (리뷰 PASS) |
| T-14 | 봇·알림·캘린더(`backend/app/notify/`, `telegram.py`: 웹훅, `Notifier` DM/채널/Log, 선점·멱등, `.ics`/`sendDocument`, `remind`·`bot_setup` CLI) + 테스트 (`030` DT-030-1~46, AC-030-1~5) | B | P0 | T-11, T-12 | 완료 (리뷰 PASS) |
| T-15 | 텔레그램 미니앱(`web/`: `TelegramPort`/`MockWebApp`, 온보딩, 내 기회, 공지 상세, 캘린더 폴백, 사기 대응, i18n `ko`+`uz` 초안·`ru`/`en` 키) + vitest (`040` DT-040-1~40, AC-040-1~5) | F | P0 | T-10, T-12, T-14 | 완료 (리뷰 PASS) |
| T-16 | 판단 과정·대시보드·프리셋·초기화(`admin.py`, `web/src/pages/admin/`, `fixtures/notices/demo/welding-2027-v1..v3-fabricated/`) + 시나리오 테스트 (`050` DT-050-1~22, AC-050-1~5) | B/F | P0 | T-13, T-14, T-15 | 완료 (리뷰 PASS) |
| T-17 | CI 검사(ruff·pytest·vitest·계약 스냅샷·spec ID 추적·금지 호출·i18n 키) + GitHub Actions(`ci`, `health`, `pipeline`, `remind`) + 배포 설정 (`000` §3.6) | O | P0 | T-11, T-13, T-14, T-15 | 완료 (리뷰 PASS) |

## 2단계: Pull Tool-Calling 에이전트 · Eval · Guardrail · Tracing (ADR-0006, 2026-12-15)
| ID | 작업 | 트랙 | 우선 | 의존 | 상태 |
|---|---|---|---|---|---|
| T-19 | `backend/app/core/logging.py` `MaskingFormatter` 전환 + Uvicorn `AccessFormatter`·인자 비밀 마스킹 회귀 테스트 (`060` REQ-060-20, `000` REQ-000-26) | B | P0 | T-17 | 완료 (리뷰 PASS) |
| T-20 | 랩실 Qwen4-35B 능력 프로브(`ops/debate-0006/tool_probe.py` → `t20-probe-result.json`) | D | P0 | - | 완료 (2026-12-14) |
| T-21 | Phase 2 계약 SSOT(`schemas/{agent,eval}.py` + `docs/contracts/` + `render.yaml`/`.env.example` 동기화) + 프레임워크 독립 도구 레지스트리(`agent/tools.py`, 공용 `calendar_service.py`) + CI 경계 확장(`LLM_SDK`·`user_id` AST·`dangerouslySetInnerHTML`) | B/O | P0 | T-19, 060·070 Approved | 완료 (리뷰 PASS) |
| T-22 | `app/llm/client.py` `chat_with_tools`·`chat_structured` + **Eval Harness 뼈대(`app/eval/`) + Layer A 스크립트 회귀 + Golden `dev` 45 + 차원 튜플 오라클 + `eval diff`(McNemar·Bootstrap)·슬라이스 게이트·8-gram CI (`070` DT-070-1~20, AC-070-1~5)** | B | P0 | T-21 | 완료 (리뷰 PASS) |
| T-23 | LangGraph `StateGraph`(`input_guard → agent ⇄ tools → synthesize → output_guard → respond`) + `agent_turns` 구조화 기억(V3) + `BusinessClock` 격리 + **`v0` 베이스라인 측정·오류 분석(`eval/error_analysis/v0-coding.md`, 공격 7건·치명 실패 전수 사람 열람 포함)** (`060` DT-060-9~12·26) | B | P0 | T-22 | 완료 (리뷰 PASS, `muse-glimmer` live `v0` k=1 측정·공격 7건 열람 완료) |
| T-24 | 결정론 4개 언어 카드 렌더러(`app/agent/cards.py`) + 3단계 가드레일(`Cf`·skeleton PII·비대칭 `risk_hint`·`answer_type` 정책·연락처 허용 목록·`uz` 키릴·우아한 실패) + **`v1` 개선 측정(`eval diff v0 v1`)** (`060` DT-060-1~8·13~20) | B | P0 | T-23 | 완료 (리뷰 PASS, `muse-glimmer` live `v1`→`v2` `eval gate` PASS) |
| T-25 | 비동기 텔레그램 웹훅(`AGENT_ENABLED`, 즉시 200+`typing`, `propose_calendar` HMAC `callback_query`, `forward_origin`·`edited_message`, 세마포어·재시작 회수) + 2단계 `[OFFLINE]` 폴백 (`060` DT-060-21~25, AC-060-1~5) | B | P0 | T-24 | 완료 (리뷰 PASS) |
| T-26 | OTel 정렬 Trace(`agent_runs`·`agent_steps` DB CHECK·bulk INSERT·일별 HMAC·1,000 run 보존·24h 드리프트·`demo_reset` 확장) + `POST /agent/chat`·`POST /playground/chat`·`/admin/agent/*` + **공개 Web Agent Playground (`/playground`)** (`060` DT-060-27~30, AC-060-6) | B/F | P0 | T-25 | 완료 (리뷰 PASS) |
| T-27 | P1 Eval 고도화: 30+30(3분할) 캘리브레이션 LLM-as-Judge 모순 탐지 후보기 + 순서 스왑 A/B 쌍대 비교 + LLM User Simulator 멀티턴 평가 + `temp × thinking` 비교 리포트 (`070` REQ-070-12~14) | B | P1 | T-26 | 완료 (리뷰 PASS) |
| T-28 | P1 생태계·복원력: FastMCP 읽기 전용 서버(비상태 4종, lazy import) + MCP 클라이언트 통합 테스트 + `010` bounded 검증 피드백 재추출(1~2회) + OTel GenAI OTLP exporter(Langfuse 수신) | B | P1 | T-26 | 완료 (리뷰 PASS) |
| T-29 | 2단계 마감 정리: `detect.py` 러시아어 `недоступно` 오탐 수정 + 선택 `OTLP_ENDPOINT`/`OTLP_AUTH_HEADER` 지연 배선·`flush()` + `000`/`010`(`REQ-010-23`)/`060`/`070` 스펙 동기화 + `/admin` 에이전트 지표·드리프트 경고 UI | B/F/D | P1 | T-28 | 완료 (리뷰 PASS) |

## 자르는 순서 (범위가 넘칠 때)
1. 사기 대응 → 정적 페이지
2. 이주청 대시보드 → 집계 표 1개 + 실행 버튼
3. 언어 → uz·ko 먼저, ru·en은 키만

에이전트 판단 과정 화면은 자르지 않는다(포트폴리오 핵심).
