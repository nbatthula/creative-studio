"""Offline tests for eval metrics. No API calls."""

from evals.metrics import aggregate, contains_pii, ranks, spearman


def test_ranks_average_ties():
    assert ranks([10, 20, 20, 30]) == [1.0, 2.5, 2.5, 4.0]


def test_spearman_perfect_and_inverse():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert spearman([1, 2, 3, 4], [40, 30, 20, 10]) == -1.0


def test_spearman_needs_three_pairs_and_variation():
    assert spearman([1, 2], [1, 2]) is None
    assert spearman([5, 5, 5], [1, 2, 3]) is None


def test_pii_detection():
    assert contains_pii("write to hello@example.com")
    assert contains_pii("call +1 555 123 4567 today")
    assert not contains_pii("32oz capacity, 5-year warranty, 2027 launch")


def _rec(status, revisions, copy_overall, critic_copy, judge_copy_overall, img_alignment=None, critic_img=None):
    styles = ["inspirational", "educational", "community"]
    r = {
        "campaign_id": f"c-{status}-{revisions}",
        "status": status,
        "revisions": revisions,
        "seconds": 60,
        "variants": [{"style": s, "caption": "ok", "hashtags": []} for s in styles],
        "critique": {
            "copy_scores": {s: critic_copy for s in styles},
            "image_scores": {s: critic_img if critic_img is not None else 8 for s in styles},
        },
        "judge_copy": {"variants": [
            {"style": s, "style_match": 5, "tone_match": 4, "unsupported_claims": [],
             "constraint_violations": [], "overall": copy_overall} for s in styles]},
    }
    if img_alignment is not None:
        r["judge_images"] = {"images": [
            {"style": s, "alignment": img_alignment, "text_or_logo_issues": False} for s in styles]}
    return r


def test_aggregate_accuracy_and_loop_metrics():
    records = [
        _rec("approved", 0, 8, 8, 8, img_alignment=8),
        _rec("approved", 2, 7, 7, 7, img_alignment=7),
        _rec("unapproved", 3, 4, 5, 4, img_alignment=4),
        {"campaign_id": "x", "status": "error", "error": "boom"},
    ]
    m = aggregate(records)
    assert m["campaigns"] == 4 and m["errors"] == 1 and m["completed"] == 3
    assert m["accuracy"]["approval_rate"] == round(2 / 3, 3)
    assert m["accuracy"]["first_pass_approval_rate"] == round(1 / 3, 3)
    assert m["accuracy"]["revision_cap_rate"] == round(1 / 3, 3)
    assert m["accuracy"]["mean_revisions_when_approved"] == 1.0
    assert m["copy_quality"]["briefs_judged"] == 3
    assert m["image_quality"]["mean_alignment_1_10"] == round((8 + 7 + 4) / 3, 3)


def test_critic_reliability_flags_false_passes():
    # Critic passed a post (score 8) that the judge rated 4: a false pass.
    records = [_rec("unapproved", 3, 4, 8, 4)]
    rel = critic_vs_judge_for(records)
    assert rel["false_pass_rate"] == 1.0
    assert rel["pairs"] == 3  # copy only: no judge_images in this record


def critic_vs_judge_for(records):
    from evals.metrics import critic_vs_judge
    return critic_vs_judge(records)
