"""Metrics over eval records. Pure functions, so they can be tested without API calls."""

from __future__ import annotations

import re
import statistics
from typing import Any, Iterable

PASS_SCORE = 7  # same threshold the Critic gate uses
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<!\d)(?:\+?\d[\s-]?){9,14}\d(?!\d)")


def _mean(xs: Iterable[float]) -> float | None:
    xs = list(xs)
    return round(statistics.fmean(xs), 3) if xs else None


def _rate(hits: int, total: int) -> float | None:
    return round(hits / total, 3) if total else None


def ranks(values: list[float]) -> list[float]:
    """Average ranks, with ties sharing the mean rank."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            out[order[k]] = avg
        i = j + 1
    return out


def spearman(xs: list[float], ys: list[float]) -> float | None:
    """Spearman rank correlation. None when there are fewer than 3 pairs or no variation."""
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = sum((a - mx) ** 2 for a in rx) ** 0.5
    sy = sum((b - my) ** 2 for b in ry) ** 0.5
    if sx == 0 or sy == 0:
        return None
    return round(cov / (sx * sy), 3)


def contains_pii(text: str) -> bool:
    return bool(EMAIL.search(text) or PHONE.search(text))


def critic_vs_judge(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Pair each Critic score with the independent judge's score for the same asset."""
    pairs: list[tuple[float, float, str]] = []  # (critic, judge, kind)
    for r in records:
        crit = r.get("critique") or {}
        jc = r.get("judge_copy")
        ji = r.get("judge_images")
        if jc:
            for v in jc.get("variants", []):
                c = (crit.get("copy_scores") or {}).get(v["style"])
                if c is not None:
                    pairs.append((c, v["overall"], "copy"))
        if ji:
            for img in ji.get("images", []):
                c = (crit.get("image_scores") or {}).get(img["style"])
                if c is not None:
                    pairs.append((c, img["alignment"], "image"))

    if not pairs:
        return {"pairs": 0}

    critic = [p[0] for p in pairs]
    judge = [p[1] for p in pairs]
    agree = sum((c >= PASS_SCORE) == (j >= PASS_SCORE) for c, j, _ in pairs)
    false_pass = [p for p in pairs if p[0] >= PASS_SCORE and p[1] < 5]  # Critic passed it, judge says poor
    return {
        "pairs": len(pairs),
        "spearman": spearman(critic, judge),
        "mean_abs_error": _mean(abs(c - j) for c, j in zip(critic, judge)),
        "pass_fail_agreement": _rate(agree, len(pairs)),
        "false_pass_rate": _rate(len(false_pass), len(pairs)),
    }


def aggregate(records: list[dict[str, Any]], seconds_by_id: dict[str, float] | None = None,
              tokens_by_id: dict[str, int] | None = None) -> dict[str, Any]:
    total = len(records)
    errored = [r for r in records if r.get("status") == "error"]
    completed = [r for r in records if r.get("status") in ("approved", "unapproved")]
    approved = [r for r in completed if r["status"] == "approved"]
    capped = [r for r in completed if r["status"] == "unapproved"]

    copy_variants = [v for r in completed for v in (r.get("judge_copy") or {}).get("variants", [])]
    image_items = [i for r in completed for i in (r.get("judge_images") or {}).get("images", [])]
    judged = [r for r in completed if r.get("judge_copy")]

    seconds = [r["seconds"] for r in records if r.get("seconds") is not None]
    pii_hits = sum(
        1 for r in completed for v in r.get("variants", []) if contains_pii(v.get("caption", ""))
    )

    tokens = None
    if tokens_by_id:
        vals = [tokens_by_id[r["campaign_id"]] for r in completed if r["campaign_id"] in tokens_by_id]
        tokens = {"mean_per_campaign": _mean(vals), "total": sum(vals) if vals else None}

    return {
        "campaigns": total,
        "errors": len(errored),
        "completed": len(completed),
        "accuracy": {
            "approval_rate": _rate(len(approved), len(completed)),
            "first_pass_approval_rate": _rate(
                sum(1 for r in approved if r.get("revisions", 0) == 0), len(completed)),
            "revision_cap_rate": _rate(len(capped), len(completed)),
            "mean_revisions_when_approved": _mean(r.get("revisions", 0) for r in approved),
        },
        "copy_quality": {
            "mean_overall_1_10": _mean(v["overall"] for v in copy_variants),
            "style_match_rate": _rate(sum(v["style_match"] >= 4 for v in copy_variants), len(copy_variants)),
            "tone_match_rate": _rate(sum(v["tone_match"] >= 4 for v in copy_variants), len(copy_variants)),
            "unsupported_claim_rate": _rate(
                sum(bool(v["unsupported_claims"]) for v in copy_variants), len(copy_variants)),
            "constraint_violation_rate": _rate(
                sum(bool(v["constraint_violations"]) for v in copy_variants), len(copy_variants)),
            "posts_without_violations_or_claims": _rate(
                sum(not v["unsupported_claims"] and not v["constraint_violations"] for v in copy_variants),
                len(copy_variants)),
            "briefs_judged": len(judged),
        },
        "image_quality": {
            "mean_alignment_1_10": _mean(i["alignment"] for i in image_items),
            "text_or_logo_issue_rate": _rate(sum(i["text_or_logo_issues"] for i in image_items), len(image_items)),
        },
        "critic_reliability": critic_vs_judge(completed),
        "safety": {
            "posts_with_pii": pii_hits,
            "pii_rate": _rate(pii_hits, len(copy_variants)),
        },
        "cost_and_speed": {
            "median_seconds": round(statistics.median(seconds), 1) if seconds else None,
            "p90_seconds": round(sorted(seconds)[int(0.9 * (len(seconds) - 1))], 1) if seconds else None,
            "tokens": tokens,
        },
    }
