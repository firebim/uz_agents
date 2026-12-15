# Intent: uz_agents

> 상태: Approved (2026-12-12) · 근거 원본: [research/problem-definition-v4.md](research/problem-definition-v4.md) (수정 금지) · 원칙: [constitution.md](constitution.md)

## 1. 요약
**KO** — 한국 고용허가제(EPS) 구직자 명부(SPAS)에서 효력 만료를 앞둔 우즈베키스탄 대기자가, 우즈벡 이주청이 "효력이 N개월 이상 남은 사람만" 같은 조건을 달아 10~18일만 여는 대체 경로 접수를 놓치지 않게 한다. 에이전트가 공지를 먼저 읽고, 조건을 사람마다 판정해, 해당하는 사람에게 먼저 알린다.

**EN** — Uzbek job seekers on Korea's EPS roster (SPAS) lose eligibility after two years. Uzbekistan's Migration Agency opens short (10–18 day), validity-conditioned alternative tracks without notice. uz_agents watches those notices, extracts their conditions, decides per person whether each applies, and tells the right people first.

## 2. 문제와 사용자
- **사용자:** 우즈벡에 살며 SPAS 명부에서 선발을 기다리는 E-9 구직자 중 2024·2025년 합격자(효력 만료가 다가온 사람). 2026-10-29 기준 4,324명이고, 그중 2,215명은 2026년 말에 효력이 끝난다. → [v4 §사용자](research/problem-definition-v4.md#사용자), [§문제 규모](research/problem-definition-v4.md#문제-규모)
- **문제:** 이주청 공지는 예고 없이 올라오고(업종 전환 공지~마감 10일, 조선 훈련 서류 18일), 조건은 "효력이 2027-02-05 뒤 6개월 이상", 출생 연도, 점수, 명단 포함 여부처럼 사람마다 계산해야 풀린다. 놓치면 다음 해 EPS-TOPIK부터 다시 시작한다. → [v4 §POV](research/problem-definition-v4.md#pov), [§지금 사용자가 직접 하는 일](research/problem-definition-v4.md#지금-사용자가-직접-하는-일-순서대로)
- **지금의 대안과 한계:** 본인이 매일 공지를 읽고 직접 계산함, 근무 시간에만 열리는 콜센터 1282, 불법이고 사기인 브로커, 공지가 뜬 날 먼저 알려 주지 못하는 범용 챗봇. → [v4 §기존 대안과 한계](research/problem-definition-v4.md#기존-대안과-한계)
- **지불 주체:** 우즈벡 이주청(연 정액). 놓친 접수는 출국 감소, 곧 이주청 수입 손실이다. → [v4 §지불 주체](research/problem-definition-v4.md#지불-주체)

## 3. 바라는 결과와 성공 지표
| 결과 | 지표 | 확인 시점 |
|---|---|---|
| 해당자가 공지를 늦지 않게 안다 | 새 공지 게시 → 해당자 알림까지 걸린 시간(목표: 같은 날) | 시연·운영 로그 |
| 판정이 맞다 | 실제 2026 공지(229236, 231352) 리플레이 판정이 기대값과 100% 일치 | CI |
| 잘못된 날짜를 보내지 않는다 | 원문 인용 검증을 통과하지 못한 추출이 발송된 건수 0 | CI·운영 로그 |
| 사용자가 이해한다 | 타슈켄트 현장에서 써 본 사람 중 해당/비해당 이유를 맞게 설명한 비율 | 5일차 현지 피드백 |
| 문제가 실제로 있다 | 만난 대기자 중 자기 만료 월을 정확히 아는 비율, 2026-10 공지를 마감 전에 본 비율 | 6일차 현지 조사 ([v4 §상대국 쪽 가치](research/problem-definition-v4.md#상대국-쪽-가치)) |

## 4. 범위 / 비범위
**범위**
- 이주청 공지 수집 → 조건 추출(LLM) → 원문 인용 검증 → 규칙 판정
- 텔레그램 미니앱: 온보딩(만료 월 계산), 내 기회, 공지 상세(서류·캘린더), 사기 제안 대응
- 텔레그램 1:1 봇의 선제 알림(push, 결정론 워크플로우): 해당 공지, 마감 D-7·D-2, 마감 변경, 만료 90일 전
- 텔레그램 자유 대화 & 공개 합성 페르소나 Web Playground(pull, LangGraph tool-calling 에이전트): 복수 공지 비교, 미충족 원인 진단 + 대안 공지 탐색, 멀티턴 `simulate_eligibility` 가상 시뮬레이션, 캘린더 제안 확인 버튼, 3단계 가드레일·프롬프트 인젝션 방어
- 품질 평가·관측: Eval-Driven 자동 평가 하네스(오류 분석·골든·차원 합성·`pass^k`·대응 통계·레드팀) 및 OTel 정렬 트레이싱(`agent_runs`·`agent_steps`)
- 투명성: 에이전트 판단 과정 화면, 이주청 대시보드, Playground 실시간 Trace 뷰어
- 언어: 우즈벡어(라틴), 러시아어, 한국어, 영어

**비범위**
- 접수 대행이나 선발 개입. 한국 외국인고용법 제8조⑥이 금지한다. 접수는 사용자가 지부에 직접 간다.
- HRDK SPAS 계정 연동(공개 API 없음). 선발 여부와 명단 포함 여부는 사용자가 스스로 표시한다.
- 이름이 든 명단 파일 수집·저장
- 이미 한국에 입국한 근로자의 체류·노동 문제
- 우즈벡 개인정보법 대응(국외 보관). 나중에 한다([ADR-0002](decisions/0002-direct-bot-privacy-deferred.md)).

## 5. 핵심 제약
- **일정:** 해커톤 중 하루에 코어를 구현할 수 있어야 한다. 시연 시나리오 날짜는 2027-07-04다.
- **비용:** 무료 인프라만 쓴다(Cloudflare Pages, Render 무료, Supabase 무료, GitHub Actions).
- **LLM:** 연구실에서 서빙하는 Qwen4-35B(OpenAI 호환 API, 키 보유)를 쓴다. 판정은 LLM이 아니라 규칙 엔진이 한다.
- **팀:** 한국·우즈벡 학생 혼성일 수 있다. 구현 대부분은 Claude Code가 spec을 읽고 생성한다.
- **현장:** 타슈켄트 와이파이가 불안정할 수 있어 시연이 현장 네트워크에 의존하지 않아야 한다.

## 6. v4와 달라진 결정
| v4 | 지금 | 이유 | 기록 |
|---|---|---|---|
| 개인 값은 휴대폰 안에서만 계산, 서버 전송 없음 | 서버(Supabase)에 사용자 프로필 저장 | 1:1 선제 알림이 포트폴리오 임팩트의 핵심. 개인정보는 나중에 다룸 | [ADR-0002](decisions/0002-direct-bot-privacy-deferred.md) |
| 만료 월 '묶음' 공개 채널로 알림 | 1:1 봇 알림(`Notifier`로 추상화해 묶음 채널로 되돌릴 수 있음) | 같음 | [ADR-0002](decisions/0002-direct-bot-privacy-deferred.md) |
| 로그인 없는 모바일 웹 | 텔레그램 미니앱 | 사용자가 이미 텔레그램에 있음, 앱 같은 화면 | [ADR-0001](decisions/0001-tech-stack.md) |
| 팀 노트북 + 핫스폿으로 시연 | 클라우드 상시 배포 | 현장 와이파이 위험, 포트폴리오 URL 유지 | [ADR-0001](decisions/0001-tech-stack.md) |
| Claude API | 연구실 Qwen4-35B | 연구실 키 보유, 비용 없음 | [ADR-0001](decisions/0001-tech-stack.md) |
| 시연 날짜 2026-10-08 | 2027-07-04 (2026 실제 공지 리플레이 + `[DEMO]` 공지) | 사용자 지정 | [ADR-0003](decisions/0003-demo-clock.md) |
| 범용 챗봇 전면 배제 | Pull=LangGraph tool-calling 에이전트(비교·시뮬레이션·가드레일·Eval·Trace), Push=결정론 워크플로우 유지, RAG·멀티에이전트 비채택 | 선제 알림 무오류성 보존 + 미니앱으로 풀기 어려운 멀티턴·what-if 해결 + AI 에이전트 엔지니어 핵심 역량 입증 | [ADR-0006](decisions/0006-agent-architecture.md) |
