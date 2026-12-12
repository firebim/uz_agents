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
- **REQ-020-4** WHEN 사용자가 `PUT /me/profile`로 프로필을 저장하면 THE SYSTEM SHALL DT-020-1~5로 검증하고 만료 구간을 계산한 뒤, 그 사용자를 `closed`가 아닌 모든 판정 대상 공지에 대해 다시 판정해 저장하고 `MeResponse`를 돌려준다.
- **REQ-020-5** WHEN `pipeline`의 evaluate 단계가 새 판정 대상 공지나 조건·마감이 바뀐 공지를 받으면 THE SYSTEM SHALL 프로필이 있는 모든 사용자를 그 공지에 대해 판정해 저장한다.
- **REQ-020-6** WHEN 사용자가 `PUT /me/notices/{id}/self-report`로 명단 포함 여부를 바꾸면 THE SYSTEM SHALL 그 공지만 다시 판정해 `Opportunity`를 돌려준다.
- **REQ-020-7** WHEN 같은 (사용자, 공지)를 다시 판정할 때 `input_hash`(판정에 쓰는 프로필 필드, 조건 id·type·group·params, 공지 `published_on`, 자기 신고, `RULES_VERSION`의 해시)가 저장된 값과 같으면 THE SYSTEM SHALL 판정 행을 바꾸지 않는다(REQ-000-18).
- **REQ-020-8** THE SYSTEM SHALL 판정마다 모든 조건의 평가값을 남기고, `fail`·`unknown` 조건에는 이유 코드, 비교한 기준값, 사용자 값, 그 조건의 `evidence_quote`를 붙인다(040 이유 표시, 050 판단 과정 화면).
- **REQ-020-9** IF 조건 type이 7종 밖이거나 params가 §3.3에서 그 type이 요구하는 필드를 갖지 않으면 THEN THE SYSTEM SHALL 그 조건을 `other`로 보고 `unknown`(`unsupported_condition`)으로 평가하며, 판정을 멈추지 않는다.
- **REQ-020-10** IF 프로필이 없는 사용자가 `GET /opportunities`나 `self-report`를 부르면 THEN THE SYSTEM SHALL 409(`profile_required`)를 준다.

**알림 시점**
- **REQ-020-11** WHEN `pipeline`의 notify 단계나 `remind` 작업이 실행되면 THE SYSTEM SHALL 그 실행의 기준일로 DT-020-50~60에 따라 알림 의도를 만들어 030에 넘긴다. '보낸 기록'은 030이 저장한 (사용자, 공지, kind, 그때의 `deadline`, 보낸 기준일)을 읽는다.
- **REQ-020-12** IF 한 실행에서 같은 사용자·같은 공지에 알림 의도가 둘 이상 생기면 THEN THE SYSTEM SHALL `deadline_changed` > `new_notice` > `deadline_d2` > `deadline_d7` 순서로 하나만 낸다. 낸 의도는 그 `days_left`에서 더 낮은 순위의 의도를 덮은 것으로 센다(DT-020-53·54).
- **REQ-020-13** IF 사용자의 `selected`가 `true`이면 THEN THE SYSTEM SHALL 그 사용자에게 어떤 알림 의도도 내지 않는다.
- **REQ-020-14** THE SYSTEM SHALL `expiry_90d`를 공지와 상관없이 같은 `expiry_earliest` 값마다 한 번만 낸다.
- **REQ-020-15** THE SYSTEM SHALL `Opportunity`와 공지가 있는 `AlertIntent`에 공지의 `source_kind`·`source_url`을 그대로 실어 030·040이 출처 표시를 붙이게 한다(REQ-000-30).

### 2.2 결정표
**만료 구간** (REQ-020-4). 만료 월 = `registered_ym` + 24개월(명부 효력 2년, [Q1](#7-열린-질문)). 정확한 만료일을 넣으면 그 값이 우선한다.

| ID | `registered_ym` | `expiry_date_exact` | 기준일 | 결과 | 이유 코드 |
|---|---|---|---|---|---|
| DT-020-1 | 2025-02 | 없음 | 2026-10-08 | 만료 월 2027-02, 구간 [2027-02-01, 2027-02-28] | - |
| DT-020-2 | 2026-02 | 없음 | 2026-10-08 | 만료 월 2028-02, 구간 [2028-02-01, 2028-02-29] (윤년) | - |
| DT-020-3 | 2025-02 | 2027-02-14 | 2026-10-08 | 구간 [2027-02-14, 2027-02-14] | - |
| DT-020-4 | 2026-11 (기준일의 달보다 뒤) | 상관없음 | 2026-10-08 | 422 | `registration_in_future` |
| DT-020-5 | 2025-02 | 2025-02-01 이전 날짜 | 상관없음 | 422 | `expiry_before_registration` |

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
| DT-020-33 | `inferred` 조건 아무것 | 같은 공지 자기 신고 `yes`면 명단이 우선 | 평가가 `fail`·`unknown`이어도 | `pass` | - |
| DT-020-34 | `other`, 모르는 type, params 빠짐 | - | 상관없음 | `unknown` | `unsupported_condition` |

**결과 조합** (REQ-020-2). 묶음 평가: 묶음 안에 `pass`가 하나라도 있으면 `pass`, 모두 `fail`이면 `fail`, 그 밖은 `unknown`.

| ID | `selected` | 조건 | 묶음 평가 | 결과 | 이유 코드(`codes`) |
|---|---|---|---|---|---|
| DT-020-35 | `true` | 상관없음 | - | `not_eligible` | `already_selected` |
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

**알림 의도** (REQ-020-11~14). '현재 마감 기록'은 보낸 기록 중 `deadline`이 지금 공지 `deadline`과 같은 것, '보낸 날의 days_left'는 그 기록의 `deadline − 보낸 기준일`이다. 판정 열의 '대상'은 `eligible`·`needs_check`다.

| ID | 판정 | 단계 | `days_left` | 보낸 기록 | 알림 의도 |
|---|---|---|---|---|---|
| DT-020-50 | 대상 | `open`·`upcoming` | 상관없음(`null` 포함) | 이 공지 기록 없음 | `new_notice` |
| DT-020-51 | `not_eligible` | 상관없음 | 상관없음 | 상관없음 | 없음 |
| DT-020-52 | 상관없음 | `closed` | - | 상관없음 | 없음 |
| DT-020-53 | 대상 | `open`·`upcoming` | 3 ~ 7 | 현재 마감 기록 중 보낸 날의 `days_left ≤ 7`인 것 없음 | `deadline_d7` |
| DT-020-54 | 대상 | `open`·`upcoming` | 0 ~ 2 | 현재 마감 기록 중 보낸 날의 `days_left ≤ 2`인 것 없음 | `deadline_d2` |
| DT-020-55 | 대상 | `open`·`upcoming` | `null` | 상관없음 | D-7·D-2 없음 |
| DT-020-56 | 대상 | `open`·`upcoming` | 상관없음 | 이 공지 기록이 있고, 모두 다른 `deadline` 값으로 보냄 | `deadline_changed` (이전·새 마감) |
| DT-020-57 | 상관없음(`selected=true`) | 상관없음 | 상관없음 | 상관없음 | 없음(만료 알림 포함) |

만료 알림은 공지와 상관없다. `d = expiry_earliest − today`.

| ID | `selected` | `d` | 같은 `expiry_earliest`로 보낸 `expiry_90d` | 알림 의도 |
|---|---|---|---|---|
| DT-020-58 | `false` | 0 ~ 90 | 없음 | `expiry_90d` |
| DT-020-59 | `false` | 0 ~ 90 | 있음 | 없음 |
| DT-020-60 | `false` | `> 90` 또는 `< 0` | 상관없음 | 없음 |

## 3. 인터페이스와 데이터 계약
(작성 중)

## 4. 예외·폴백·보안 경계
(작성 중)

## 5. 수락 기준
(작성 중)

## 6. 테스트 매핑
(작성 중)

## 7. 열린 질문
(작성 중)

## 8. 변경 이력
| 날짜 | 상태 | 내용 | 영향 ID |
|---|---|---|---|
| 2026-12-12 | Draft | 뼈대 생성 | |
