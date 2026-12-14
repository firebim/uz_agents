# Contracts

`backend/app/schemas/`(Pydantic v2, [constitution](../constitution.md) 7)에서 생성한 스냅샷이다. 손으로 고치지 않는다.

| 파일 | 내용 |
|---|---|
| `schemas.json` | 모든 계약 모델의 JSON Schema(`$defs`). `x-modules`에 모듈별 모델 이름 |
| `llm_extraction.schema.json` | LLM 구조화 출력으로 보내는 `LlmExtraction` 스키마(010 §3.2). 날짜 필드 없음 |

같은 스크립트가 미니앱 타입 `web/src/types/contracts.ts`도 만든다. OpenAPI 스냅샷은 API 라우트가 생기면(T-11~) 더한다.

```
cd backend
uv run python scripts/contracts.py          # 다시 생성
uv run python scripts/contracts.py --check  # 낡았으면 종료 코드 1 (CI)
```

`backend/tests/schemas/test_contracts_snapshot.py`가 생성물과 이 폴더·`contracts.ts`가 같은지 검사한다.
