"""Compare your ratings (from the UI review panel) with the judge's scores.

    .venv/bin/python -m evals.human_agreement

If the judge agrees with you, its scores on the other campaigns are more believable.
Low agreement means the judge needs changes before you trust its numbers.
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

from dotenv import load_dotenv

from evals.judge import judge_copy
from evals.metrics import spearman
from evals.rejudge import load_images
from studio.config import load_settings
from studio.llm import get_chat_model

RUNS_DIR = Path("output/runs")
OUT = Path("evals/results/human_agreement.md")


def reviewed_runs(runs_dir: Path = RUNS_DIR) -> list[dict]:
    rows = []
    for path in sorted(runs_dir.glob("*.json")):
        run = json.loads(path.read_text())
        ratings = (run.get("review") or {}).get("ratings") or {}
        if ratings and run.get("result"):
            rows.append(run)
    return rows


def agreement(pairs: list[tuple[float, float]]) -> dict:
    """pairs = (human rating, judge score) for the same post."""
    human = [h for h, _ in pairs]
    judge = [j for _, j in pairs]
    rho = spearman(human, judge)
    if len(pairs) >= 2:
        mean_gap = sum(abs(h / 5 - j / 10) for h, j in pairs) / len(pairs)
    else:
        mean_gap = None
    return {"pairs": len(pairs), "spearman": rho,
            "mean_gap_on_0_to_1": round(mean_gap, 3) if mean_gap is not None else None}


def main() -> None:
    load_dotenv()
    base = load_settings()
    judge = get_chat_model(dataclasses.replace(base, llm_model_id=os.getenv("STUDIO_JUDGE_MODEL") or base.llm_model_id))
    pairs: list[tuple[float, float]] = []
    reviewed = reviewed_runs()
    for run in reviewed:
        cid = f"cmp-{run['id']}"
        variants = run["result"]["variants"]
        ratings = run["review"]["ratings"]
        try:
            judged = judge_copy(judge, run["brief"], variants).variants
        except Exception as exc:
            print(f"skip {cid}: judge failed ({type(exc).__name__})")
            continue
        by_style = {v.style: v.overall for v in judged}
        for style, rating in ratings.items():
            if style in by_style:
                pairs.append((float(rating), float(by_style[style])))

    result = agreement(pairs)
    lines = [
        "# Human vs judge agreement", "",
        f"Reviewed campaigns: **{len(reviewed)}** · rated posts compared: **{result['pairs']}**", "",
        "| Metric | Value |", "|---|---|",
        f"| Rank correlation (Spearman, 1 is perfect) | {result['spearman']} |",
        f"| Mean gap between human and judge (0 to 1 scale) | {result['mean_gap_on_0_to_1']} |", "",
        "Under 10 rated posts, treat these numbers as indicative only.",
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
