from __future__ import annotations

from typing import Any, TypedDict


class CampaignState(TypedDict, total=False):
    brief: dict[str, Any]
    strategy: dict[str, Any]
    copy: dict[str, Any]  # CopySet.model_dump()
    images: dict[str, dict[str, str]]  # style -> {"uri": ..., "b64": ...}
    critique: dict[str, Any]  # Critique.model_dump() plus "verdict"
    verdict: str  # APPROVED | NEEDS_REVISION
    revisions: int  # NEEDS_REVISION cycles so far
    status: str  # running | approved | unapproved
    timeline: list[dict[str, Any]]
    tasks: list[str]  # where the PM's tasks were written
