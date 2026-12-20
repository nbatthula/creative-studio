"""Re-run the judge on campaigns that already ran, without regenerating anything.

Reads the variants from a results file and the images from output/campaigns/<id>/,
then writes a new results file with the judge fields filled in.

    .venv/bin/python -m evals.rejudge evals/results/run_XXXX.jsonl
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
from pathlib import Path

from dotenv import load_dotenv

from evals.judge import judge_copy, judge_images
from studio.config import load_settings
from studio.llm import get_chat_model

OUTPUT = Path("output/campaigns")
STYLES = ("inspirational", "educational", "community")


def load_images(campaign_id: str) -> dict[str, str] | None:
    """Return {style: base64} from the latest revision folder that has all three images."""
    import base64

    root = OUTPUT / campaign_id
    if not root.is_dir():
        return None
    revs = sorted((d for d in root.iterdir() if d.is_dir() and d.name.startswith("rev")),
                  key=lambda d: int(d.name[3:]) if d.name[3:].isdigit() else -1, reverse=True)
    for rev in revs:
        found = {}
        for style in STYLES:
            matches = list(rev.glob(f"{style}.*"))
            if matches:
                found[style] = base64.b64encode(matches[0].read_bytes()).decode("ascii")
        if len(found) == len(STYLES):
            return found
    return None


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="evals.rejudge")
    parser.add_argument("results", type=Path)
    args = parser.parse_args()

    base = load_settings()
    judge_settings = dataclasses.replace(base, llm_model_id=os.getenv("STUDIO_JUDGE_MODEL") or base.llm_model_id)
    llm = get_chat_model(judge_settings)

    rows = [json.loads(line) for line in args.results.read_text().splitlines() if line.strip()]
    out = args.results.with_name(args.results.stem + "_judged.jsonl")
    with out.open("w") as fh:
        for n, r in enumerate(rows, 1):
            r.pop("judge_error", None)
            r.pop("judge_copy", None)
            r.pop("judge_images", None)
            if r.get("status") in ("approved", "unapproved") and r.get("variants"):
                try:
                    r["judge_copy"] = judge_copy(llm, r["brief"], r["variants"]).model_dump()
                    images = load_images(r["campaign_id"])
                    if images:
                        r["judge_images"] = judge_images(llm, r["brief"], r["variants"], images).model_dump()
                    else:
                        r["judge_error"] = "images not found on disk"
                except Exception as exc:
                    r["judge_error"] = f"{type(exc).__name__}: {exc}"[:500]
            fh.write(json.dumps(r) + "\n")
            print(f"[{n}/{len(rows)}] {r['campaign_id']} "
                  f"copy={'ok' if r.get('judge_copy') else '-'} "
                  f"images={'ok' if r.get('judge_images') else '-'} "
                  f"{r.get('judge_error', '')[:80]}", flush=True)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
