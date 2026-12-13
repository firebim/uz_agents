# 020: 효력 계산·자격 판정

## 메타
| 항목 | 값 |
|---|---|
| ID | 020 |
| 상태 | Draft |
| Intent | [intent.md §2 문제, §3 '판정이 맞다'](../intent.md) |
| ADR | [ADR-0002](../decisions/0002-direct-bot-privacy-deferred.md)(프로필 서버 저장), [ADR-0003](../decisions/0003-demo-clock.md)(Clock), [ADR-0004](../decisions/0004-sdd-format.md)(결정표) |
| 코드 SSOT | `backend/app/rules/`, `backend/app/schemas/eligibility.py` (구현 후) |
| 의존 | 000(Clock·인증·API 표·출처 표시), 010(공지·조건 입력) |

## 1. 목적과 범위
- 목적: 사용자 프로필로 명부 효력 만료 구간을 계산하고, 010이 검증한 공지 조건을 결정론적 규칙으로 사람마다 판정해 `eligible`·`not_eligible`·`needs_check`와 그 이유를 낸다. 알림을 보낼 시점(알림 의도)도 정한다([constitution](../constitution.md) 1).
- 포함:
  - 프로필 검증과 만료 구간 계산(등록 연·월, 정확한 만료일 선택 입력)
  - 조건 7종 평가: `validity_after`, `expiring_within_months`, `on_list`(자기 신고), `birth_year_range`, `min_score`, `industry`, `other`
  - 조건 묶음(묶음 안 OR, 묶음끼리 AND)으로 결과 조합
  - 공지 단계(`upcoming`·`open`·`closed`)와 알림 의도 5종: 새 공지, 마감 D-7·D-2, 마감 변경, 만료 90일 전
  - API: `GET /me`, `PUT /me/profile`, `GET /opportunities`, `PUT /me/notices/{id}/self-report`
- 제외:
  - LLM 호출·조건 추출·인용 검증·날짜 해석(010)
  - 발송, 알림 문구, 발송 기록 저장, .ics(030). 화면(040). 판단 과정 화면·대시보드 집계(050)

### 1.1 이 spec에서 쓰는 말
- **만료 구간(expiry window):** 사용자의 효력 만료일이 있을 수 있는 날짜 범위 `[expiry_earliest, expiry_latest]`. 등록 연·월만 알면 만료 월 한 달 전체이고, 정확한 만료일을 넣으면 하루다.
- **평가값:** 조건 하나의 결과 `pass`·`fail`·`unknown`. `unknown`은 사용자 값이 모자라거나 경계에 걸려 정할 수 없다는 뜻이다.
- **조건 묶음(`group`):** 같은 묶음의 조건은 하나만 맞으면 되고(OR), 공지는 모든 묶음을 채워야 한다(AND).
- **추정 조건(`inferred`):** 공지가 기준일·개월 수를 적지 않아 020 기본값으로 채운 조건.
- **자기 신고(`self_report`):** 사용자가 공지마다 표시하는 명단 포함 여부 `yes`·`no`·`null`(모름). 명단 파일은 보지 않는다([constitution](../constitution.md) 3).
- **기준일 `today`:** 000의 `BusinessClock.today()`. **`days_left`** = `deadline − today`(일).
- **알림 의도(`AlertIntent`):** "지금 이 사람에게 이 종류 알림을 보내야 한다"는 020의 결과. 문구와 발송은 030이 한다.
- **`add_months(d, n)`:** 날짜 `d`에 n개월을 더한다. 그 달에 같은 날이 없으면 그 달 마지막 날로 한다(2026-08-31 + 6 → 2027-02-28).

## 2. 동작 규칙
### 2.1 시스템 동작 (EARS)
**판정**
- **REQ-020-1** THE SYSTEM SHALL 만료·판정·단계·알림 의도 계산을 `backend/app/rules/`의 순수 함수로 두고, 기준일은 호출하는 쪽이 `BusinessClock.today()`로 구해 넘긴 인자 `today`로만 받으며, 이 모듈 안에서 Clock·DB·네트워크·`backend/app/llm/`을 쓰지 않는다(REQ-000-1·28).
- **REQ-020-2** THE SYSTEM SHALL 판정(`evaluate`)을 프로필·공지·조건·자기 신고만의 함수로 만들어 기준일에 의존하지 않게 한다. 기준일은 프로필 검증, 공지 단계, 알림 의도에만 쓴다.
- **REQ-020-3** THE SYSTEM SHALL 판정 대상을 010이 `kind=opportunity`이고 `verification=passed`로 넘긴 공지로 한정하고, 그 밖의 공지에는 판정 행도 알림 의도도 만들지 않는다([constitution](../constitution.md) 2).
- **REQ-020-4** WHEN 사용자가 `PUT /me/profile`로 프로필을 저장하면 THE SYSTEM SHALL DT-020-1~5·61·62로 검증하고 만료 구간을 계산한 뒤, 그 사용자를 모든 판정 대상 공지(`closed` 포함)에 대해 다시 판정해 저장하고 `MeResponse`를 돌려준다. 바뀌지 않은 행은 REQ-020-7로 건너뛴다.
- **REQ-020-5** WHEN `pipeline`의 evaluate 단계가 실행되면 THE SYSTEM SHALL 프로필이 있는 모든 사용자를 모든 판정 대상 공지(`closed` 포함)에 대해 판정하고, `input_hash`가 바뀐 행만 저장한다(REQ-020-7). 판정은 기준일과 무관하므로(REQ-020-2) 시연 기준일을 바꿔도 다시 판정할 필요가 없다.
- **REQ-020-6** WHEN 사용자가 `PUT /me/notices/{id}/self-report`로 명단 포함 여부를 바꾸면 THE SYSTEM SHALL 그 공지만 다시 판정해 `Opportunity`를 돌려준다. 공지가 없거나 판정 대상이 아니면(REQ-020-3) 404(`notice_not_found`), 그 공지에 `on_list` 조건이 없으면 422(`on_list_not_applicable`)를 주고 신고를 저장하지 않는다.
- **REQ-020-7** WHEN 같은 (사용자, 공지)를 다시 판정할 때 `input_hash`(판정에 쓰는 프로필 필드, 조건 id·type·group·params·`evidence_quote`, 공지 `published_on`, 자기 신고, `RULES_VERSION`의 해시)가 저장된 값과 같으면 THE SYSTEM SHALL 판정 행을 바꾸지 않는다(REQ-000-18).
- **REQ-020-8** THE SYSTEM SHALL 판정마다 모든 조건의 평가값을 남기고, `fail`·`unknown` 조건에는 이유 코드, 비교한 기준값, 사용자 값, 그 조건의 `evidence_quote`를 붙인다(040 이유 표시, 050 판단 과정 화면). `selected=true`여도(DT-020-35) 조건 평가값은 모두 채운다. `codes`는 중복 없이 (`group`, `condition_id`) 순서로 쌓는다.
- **REQ-020-9** IF 조건 type이 7종 밖이거나 params가 §3.3에서 그 type이 요구하는 필드·제약을 갖추지 않으면 THEN THE SYSTEM SHALL 그 조건을 `other`로 보고 `unknown`(`unsupported_condition`)으로 평가하며, 판정을 멈추지 않는다.
- **REQ-020-10** IF 프로필이 없는 사용자가 `GET /opportunities`나 `self-report`를 부르면 THEN THE SYSTEM SHALL 409(`profile_required`)를 준다.

**알림 시점**
- **REQ-020-11** WHEN `pipeline`의 notify 단계가 실행되면 THE SYSTEM SHALL 그 실행의 기준일로 DT-020-50·56(새 공지·마감 변경)만 계산하고, WHEN `remind` 작업이 실행되면 DT-020-50~60 전부(새 공지는 notify 실패를 따라잡는 용도)를 계산해 알림 의도를 030에 넘긴다. '보낸 기록'은 030이 저장한 (사용자, 공지, kind, 그때의 `deadline`, 보낸 기준일, 보낸 실제 시각 `sent_at`)을 `sent_at` 순서로 읽는다.
- **REQ-020-12** IF 한 실행에서 같은 사용자·같은 공지에 알림 의도가 둘 이상 생기면 THEN THE SYSTEM SHALL `deadline_changed` > `new_notice` > `deadline_d2` > `deadline_d7` 순서로 하나만 낸다. 낸 의도는 그 `days_left`에서 더 낮은 순위의 의도를 덮은 것으로 센다(DT-020-53·54).
- **REQ-020-13** IF 사용자의 `selected`가 `true`이면 THEN THE SYSTEM SHALL 그 사용자에게 어떤 알림 의도도 내지 않는다.
- **REQ-020-14** THE SYSTEM SHALL `expiry_90d`를 공지와 상관없이 같은 `expiry_earliest` 값마다 한 번만 낸다.
- **REQ-020-15** THE SYSTEM SHALL `Opportunity`와 공지가 있는 `AlertIntent`에 공지의 `source_kind`·`source_url`·`snapshot_at`(스냅샷 저장 시각, `source_kind=snapshot`일 때 필수)을 그대로 실어 030·040이 출처 표시를 붙이게 한다(REQ-000-30, DT-000-13·14).

### 2.2 결정표
**만료 구간** (REQ-020-4). 만료 월 = `registered_ym` + 24개월(명부 효력 2년, [Q1](#7-열린-질문)). 정확한 만료일을 넣으면 구간과 `expiry_month`(그 날짜의 `YYYY-MM`)가 모두 그 값을 따른다. 검사는 DT-020-4 → DT-020-5 순서이고 처음 걸린 오류 하나만 낸다.

| ID | `registered_ym` | `expiry_date_exact` | 기준일 | 결과 | 이유 코드 |
|---|---|---|---|---|---|
| DT-020-1 | 2025-02 | 없음 | 2026-10-08 | 만료 월 2027-02, 구간 [2027-02-01, 2027-02-28] | - |
| DT-020-2 | 2026-02 | 없음 | 2026-10-08 | 만료 월 2028-02, 구간 [2028-02-01, 2028-02-29] (윤년) | - |
| DT-020-3 | 2025-02 | 2027-02-14 | 2026-10-08 | 만료 월 2027-02, 구간 [2027-02-14, 2027-02-14] | - |
| DT-020-61 | 2024-11 | 2026-12-01 | 2026-10-08 | 만료 월 2026-12(정확한 날 기준), 구간 [2026-12-01, 2026-12-01] | - |
| DT-020-4 | 2026-11 (기준일의 달보다 뒤) | 상관없음 | 2026-10-08 | 422 | `registration_in_future` |
| DT-020-5 | 2025-02 (기준일의 달 이하) | 2025-02-01 이전 날짜 | 2026-10-08 | 422 | `expiry_before_registration` |
| DT-020-62 | 2026-11 | 2026-10-15 | 2026-10-08 | 422 (DT-020-4가 먼저) | `registration_in_future` |

**조건 하나 평가** (REQ-020-8·9). 사용자 값이 구간 `[lo, hi]`일 때 "값 ≥ T"는 `lo ≥ T` → `pass`, `hi < T` → `fail`, 그 밖 → `unknown`이다. "값 ≤ T"는 `hi ≤ T` → `pass`, `lo > T` → `fail`, 그 밖 → `unknown`. 출생 연도 `Y`의 구간은 `[Y-01-01, Y-12-31]`이다. `anchor_date`가 `null`이면 공지 `published_on`을, `expiring_within_months`의 `months`가 `null`이면 `NEAR_EXPIRY_DEFAULT_MONTHS = 6`을 쓰고 조건을 `inferred`로 표시한다([Q4](#7-열린-질문)). 경계는 모두 포함이다.

| ID | type · params | 규칙 | 사용자 값 | 평가 | 이유 코드 |
|---|---|---|---|---|---|
| DT-020-10 | `validity_after` anchor 2027-02-05, months 6 | 만료 ≥ T = 2027-08-05 | 만료 월 2027-09 | `pass` | - |
| DT-020-11 | 위와 같음 | 위와 같음 | 만료 월 2027-08 | `unknown` | `validity_boundary_month` |
| DT-020-12 | 위와 같음 | 위와 같음 | 만료 월 2027-02 | `fail` | `validity_too_short` |
| DT-020-13 | 위와 같음 | 위와 같음 | 정확한 만료일 2027-08-05 | `pass` | - |
| DT-020-14 | 위와 같음 | 위와 같음 | 정확한 만료일 2027-08-04 | `fail` | `validity_too_short` |
| DT-020-15 | `validity_after` anchor 2026-08-31, months 6 | 만료 ≥ T = 2027-02-28 (말일 보정) | 정확한 만료일 2027-02-28 | `pass` | - |
| DT-020-16 | `expiring_within_months` anchor 2026-10-08, months 6 | anchor ≤ 만료 ≤ T = 2027-04-08 | 만료 월 2026-12 | `pass` | - |
| DT-020-17 | 위와 같음 | 위와 같음 | 만료 월 2027-04 | `unknown` | `expiry_window_boundary_month` |
| DT-020-18 | 위와 같음 | 위와 같음 | 만료 월 2027-09 | `fail` | `expiry_not_near` |
| DT-020-19 | 위와 같음 | 위와 같음 | 만료 월 2026-09 | `fail` | `already_expired` |
| DT-020-63 | 위와 같음 | 위와 같음 | 만료 월 2026-10 (`lo < anchor ≤ hi`) | `unknown` | `expiry_window_boundary_month` |
| DT-020-20 | `expiring_within_months` anchor `null`, months `null`, 공지 `published_on` 2026-10-08 | `inferred`, T = 2027-04-08 | 만료 월 2027-02 | `pass` (`inferred=true`) | - |
| DT-020-21 | `birth_year_range` 1992-01-01 ~ 2006-12-31 | born_from ≤ 생일 ≤ born_to | 1996 | `pass` | - |
| DT-020-22 | 위와 같음 | 위와 같음 | 1991 | `fail` | `birth_out_of_range` |
| DT-020-23 | `birth_year_range` 1992-06-01 ~ `null` | 위와 같음 | 1992 | `unknown` | `birth_boundary_year` |
| DT-020-24 | `birth_year_range` 아무 값 | 위와 같음 | 없음 | `unknown` | `birth_year_missing` |
| DT-020-25 | `min_score` 80 | 점수 ≥ 80 | 80 | `pass` | - |
| DT-020-26 | 위와 같음 | 위와 같음 | 79 | `fail` | `score_below_min` |
| DT-020-27 | 위와 같음 | 위와 같음 | 없음 | `unknown` | `score_missing` |
| DT-020-28 | `industry` [`manufacturing`] | 업종 ∈ 목록 | `manufacturing` | `pass` | - |
| DT-020-29 | 위와 같음 | 위와 같음 | `service` | `fail` | `industry_mismatch` |
| DT-020-30 | `on_list` | 자기 신고 | `yes` | `pass` | - |
| DT-020-31 | 위와 같음 | 위와 같음 | `no` | `fail` | `on_list_no` |
| DT-020-32 | 위와 같음 | 위와 같음 | `null` | `unknown` | `on_list_unknown` |
| DT-020-33 | `inferred` 조건 아무것, 같은 공지에 `on_list` 조건이 있음 | 자기 신고 `yes`면 명단이 우선 | 평가가 `fail`·`unknown`이어도 | `pass` | - |
| DT-020-64 | `inferred` 조건, 같은 공지에 `on_list` 조건 없음(재추출 전 `yes` 신고가 남아 있어도) | 명단 우선 없음 | 상관없음 | 원래 평가값 | 원래 이유 코드 |
| DT-020-34 | `other`, 모르는 type, params 빠짐·제약 위반 | - | 상관없음 | `unknown` | `unsupported_condition` |

**결과 조합** (REQ-020-2). 묶음 평가: 묶음 안에 `pass`가 하나라도 있으면 `pass`, 모두 `fail`이면 `fail`, 그 밖은 `unknown`.

| ID | `selected` | 조건 | 묶음 평가 | 결과 | 이유 코드(`codes`) |
|---|---|---|---|---|---|
| DT-020-35 | `true` | 상관없음 | 계산은 함(REQ-020-8) | `not_eligible` | `already_selected`만 |
| DT-020-36 | `false` | 0개 | - | `eligible` | `no_conditions` |
| DT-020-37 | `false` | 1개 이상 | 모두 `pass` | `eligible` | - |
| DT-020-38 | `false` | 1개 이상 | `fail` 묶음이 하나라도 있음(다른 묶음이 `unknown`이어도) | `not_eligible` | `fail` 묶음 안 조건들의 코드 |
| DT-020-39 | `false` | 1개 이상 | `fail` 없음, `unknown` 묶음 있음 | `needs_check` | `unknown` 묶음 안 조건들의 코드 |
| DT-020-40 | `false` | 묶음 {`fail`, `pass`} + 나머지 `pass` | 그 묶음 `pass` | `eligible` | - |
| DT-020-41 | `false` | 묶음 {`fail`, `unknown`} + 나머지 `pass` | 그 묶음 `unknown` | `needs_check` | 그 묶음의 `fail`·`unknown` 코드 |

**공지 단계** (REQ-020-11). `open_on`·`deadline`이 `null`이면 그 비교는 건너뛴다.

| ID | `deadline` | `open_on` | 단계 |
|---|---|---|---|
| DT-020-45 | `< today` | 상관없음 | `closed` |
| DT-020-46 | `≥ today` 또는 `null` | `> today` | `upcoming` |
| DT-020-47 | `≥ today` 또는 `null` | `≤ today` 또는 `null` | `open` |

**알림 의도** (REQ-020-11~14). '최근 기록'은 이 공지의 보낸 기록 중 `sent_at`이 가장 늦은 것이다. '현재 마감 기록'은 `sent_at` 순서로 보아 끝에서부터 `deadline`이 지금 공지 `deadline`과 같은 기록이 이어지는 부분(마지막 마감 변경 뒤의 기록)이다. `deadline` 비교에서 `null == null`은 같고 `null`과 날짜는 다르다. '보낸 날의 days_left'는 그 기록의 `deadline − 보낸 기준일`이다. 판정 열의 '대상'은 `eligible`·`needs_check`다. 어느 행에도 맞지 않으면 의도는 없다.

| ID | 판정 | 단계 | `days_left` | 보낸 기록 | 알림 의도 |
|---|---|---|---|---|---|
| DT-020-50 | 대상 | `open`·`upcoming` | 상관없음(`null` 포함) | 이 공지 기록 없음 | `new_notice` |
| DT-020-51 | `not_eligible` | 상관없음 | 상관없음 | 상관없음 | 없음 |
| DT-020-52 | 상관없음 | `closed` | - | 상관없음 | 없음 |
| DT-020-53 | 대상 | `open`·`upcoming` | 3 ~ 7 | 현재 마감 기록 중 보낸 날의 `days_left ≤ 7`인 것 없음 | `deadline_d7` |
| DT-020-54 | 대상 | `open`·`upcoming` | 0 ~ 2 | 현재 마감 기록 중 보낸 날의 `days_left ≤ 2`인 것 없음 | `deadline_d2` |
| DT-020-55 | 대상 | `open`·`upcoming` | `null` | 상관없음 | D-7·D-2 없음 |
| DT-020-56 | 대상 | `open`·`upcoming` | 상관없음 | 최근 기록의 `deadline` ≠ 지금 `deadline` | `deadline_changed` (`previous_deadline` = 최근 기록의 `deadline`) |
| DT-020-65 | 대상 | `open`·`upcoming` | 8 이상 | 이 공지 기록 있음, 최근 기록의 `deadline` = 지금 `deadline` | 없음 |
| DT-020-57 | 상관없음(`selected=true`) | 상관없음 | 상관없음 | 상관없음 | 없음(만료 알림 포함) |

만료 알림은 공지와 상관없다. `d = expiry_earliest − today`.

| ID | `selected` | `d` | 같은 `expiry_earliest`로 보낸 `expiry_90d` | 알림 의도 |
|---|---|---|---|---|
| DT-020-58 | `false` | 0 ~ 90 | 없음 | `expiry_90d` |
| DT-020-59 | `false` | 0 ~ 90 | 있음 | 없음 |
| DT-020-60 | `false` | `> 90` 또는 `< 0` | 상관없음 | 없음 |

## 3. 인터페이스와 데이터 계약
### 3.1 API (인증은 모두 initData, REQ-000-8)
| 메서드·경로 | 요청 | 응답 |
|---|---|---|
| `GET /me` | - | 200 `MeResponse` (프로필이 없으면 `profile=null`, `expiry=null`) |
| `PUT /me/profile` | `ProfileInput` | 200 `MeResponse` / 422 `invalid_request`·`registration_in_future`·`expiry_before_registration` |
| `GET /opportunities?include_closed=false` | - | 200 `list[Opportunity]` / 409 `profile_required` |
| `PUT /me/notices/{id}/self-report` | `SelfReportInput` | 200 `Opportunity` / 404 `notice_not_found`(없거나 판정 대상 아님) / 409 `profile_required` / 422 `on_list_not_applicable` |

`GET /opportunities` 정렬: 판정(`eligible` → `needs_check` → `not_eligible`), 단계(`open` → `upcoming` → `closed`), `deadline` 오름차순(`null`은 뒤), 공지 id. `include_closed=false`면 `closed`를 뺀다. `self-report` 경로는 000 §3.3 표에 아직 없다([Q8](#7-열린-질문)).

### 3.2 데이터 계약 (Draft 동안 이 표가 계약)
| 모델 | 필드 | 타입·값 |
|---|---|---|
| `Industry` | - | `manufacturing`\|`construction`\|`agriculture`\|`fishery`\|`service` ([Q5](#7-열린-질문)) |
| `ProfileInput` | `registered_ym` | `str` `YYYY-MM`, 필수 (SPAS 명부 등록 연·월) |
| | `expiry_date_exact` | `date \| null` (사용자가 아는 정확한 만료일) |
| | `industry` | `Industry`, 필수 |
| | `eps_topik_score`, `birth_year` | `int \| null` (0~200), `int \| null` (1900~기준일 연도) |
| | `selected`, `lang` | `bool`(기본 `false`, 근로계약을 받았다고 스스로 표시), `Lang \| null`(선택. 없으면 저장된 값, 처음이면 REQ-000-21 값) |
| `ExpiryInfo` | `expiry_month`, `expiry_earliest`, `expiry_latest`, `exact`, `days_to_expiry` | `YYYY-MM`, `date`, `date`, `bool`, `int`(`expiry_earliest − today`) |
| `MeResponse` | `profile`, `expiry` | `ProfileInput \| null`, `ExpiryInfo \| null` |
| `SelfReportInput` | `on_list` | `yes`\|`no`\|`null` |
| `ConditionResult` | `condition_id`, `type`, `group`, `result` | `str`, 조건 type, `int`, `pass`\|`fail`\|`unknown` |
| | `code`, `threshold`, `user_value` | `str \| null`(이유 코드), `str \| null`(기준값: ISO 날짜·구간·숫자), `str \| null`(사용자 값: 만료 구간·출생 연도·점수·업종·신고) |
| | `inferred`, `evidence_quote` | `bool`, `str` |
| `Eligibility` | `status`, `codes` | `eligible`\|`not_eligible`\|`needs_check`, `list[str]` |
| | `conditions`, `rules_version`, `evaluated_on`, `input_hash` | `list[ConditionResult]`, `str`, `date`(판정한 기준일, 기록용), `str` |
| `NoticeBrief` | `id`, `title`, `source_kind`, `source_url`, `snapshot_at` | `str`, `str`(사용자 언어, 010 요약), `SourceKind`, `str`, `datetime \| null`(`snapshot`이면 필수) |
| | `published_on`, `open_on`, `deadline`, `phase`, `days_left` | `date`, `date \| null`, `date \| null`, `upcoming`\|`open`\|`closed`, `int \| null` |
| `Opportunity` | `notice`, `eligibility`, `on_list` | `NoticeBrief`, `Eligibility`, `yes`\|`no`\|`null` |
| `AlertIntent` | `user_id`, `kind` | `int`, `new_notice`\|`deadline_d7`\|`deadline_d2`\|`deadline_changed`\|`expiry_90d` |
| | `notice_id`, `deadline`, `previous_deadline`, `days_left` | `str \| null`, `date \| null`, `date \| null`, `int \| null` |
| | `status`, `codes`, `business_date` | 판정 결과 `\| null`, `list[str]`, `date` |
| | `source_kind`, `source_url`, `snapshot_at` | `SourceKind \| null`, `str \| null`, `datetime \| null`(`snapshot`이면 필수) |
| | `expiry_earliest` | `date \| null`(`expiry_90d`일 때) |

### 3.3 010에서 받는 입력 (가정, [Q7](#7-열린-질문))
| 모델 | 필드 | 타입·값 |
|---|---|---|
| `NoticeForRules` | `id`, `kind`, `verification` | `str`, `opportunity`\|`info`, `passed`\|그 밖(010이 정함) |
| | `published_on`, `open_on`, `deadline`, `source_kind`, `source_url`, `snapshot_at` | `date`, `date \| null`, `date \| null`(접수 마지막 날, 포함), `SourceKind`, `str`, `datetime \| null`(`snapshot`이면 필수) |
| `Condition` | `id`, `notice_id`, `type`, `group`, `params`, `evidence_quote` | `str`, `str`, 7종, `int`(같은 값끼리 OR), 아래 표, `str` |

| type | `params` (날짜는 010이 인용구에서 코드로 해석한 값) |
|---|---|
| `validity_after` | `anchor_date: date \| null`, `months: int ≥ 0` — 만료 ≥ `add_months(anchor, months)` |
| `expiring_within_months` | `anchor_date: date \| null`, `months: int ≥ 1 \| null` — anchor ≤ 만료 ≤ `add_months(anchor, months)` |
| `on_list` | 없음 |
| `birth_year_range` | `born_from: date \| null`, `born_to: date \| null` (포함 경계, 둘 중 하나 이상, 둘 다 있으면 `born_from ≤ born_to`) |
| `min_score` | `min_score: int` (EPS-TOPIK 점수, 0~200) |
| `industry` | `industries: list[Industry]` (1개 이상) |
| `other` | 없음. 규칙으로 못 푸는 조건. `evidence_quote`가 "무엇을 확인할지"가 된다 |

불변식:
- `status == eligible`이면 `fail` 묶음이 없고 모든 묶음이 `pass`다(또는 조건 0개). `not_eligible`이면 `codes`에 `fail` 조건 코드나 `already_selected`가 있다. `needs_check`이면 `fail` 묶음이 없고 `unknown` 조건 코드가 하나 이상 있다.
- 같은 (프로필, 공지, 조건, 자기 신고, `RULES_VERSION`)은 기준일과 상관없이 같은 `Eligibility`(`evaluated_on` 제외)를 낸다.
- DB: 판정은 (user_id, notice_id)마다 1행, 자기 신고도 (user_id, notice_id)마다 1행이다.
- `Opportunity.notice.source_url`과 공지가 있는 `AlertIntent.source_url`은 비어 있지 않다.

## 4. 예외·폴백·보안 경계
| 상황 | 처리 | 관련 |
|---|---|---|
| 조건 params 깨짐·모르는 type | `other`로 보고 `unknown`. 공지 전체 판정은 계속 | REQ-020-9 |
| 공지 `verification`이 `passed`가 아님 | 판정·알림 없음. 이전 판정은 지우지 않고 그대로 둔다 | REQ-020-3, 010 |
| 프로필 없음 | 판정하지 않음. API는 409 | REQ-020-10 |
| `deadline < open_on` (010 오류) | 단계 결정표대로 계산하고 경고 로그만 남긴다 | DT-020-45~47 |
| `RULES_VERSION`이 바뀜 | `input_hash`가 달라져 다음 `pipeline`에서 모든 판정을 다시 계산한다 | REQ-020-7 |
| `remind` cron이 하루 빠짐 | D-7·D-2를 '그날'이 아니라 '구간 안에서 아직 안 보냄'으로 정해 다음 실행이 따라잡는다 | DT-020-53·54·58 |

보안·원칙 경계:
- `backend/app/rules/`는 `backend/app/llm/`을 import하지 않는다. 프로필은 LLM으로 가지 않는다(REQ-000-28, [constitution](../constitution.md) 3). CI 금지 import 검사로 확인한다.
- `eligible`은 "공지에 적힌 접수 조건에 맞음"만 뜻한다. 선발·합격 가능성을 말하거나 순위를 매기지 않는다([constitution](../constitution.md) 4). 문구는 030·040이 정한다.
- 자기 신고는 사용자 본인의 표시일 뿐이고, 명단 파일을 받거나 대조하지 않는다([constitution](../constitution.md) 3).
- `[DEMO]`·`snapshot` 공지도 같은 규칙으로 판정하고, 공지 날짜를 바꾸지 않는다([constitution](../constitution.md) 5).
- 사용자 id는 검증된 initData에서만 꺼낸다. 경로의 `{id}`는 공지 id이고 남의 판정·신고를 읽거나 쓰지 못한다(000 §4).

## 5. 수락 기준
아래 조건은 손으로 쓴 판정 입력 픽스처다. 실제 공지 229236·231352를 010이 추출한 결과의 기대값은 T-07이 정한다.
- **AC-020-1** 2026 리플레이에서 사람마다 다른 판정과 이유가 나온다
  - Given 기준일 2026-10-08. 사용자 A(`registered_ym` 2025-02, `manufacturing`, 85점, 1996년생)와 B(2025-09, `manufacturing`, 85점, 1996년생). 조선 훈련 공지 조건: 묶음1 `validity_after`(2027-02-05, 6), 묶음2 `birth_year_range`(1992-01-01~2006-12-31), 묶음3 `min_score` 80. 업종 전환 공지(`published_on` 2026-10-08) 조건: 묶음1 `on_list`, 묶음2 `expiring_within_months`(`null`, `null`), 묶음3 `industry` [`manufacturing`]
  - When `pipeline` evaluate가 두 공지를 판정한다
  - Then 조선 훈련은 A `not_eligible`(`validity_too_short`, 기준값 2027-08-05, 사용자 값 2027-02-01~2027-02-28), B `eligible`이다. 업종 전환은 A `needs_check`(`on_list_unknown`), B `not_eligible`(`expiry_not_near`)이다. A가 업종 전환에 `on_list=yes`를 신고하면 A는 `eligible`이 되고, B가 `yes`를 신고하면 추정 조건이 명단에 밀려 B도 `eligible`이 된다(DT-020-33)
- **AC-020-2** 경계 월은 확인을 요청하고, 정확한 만료일로 풀린다
  - Given 사용자 C(`registered_ym` 2025-08, 나머지는 A와 같음), AC-020-1의 조선 훈련 공지
  - When 판정하고, C가 `PUT /me/profile`로 `expiry_date_exact`를 2027-08-20으로, 다시 2027-08-01로 바꾼다
  - Then 처음은 `needs_check`(`validity_boundary_month`)이고, 2027-08-20이면 `eligible`, 2027-08-01이면 `not_eligible`(`validity_too_short`)이다. `PUT /me/profile` 응답의 `ExpiryInfo`와 이어서 부른 `GET /opportunities`의 `Opportunity`가 바로 바뀐다
- **AC-020-3** 시연 공지의 알림 시점이 마감 변경까지 맞다
  - Given `[DEMO]` 공지(`published_on`·`open_on` 2027-07-04, `deadline` 2027-07-14), 판정 `eligible`인 사용자 D와 `not_eligible`인 사용자 E
  - When 기준일 2027-07-04부터 2027-07-21까지 매일 `remind`(07-04는 `pipeline` 포함)를 돌리고, 07-10에 010이 마감을 2027-07-20으로 바꾼다
  - Then D의 알림 의도는 07-04 `new_notice`, 07-07 `deadline_d7`, 07-10 `deadline_changed`(07-14 → 07-20), 07-13 `deadline_d7`, 07-18 `deadline_d2`뿐이고 모두 `source_kind=demo_fixture`다. E는 하나도 없다
- **AC-020-4** 다시 돌려도 중복이 없고, 빠진 날은 따라잡는다
  - Given AC-020-3의 공지와 사용자 D, 030의 보낸 기록이 쌓여 있다
  - When 07-07 `remind`를 두 번 돌린다. 다른 경우로, 07-07 실행이 빠지고 07-08에 돈다. 또 다른 경우로, 공지가 `days_left` 5인 날 처음 들어온다
  - Then 두 번째 실행은 의도 0개다. 07-08 실행은 `deadline_d7`을 한 번 낸다. 처음 들어온 날은 `new_notice`만 내고 D-7은 내지 않으며, `days_left` 2인 날 `deadline_d2`를 낸다. 마감이 07-08에 07-20으로 바뀌었다가 07-10에 07-14로 되돌아오면 두 번 모두 `deadline_changed`(07-14 → 07-20, 07-20 → 07-14)를 내고, 그 뒤 D-7은 없으며 07-12에 `deadline_d2`를 낸다
- **AC-020-5** 만료 90일 전 알림은 한 번, 선발된 사람에게는 없다
  - Given 사용자 F(`registered_ym` 2024-12, `selected=false`, `expiry_earliest` 2026-12-01)와 G(같은 값, `selected=true`)
  - When 기준일 2026-09-01, 2026-09-02, 2026-09-03에 `remind`를 돈다
  - Then F는 2026-09-02에만 `expiry_90d`(`expiry_earliest` 2026-12-01)를 받고, G는 어느 날에도 알림 의도가 없다

## 6. 테스트 매핑
| ID | 테스트 |
|---|---|
| DT-020-1~5·61·62 | `backend/tests/rules/test_expiry.py::test_expiry_window` (parametrize) |
| DT-020-10~34·63·64 | `backend/tests/rules/test_conditions.py::test_condition_eval` (parametrize) |
| DT-020-35~41 | `backend/tests/rules/test_combine.py::test_combine` (parametrize) |
| DT-020-45~47 | `backend/tests/rules/test_phase.py::test_phase` (parametrize) |
| DT-020-50~60·65 | `backend/tests/rules/test_alerts.py::test_alert_intents` (parametrize) |
| AC-020-1 | `backend/tests/rules/test_replay_personas.py::test_replay_2026` |
| AC-020-2 | `backend/tests/api/test_profile.py::test_boundary_month_resolved_by_exact_date` |
| AC-020-3 | `backend/tests/rules/test_alerts.py::test_demo_timeline_with_deadline_change` |
| AC-020-4 | `backend/tests/jobs/test_remind.py::test_remind_idempotent_and_catch_up` |
| AC-020-5 | `backend/tests/rules/test_alerts.py::test_expiry_90d_once_and_selected` |
| REQ-020-1·2 | `backend/tests/ci/test_forbidden_calls.py::test_rules_pure` (Clock·DB·`llm` import 금지), `test_combine.py::test_today_independent` |

## 7. 열린 질문
- [Q1] 만료 월 = 등록 연·월 + 24개월은 가정이다. 2년이 명부 등록일부터인지(EPS-TOPIK 합격·기능시험 기준이 아닌지), 만료일이 등록일과 같은 날인지 하루 앞인지 모른다. 실제 업종 전환 명단의 만료일이 2026-11-13~12-01에 몰려 있어(v4 [35]) 만료 월 단위 계산이 한 달 어긋날 수 있다. HRDK·이주청 원문으로 확인할 때까지 정확한 만료일 입력(`expiry_date_exact`)으로 보완한다.
- [Q2] 경계 포함 여부: "at least 6 months after February 5, 2027"를 `만료 ≥ 2027-08-05`로, "born after January 1, 1992"를 `born_from = 1992-01-01`(포함)로 읽었다. 원문 의도가 다를 수 있다. 010이 인용구를 `born_from`·`born_to`(포함 경계)로 바꾸는 규칙과 함께 사용자가 확인한다.
- [Q3] 229236 원문에는 "2026 EPS-TOPIK 합격 후 명부 등록 승인 중인 사람"도 대상으로 적혀 있다(v4 [4]). 이것이 효력 조건과 OR인지, 010이 같은 묶음의 `other`로 넣을지에 따라 A의 결과가 `not_eligible`에서 `needs_check`로 바뀐다(DT-020-41). 우리 사용자(2024·2025 등록자)에게는 해당하지 않으므로 `registration_pending` 같은 type을 더할지 010과 정하고, T-07 기대값에 반영한다.
- [Q4] 업종 전환 공지는 "효력 만료가 가까운"만 적었다. 기본 6개월 창(`NEAR_EXPIRY_DEFAULT_MONTHS`)과 기준일=공지일은 v4 제안을 따른 값이다. 추정 조건은 자기 신고 `yes`에 밀린다(DT-020-33). 이 두 규칙을 사용자가 확인한다.
- [Q5] `Industry` 값(제조업·건설업·농축산업·어업·서비스업)은 고용허가제 업종으로 알고 있는 것을 적었다. 2026년 기준 업종 목록과 조선업이 따로 있는지 확인이 필요하다.
- [Q6] 나이 조건("aged 20–35", v4 [32])은 기준 날짜가 없으면 출생 범위로 바꿀 수 없어 지금은 `other`(`needs_check`)다. `age_range`(나이를 계산할 기준일 포함)를 더할지 정한다.
- [Q7] 010(T-03)에 대한 가정: 공지에 `kind`·`verification`·`published_on`·`open_on`·`deadline`(포함, 날짜만)을 주고, 조건에 `type`·`group`·`params`·`evidence_quote`를 준다. 기본값 채우기(`inferred`)는 020이 하고 010은 원문에 없는 값을 `null`로 둔다. 마감이 바뀌면 010이 공지의 `deadline`을 새 값으로 바꾸고 020은 보낸 기록의 `deadline`과 비교해 알아챈다. 010 spec과 맞춰야 한다.
- [Q8] 000 §3.3 API 표에 `PUT /me/notices/{id}/self-report`와 오류 코드 `profile_required`·`notice_not_found`·`on_list_not_applicable`·`registration_in_future`·`expiry_before_registration`를 더해야 한다(000 담당자가 고친다).
- [Q9] 000은 발송 멱등 키를 030에 맡겼다. 020은 '보낸 기록'에 (사용자, 공지, kind, 그때의 `deadline`, 보낸 기준일, 보낸 실제 시각 `sent_at`)이 있다고 가정한다. 마감 변경 판단(DT-020-56)은 `sent_at` 순서에 기댄다. 030이 이 필드를 저장하는지 확인한다.
- [Q10] 이유 코드가 16개라 화면에 모두 UI 키로 두면 000의 50개 한도(REQ-000-23)를 많이 쓴다. 코드별 문장을 040이 어떻게 줄일지(예: 조건 type별 키 + 기준값 끼워 넣기) 정한다.
- [Q11] `needs_check`에도 새 공지·D-7·D-2 알림을 보낸다. 명단 확인이 필요한 사람이 많으면 알림이 잦을 수 있다. 또 조건만 바뀌어 `not_eligible`이 `eligible`로 바뀐 경우는 '새 공지' 알림으로 간다(DT-020-50, 그 공지 기록이 없을 때). 이 정책을 사용자가 확인한다.
- [Q12] EPS-TOPIK 점수 범위 0~200, `selected=true`면 모든 알림을 멈추는 것은 제안값이다.
- [Q13] 용어집에 넣을 말(우즈벡어·러시아어는 모름): 만료 구간 `expiry_window`, 등록 연·월 `registered_ym`, 조건 묶음 `condition_group`, 추정 조건 `inferred`, 자기 신고 `self_report`, 선발됨 `selected`, 공지 단계 `phase`(`upcoming`·`open`·`closed`), 알림 의도 `alert_intent`, 남은 일수 `days_left`, 경계 월 `boundary_month`.
- [Q14] 스냅샷 저장 시각 `snapshot_at`(R6)은 010이 `NoticeForRules`에 채워 줘야 한다. 010 spec의 필드 이름과 맞춘다.

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
| 2026-12-12 | Draft | 본문 작성: 만료 구간, 조건 7종 평가, 묶음 조합, 공지 단계, 알림 의도 결정표, API·데이터 계약, 010 입력 가정 (coder(Claude)) | REQ-020-1~15, DT-020-1~5·10~41·45~47·50~60, AC-020-1~5 |
| 2026-12-13 | Draft | r1 리뷰 반영 (coder(Claude)): 마감 변경을 최근 기록 기준으로 바꾸고 `previous_deadline`·`null` 비교 정의(R1), anchor 경계 월 행(R2), 프로필 검사 순서·`expiry_month` 정의(R3), 판정 대상을 `closed` 포함 전체로 통일(R4), 명단 우선을 `on_list` 조건이 있는 공지로 한정·self-report 404/422(R5), `snapshot_at` 추가(R6), pipeline·remind 의도 범위, params 제약, `codes` 순서, `lang` 선택(S1~S4) | REQ-020-4~9·11·15, DT-020-3·5·33·35·56·61~65, AC-020-2·4 |
