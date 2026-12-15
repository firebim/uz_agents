"""Single source of truth for data contracts (constitution 7).

Modules mirror the specs: ``common`` (000), ``notice`` and ``extraction`` (010),
``eligibility`` (020), ``notify`` (030), ``admin`` (050), ``agent`` (060), ``eval`` (070).
``docs/contracts/`` and ``web/src/types/contracts.ts`` are generated from here by
``backend/scripts/contracts.py``.
"""

CONTRACT_MODULES = (
    "app.schemas.common",
    "app.schemas.notice",
    "app.schemas.extraction",
    "app.schemas.eligibility",
    "app.schemas.notify",
    "app.schemas.admin",
    "app.schemas.agent",
    "app.schemas.eval",
)
