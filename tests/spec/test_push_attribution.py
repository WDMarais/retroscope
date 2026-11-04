"""§1h Who pushed, who closed — provisional readings over neutral records.

Only the PR author's own non-base pushes are the author iterating: they arm reviewer
windows (§3), void standing approvals (§2a) and open approval rounds (§2b). A push by
anyone else (maintainer, bot) is landing/assisting — still activity, never iteration.
Per PR: maintainer_pushes, push_history_lost (commit-sourced pushes + a force-push),
rejected_by (person | bot | None). Summary carries the cohort rates.
"""

import pytest

from retroscope import aggregate as agg
from retroscope.metrics import approval_rounds, compute_pr_metrics, latency, reaction
from retroscope.records import ForgeRecord

from _builders import (neutral_record, comment, approval, push, event, state_change,
                       diffstat, reviewer, cfg, at)

pytestmark = pytest.mark.push_attribution

AUTHOR, MAINT, REV = "j.doe", "maint", "jane"


def rec(push_source=None, **over):
    d = neutral_record(reviewers=[reviewer(REV)],
                       diff=diffstat(lines_added=300, lines_removed=100), **over)
    d["metadata"]["push_source"] = push_source
    return ForgeRecord.model_validate(d)


def force_push(actor, ts):
    return event("force_push", actor, ts)


# ── only author pushes are iteration ─────────────────────────────────────────
def test_maintainer_push_does_not_arm_a_reviewer():
    r = rec(state="OPEN", activity=[push(MAINT, at(0))])
    assert reaction.reviewer_windows(r, cfg()) == []


def test_maintainer_push_does_not_void_a_standing_approval():
    r = rec(merged_on=at(hours=10),
            comments=[comment(1, REV, at(hours=1))],
            activity=[push(AUTHOR, at(0)), approval(REV, at(hours=2)),
                      push(MAINT, at(hours=5), lines_added=200),     # would be significant
                      state_change("MERGED", at(hours=10))])
    b = latency.compute_buckets(r, cfg())
    assert b.release_wait_hours == 8.0                               # approval at 2h stands


def test_maintainer_push_does_not_open_an_approval_round():
    r = rec(merged_on=at(hours=10),
            activity=[push(AUTHOR, at(0)), approval(REV, at(hours=2)),
                      push(MAINT, at(hours=5), lines_added=200),
                      state_change("MERGED", at(hours=10))])
    assert approval_rounds.compute_rounds(r, cfg()).round_count == 1


def test_author_push_still_opens_an_approval_round():
    r = rec(merged_on=at(hours=10),
            activity=[push(AUTHOR, at(0)), approval(REV, at(hours=2)),
                      push(AUTHOR, at(hours=5), lines_added=200),
                      state_change("MERGED", at(hours=10))])
    assert approval_rounds.compute_rounds(r, cfg()).round_count == 2


def test_maintainer_push_still_counts_as_activity_for_stall():
    """A reviewer armed by the author, then a maintainer pushes: the PR is not silent."""
    r = rec(state="OPEN", fetched_at=at(days=10),
            activity=[push(AUTHOR, at(0)), push(MAINT, at(days=9))])
    [w] = reaction.reviewer_windows(r, cfg(), now=at(days=10))
    assert w.close_reason == "censored"


# ── per-PR facts ─────────────────────────────────────────────────────────────
def test_maintainer_pushes_count_non_author_non_bot_non_base_pushes():
    r = rec(merged_on=at(hours=10),
            activity=[push(AUTHOR, at(0)), push(MAINT, at(1)), push(MAINT, at(2)),
                      push("pre-commit-ci[bot]", at(3), is_bot=True),
                      push(MAINT, at(4), is_merge_from_base=True),
                      state_change("MERGED", at(hours=10), actor=MAINT)])
    assert compute_pr_metrics(r, cfg()).maintainer_pushes == 2


@pytest.mark.parametrize("source,forced,lost", [
    ("commits", True, True), ("commits", False, False), ("runs", True, False),
])
def test_push_history_lost_only_when_commits_were_rewritten(source, forced, lost):
    act = [push(AUTHOR, at(0))] + ([force_push(AUTHOR, at(1))] if forced else [])
    r = rec(state="OPEN", push_source=source, activity=act)
    assert compute_pr_metrics(r, cfg()).push_history_lost is lost


@pytest.mark.parametrize("closer,is_bot,expected", [
    ("maint", False, "person"), ("stale[bot]", True, "bot"), ("", False, None),
])
def test_rejected_by_reads_the_closer(closer, is_bot, expected):
    close = event("state_change", closer, at(hours=5), is_bot=is_bot,
                  **{"from": "OPEN", "to": "DECLINED"})
    r = rec(state="DECLINED", activity=[push(AUTHOR, at(0)), close])
    assert compute_pr_metrics(r, cfg()).rejected_by == expected


def test_merged_pr_has_no_rejected_by():
    r = rec(merged_on=at(hours=5), activity=[push(AUTHOR, at(0)),
                                             state_change("MERGED", at(hours=5))])
    assert compute_pr_metrics(r, cfg()).rejected_by is None


# ── shape ────────────────────────────────────────────────────────────────────
def test_bot_closed_shape_wins_over_comments():
    close = event("state_change", "checklist[bot]", at(hours=5), is_bot=True,
                  **{"from": "OPEN", "to": "DECLINED"})
    r = rec(state="DECLINED", comments=[comment(1, REV, at(hours=1))],
            activity=[push(AUTHOR, at(0)), close])
    assert compute_pr_metrics(r, cfg()).shape == "bot_closed"


def test_person_declined_without_comments_stays_superseded():
    r = rec(state="DECLINED", activity=[push(AUTHOR, at(0)),
                                        state_change("DECLINED", at(hours=5), actor=MAINT)])
    assert compute_pr_metrics(r, cfg()).shape == "superseded"


# ── summary ──────────────────────────────────────────────────────────────────
def _declined(id, closer, is_bot=False):
    close = event("state_change", closer, at(hours=5), is_bot=is_bot,
                  **{"from": "OPEN", "to": "DECLINED"})
    return rec(id=id, state="DECLINED", activity=[push(AUTHOR, at(0)), close])


def _merged(id, maint_push, source="runs", forced=False):
    act = [push(AUTHOR, at(0))]
    act += [push(MAINT, at(1))] if maint_push else []
    act += [force_push(AUTHOR, at(2))] if forced else []
    act += [state_change("MERGED", at(hours=5), actor=MAINT)]
    return rec(id=id, merged_on=at(hours=5), push_source=source, activity=act)


def test_summary_carries_rejection_split_and_landing_rates():
    recs = [_declined("1", "maint"), _declined("2", "bot[bot]", True),
            _declined("3", "bot[bot]", True), _declined("4", ""),
            _merged("5", True), _merged("6", False, source="commits", forced=True),
            _merged("7", False), _merged("8", True)]
    s = agg.aggregate([compute_pr_metrics(r, cfg()) for r in recs], cfg()).summary
    assert s["rejected_by"] == {"person": 1, "bot": 2, "unknown": 1}
    assert s["maintainer_push_rate"] == 0.5          # 2 of 4 merged
    assert s["push_history_lost_rate"] == 1 / 8
    assert s["push_source"] == {"runs": 3, "commits": 1, "none": 4}
