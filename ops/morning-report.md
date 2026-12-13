# 야간 실행 아침 보고 (night/2026-12-12)

> 종료 시각: 2026-12-13 17:27 KST · 멈춤 조건: `ops/night-run.md` §6-1 충족 (T-01~T-07 전원 `리뷰 PASS (승인 대기)`) · 모든 spec 상태: `Draft` 유지 (구현 코드 미작성)

## 1. 작업별 결과

| ID | 작업 | 결과 | 리뷰 회차 | 한 줄 요약 | 리뷰 파일 |
|---|---|---|---|---|---|
| T-01 | `000-overview` 작성 | 리뷰 PASS (승인 대기) | 2회 (r1 FIX → r2 PASS) | 전체 구성요소·데이터 흐름·Clock·initData 인증·`/health`·CORS·i18n·환경변수·CI 검사·출처 표시 규칙 확정 (`276줄`) | [r1](reviews/T-01-r1.md) · [r2](reviews/T-01-r2.md) |
| T-02 | `020-eligibility-engine` 작성 | 리뷰 PASS (승인 대기) | 2회 (r1 FIX → r2 PASS) | 만료 구간·조건 7종·묶음 조합·공지 단계·알림 의도 결정표(DT-020-1~65)와 순수 판정 엔진 계약 확정 (`279줄`) | [r1](reviews/T-02-r1.md) · [r2](reviews/T-02-r2.md) |
| T-03 | `010-ingestion-extraction` 작성 | 리뷰 PASS (승인 대기) | 2회 (r1 FIX → r2 PASS) | gov.uz·t.me/s 수집·폴백, 날짜 없는 LLM 스키마, 인용·날짜·경계 검증 결정표(DT-010-1~32), 020 `NoticeForRules` 1:1 정합 (`281줄`) | [r1](reviews/T-03-r1.md) · [r2](reviews/T-03-r2.md) |
| T-04 | `030-bot-notifier` 작성 | 리뷰 PASS (승인 대기) | 3회 (r1 FIX → r2 FIX → r3 PASS) | 웹훅·DM 허용 상태·`Notifier`(DM/채널/log)·선점 멱등·채널 중복 방지(`ChannelPost`)·`.ics`/`sendDocument` 폴백·040 연동 계약 확정 (`295줄`) | [r1](reviews/T-04-r1.md) · [r2](reviews/T-04-r2.md) · [r3](reviews/T-04-r3.md) |
| T-05 | `040-miniapp-ui` 작성 | 리뷰 PASS (승인 대기) | 2회 (r1 FIX → r2 PASS) | `TelegramPort`/`MockWebApp`·딥링크(`?notice=`·`n-{base64url}`)·온보딩·내 기회·공지 상세·조건 줄·캘린더 폴백·사기 대응·UI 키 43개 (`296줄`) | [r1](reviews/T-05-r1.md) · [r2](reviews/T-05-r2.md) |
| T-06 | `050-transparency-demo` + 시연 시나리오 | 리뷰 PASS (승인 대기) | 2회 (r1 FIX → r2 PASS) | 판단 과정(`NoticeTrace`)·대시보드 집계·`job_runs`·시연 프리셋(`clock_demo` 포함)·초기화·2027-07-04 시나리오 장면 0~4 1:1 정합 (`050` `277줄`, 시나리오 `173줄`) | [r1](reviews/T-06-r1.md) · [r2](reviews/T-06-r2.md) |
| T-07 | 실제 공지 스냅샷(229236, 231352) + 기대 판정값 | 리뷰 PASS (승인 대기) | 1회 (r1 PASS) | gov.uz 실제 원문 HTML 2건(첨부 PDF 미수집)·`meta.json`·`llm.json`·추출 기대값 2건·리플레이 16케이스 기대 판정값(`14개 파일`) | [r1](reviews/T-07-r1.md) |

---

## 2. 사용자가 승인할 spec·문서 목록

모든 문서가 `Draft` 상태입니다. 아래 6개 spec과 시연 시나리오·픽스처를 검토하고 열린 질문을 확정한 뒤 `Approved`로 바꾸면 1단계 구현을 열 수 있습니다.

1. [docs/specs/000-overview.md](../docs/specs/000-overview.md) (Draft · 276줄)
2. [docs/specs/010-ingestion-extraction.md](../docs/specs/010-ingestion-extraction.md) (Draft · 281줄)
3. [docs/specs/020-eligibility-engine.md](../docs/specs/020-eligibility-engine.md) (Draft · 279줄)
4. [docs/specs/030-bot-notifier.md](../docs/specs/030-bot-notifier.md) (Draft · 295줄)
5. [docs/specs/040-miniapp-ui.md](../docs/specs/040-miniapp-ui.md) (Draft · 296줄)
6. [docs/specs/050-transparency-demo.md](../docs/specs/050-transparency-demo.md) (Draft · 277줄)
7. [docs/demo/scenario-2027-07-04.md](../docs/demo/scenario-2027-07-04.md) (Draft · 173줄)
8. [fixtures/README.md](../fixtures/README.md) · [fixtures/expected/README.md](../fixtures/expected/README.md) (실제 공지 229236·231352 스냅샷 및 기대 판정값)

---

## 3. 승인 전 핵심 결정 사항 (스펙 간 교차 쟁점)

개별 열린 질문 중 **구현 전에 먼저 결정해야 여러 spec이 한꺼번에 맞춰지는 7가지**입니다:

1. **실제 공지 229236 원문 해석 (`010 Q4·Q5`, `020 Q2·Q3`, `T07-Q1~Q4`)**
   - `born after January 1, 1992`: `010`/`T-07`은 `1992-01-02`(미포함 → 1992년생 `needs_check`), `020 AC-020-1` 손 픽스처는 `1992-01-01`(포함)로 어긋남.
   - 229236 원문의 ② 승인 대기(2026 합격자)·④ 80점 미만 자격증 대안이 OR 묶음 `other`로 들어가면서 실제 리플레이에서 A·`C_exact_0801`이 `not_eligible` 대신 `needs_check`가 됨. `registration_pending` type을 둘지, ②·④를 그대로 `other`로 둘지 결정 필요.
2. **후속 spec이 추가한 항목을 `000`/`010`에 역반영 (`010 Q15`, `020 Q8`, `030 Q5·Q7`, `040 Q7`, `050 Q1·Q2`)**
   - `000 §3.3` API·오류 코드 추가: `PUT /me/notices/{id}/self-report`, `GET /me/notify`, `POST /me/notices/{id}/calendar/send`, `GET /admin/notices/{id}/trace`, `POST /admin/demo/reset` 및 관련 오류 코드.
   - `000 §3.5` 환경변수 추가: `NOTIFIER_MODE`, `TELEGRAM_CHANNEL_MAP`, `TELEGRAM_MINIAPP_LINK`, `DEMO_TELEGRAM_IDS`, 봇 설정 CLI 열.
   - `000 §3.6` 구조·공통 소유: `backend/app/ingest/`, `job_runs` 소유(000 vs 050).
   - `010 §3.5` `NoticeDetail`에 `calendar_url` 추가(`030 Q7`, `040 Q7`), `extraction_runs.run_id`·`version` 및 `PipelineRunRequest.path` 단위 명확화(`050 Q2`), `AC-010-1` 인용 오타(`"2027 , meaning"` → `"2027, meaning"`)·`body_text`·`Condition.id` 직렬화 규칙(`T07-Q5~Q7`).
3. **UI 키 50개 한도 (`000 REQ-000-23`, `040 Q3`, `050 Q8`)**
   - 040이 43개, 050이 6개를 쓰면 총 49개로 빠듯함. 한도를 올릴지, 050 관리자 화면을 한도에서 뺄지 결정.
4. **리플레이 `[CACHED]` 표시 및 스냅샷 시각 (`000 Q4`, `050 Q4`, `T07-Q9`)**
   - 2026-10-08 리플레이인데 실제 스냅샷 수집 시각이 2026-12-13이라 `[CACHED]` 시각이 기준일보다 미래로 보임. 그대로 두고 발표로 설명할지, `[REPLAY]` 표기를 따로 둘지(constitution 5 변경 필요) 결정.
5. **시연 중 cron 충돌 방지 및 시연 배포 분리 (`050 Q5·Q6`)**
   - 기준일이 전역이라 시연 시간에는 `pipeline`·`remind` cron을 꺼야 함. 끄는 절차·안전장치 및 운영/시연 분리 여부 결정.
6. **우즈벡어(라틴)·러시아어 문구·날짜 파싱 (`000 Q8`, `010 Q3`, `030 Q4`, `040 Q5`, `시나리오 S2`)**
   - 우즈벡어·러시아어 봇/UI 문구와 비영어(`tme:`) 날짜 파싱 단어표는 지어내지 않았으므로 현지 팀원 검수·작성 필요.
7. **용어집(`docs/glossary.md`) 일괄 반영 (`000 Q10`, `010 Q16`, `020 Q13`, `030 Q12`, `040 Q12`, `050 Q14`)**
   - 각 spec에 모아 둔 용어 후보를 승인 시 `docs/glossary.md`로 합칠 것.

---

## 4. spec별 '열린 질문' 모음

### 4.1 `000-overview` ([docs/specs/000-overview.md#L259-L269](../docs/specs/000-overview.md#L259-L269))
- **[Q1]** ADR-0001의 `/remind`를 HTTP 대신 GitHub Actions 러너 CLI `remind` 작업으로 해석해도 되는지 확인.
- **[Q2]** initData 허용 나이 86400초(24시간)와 미래 허용 60초(제안값) 적정성 확인.
- **[Q3]** 관리자 인증 두 경로(`ADMIN_TOKEN`, `ADMIN_TELEGRAM_IDS`) 확정 및 시연 이주청 역할 지정(050 Q7 제안).
- **[Q4]** 리플레이에 `[CACHED]` 대신 `[REPLAY]`를 둘지(constitution 5 개정 여부).
- **[Q5]** `[DEMO]` 원문 링크인 이주청 영어 뉴스 목록의 정확한 URL 확인.
- **[Q6]** GitHub Actions schedule 지연/비활성화 조건 및 14분 간격의 Render 15분 잠듦 방지 여부 실확인.
- **[Q7]** Supabase 풀러 트랜잭션 모드에서 `pg_try_advisory_lock` 유지 여부(직접/세션 모드 연결 필요성) 확인.
- **[Q8]** 우즈벡어 라틴 문자 전용 정책과 키릴 우즈벡어 사용자의 `language_code` 확인.
- **[Q9]** `pipeline` 하루 4회(타슈켄트 08·12·16·20시) 주기 적정성.
- **[Q10]** 용어집 후보: `business_date`, `real_time`, `source_kind`, `replay`, `demo_mode`, `job`, `init_data`.

### 4.2 `010-ingestion-extraction` ([docs/specs/010-ingestion-extraction.md#L251-L274](../docs/specs/010-ingestion-extraction.md#L251-L274))
- **[Q1]** gov.uz 영어 뉴스 목록 URL 및 t.me/s HTML 선택자 확인 *(개별 페이지 DOM은 T-07 `fixtures/README.md §1.3`에서 확인됨)*.
- **[Q2]** GitHub Actions 러너(미국 IP)에서 gov.uz 접속 가능 여부 확인.
- **[Q3]** 영어 외(우즈벡어·러시아어) 날짜·경계 단어표 부재로 `tme:` 단독 게시가 `held`되는 점의 P0 수용 여부.
- **[Q4]** 229236의 2026 승인 대기 문구 OR 처리(`other` vs `registration_pending`).
- **[Q5]** `"born after January 1, 1992"` 해석(`1992-01-02` vs `1992-01-01`, 020 Q2·T07-Q3 연계).
- **[Q6]** `Industry`에서 `shipbuilding` 제외(020 Q5와 연계).
- **[Q7]** LLM 미실행 판의 `kind=null` 유지(020 수정 불필요 판단 확인).
- **[Q8]** 조건 0개 기회 공지를 `held`(`no_conditions`)로 막는 정책 확인.
- **[Q9]** `held` 판 관리자 수동 승인 API(`POST /admin/notices/{id}/approve`) 추가 여부.
- **[Q10]** `is_opportunity=false`(`info`) 공지를 대시보드에 표시할지 여부.
- **[Q11]** 영어 숫자 단어(`"six months"`) 허용 여부.
- **[Q12]** 한 인용에 두 출생 경계가 있는 형식(`"born between 1992 and 2006"`) 지원 여부.
- **[Q13]** 제안 상수값(목록 20개, 1초 간격/15초, LLM 60초/재시도 1회, 본문 20,000자, 인용 10자/서류 3자, 30일 되돌아보기, 요약 280자).
- **[Q14]** 연구실 Qwen4-35B의 `response_format=json_schema` 지원 여부 실확인.
- **[Q15]** 000 §3.6에 `backend/app/ingest/` 및 `POST /admin/jobs/pipeline` 본문 `PipelineRunRequest` 반영.
- **[Q16]** 용어집 후보: `notice_id`, `body_text`, `version`, `current_version`, `open_on`, `deadline`, `published_on`, `held`, `opportunity`/`info`, `alt_group`, `notice_event`, `anchor_date`.

### 4.3 `020-eligibility-engine` ([docs/specs/020-eligibility-engine.md#L258-L272](../docs/specs/020-eligibility-engine.md#L258-L272))
- **[Q1]** 만료 월 = 등록 연·월 + 24개월 기산일(등록일 vs 시험 합격일, 당일 vs 전일) 원문 확인.
- **[Q2]** 효력(`≥ 2027-08-05`) 및 출생(`1992-01-01` vs `1992-01-02`) 경계 포함 여부.
- **[Q3]** 229236 2026 승인 대기 문구(`registration_pending` type 신설 여부).
- **[Q4]** 업종 전환 기본 6개월 창(`NEAR_EXPIRY_DEFAULT_MONTHS`)·공지일 기준 및 추정 조건의 명단 자기신고 우선 규칙(`DT-020-33`).
- **[Q5]** 2026 EPS 업종 5종 목록 및 조선업 별도 포함 여부.
- **[Q6]** 나이 조건(`"aged 20–35"`)용 `age_range` type 추가 여부.
- **[Q7]** 010 입력 계약 가정 *(T-03 r2에서 1:1 정합 완료, 승인 시 Q7 닫기 가능)*.
- **[Q8]** 000 §3.3 API 표에 `PUT /me/notices/{id}/self-report` 및 020 오류 코드 5종 추가.
- **[Q9]** 030 `SentAlert` 필드 확인 *(T-04 r3에서 `030 Q6`로 일치 확인, 020 참조 정리 필요)*.
- **[Q10]** 이유 코드 16개의 미니앱 UI 키 축약 방식 *(040에서 조건 type별 키 + 기준값 조합으로 해결)*.
- **[Q11]** `needs_check` 알림 발송 빈도 및 `not_eligible`→`eligible` 전환 시 `new_notice` 발송 정책 확인.
- **[Q12]** EPS-TOPIK 점수 범위 0~200 및 `selected=true` 시 모든 알림 중지 정책 확인.
- **[Q13]** 용어집 후보: `expiry_window`, `registered_ym`, `condition_group`, `inferred`, `self_report`, `selected`, `phase`, `alert_intent`, `days_left`, `boundary_month`.
- **[Q14]** 010 `snapshot_at` 필드 정합 *(T-03 r2에서 동일 이름으로 맞춤, 닫기 가능)*.

### 4.4 `030-bot-notifier` ([docs/specs/030-bot-notifier.md#L275-L287](../docs/specs/030-bot-notifier.md#L275-L287))
- **[Q1]** Telegram Bot API의 `user.allows_write_to_pm`·`write_access_allowed` 서비스 메시지 및 403 `description` 세분화(`blocked` vs `not_allowed`) 공식 문서 확인.
- **[Q2]** `WebApp.downloadFile`(Bot API 8.0+) 서버 응답 요건(헤더·CORS) 공식 문서 확인.
- **[Q3]** 텔레그램 발송 속도 한도(전체 25/초, 단일 chat 1/초) 공식 문서 확인.
- **[Q4]** uz·ru·en 봇 템플릿 작성·검수, 날짜 형식(`YYYY-MM-DD`), 전역 메뉴 버튼 문구 확정.
- **[Q5]** 000 §3.3·§3.5에 030 API·오류 코드·환경변수 반영.
- **[Q6]** 차단 해제 뒤 과거 공지 알림 따라잡기(`AC-030-3`) 정책 확인 및 020 `SentAlert` 참조 맞춤.
- **[Q7]** 040·010 연동 계약 *(040은 T-05 r2에서 1:1 반영 완료, 010 §3.5에 `NoticeDetail.calendar_url`만 반영 필요)*.
- **[Q8]** `TelegramChannel`의 ADR-0002 개인정보 전환과의 차이, 채널 언어(`uz`), `startapp` 64자 제한·채널 `web_app` 버튼 제약, 원복 `deadline_changed` 미재게시 확인.
- **[Q9]** 제안 상수값(`pending` 10분, 재시도 3회, 요청 10초, 429 대기 30초, 재요청 60초, 캘린더 알림 D-7/D-2 09:00).
- **[Q10]** 같은 기준일 내 마감 A→B→A→B 왕복 시 두 번째 A→B가 `dedupe_key`에 막히는 경계 수용 여부.
- **[Q11]** `expiry_90d` 메시지에 이주청 뉴스 목록 링크 첨부 여부.
- **[Q12]** 용어집 후보: `dm_status`, `sent_alert`, `dedupe_key`, `claim`, `recipient`, `delivery`, `bucket_channel`, `no_brokerage_notice`, `ics`.

### 4.5 `040-miniapp-ui` ([docs/specs/040-miniapp-ui.md#L277-L289](../docs/specs/040-miniapp-ui.md#L277-L289))
- **[Q1]** `demo:<slug>` 허용 문자 정규식(`[A-Za-z0-9_-]{1,40}`) 및 `start_param` 64자(base64url 최대 46바이트) 제약 확인.
- **[Q2]** `WebApp.downloadFile`(8.0+) 콜백/오류 이벤트와 `requestWriteAccess`(6.9+) 재호출 동작 공식 문서 확인.
- **[Q3]** UI 키 50개 한도(040 43개 + 050 6개) 상향 또는 관리자 화면 제외 여부.
- **[Q4]** 카드 첫 조건 줄 요약 방식(`eligible`이면 생략)의 현장 이해도 확인.
- **[Q5]** uz·ru·en 문구 현지 검수 및 `industry.*`·`fraud.body` 공식 표현 사용 여부.
- **[Q6]** 사기 대응 링크·1282 운영 시간 재확인 및 공식 입장 인용 언어 정책.
- **[Q7]** 010 §3.5 `NoticeDetail.calendar_url` 반영 및 영어 원문 `documents`·`submit_where` 번역 표시 여부.
- **[Q8]** 등록 연·월 선택 범위(기준일 − 4년) 및 `birth_boundary_year` 해소용 생일 입력 추가 여부.
- **[Q9]** 공개 Pages 배포에서 브라우저 포트폴리오 방문자용 별도 개발 API 배포 vs 녹화 영상 선택.
- **[Q10]** 언어 중립 표기(`[DEMO]`·`[CACHED]`·`[MOCK]`·`D-n`·언어 이름)를 UI 키 밖 상수로 두는 것의 `REQ-000-20` 합치 여부.
- **[Q11]** 마감된 공지 목록(`include_closed=true`) P1 보류 확인.
- **[Q12]** 용어집 후보: `mini_app`, `telegram_port`, `deep_link`, `write_access`, `condition_row`, `calendar_ics`, `fraud_offer`, `clock_banner`.

### 4.6 `050-transparency-demo` & `scenario-2027-07-04` ([050 §7](../docs/specs/050-transparency-demo.md#L256-L270), [시나리오 §6](../docs/demo/scenario-2027-07-04.md#L161-L166))
- **[Q1]** 000 §3.3·§3.5에 `GET /admin/notices/{id}/trace`·`POST /admin/demo/reset`·`demo_mode_required`·`DEMO_TELEGRAM_IDS` 추가 및 `job_runs` 소유 결정.
- **[Q2]** 010 `extraction_runs`에 `run_id`·`version` 추가, `PipelineRunRequest.path` 단위(단일 디렉터리) 확정, `notice_versions`의 이슈 없는 보류 사유 칸 추가.
- **[Q3]** `[DEMO]` `source_url`(이주청 영어 뉴스 목록 URL) 확인.
- **[Q4]** 리플레이 `[CACHED]` 시각(2026-12-13 > 2026-10-08) 설명 vs `[REPLAY]` 표기 도입.
- **[Q5]** 전역 기준일과 실제 사용자 공존 시 시연 전용 배포 분리 여부.
- **[Q6]** 시연 시간 `pipeline`·`remind` cron 중지 방법 및 실수 방지 장치.
- **[Q7]** 텔레그램 데스크톱에서 관리자 미니앱 `initData` 동일 동작 여부 확인(이주청 역할 = 페르소나 E 겸임 제안).
- **[Q8]** 관리자 화면 UI 키 6개 + 영어 계약 코드 직접 노출의 심사위원 가독성 및 50키 한도 포함 여부.
- **[Q9]** `T07-Q1~Q3` 결정에 따른 리플레이 기대값·장면 1 멘트 동기화.
- **[Q10]** 질의응답 시 `[DEMO]` 픽스처를 실제 Qwen(`llm=live`)으로 호출하는 장면 포함 여부.
- **[Q11]** 시연 초기화(`POST /admin/demo/reset`)의 보호 경계(`demo_mode` + `DEMO_TELEGRAM_IDS`) 충분성.
- **[Q12]** 제안 상수값(`abandoned` 30분, 프리셋 3초 간격/5분 한도, 최근 실행 10개, UI 키 6개).
- **[Q13]** `[DEMO]` 가상 공지(`FICTIONAL NOTICE` 제목 + 본문 밖 안내)의 오해 방지 충분성.
- **[Q14]** 용어집 후보: `trace`, `quote_check`, `target`, `reached`, `lag_days`, `job_run`, `demo_preset`, `demo_reset`, `demo_account`.
- **[시나리오 S1~S4]** ADR-0003 시연 날짜(2027-07-04) 변경 시 연동 갱신, 무대 멘트 언어 및 현지 검수자 지정, 프로젝터 미러링·장면 3 동시 진행 순서, 장면 1 사전 실행 여부.

### 4.7 T-07 실제 공지 픽스처 ([fixtures/README.md#L60-L82](../fixtures/README.md#L60-L82))
- **[T07-Q1~Q4]** 229236 원문 해석 4건: ① 효력 OR ② 승인 대기, ③ 80점 OR ④ 자격증 대안, `"born after January 1, 1992"`(`1992-01-02` vs `1992-01-01`), `'🚫 Note'` 결격 사유 조건 제외.
- **[T07-Q5~Q8]** spec-픽스처 세부 규칙: `AC-010-1` 쉼표 공백 오타 및 `body_text` 추출 규칙, `content_hash` 미기재, `Condition.id` JSON 직렬화 규칙, `ConditionResult.threshold`/`user_value` 문자열 형식(`pass` 조건의 `null` vs `040 DT-040-20` 표시).
- **[T07-Q9~Q14]** 2026-12-13 수정판 스냅샷 시각, 게시 시각 시간대 미표시, 231352 선발 기간(`19–23 October`) 오선택 방지 프롬프트/규칙 필요성, 229236 `"for the manufacturing sector"` 업종 조건 여부, `fetched_at` 출처(`Date` 헤더 vs `RealClock`), 원문 해석 확인용 `/ru/`·`/uz/` 4쪽 열람(미저장)의 범위 수용 여부.

---

## 5. 남은 워크트리·브랜치

- **없음.** 모든 작업 브랜치(`task/T-01`~`task/T-07`)를 `night/2026-12-12`에 `--no-ff` 병합했고, 워크트리(`.worktrees/T-01`~`T-07`)·코더 pane·작업 브랜치를 모두 정리했습니다.
- 현재 체크아웃: `C:\Users\guszh\uz_agents` (`night/2026-12-12`), Herdr `w7` pane: `orch`(`w7:p1`), `reviewer`(`w7:p2`), `watchdog`(`w7:p3`)만 유지.

---

## 6. 사용량 및 실행 특이사항

| 항목 | 값 |
|---|---|
| 시작 `agy usage` | Gemini 주간 **92%** / 5시간 **99%** (실측 91% / 98%) |
| 종료 `agy usage` | Gemini 주간 **69%** / 5시간 **29%** · Claude/GPT 주간 100% / 5시간 100% |
| Gemini 주간 잔량 소모 | -23%p (종료 시 69%, 멈춤 기준 30% 대비 여유) |
| 코더 사용 한도 걸린 횟수 | **0회** (`coder-t-01`~`coder-t-07` 전원 한도 중단 없이 완료) |
| 총 리뷰 라운드 | 14회 (평균 2.0회/작업, 전원 최종 PASS) |

- **특이사항:** 초기 야간 구간(12-12 01:18~09:33, 12-12 10:44~12-13 16:03)에 Windows AppContainer 샌드박스 오류(`-1073741502`)로 인한 샌드박스 밖 실행 승인 창에 `orch`가 대기했습니다. 사용자께서 권한 설정을 변경하신 12-13 16:45 이후에는 T-04·T-05·T-06·T-07의 작성·리뷰·병합·정리가 무인으로 연속 완료되었습니다.
