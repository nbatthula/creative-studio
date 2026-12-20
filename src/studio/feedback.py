"""Post human review results to LangSmith so they sit next to the campaign's trace."""

from __future__ import annotations

import os


def post_review_feedback(campaign_id: str, approved: bool, ratings: dict[str, int] | None) -> bool:
    """Attach human approval and 1-5 ratings to the campaign's root trace. Returns False if no trace is found."""
    from langsmith import Client

    client = Client()
    project = os.getenv("LANGSMITH_PROJECT", "creative-studio")
    runs = list(client.list_runs(
        project_name=project,
        filter=f'eq(name, "campaign {campaign_id}")',
        is_root=True,
        limit=1,
    ))
    if not runs:
        return False
    rid = runs[0].id
    client.create_feedback(rid, "human_approved", score=1.0 if approved else 0.0)
    for style, rating in (ratings or {}).items():
        client.create_feedback(rid, f"human_{style}", score=round(rating / 5, 3))
    return True
