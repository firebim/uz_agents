# uz_agents

An AI agent that helps Uzbek job seekers on Korea's EPS roster catch short, validity-conditioned application windows opened by Uzbekistan's Migration Agency. It runs as a Telegram Mini App with a bot that notifies the right people first.

한국 고용허가제 명부에서 효력 만료를 앞둔 우즈벡 대기자가, 우즈벡 이주청이 조건을 달아 짧게 여는 대체 경로 접수를 놓치지 않게 돕는 텔레그램 미니앱 에이전트입니다. KMU × TUIT 해커톤.

## Docs
- [Intent](docs/intent.md) · [Constitution](docs/constitution.md) · [Specs](docs/specs/) · [Decisions](docs/decisions/) · [Tasks](docs/tasks.md) · [Glossary](docs/glossary.md)

## Status
Phase 1 implementation (specs 000~050 Approved). Skeleton and data contracts are in place.

## Develop
```
cd backend
uv sync
uv run pytest
uv run ruff check .
uv run python scripts/contracts.py --check   # docs/contracts/ and web types up to date

cd web
npm install          # npm.cmd on Windows PowerShell
npm test
npm run build
```
Contracts: `backend/app/schemas/` is the single source; `docs/contracts/` and `web/src/types/contracts.ts` are generated from it. Environment variable names: [.env.example](.env.example).
