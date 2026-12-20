"""Run campaigns from evals/briefs.jsonl, judge each output, and save the records.

    .venv/bin/python -m evals.run_evals --n 25 --workers 3

Eval runs write Notion tasks to a local file instead of your Notion database.
The UI's daily cap does not apply here, because this calls the pipeline directly.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from evals.judge import judge_copy, judge_images
from evals.rejudge import load_images
from studio.cli import configure_langsmith, run_campaign
from studio.config import Settings, load_settings
from studio.llm import get_chat_model

RESULTS_DIR = Path("evals/results")
BRIEFS = Path("evals/briefs.jsonl")


def load_briefs(n: int) -> list[dict]:
    rows = [json.loads(line) for line in BRIEFS.read_text().splitlines() if line.strip()]
    return rows[:n]


def run_one(idx: int, brief: dict, settings: Settings, judge_settings: Settings) -> dict:
    campaign_id = f"eval-{datetime.now(timezone.utc):%m%d}-{idx:02d}-{uuid.uuid4().hex[:6]}"
    record: dict = {"index": idx, "campaign_id": campaign_id, "product": brief["product"], "brief": brief}
    started = time.time()
    try:
        final = run_campaign({**brief, "campaign_id": campaign_id}, settings)
        variants = (final.get("copy") or {}).get("variants", [])
        record.update(
            status=final.get("status"),
            verdict=final.get("verdict"),
            revisions=final.get("revisions", 0),
            critique=final.get("critique"),
            variants=variants,
        )
    except Exception as exc:  # one failed campaign must not stop the batch
        record.update(status="error", error=f"{type(exc).__name__}: {exc}")
        record["seconds"] = round(time.time() - started, 1)
        return record

    record["seconds"] = round(time.time() - started, 1)
    # Judging runs separately, so a judge failure keeps the campaign result.
    try:
        judge_llm = get_chat_model(judge_settings)
        record["judge_copy"] = judge_copy(judge_llm, brief, variants).model_dump()
        images_b64 = load_images(campaign_id)  # bytes are read from storage, not kept in state
        if images_b64:
            record["judge_images"] = judge_images(judge_llm, brief, variants, images_b64).model_dump()
    except Exception as exc:
        record["judge_error"] = f"{type(exc).__name__}: {exc}"
    return record


def main() -> None:
    load_dotenv()
    configure_langsmith()
    parser = argparse.ArgumentParser(prog="evals")
    parser.add_argument("--n", type=int, default=25)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()

    base = load_settings()
    settings = dataclasses.replace(
        base,
        notion_token=None,
        notion_database_id=None,
        tasks_path=str(RESULTS_DIR / "eval_tasks.json"),
    )
    judge_settings = dataclasses.replace(
        settings, llm_model_id=os.getenv("STUDIO_JUDGE_MODEL") or settings.llm_model_id
    )

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"run_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}.jsonl"
    briefs = load_briefs(args.n)
    print(f"Running {len(briefs)} campaigns with {args.workers} workers -> {out}", flush=True)

    done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool, out.open("a") as fh:
        futures = [pool.submit(run_one, i, b, settings, judge_settings) for i, b in enumerate(briefs, 1)]
        for fut in as_completed(futures):
            record = fut.result()
            fh.write(json.dumps(record) + "\n")
            fh.flush()
            done += 1
            print(f"[{done}/{len(briefs)}] {record['campaign_id']} {record.get('status')} "
                  f"verdict={record.get('verdict')} revisions={record.get('revisions')} "
                  f"{record.get('seconds')}s", flush=True)
    print(f"Done. Results: {out}")


if __name__ == "__main__":
    main()
