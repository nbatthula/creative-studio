---
marp: true
theme: default
paginate: true
---

# Creative Studio
## Multi-agent social campaign pipeline

**Team:** Product + Engineering + Marketing Ops  
**Tech:** Python, LangGraph, FastAPI, OpenRouter, Vercel AI Gateway

---

# 1) Problem

Creating social campaign assets is slow and fragmented:
- Strategy, copy, design, review, and PM handoff are separate steps
- Feedback loops are manual and inconsistent
- Approval quality bars vary by reviewer

**Goal:** Automate campaign generation with structured quality control.

---

# 2) Solution in one sentence

Creative Studio is a multi-agent workflow that turns a brief into:
- strategy
- 3 post variants with captions + hashtags + image prompts
- generated images
- scored critique with revision loop
- launch task timeline

---

# 3) How it works (agent pipeline)

`strategist` → `copywriter` → `designer` → `critic` → `pm`

Revision routing logic:
- if verdict is `APPROVED` → `pm`
- if revision cap reached (`status = unapproved`) → stop
- if copy feedback exists → return to `copywriter`
- otherwise → return to `designer`

This keeps changes targeted and reduces unnecessary rework.

---

# 4) Quality gate and autonomy

The `critic` scores each style for:
- copy quality (`brand fit`, `tone`, `clarity`)
- image quality (`caption match`, `style match`)

Approval is code-enforced (not trust-based):
- all required style scores must exist
- minimum score across all copy+image scores must be ≥ `pass_score`
- otherwise revision count increments

---

# 5) Inputs and outputs

**Input:** campaign brief (`product`, `goal`, `audience`, `tone`, `channels`, constraints, launch date)

**Outputs per run:**
- versioned assets in `output/campaigns/<campaign_id>/revN/`
- run records in `output/runs/<run_id>.json`
- PM task sink output (Notion or local JSON)

---

# 6) Architecture and integration

Core design choices:
- clean dependency boundaries via Protocols:
  - `ImageGenerator`
  - `AssetStore`
  - `TaskSink`
- production adapters and local fallbacks
- no direct HTTP calls inside agent logic

Benefits:
- easy to test
- easier to swap infrastructure providers
- predictable behavior offline

---

# 7) Interfaces for users

Two entry points:
- CLI (`studio run`, `studio serve`)
- Web UI (FastAPI + static frontend)

Web features:
- start campaigns
- poll status + stage progress
- inspect outputs and critique
- enforce optional API password + daily run cap

---

# 8) Reliability and testability

Project includes offline tests with fake clients:
- graph routing and revision behavior
- adapter behavior
- web API behavior
- metrics/eval components

Current health check: full test suite passing.

---

# 9) Security and operations

Operational controls:
- secrets from environment only
- local-only server bind (`127.0.0.1`)
- optional password guard for API routes
- daily run cap to control API spend
- reproducible run artifacts for audit/debug

---

# 10) Demo flow (5 minutes)

1. Start the server
2. Submit a brief
3. Watch stages update live
4. Show generated variants + images
5. Show critique and any revision cycle
6. Show approved task timeline output

---

# 11) Impact and KPIs

Measure project value with:
- time to first campaign draft
- approval rate within max revisions
- average number of revisions per campaign
- score distribution by style
- task handoff completion speed

---

# 12) Roadmap

Near-term:
- richer critique rubrics by channel
- variant-level A/B recommendation scoring
- stronger observability dashboards
- dependency export automation from workspace imports
- expanded integrations for task sinks and asset stores

---

# Appendix: talk track tips

- Lead with the business pain, not the stack
- Emphasize deterministic gating in code
- Show one revision loop to prove quality control
- Close with KPIs and rollout plan
