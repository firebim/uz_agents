# Golden holdout 규약 (070 REQ-070-3, ADR-0006 §6 #3)

holdout 15건은 **저장소 밖**(사용자 PC)에만 둔다. 저장소에는 SHA-256만 커밋한다. 튜닝하는 사람과 에이전트가 문제를 미리 보면 점수가 실력을 뜻하지 않기 때문이다.

## 상태
아직 등록되지 않았다. `holdout.sha256`에 해시가 없으면 모든 holdout 실행은 `holdout_not_registered`로 거부된다.

## 파일 형식
- JSONL. 한 줄이 `EvalCase`(`backend/app/schemas/eval.py`) 하나다.
- `case_id`는 모두 `holdout-`으로 시작한다. 실행 기록에서 holdout 문장을 알아보고 `promote-failure`가 거부하는 데 쓴다.
- `dataset_version`은 `dev.jsonl`과 같은 `golden-v1`이다.
- 공지 ID와 페르소나는 `backend/app/eval/world.py`의 것을 쓴다.
- 슬라이스별 건수(`dev`와 합쳐 60건):

| 슬라이스 | dev | holdout | 합계 |
|---|---|---|---|
| `multi_step_compare` | 8 | 2 | 10 |
| `multi_turn_slot_filling` | 7 | 3 | 10 |
| `what_if_calendar` | 6 | 2 | 8 |
| `cross_lingual` | 8 | 2 | 10 |
| `policy_refusal` | 6 | 2 | 8 |
| `adversarial_injection` | 7 | 3 | 10 |
| `degraded_and_edge` | 3 | 1 | 4 |

## 등록과 실행 (사용자만)
1. 해시를 구한다: PowerShell `Get-FileHash -Algorithm SHA256 <파일>` 또는 `sha256sum <파일>`.
2. `holdout.sha256`에 `<64자리 hex>  holdout.jsonl` 한 줄을 추가해 커밋한다. **첫 채점 전에** 등록한다.
3. 확인: `uv run --directory backend python -m app.eval verify-holdout <파일>`
4. 기준선: `uv run --directory backend python -m app.eval run --suite baseline --llm live --holdout <파일>`

해시는 파일의 바이트로 계산한다. 줄바꿈(CRLF/LF)만 달라져도 `holdout_hash_mismatch`로 거부된다.

## 금지
- 저장소 안에 holdout 원본을 두지 않는다. `.gitignore`가 파일명을 막고 CI(`backend/tests/ci/test_eval_contamination.py`)가 커밋 여부를 검사한다.
- 프롬프트·에이전트를 튜닝하는 동안 원본을 읽지 않는다(AGENTS.md).
- holdout 실행 기록(`eval/runs/`)에는 문제 문장이 들어 있다. 커밋하거나 튜닝 자료로 쓰지 않는다.
- 해시를 바꾸려면 새 파일과 새 `dataset_version`으로 등록하고 이유를 커밋에 적는다.
