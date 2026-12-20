# Creative Studio – AI agent instructions

Multi-agent social-campaign pipeline built on LangGraph (Python ≥3.11, package in `src/studio`, CLI entry `studio`).

## Architecture
- [src/studio/graph.py](../src/studio/graph.py) is the "Creative Director": linear flow `strategist → copywriter → designer → critic`, then `route_after_critic` decides: `APPROVED` → `pm`; `status == "unapproved"` (revision cap hit) → END; non-empty `critique.copy_feedback` → `copywriter`; else → `designer`. Change routing there, not inside agents.
- [src/studio/agents.py](../src/studio/agents.py): node functions take `deps` first and are bound with `functools.partial(agents.x, deps)`. State shape lives in [state.py](../src/studio/state.py); structured LLM outputs in [schemas.py](../src/studio/schemas.py).
- [src/studio/deps.py](../src/studio/deps.py): infrastructure behind small `Protocol`s (`ImageGenerator`, `AssetStore`, `TaskSink`) with local fallbacks (files in `output/`, `campaign_tasks.json`) when S3/Notion aren't configured. Add new integrations as a Protocol implementation, never call HTTP directly from agents.
- [llm.py](../src/studio/llm.py) / [config.py](../src/studio/config.py): LLM via OpenRouter (`langchain-openai`), images via Vercel AI Gateway (OpenAI-style `/images/generations`); all settings come from env (`.env.example` lists them: `STUDIO_PASS_SCORE`, `STUDIO_MAX_REVISIONS`, `STUDIO_DAILY_RUN_CAP`, `STUDIO_UI_PASSWORD`, …).
- [web.py](../src/studio/web.py) (FastAPI) + `static/index.html` serve the local UI; [cli.py](../src/studio/cli.py) provides `studio run --brief examples/brief.json` and `studio serve` (binds 127.0.0.1 only).
- Outputs: `output/campaigns/<id>/rev<N>/` per revision, run records in `output/runs/<id>.json`. Treat `output/` as generated; don't edit.
- Notion tasks go through the REST API (no MCP). Needs DB properties Name, Owner, Campaign, Due.

## Workflows
- Setup: `python3.11 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"`; `boto3` only via `.[aws]`.
- Tests: `.venv/bin/python -m pytest -q` (pythonpath = `src`, `.`). Tests use fake clients; never make real API calls in tests (see [tests/test_graph.py](../tests/test_graph.py), `test_adapters.py`).
- Evals: [evals/](../evals) (`run_evals.py`, `judge.py`, `metrics.py`, `briefs.jsonl`); results go to `evals/results/`.

## Conventions / gotchas
- Never commit real secrets: `.env.example` must hold blank placeholders only (`NOTION_TOKEN`, `LANGSMITH_API_KEY`, `OPENROUTER_API_KEY`). Real values go in git-ignored `.env`.
- README still mentions Bedrock/Titan; the code actually uses OpenRouter + Vercel AI Gateway. Trust the code.
- LangSmith tracing is opt-in (`LANGSMITH_TRACING`); traces include briefs, copy and image data.
- Use `from __future__ import annotations` and type hints, matching existing modules.
