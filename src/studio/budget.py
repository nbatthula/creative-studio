"""Spend guard: stop starting new campaigns when the OpenRouter balance is nearly used up."""

from __future__ import annotations

import logging
from typing import Callable

log = logging.getLogger("studio.budget")


class BudgetError(RuntimeError):
    pass


def openrouter_remaining(api_key: str) -> float | None:
    """Remaining credit in USD, or None if the key has no limit."""
    import httpx

    resp = httpx.get(
        "https://openrouter.ai/api/v1/key",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json().get("data", {}).get("limit_remaining")


def check_budget(
    api_key: str | None,
    min_credit_usd: float,
    fetch: Callable[[str], float | None] = openrouter_remaining,
) -> None:
    """Raise BudgetError if credit is below the floor. If the balance can't be read, warn and continue."""
    if not api_key or min_credit_usd <= 0:
        return
    try:
        remaining = fetch(api_key)
    except Exception as exc:  # a failed balance check should not block work
        log.warning("Could not read OpenRouter balance: %s", exc)
        return
    if remaining is not None and remaining < min_credit_usd:
        raise BudgetError(
            f"OpenRouter credit is ${remaining:.2f}, below the ${min_credit_usd:.2f} floor. "
            "Add credits, or lower STUDIO_MIN_CREDIT_USD."
        )
