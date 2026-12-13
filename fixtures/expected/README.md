# expected

실제 공지 2건(229236 조선 훈련, 231352 업종 전환)의 리플레이 기대값이다. intent의 '판정이 맞다'(리플레이 판정이 기대값과 100% 일치, CI)의 기준이다. 원문 출처와 가정, 열린 질문은 [../README.md](../README.md)에 있다.

## 파일
| 파일 | 내용 | 쓰는 테스트 |
|---|---|---|
| `229236.extraction.json` | `pipeline --mode snapshot --llm recorded`로 `fixtures/notices/real/229236/`을 돌렸을 때 1판의 `kind`·`verification`·`issues`·`html_title`·`published_on`·`documents`·`submit_where`, 지워야 할 첨부 링크, 020으로 넘길 `NoticeForRules`(`rules_input`) | AC-010-1 |
| `231352.extraction.json` | 위와 같음(231352) | AC-010-2 |
| `replay-2026-10-08.eligibility.json` | 기준일 2026-10-08에 위 두 `rules_input`을 020 결정표로 판정한 결과. 페르소나 프로필, 공지 단계, `days_left`, 보낸 기록이 없을 때 `pipeline` notify 단계의 알림 의도 | 020 리플레이(AC-020-1과 같은 페르소나, T07-Q1 참고) |

- 날짜는 모두 010이 인용구에서 해석할 값이다. `llm.json`에는 날짜 필드가 없다.
- `attachment_links_removed`의 주소는 본문 글에 없어야 하고 요청하지도 않아야 한다(REQ-010-3, AC-010-2).
- `content_hash`는 넣지 않았다(T07-Q6). `Condition.id`는 T07-Q7의 직렬화를 가정했다.
- `ConditionResult.threshold`·`user_value` 형식은 가정이다(T07-Q8).

## 추출 기대값 요약
| 공지 | `open_on` | `deadline` | 근거 인용(접수 기간) | 해석 규칙 |
|---|---|---|---|---|
| 229236 (게시 2026-10-06) | 2026-10-06 | 2026-10-23 | "Document submission — October 6–23" | DT-010-8·10 |
| 231352 (게시 2026-10-08) | `null` | 2026-10-18 | "contact the Migration Agency branch in your area of residence by 18 October" | DT-010-8·17 |

229236 조건(묶음 안 OR, 묶음끼리 AND):

| 묶음 | type | 값 | 근거 |
|---|---|---|---|
| 1 | `validity_after` | `anchor_date=2027-02-05`, `months=6` (August 2027과 일치, DT-010-14) | 효력 6개월 |
| 1 | `registration_pending` | - | 2026 합격 후 승인 대기 (2026-12-13 확정, 020 DT-020-66) |
| 2 | `min_score` | 80 | 80점 이상 |
| 2 | `other` | - | 80점 미만 + TOPIK·세종 자격증 (T07-Q2) |
| 3 | `birth_year_range` | `born_from=1992-01-02` (DT-010-15, T07-Q3) | born after January 1, 1992 |
| 4 | `birth_year_range` | `born_to=2006-12-31` (DT-010-17) | born by December 31, 2006 |

231352 조건: 묶음1 `on_list`, 묶음2 `expiring_within_months`(`anchor_date=null`, `months=null` → 020이 2026-10-08~2027-04-08로 추정), 묶음3 `industry`(`manufacturing`).

## 판정 기대값 요약 (기준일 2026-10-08)
페르소나는 모두 `manufacturing`, 85점, 1996년생, `selected=false`이고 아래만 다르다. A·B·C는 AC-020-1·2와 같은 사람이다.

| 페르소나 | 다른 값 | 만료 구간 |
|---|---|---|
| A | 등록 2025-02 | 2027-02-01~2027-02-28 |
| B | 등록 2025-09 | 2027-09-01~2027-09-30 |
| C | 등록 2025-08 | 2027-08-01~2027-08-31 |
| C_exact_0820 / C_exact_0801 | C + 정확한 만료일 2027-08-20 / 2027-08-01 | 그날 하루 |
| S75 | 등록 2025-09, 75점 | 2027-09-01~2027-09-30 |
| Y1992 | 등록 2025-09, 1992년생 | 2027-09-01~2027-09-30 |

| 경우 | 결과 | `codes` | notify 의도 | 손 픽스처(AC-020)와 다른가 |
|---|---|---|---|---|
| A / 229236 | `not_eligible` | `already_registered`, `validity_too_short` | 없음 | 같음 (2026-12-13 `registration_pending` 확정) |
| B / 229236 | `eligible` | - | `new_notice` | 같음 |
| C / 229236 | `needs_check` | `already_registered`, `validity_boundary_month` | `new_notice` | 결과 같음, 코드 하나 더 |
| C_exact_0820 / 229236 | `eligible` | - | `new_notice` | 같음 |
| C_exact_0801 / 229236 | `not_eligible` | `already_registered`, `validity_too_short` | 없음 | 같음 (2026-12-13 `registration_pending` 확정) |
| S75 / 229236 | `needs_check` | `unsupported_condition`, `score_below_min` | `new_notice` | (AC 없음, ④ `other` 유지 확정) |
| Y1992 / 229236 | `needs_check` | `birth_boundary_year` | `new_notice` | (AC 없음, `1992-01-02` 확정) |
| A / 231352 | `needs_check` | `on_list_unknown` | `new_notice` | 같음 |
| B / 231352 | `not_eligible` | `expiry_not_near` | 없음 | 같음 |
| C, S75, Y1992 / 231352 | `not_eligible` | `expiry_not_near` | 없음 | (AC 없음) |
| A / 231352, `on_list=yes` | `eligible` | - | `new_notice` | 같음 |
| A / 231352, `on_list=no` | `not_eligible` | `on_list_no` | 없음 | (AC 없음) |
| B / 231352, `on_list=yes` | `eligible` (추정 조건이 명단에 밀림, DT-020-33) | - | `new_notice` | 같음 |
| B / 231352, `on_list=no` | `not_eligible` | `on_list_no`, `expiry_not_near` | 없음 | (AC 없음) |

공지 단계는 둘 다 `open`이고 `days_left`는 229236이 15, 231352가 10이다. 만료 90일 전 알림은 `remind` 작업 몫이라 넣지 않았다(이 페르소나들은 `expiry_earliest`까지 90일이 넘는다).

## 다시 만들기
기대값은 coder(Claude)가 010·020 결정표로 손 계산하고, 저장소 밖의 일회용 스크립트로 교차 확인했다(인용이 본문 글에 글자 그대로 있는지, 날짜·경계 해석, `Condition.id`, 묶음 번호, 판정). 구현이 생기면 그 코드로 이 파일과 비교하며, 다른 값이 나오면 spec과 원문을 먼저 확인하고 이 파일을 함부로 덮어쓰지 않는다.
