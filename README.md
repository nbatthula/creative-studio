# Creative Studio

Multi-agent social campaign studio on AWS Bedrock, built with LangGraph.

Agents: Strategist, Copywriter, Designer (Titan Image Generator v2), Critic, and Project Manager.
The Creative Director routes work between them. When the Critic returns `NEEDS_REVISION`, feedback goes to the copywriter or designer automatically, up to `STUDIO_MAX_REVISIONS`.

## Setup

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env   # then edit
```

You need an OpenRouter key (`OPENROUTER_API_KEY`) for the LLM and images. Notion is optional.

## Web UI (local)

1. Start the app: `.venv/bin/studio serve`
2. Open http://127.0.0.1:8000 and fill in the brief.

No password is set, so the UI is open to anyone on your Mac. To add one later, set `STUDIO_UI_PASSWORD` in `.env`; the API will then require it. The daily cap is `STUDIO_DAILY_RUN_CAP` (default 5).

The server binds to 127.0.0.1 only, so other devices can't reach it. Don't expose it to a network without setting a password first.

## Run from the command line

```bash
studio run --brief examples/brief.json
```

Images go to `./output/` (or S3 if `STUDIO_S3_BUCKET` is set). Without Notion configured, tasks go to `campaign_tasks.json`.

## Test

```bash
pytest
```

The tests use fake clients and make no API calls.

## Status

- Phase 1 (end-to-end flow, revision loop): implemented and verified on OpenRouter + Notion.
- Web UI (local, password + daily cap): implemented.
- Phase 2 (observability): not started.
- Phase 3 (evals and guardrails): not started.
- Notion: tasks are written through the Notion REST API. MCP is not used.
# creative-studio
