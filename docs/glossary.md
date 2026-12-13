# 용어집

코드에서는 `코드 이름` 열을 쓴다. 우즈벡어·러시아어 칸이 `?`인 것은 확인되지 않은 것이라 현지 팀원이나 이주청 원문으로 검수한다.

| 한국어 | 코드 이름 | English | O‘zbekcha | Русский | 뜻 |
|---|---|---|---|---|---|
| 고용허가제 | `eps` | Employment Permit System (EPS) | ? | ? | 한국이 송출국과 협약해 외국인 근로자를 받는 제도 |
| 외국인구직자 명부 | `spas_roster` | SPAS job seeker roster | ? | ? | HRDK가 관리하는 명부. 한국 사용자는 여기서 근로자를 고른다 |
| 명부 효력 | `validity` | roster validity | ? | ? | 명부에 올라 있는 기간. 2년이며 우즈벡 이주청이 늘릴 수 없다 |
| 효력 만료 월 | `expiry_month` | validity expiry month | ? | ? | 이 서비스가 사용자 입력으로 계산하는 값 |
| 비전문취업 체류자격 | `e9` | E-9 visa | ? | ? | 고용허가제 근로자의 한국 체류자격 |
| 한국어능력시험(EPS) | `eps_topik` | EPS-TOPIK | ? | ? | 명부에 오르기 위한 한국어 시험 |
| 기능시험 | `skills_test` | skills test | ? | ? | EPS-TOPIK 뒤 보는 기능 시험 |
| 한국산업인력공단 | `hrdk` | HRD Korea | ? | ? | 한국 쪽 시험·명부 운영 기관 |
| 이주청 | `migration_agency` | Migration Agency (under the Cabinet of Ministers) | ? | Агентство миграции при Кабинете Министров | 우즈벡 쪽 EPS 송출 기관. 공지·접수 주체이자 지불 주체 |
| 이주청 지부 | `agency_branch` | territorial branch | ? | ? | 사용자가 서류를 직접 내는 곳 |
| 콜센터 1282 | `hotline_1282` | short number 1282 | ? | ? | 이주청 상담 번호(근무 시간만) |
| 업종 전환 | `sector_switch` | sector switch (manufacturing → service) | ? | ? | 만료 임박 제조업 후보를 서비스업으로 돌리는 대체 경로. 명단 포함자만 |
| 조선 훈련 선발 | `shipbuilding_training` | shipbuilding training selection | ? | ? | 이주청과 HD현대중공업의 훈련 선발. 효력 조건이 있다 |
| 효력 조건 | `validity_after` | validity condition | ? | ? | "효력이 기준일 뒤 N개월 이상 남은 사람" 형태의 공지 조건 |
| 명단 포함 | `on_list` | on the list | ? | ? | 공지가 이름 명단으로 대상을 정할 때. 사용자가 스스로 표시한다 |
| 기초계산단위 | `bca` | base calculation amount (BCA) | bazaviy hisoblash miqdori (BHM) | базовая расчётная величина (БРВ) | 우즈벡 법정 금액 단위. 10 BCA = 440만 숨(2026-10) |
| 근거 인용 | `evidence_quote` | evidence quote | — | — | LLM이 조건마다 내는 원문 인용. 원문에 그대로 있어야 한다 |
| 해당 / 비해당 / 확인 필요 | `eligible` / `not_eligible` / `needs_check` | — | ? | ? | 판정 결과 |
| 기준일 | `business_date` | business date | — | — | `BusinessClock.today()`가 돌려주는 서비스 기준 날짜 (`Asia/Tashkent`) |
| 실제 시각 | `real_time` | real time | — | — | `RealClock`이 돌려주는 실제 시스템 시각(인증·로그·기록용) |
| 출처 종류 | `source_kind` | source kind | — | — | `live` · `snapshot` · `demo_fixture` |
| 리플레이 | `replay` | replay | — | — | 실제 2026 공지 스냅샷을 과거 기준일(2026-10-08)로 재실행해 검증 |
| 시연 모드 | `demo_mode` | demo mode | — | — | `clock_source != "system"`인 상태 |
| 작업 / 작업 실행 기록 | `job` / `job_run` | job / job run | — | — | `pipeline` · `remind` 작업과 그 실행 이력(`job_runs`) |
| 미니앱 초기 데이터 | `init_data` | initData | — | — | 텔레그램 미니앱 서명 인증 문자열 |
| 공지 id / 본문 | `notice_id` / `body_text` | notice ID / body text | — | — | `govuz:<번호>` · `tme:<번호>` · `demo:<slug>`, 첨부 링크 제거 후 원문 텍스트 |
| 판 / 유효 판 | `version` / `current_version` | notice version / active version | — | — | 해시별 공지 판 번호와 `verification=passed`인 최신 판 |
| 접수 시작 / 마감 / 게시일 | `open_on` / `deadline` / `published_on` | open date / deadline / published date | ? | ? | 공지 접수 기간과 게시일(코드 해석값) |
| 효력 기준일 | `anchor_date` | validity anchor date | — | — | 효력 조건 "날짜 D 뒤 N개월"의 D (`business_date`와 구분) |
| 보류 / 기회·안내 공지 | `held` / `opportunity`·`info` | held / opportunity·info notice | — | — | 검증 실패로 발송 보류된 판, 신청 대상 기회 공지와 일반 안내 |
| 대체 그룹 / 판 이력 | `alt_group` / `notice_event` | alternative group / notice event | — | — | LLM OR 묶음 키와 `notice_verified` · `deadline_changed` 감사 기록 |
| 등록 승인 대기 | `registration_pending` | registration pending | ? | ? | 신규 시험 합격 후 SPAS 명부 등록 승인 중인 대상군 조건 |
| 등록 연·월 / 만료 구간 | `registered_ym` / `expiry_window` | registration year-month / expiry window | ? | ? | 사용자 등록 연·월과 계산된 만료 날짜 범위 `[expiry_earliest, expiry_latest]` |
| 경계 월 / 추정 조건 | `boundary_month` / `inferred` | boundary month / inferred condition | — | — | 만료 월이 기준 날짜에 걸쳐 `unknown`인 경우, 공지에 없는 값을 기본값으로 채운 조건 |
| 조건 묶음 / 자기 신고 / 선발됨 | `condition_group` / `self_report` / `selected` | condition group / self-report / selected | — | — | OR 묶음 번호, 명단 포함 자기 표시(`yes`·`no`·`null`), 근로계약 선발 여부 |
| 공지 단계 / 남은 일수 | `phase` / `days_left` | notice phase / days left | — | — | `upcoming`·`open`·`closed` 단계와 `deadline − today` |
| 알림 의도 / 발송 기록 | `alert_intent` / `sent_alert` | alert intent / sent alert | — | — | 020이 산출한 발송 대상과 030이 저장한 발송 이력 |
| DM 허용 상태 / 멱등 키 / 선점 | `dm_status` / `dedupe_key` / `claim` | DM status / dedupe key / claim | — | — | `allowed`·`not_allowed`·`blocked`, 중복 발송 방지 키, 발송 전 `pending` 선점 |
| 받는 곳 / 발송 묶음 / 묶음 채널 | `recipient` / `delivery` / `bucket_channel` | recipient / delivery / bucket channel | — | — | `dm:`·`channel:`·`log` 수신처, 메시지 묶음, 만료 월별 공개 채널 모드 |
| 비알선 문구 / 캘린더 파일 | `no_brokerage_notice` / `calendar_ics` | no-brokerage notice / `.ics` file | ? | ? | 접수 대행 금지·원문 링크 안내 문구(constitution 4)와 RFC 5545 마감 캘린더 |
| 미니앱 / 래퍼 / 공지 지정 | `mini_app` / `telegram_port` / `deep_link` | Mini App / TelegramPort / deep link | — | — | 텔레그램 미니앱, `RealWebApp`·`MockWebApp` 래퍼, `?notice=`·`start_param` 진입 |
| 쓰기 권한 / 조건 줄 / 사기 의심 제안 / 시연 배너 | `write_access` / `condition_row` / `fraud_offer` / `clock_banner` | write access / condition row / fraud offer / clock banner | — | — | 봇 선제 알림 허용, 조건별 근거 UI 행, 사기 대응 안내, 시연 기준일 상단 배너 |
| 판단 과정 / 인용 확인 | `trace` / `quote_check` | decision trace / quote check | — | — | 050 관리자 판단 과정 보기와 인용별 검증 결과 |
| 대상자 / 도달 / 게시→알림 지연 | `target` / `reached` / `lag_days` | target / reached / notification lag | — | — | `eligible`·`needs_check` 인원, `sent` 도달 수, `first_sent_on − published_on` |
| 시연 프리셋 / 시연 초기화 / 시연 계정 | `demo_preset` / `demo_reset` / `demo_account` | demo preset / demo reset / demo account | — | — | 050 고정 시연 버튼, `demo:`·시연 계정 데이터 초기화, `DEMO_TELEGRAM_IDS` 계정 |
