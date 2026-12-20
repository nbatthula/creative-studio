# Creative Studio

Creative Studio turns a product brief into a social campaign:

- 3 post variants (inspirational, educational, community)
- 1 generated image per variant
- a critic gate with revision routing
- a launch task list

Human review is the final decision step.

> **Status:** works end to end with 45 offline tests. Not production-hardened yet; see [Known limitations](#known-limitations).

---

## Contents

- [What it does](#what-it-does)
- [Architecture](#architecture)
- [Quick start](#quick-start)
- [Using the web UI](#using-the-web-ui)
- [Using the command line](#using-the-command-line)
- [Example](#example)
- [Sample generated images](#sample-generated-images)
- [Configuration](#configuration)
- [Evaluation](#evaluation)
- [Observability](#observability)
- [Project layout](#project-layout)
- [Testing](#testing)
- [Security and cost](#security-and-cost)
- [Known limitations](#known-limitations)

---

## What it does

| Agent | Job |
|---|---|
| Creative Director | Routes work between agents and runs the revision loop (LangGraph). |
| Brand Strategist | Defines the audience, competitor positioning, trends, and brand positioning. |
| Copywriter | Writes three posts: inspirational, educational, and community. |
| Designer | Generates one image per post and saves it. |
| Critic | Scores each caption and image from 1 to 10, and checks claims in code. |
| Project Manager | Builds a launch timeline and writes tasks to Notion, or to a local file. |

Routing and gate rules:

- Copy feedback routes to the Copywriter; design feedback routes to the Designer.
- The loop stops at `STUDIO_MAX_REVISIONS`.
- Approval requires every caption and image to meet `STUDIO_PASS_SCORE` (default 7), plus no flagged claims.
- Approval is enforced in code, not by model self-report.

---

## Architecture

```mermaid
flowchart TB
  subgraph Clients[Entry points]
    UI[Web UI\nstudio serve]
    CLI[CLI\nstudio run]
    EVAL[Eval tools\nevals/*]
  end

  UI --> API[FastAPI backend\nweb.py]
  API --> QUEUE[Run queue\nmax concurrent]
  CLI --> DIR
  EVAL --> DIR
  QUEUE --> DIR[Creative Director\nLangGraph]

  subgraph Agents[Agent pipeline]
    S[Strategist] --> C[Copywriter] --> D[Designer] --> K[Critic]
    K -->|APPROVED| P[Project Manager]
    K -->|copy feedback| C
    K -->|design feedback| D
    K -->|revision cap| U[Unapproved]
  end

  DIR --> Agents

  S -.structured output.-> LLM[(OpenRouter LLM)]
  C -.structured output.-> LLM
  K -.structured output.-> LLM
  P -.structured output.-> LLM

  D -->|generate| IMG[(Image model)]
  D -->|save assets| STORE[(Asset store\noutput/ or S3)]
  K -->|read assets| STORE
  P -->|write timeline tasks| TASKS[(Notion or local JSON)]

  DIR -.trace runs.-> LS[(LangSmith)]
  API -.human ratings.-> LS
```

```mermaid
stateDiagram-v2
  [*] --> Queued
  Queued --> Running
  Running --> Approved: Critic approved + PM complete
  Running --> Unapproved: max revisions reached
  Running --> Error
  Running --> Cancelled
  Queued --> Cancelled
  Running --> Interrupted: server restart

  Approved --> HumanReview
  Unapproved --> HumanReview
  HumanReview --> ApprovedByHuman: approve
  HumanReview --> RejectedByHuman: reject
```

Four design choices shape the code:

- Agents are plain functions in `src/studio/agents.py`. Each one receives the shared state and returns only the fields it changed.
- External services sit behind small adapters: `ImageGenerator`, `AssetStore`, and `TaskSink` in `src/studio/deps.py`. Each has a real implementation and a local fallback, so tests run on fakes.
- The state holds file paths, not image bytes. The Critic reads images from storage. This keeps traces small.
- The web backend only queues runs, tracks progress, handles cancel and review, and serves files. The campaign logic lives in the graph.

---

## Quick start

You need Python 3.11 or newer, and an [OpenRouter](https://openrouter.ai/keys) key with some credit.

```bash
git clone <this repo> creative-studio
cd creative-studio

python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# Open .env and set OPENROUTER_API_KEY
```

Notion and LangSmith are optional. If Notion is not set, tasks are written to `campaign_tasks.json`.

---

## Using the web UI

```bash
.venv/bin/studio serve
```

Open http://127.0.0.1:8000.

1. Fill in the brief (only `product` is required).
2. Start a campaign. It queues if all worker slots are busy.
3. Review posts, images, and Critic notes.
4. Approve or reject with optional 1–5 ratings; ratings can be sent to LangSmith.

You can cancel queued/running campaigns (between agent steps), download outputs, and delete past runs.

By default the UI binds to `127.0.0.1` with no password. To expose it beyond localhost, set `STUDIO_UI_PASSWORD`.

---

## Using the command line

Run one campaign and print the result:

```bash
.venv/bin/studio run --brief examples/brief.json
```

Write your own brief as a JSON file:

```json
{
  "product": "Trailhead Insulated Water Bottle",
  "goal": "Launch awareness for the new 32oz model",
  "target_audience": "Hikers and trail runners aged 25-40 who care about sustainability",
  "tone": "Energetic, warm, not salesy",
  "channels": ["Instagram", "LinkedIn"],
  "constraints": ["No medical claims", "Mention the lifetime warranty once"],
  "launch_date": "2027-03-01"
}
```

| Field | Required | Notes |
|---|---|---|
| `product` | yes | What you're promoting. |
| `goal` | no | What the campaign should achieve. |
| `target_audience` | no | Who the posts are for. |
| `tone` | no | The voice you want. |
| `channels` | no | Where the posts will run, such as Instagram or LinkedIn. |
| `constraints` | no | Rules the copy must follow. The Critic checks each one. |
| `launch_date` | no | Dates the launch tasks. Format: `YYYY-MM-DD`. |

---

## Example

This is the input brief from above. The output below is an illustration of the format, abridged. It isn't a saved run.

```
Campaign: cmp-3f9a1c2b
Status: approved  verdict: APPROVED  revisions: 0
Copy scores:  {'inspirational': 8, 'educational': 7, 'community': 9}
Image scores: {'inspirational': 9, 'educational': 7, 'community': 8}

[inspirational] Every great trail story starts with a first step and a full bottle...
  #TrailheadGear #HikeMore #SustainableOutdoors

[educational] Meet the new 32oz Trailhead Insulated Water Bottle...
  #GearTalk #TrailheadGear #ReusableBottle

[community] Trail people, this one's for you...
  #MyTrailheadTrail #TrailheadCommunity

Image inspirational: output/campaigns/cmp-3f9a1c2b/rev0/inspirational.webp
Tasks: https://www.notion.so/...
```

Images are saved under `output/campaigns/<id>/`. The full run record is in `output/runs/<id>.json`.

---

## Sample generated images

These are real outputs from one completed campaign (`rev0`), copied to `docs/images` so they render on GitHub.

| Style | Image |
|---|---|
| Inspirational | ![Inspirational sample](docs/images/sample-inspirational.webp) |
| Educational | ![Educational sample](docs/images/sample-educational.webp) |
| Community | ![Community sample](docs/images/sample-community.webp) |

---

## Configuration

Set everything in `.env`. The defaults in `.env.example` work for a local setup.

**Required**

| Variable | Purpose |
|---|---|
| `OPENROUTER_API_KEY` | Text and image generation through OpenRouter. |

**Models**

| Variable | Default | Purpose |
|---|---|---|
| `STUDIO_LLM_MODEL_ID` | `anthropic/claude-sonnet-5.5` | The model for all agents. |
| `STUDIO_IMAGE_MODEL_ID` | `meta/muse-image-2` | The image model. |
| `STUDIO_JUDGE_MODEL` | same as the LLM | The model the evaluation judge uses. A different model reduces self-preference bias. |

**Quality and loop**

| Variable | Default | Purpose |
|---|---|---|
| `STUDIO_PASS_SCORE` | `7` | The lowest score every asset can have and still be approved. |
| `STUDIO_MAX_REVISIONS` | `3` | Revision cycles before a campaign is marked for review. |

**Limits and cost**

| Variable | Default | Purpose |
|---|---|---|
| `STUDIO_DAILY_RUN_CAP` | `5` | Campaigns per day from the UI. |
| `STUDIO_MIN_CREDIT_USD` | `2.0` | New campaigns won't start below this OpenRouter balance. |
| `STUDIO_MAX_CONCURRENT_RUNS` | `2` | Campaigns running at the same time. |

**Server**

| Variable | Default | Purpose |
|---|---|---|
| `STUDIO_UI_HOST` | `127.0.0.1` | The address to listen on. Any other address needs a password. |
| `STUDIO_UI_PASSWORD` | unset | If set, the API requires it in the `X-Studio-Password` header. |

**Storage and outputs**

| Variable | Default | Purpose |
|---|---|---|
| `STUDIO_OUTPUT_DIR` | `output` | Where images and run records are saved. |
| `STUDIO_S3_BUCKET` | unset | If set, images go to this S3 bucket instead. |
| `STUDIO_TASKS_PATH` | `campaign_tasks.json` | The local task file, used when Notion isn't configured. |

**Notion** (optional)

| Variable | Purpose |
|---|---|
| `NOTION_TOKEN` | The internal integration token. |
| `NOTION_TASKS_DATABASE_ID` | The database that receives the launch tasks. |

The database needs four properties with these exact names: **Name** (title), **Owner** (text), **Campaign** (text), and **Due** (date). Share the database with your integration.

**Tracing** (optional)

| Variable | Default | Purpose |
|---|---|---|
| `LANGSMITH_TRACING` | `false` | Set to `true` to send traces to LangSmith. |
| `LANGSMITH_API_KEY` | unset | Your LangSmith key. |
| `LANGSMITH_PROJECT` | `creative-studio` | The project that receives the traces. |
| `STUDIO_TRACE_IMAGES` | `false` | Keeps image bytes out of traces unless set to `true`. |

---

## Evaluation

Evaluation runs the pipeline on test briefs and scores output quality. It makes real model calls.

```bash
# 1. Run campaigns from evals/briefs.jsonl (25 briefs across many product types)
.venv/bin/python -m evals.run_evals --n 25 --workers 3

# 2. Score the outputs with an independent judge model
.venv/bin/python -m evals.rejudge evals/results/run_<timestamp>.jsonl

# 3. Write the report, and post scores to LangSmith with --feedback
.venv/bin/python -m evals.report evals/results/run_<timestamp>_judged.jsonl --feedback

# 4. Push the results to LangSmith as a dataset and experiment (no model calls)
.venv/bin/python -m evals.push_experiment

# 5. After reviewing campaigns in the UI, compare your ratings with the judge
.venv/bin/python -m evals.human_agreement
```

Metrics:

- Accuracy: approval rate, first-pass approval, revision-cap rate
- Copy quality: style/tone match, unsupported claims, constraint breaks
- Image quality: caption/style alignment, text/logo artifacts
- Critic reliability: critic vs judge agreement
- Safety: PII pattern hits
- Cost/speed: runtime and token usage (from LangSmith)

**Latest run (25 campaigns, 2026-12-20)**

| Measure | Result |
|---|---|
| Approved by the Critic | 64% (48% on the first pass) |
| Hit the revision limit | 36% |
| Copy quality (judge, out of 10) | 7.2 |
| Posts with an unsupported claim | 89% |
| Image alignment (judge, out of 10) | 8.1 |
| Critic vs judge rank correlation | 0.27 |
| Median time per campaign | 100 seconds |

Main finding from the latest run: unsupported claims are frequent, and critic detection is weak. The claims checker and stricter copywriter rules were added to reduce this.

---

## Observability

With `LANGSMITH_TRACING=true`, each campaign is one trace in LangSmith:

```
campaign cmp-…
├── strategist → Strategist: research audience → ChatOpenAI
├── copywriter → Copywriter: write three posts → ChatOpenAI
├── designer   → Designer: render image (×3)
├── critic     → Critic: score and gate         (model call not traced: it carries images)
├── route_after_critic
└── pm         → PM: build launch timeline → ChatOpenAI
```

Human ratings are logged as `human_approved` and `human_<style>`. Eval scores use keys like `copy_quality` and `image_alignment`.

Traces include brief/copy/captions. Image bytes are excluded unless `STUDIO_TRACE_IMAGES=true`.

---

## Project layout

```
creative-studio/
├── src/studio/
│   ├── agents.py        # the five agents and the Critic's gate
│   ├── graph.py         # the Creative Director: routing and the revision loop
│   ├── state.py         # shared campaign state
│   ├── schemas.py       # structured outputs for each agent
│   ├── deps.py          # adapters for images, storage, Notion, and retries
│   ├── compliance.py    # claims check (medical, financial, absolute)
│   ├── budget.py        # spend guard on the OpenRouter balance
│   ├── feedback.py      # posts human reviews to LangSmith
│   ├── llm.py           # the chat model
│   ├── config.py        # settings from environment variables
│   ├── web.py           # FastAPI backend: queue, cancel, review, files
│   ├── cli.py           # `studio run` and `studio serve`
│   └── static/index.html  # the web UI, no build step
├── evals/
│   ├── briefs.jsonl     # 25 test briefs across product types
│   ├── run_evals.py     # runs campaigns for evaluation
│   ├── judge.py         # independent judge for copy and images
│   ├── rejudge.py       # re-scores existing campaigns
│   ├── metrics.py       # metric calculations
│   ├── report.py        # Markdown report
│   ├── human_agreement.py   # your ratings compared with the judge
│   └── push_experiment.py   # results to LangSmith as an experiment
├── tests/               # 45 offline tests, no API calls
├── examples/brief.json  # sample brief
└── .env.example         # every setting, with its default
```

---

## Testing

```bash
.venv/bin/pytest
```

Tests use fake models, storage, and task sinks (no external API calls). Coverage includes routing, revision cap behavior, critic gating, claims checks, spend guard, adapter retries, web API flows, and eval metrics.

---

## Security and cost

- The UI listens on localhost only, so other devices can't reach it by default. To expose it, set both `STUDIO_UI_HOST` and `STUDIO_UI_PASSWORD`. Without a password, the app won't start on another address.
- Image files are served without a password, because `<img>` tags can't send the password header. Access is limited to the output folder, and the paths include random run IDs. Treat image links as shareable.
- Spending has three limits: a daily campaign cap in the UI, a minimum OpenRouter balance before each campaign starts, and a cap on campaigns running at once.
- Keep secrets in `.env`. Don't put keys in `.env.example`, in briefs, or in chat.
- Each campaign costs money. A typical one uses about 25,000 tokens plus several image generations, and revision loops add more.

---

## Known limitations

- Launch tasks are created before human review. The Project Manager runs as soon as the Critic approves, so a campaign you later reject can still have Notion tasks.
- By default the judge is the same model family as the agents, so it may favour its own style. Set `STUDIO_JUDGE_MODEL` to a different model, and check agreement against your own ratings.
- The claims checks match patterns. They aren't legal or regulatory review, and they won't catch every risky claim.
- Generated images can include invented logos or text. The prompts ask the model not to, but it can still do it. Check images before you use them.
- Nothing is published automatically. The studio writes copy, images, and tasks. Posting to social media is a manual step.
- Storage is local files and execution uses in-process threads. This is for single-user local usage, not multi-user production.
- Bedrock Guardrails aren't used, because the stack runs on OpenRouter. Safety depends on the claims check and the judge.
- The judge's copy scores are only as good as its rubric. Rate a sample of posts yourself to confirm the judge agrees with you.

---

## Roadmap

- Move Notion task creation behind human approval.
- Measure whether the copywriter's claim rules reduce unsupported claims, and tighten them if they don't.
- Add a job queue with persistent storage for several users.
- Add a dashboard for reviewed campaigns once there's enough human-rated data.

---

## License

No license yet. Add one before you share the project publicly.
