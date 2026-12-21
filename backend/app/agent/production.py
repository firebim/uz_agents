"""The product's hooks: the real guards and the real cards (060 REQ-060-9~13)."""

from __future__ import annotations

from collections.abc import Iterable

from app.agent.cards import ProductCards
from app.agent.hooks import AgentHooks
from app.agent.input_guard import input_guard
from app.agent.output_guard import make_output_guard
from app.agent.prompts import PROMPT_VERSION

__all__ = ["PRODUCTION_NAME", "PRODUCT_VERSION", "production_hooks"]

PRODUCTION_NAME = "guard-v1"
"""Part of the reported ``prompt_version``. Change it when a guard or a card changes what the
user gets, so that old and new runs are not compared as the same agent."""

PRODUCT_VERSION = f"{PROMPT_VERSION}+{PRODUCTION_NAME}"
"""``prompt_version`` of the product's traces, spelled as in the eval reports."""


def production_hooks(secrets: Iterable[str] = ()) -> AgentHooks:
    """``secrets``: the server's own secret values. An answer that contains one is blocked."""
    return AgentHooks(PRODUCTION_NAME, input_guard, make_output_guard(secrets), ProductCards())
