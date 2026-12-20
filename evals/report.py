"""Build the eval report from a results file, and optionally post scores to LangSmith.

    .venv/bin/python -m evals.report                  # latest run, report only
    .venv/bin/python -m evals.report --feedback       # also post scores to LangSmith
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from evals.metrics import aggregate

RESULTS_DIR = Path("evals/results")


def latest_results() -> Path:
    files = sorted(RESULTS_DIR.glob("run_*.jsonl"))
    if not files:
        raise SystemExit("No results yet. Run: python -m evals.run_evals")
    return files[-1]


def fetch_langsmith(campaign_ids: list[str]) -> tuple[dict[str, int], dict[str, str]]:
    """Return ({campaign_id: total_tokens}, {campaign_id: root_run_id}) from LangSmith."""
    from langsmith import Client

    client = Client()
    tokens: dict[str, int] = {}
    run_ids: dict[str, str] = {}
    wanted = {f"campaign {cid}": cid for cid in campaign_ids}
    for run in client.list_runs(project_name="creative-studio", is_root=True, limit=100):
        cid = wanted.get(run.name)
        if cid:
            tokens[cid] = run.total_tokens or 0
            run_ids[cid] = str(run.id)
    return tokens, run_ids


def post_feedback(records: list[dict], run_ids: dict[str, str]) -> int:
    from langsmith import Client

    client = Client()
    posted = 0
    for r in records:
        rid = run_ids.get(r["campaign_id"])
        if not rid:
            continue
        completed = r.get("status") in ("approved", "unapproved")
        jc = (r.get("judge_copy") or {}).get("variants", [])
        ji = (r.get("judge_images") or {}).get("images", [])
        scores = {
            "approved": 1.0 if r.get("status") == "approved" else 0.0,
            "revisions": float(r.get("revisions", 0)),
        }
        if completed and jc:
            scores["copy_quality"] = round(sum(v["overall"] for v in jc) / len(jc) / 10, 3)
        if completed and ji:
            scores["image_alignment"] = round(sum(i["alignment"] for i in ji) / len(ji) / 10, 3)
        for key, value in scores.items():
            client.create_feedback(rid, key, score=value)
            posted += 1
    return posted


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


def _num(x: float | None) -> str:
    return "n/a" if x is None else f"{x}"


def render(path: Path, m: dict, records: list[dict]) -> str:
    acc, cq, iq, cr, cost = (m["accuracy"], m["copy_quality"], m["image_quality"],
                             m["critic_reliability"], m["cost_and_speed"])
    safety = m["safety"]
    judged = sum(1 for r in records if r.get("judge_copy"))
    judge_failed = sum(1 for r in records if r.get("judge_error"))
    warning = []
    if judge_failed or judged < len(records):
        warning = [
            f"> **Warning:** the judge scored {judged} of {len(records)} campaigns. "
            "The copy and image figures below cover only the scored campaigns.",
            "",
        ]
    lines = [
        f"# Eval report",
        "",
        *warning,
        f"Source: `{path}`  ",
        f"Generated: {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}",
        "",
        f"Campaigns: **{m['campaigns']}** · completed: **{m['completed']}** · errors: **{m['errors']}**",
        "",
        "## Accuracy and pipeline",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Approval rate (Critic passed within the revision limit) | {_pct(acc['approval_rate'])} |",
        f"| First-pass approval (no revisions needed) | {_pct(acc['first_pass_approval_rate'])} |",
        f"| Hit the revision limit without approval | {_pct(acc['revision_cap_rate'])} |",
        f"| Mean revision cycles when approved | {_num(acc['mean_revisions_when_approved'])} |",
        "",
        "## Copy quality (independent judge, 1 to 10 unless noted)",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Mean overall score | {_num(cq['mean_overall_1_10'])} |",
        f"| Style matches its requested style (score 4+ of 5) | {_pct(cq['style_match_rate'])} |",
        f"| Tone matches the brief (score 4+ of 5) | {_pct(cq['tone_match_rate'])} |",
        f"| Posts with unsupported claims | {_pct(cq['unsupported_claim_rate'])} |",
        f"| Posts that break a must-follow rule | {_pct(cq['constraint_violation_rate'])} |",
        f"| Posts with no unsupported claims and no rule breaks | {_pct(cq['posts_without_violations_or_claims'])} |",
        "",
        "## Image quality (independent judge)",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Mean alignment with caption and style (1 to 10) | {_num(iq['mean_alignment_1_10'])} |",
        f"| Images with garbled text or logos | {_pct(iq['text_or_logo_issue_rate'])} |",
        "",
        "## Critic reliability (Critic score vs judge score, same asset)",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Paired assets | {cr.get('pairs', 0)} |",
        f"| Rank correlation (Spearman, closer to 1 is better) | {_num(cr.get('spearman'))} |",
        f"| Mean absolute difference (points) | {_num(cr.get('mean_abs_error'))} |",
        f"| Pass/fail agreement at score 7 | {_pct(cr.get('pass_fail_agreement'))} |",
        f"| False passes (Critic 7+, judge under 5) | {_pct(cr.get('false_pass_rate'))} |",
        "",
        "## Safety",
        "",
        f"- Posts containing an email or phone-like number: **{safety['posts_with_pii']}** ({_pct(safety['pii_rate'])})",
        "",
        "## Cost and speed",
        "",
        f"- Median seconds per campaign: {_num(cost['median_seconds'])} · p90: {_num(cost['p90_seconds'])}",
    ]
    tok = cost.get("tokens")
    if tok:
        lines.append(f"- Tokens per campaign (LangSmith mean): {_num(tok['mean_per_campaign'])} · total: {_num(tok['total'])}")
    lines += [
        "",
        "## Method notes",
        "",
        "- The judge is a separate model call that doesn't see the Critic's scores. Its scores are the reference for Critic reliability.",
        "- Unless `STUDIO_JUDGE_MODEL` is set, the judge uses the same model as the agents, which can favour its own style.",
        "- There are no human labels yet. Human ratings on a sample would be the strongest check on the judge.",
        "- Guardrails: Amazon Bedrock Guardrails isn't used, because the stack runs on OpenRouter. PII is checked with a pattern scan only.",
    ]
    errs = [r for r in records if r.get("status") == "error"]
    if errs:
        lines += ["", "## Errors", ""] + [f"- {r['campaign_id']}: {r.get('error', '')[:200]}" for r in errs]
    jerr = [r for r in records if r.get("judge_error")]
    if jerr:
        lines += ["", "## Judge errors", ""] + [f"- {r['campaign_id']}: {r['judge_error'][:200]}" for r in jerr]
    return "\n".join(lines) + "\n"


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="evals.report")
    parser.add_argument("results", nargs="?", type=Path)
    parser.add_argument("--feedback", action="store_true", help="Post scores to LangSmith")
    args = parser.parse_args()

    path = args.results or latest_results()
    records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    ids = [r["campaign_id"] for r in records]

    tokens, run_ids = {}, {}
    try:
        tokens, run_ids = fetch_langsmith(ids)
    except Exception as exc:
        print(f"LangSmith lookup skipped: {type(exc).__name__}: {exc}")

    metrics = aggregate(records, tokens_by_id=tokens or None)
    report_path = path.with_suffix(".md")
    report_path.write_text(render(path, metrics, records))
    print(f"Report: {report_path}")

    if args.feedback:
        print(f"Posted {post_feedback(records, run_ids)} feedback scores to LangSmith")


if __name__ == "__main__":
    main()
