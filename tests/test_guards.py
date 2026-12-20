"""Tests for the claims check and the spend guard. No API calls."""

import pytest

from studio.budget import BudgetError, check_budget
from studio.compliance import find_violations


def test_flags_medical_and_absolute_claims():
    hits = find_violations("This bottle cures thirst and is the only one you need. Guaranteed!")
    assert any(h.startswith("medical") for h in hits)
    assert any(h.startswith("absolute") for h in hits)


def test_allows_warranty_and_plain_features():
    assert find_violations("32oz capacity, double-wall insulation, lifetime warranty") == []


def test_budget_blocks_below_floor():
    with pytest.raises(BudgetError):
        check_budget("k", 2.0, fetch=lambda key: 0.5)


def test_budget_allows_above_floor_and_unlimited_keys():
    check_budget("k", 2.0, fetch=lambda key: 30.0)
    check_budget("k", 2.0, fetch=lambda key: None)


def test_budget_warns_but_continues_when_balance_unreadable():
    def broken(key):
        raise OSError("network down")
    check_budget("k", 2.0, fetch=broken)  # must not raise


def test_agreement_on_perfectly_matched_ratings():
    from evals.human_agreement import agreement
    res = agreement([(5, 9), (4, 8), (2, 3), (1, 1)])
    assert res["pairs"] == 4
    assert res["spearman"] == 1.0


def test_agreement_needs_pairs():
    from evals.human_agreement import agreement
    assert agreement([(3, 6)])["spearman"] is None


def test_judge_clamp_is_logged(caplog):
    import logging
    from evals.judge import VariantJudgement
    with caplog.at_level(logging.WARNING, logger="evals.judge"):
        v = VariantJudgement(style="educational", style_match=9, tone_match=3,
                             unsupported_claims=[], constraint_violations=[], overall=8)
    assert v.style_match == 5
    assert any("clamped" in r.message for r in caplog.records)
