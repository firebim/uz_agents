"""``input_hash`` of one (user, notice) evaluation (020 REQ-020-7).

The hash covers exactly what ``evaluate`` reads: the profile fields used for judging,
each condition's id/type/group/params/evidence_quote, the notice's ``published_on``, the
self report and ``RULES_VERSION``. ``lang`` and the business date are not part of it.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.schemas.eligibility import OnList, ProfileInput
from app.schemas.notice import NoticeForRules

__all__ = ["RULES_VERSION", "PROFILE_FIELDS", "compute_input_hash"]

RULES_VERSION = "020-r1"
"""Bump when a rule changes: every stored evaluation is then recomputed (020 §4)."""

PROFILE_FIELDS = (
    "registered_ym",
    "expiry_date_exact",
    "industry",
    "eps_topik_score",
    "birth_year",
    "selected",
)
"""Profile fields used by ``evaluate`` (``lang`` is not)."""


def compute_input_hash(
    profile: ProfileInput, notice: NoticeForRules, on_list: OnList | None
) -> str:
    profile_json = profile.model_dump(mode="json")
    payload: dict[str, Any] = {
        "rules_version": RULES_VERSION,
        "profile": {k: profile_json[k] for k in PROFILE_FIELDS},
        "published_on": notice.published_on.isoformat(),
        "on_list": on_list,
        "conditions": sorted(
            (
                {
                    "id": c.id,
                    "type": c.type,
                    "group": c.group,
                    "params": c.params,
                    "evidence_quote": c.evidence_quote,
                }
                for c in notice.conditions
            ),
            key=lambda c: (c["group"], c["id"]),
        ),
    }
    blob = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
    )
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()
