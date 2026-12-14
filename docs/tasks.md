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
| T-16 | 판단 과정·대시보드·프리셋·초기화(`admin.py`, `web/src/pages/admin/`, `fixtures/notices/demo/welding-2027-v1..v3-fabricated/`) + 시나리오 테스트 (`050` DT-050-1~22, AC-050-1~5) | B/F | P0 | T-13, T-14, T-15 | 진행 중 (coder-t-16) |
| T-17 | CI 검사(ruff·pytest·vitest·계약 스냅샷·spec ID 추적·금지 호출·i18n 키) + GitHub Actions(`ci`, `health`, `pipeline`, `remind`) + 배포 설정 (`000` §3.6) | O | P0 | T-11, T-13, T-14, T-15 | 진행 중 (coder-t-17) |

## 자르는 순서 (범위가 넘칠 때)
1. 사기 대응 → 정적 페이지
2. 이주청 대시보드 → 집계 표 1개 + 실행 버튼
3. 언어 → uz·ko 먼저, ru·en은 키만

에이전트 판단 과정 화면은 자르지 않는다(포트폴리오 핵심).
