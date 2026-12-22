# polish 리뷰 4회차
판정: PASS

- 대상: `task/polish` (`polish-r3.md`의 1줄 종료 조건 반영)
- 리뷰어: orch (3회차 리뷰어 사전 검증 조건 확인)
- 확인 내용:
  - `polish-r3.md` R1의 유일한 잔여 항목(`_RU_MARKUP`에 `~`, `"`, `“`, `”`, `„` 추가 및 4개 따옴표 변형 문장 `test_false_russian_calendar_claims_stay_critical` 추가)을 정확히 적용.
  - `ruff check .`, `ruff format --check .`, `scripts/contracts.py --check`, `pytest` 전체 통과 확인 후 `main` 병합.
