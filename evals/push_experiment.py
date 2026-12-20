"""Push the existing eval results to LangSmith as a dataset and an experiment.

No model calls are made. The results from the judged eval file are replayed as the
experiment's outputs, and the scores become evaluator results.

    .venv/bin/python -m evals.push_experiment
"""

from __future__ import annotations

import glob
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from langsmith import Client
from langsmith.evaluation import evaluate

DATASET = "creative-studio-briefs"


def latest_judged() -> Path:
    files = sorted(glob.glob("evals/results/run_*_judged.jsonl"), key=os.path.getmtime)
    if not files:
        raise SystemExit("No judged results found. Run evals.rejudge first.")
    return Path(files[-1])


def key_of(brief: dict) -> str:
    return json.dumps(brief, sort_keys=True)


def main() -> None:
    load_dotenv()
    os.environ.setdefault("LANGSMITH_PROJECT", "creative-studio")
    rows = [json.loads(line) for line in latest_judged().read_text().splitlines() if line.strip()]
    by_brief = {key_of(r["brief"]): r for r in rows}

    client = Client()
    if client.has_dataset(dataset_name=DATASET):
        dataset = client.read_dataset(dataset_name=DATASET)
    else:
        dataset = client.create_dataset(DATASET, description="Briefs from evals/briefs.jsonl")
        client.create_examples(
            dataset_id=dataset.id,
            inputs=[r["brief"] for r in rows],
        )

    def target(inputs: dict) -> dict:
        rec = by_brief.get(key_of(inputs))
        if rec is None:
            return {"status": "missing"}
        return {
            "status": rec.get("status"),
            "verdict": rec.get("verdict"),
            "revisions": rec.get("revisions", 0),
            "variants": rec.get("variants", []),
            "campaign_id": rec["campaign_id"],
        }

    def _avg(xs):
        xs = list(xs)
        return sum(xs) / len(xs) if xs else None

    def approved(run, example):
        return {"key": "approved", "score": 1.0 if run.outputs.get("status") == "approved" else 0.0}

    def revisions(run, example):
        return {"key": "revisions", "score": float(run.outputs.get("revisions", 0))}

    def _rec(run):
        return by_brief.get(key_of(run.inputs)) or {}

    def copy_quality(run, example):
        jc = (_rec(run).get("judge_copy") or {}).get("variants", [])
        s = _avg(v["overall"] / 10 for v in jc)
        return {"key": "copy_quality", "score": s}

    def image_alignment(run, example):
        ji = (_rec(run).get("judge_images") or {}).get("images", [])
        s = _avg(i["alignment"] / 10 for i in ji)
        return {"key": "image_alignment", "score": s}

    def style_match(run, example):
        jc = (_rec(run).get("judge_copy") or {}).get("variants", [])
        return {"key": "style_match", "score": _avg(v["style_match"] / 5 for v in jc)}

    def unsupported_claims(run, example):
        jc = (_rec(run).get("judge_copy") or {}).get("variants", [])
        return {"key": "unsupported_claims", "score": 1.0 if any(v["unsupported_claims"] for v in jc) else 0.0}

    def constraint_violation(run, example):
        jc = (_rec(run).get("judge_copy") or {}).get("variants", [])
        return {"key": "constraint_violation", "score": 1.0 if any(v["constraint_violations"] for v in jc) else 0.0}

    prefix = f"eval-{datetime.now(timezone.utc):%Y%m%d-%H%M}"
    results = evaluate(
        target,
        data=DATASET,
        evaluators=[approved, revisions, copy_quality, image_alignment, style_match,
                    unsupported_claims, constraint_violation],
        experiment_prefix=prefix,
        max_concurrency=1,
        client=client,
    )
    print(f"Experiment: {prefix}")
    print(f"Results pushed for {len(rows)} campaigns. Open LangSmith > Datasets > {DATASET} > Experiments.")


if __name__ == "__main__":
    main()
