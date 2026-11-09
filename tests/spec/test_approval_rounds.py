"""§2b Approval-round tracking + the significant-push threshold.

BUILD-STATUS: NET-NEW. The current code has NO approval-round or significant-
*push* logic (its only "significant" constant is the unrelated
_SIGNIFICANT_LOC_PER_COMMENT=150 reviewed-a-PR gate). These tests assert new
behaviour. The threshold is load-bearing — §2a stale-on-push and §3 re-arm/
burst-coalescing all key on `is_significant_push`.

Threshold: cumulative post-approval push lines cross min(5% of PR total lines, 50),
base-branch merges excluded, cumulative (no drip-feeding).
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import approval_rounds as ar

from _builders import (neutral_record, comment, approval, push, state_change,
                       diffstat, cfg, at)

pytestmark = pytest.mark.approval_rounds


def rec(**over):
    return ForgeRecord.model_validate(neutral_record(**over))


# ── the threshold, as a unit (min(5% of PR lines, 50)) ──────────────────────
SIG_XF = dict(reason="metrics.approval_rounds.is_significant_push not implemented", strict=True)


def test_threshold_small_pr_uses_5_percent():
    # PR=200 → min(10, 50) = 10
    assert ar.is_significant_push(cumulative_lines=15, pr_total_lines=200) is True
    assert ar.is_significant_push(cumulative_lines=8, pr_total_lines=200) is False


def test_threshold_large_pr_caps_at_50():
    # PR=2000 → min(100, 50) = 50 (the 50-line cap bites)
    assert ar.is_significant_push(cumulative_lines=60, pr_total_lines=2000) is True
    assert ar.is_significant_push(cumulative_lines=40, pr_total_lines=2000) is False


def test_threshold_boundary_is_inclusive_cross():
    # exactly at 5% (=10 on a 200-line PR): a cumulative that REACHES the threshold triggers
    assert ar.is_significant_push(cumulative_lines=10, pr_total_lines=200) is True
    assert ar.is_significant_push(cumulative_lines=9, pr_total_lines=200) is False


def test_threshold_zero_line_pr_needs_a_line():
    # PR=0 lines → threshold 0; a 0-line cumulative never crosses, 1 line does
    assert ar.is_significant_push(cumulative_lines=0, pr_total_lines=0) is False
    assert ar.is_significant_push(cumulative_lines=1, pr_total_lines=0) is True


def test_zero_line_push_on_zero_line_pr_opens_no_round():
    r = ar.compute_rounds(rec(
        merged_on=at(days=2),
        diff=diffstat(lines_added=0, lines_removed=0),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)),
                  push("j.doe", at(hours=8), lines_added=0),
                  state_change("MERGED", at(days=2))],
    ), cfg())
    assert r.round_count == 1


# ── rounds over a record ─────────────────────────────────────────────────────
ROUND_XF = dict(reason="metrics.approval_rounds.compute_rounds not implemented", strict=True)


def test_single_round_no_post_approval_push():
    r = ar.compute_rounds(rec(
        merged_on=at(days=1),
        diff=diffstat(lines_added=120, lines_removed=80),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)), state_change("MERGED", at(days=1))],
    ), cfg())
    assert r.round_count == 1
    assert r.rounds[0].approved_at == at(hours=6)


def test_two_rounds_significant_push_after_approval():
    # PR=200 (threshold 10); a 15-line push after approval opens a new round
    r = ar.compute_rounds(rec(
        merged_on=at(days=2),
        diff=diffstat(lines_added=120, lines_removed=80),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)),
                  push("j.doe", at(hours=8), lines_added=15),
                  approval("jane", at(hours=12)),
                  state_change("MERGED", at(days=2))],
    ), cfg())
    assert r.round_count == 2
    assert r.rounds[1].start == at(hours=8)
    assert r.rounds[1].approved_at == at(hours=12)


def test_cumulative_pushes_cannot_evade_threshold():
    # PR=200 (threshold 10): 8 then 5 → cumulative 13 crosses at the SECOND push
    r = ar.compute_rounds(rec(
        merged_on=at(days=2),
        diff=diffstat(lines_added=120, lines_removed=80),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)),
                  push("j.doe", at(hours=8), lines_added=8),    # cumulative 8, no trigger
                  push("j.doe", at(hours=9), lines_added=5),    # cumulative 13, triggers
                  state_change("MERGED", at(days=2))],
    ), cfg())
    assert r.round_count == 2
    assert r.rounds[1].start == at(hours=9)


def test_base_branch_merge_excluded_from_cumulative():
    # merge-from-base contributes 0 attribution; the trailing 4-line push stays below 10
    r = ar.compute_rounds(rec(
        merged_on=at(days=2),
        diff=diffstat(lines_added=120, lines_removed=80),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)),
                  push("j.doe", at(hours=7), lines_added=500, is_merge_from_base=True),
                  push("j.doe", at(hours=9), lines_added=4),
                  state_change("MERGED", at(days=2))],
    ), cfg())
    assert r.round_count == 1                        # base merge ignored; 4 < 10


def test_multi_round_growth_signal():
    r = ar.compute_rounds(rec(
        merged_on=at(days=5),
        diff=diffstat(lines_added=300, lines_removed=200),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)),
                  push("j.doe", at(hours=10), lines_added=60), approval("jane", at(hours=14)),
                  push("j.doe", at(hours=20), lines_added=60), approval("jane", at(hours=24)),
                  push("j.doe", at(days=2), lines_added=60), approval("jane", at(days=2, hours=4)),
                  push("j.doe", at(days=3), lines_added=60), approval("jane", at(days=3, hours=4)),
                  state_change("MERGED", at(days=5))],
    ), cfg())
    assert r.round_count == 5
    assert r.linecount_growth_pct > 100              # net grew across rounds; flagged for attention


def test_post_merge_approval_flagged_not_anchor():
    r = ar.compute_rounds(rec(
        merged_on=at(hours=10),
        diff=diffstat(lines_added=120, lines_removed=80),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[state_change("MERGED", at(hours=10)),
                  approval("jane", at(days=1))],       # approval AFTER merge
    ), cfg())
    assert r.approval_after_merge is True
    # the post-merge approval does not open/close a real round anchor
    assert r.round_count == 1


# === SPEC GAPS ===
# test_multi_round_growth_signal: spec gives linecount_growth_pct=160 as an
#   illustration but does not define the exact formula (net-lines vs cumulative-
#   pushed vs diffstat delta). Asserted only as ">100" until the definition is pinned.
# Drip below threshold that NEVER crosses: spec implies it stays one round; asserted
#   via test_base_branch_merge_excluded (4 < 10) but a pure sub-threshold drip series
#   (e.g. 3+3+3=9) has no dedicated case — add if the definition needs it.
