"""§2a Three-bucket latency, configurable-K anchor.

queue → active_review → release_wait, review→release boundary on the K-th
STANDING approval (K = required_approvals, default 1). `service` is derived
(active_review + release_wait). time_to_approval is always first-approval
(coverage signal, never the anchor). Reviewer clocks subtract draft (§2c) and,
if configured, weekends (§2d) — exercised in their own files.

Metrics tests build a neutral record dict (_builders), bridge it into the real
model via ForgeRecord.model_validate, then call the real compute fn — so the
xfail lands on `metrics.latency.compute_buckets`, not on data construction.
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import latency

from _builders import (neutral_record, comment, approval, push, state_change,
                       diffstat, cfg, at, iso, T0)

pytestmark = pytest.mark.latency

XF = dict(reason="metrics.latency.compute_buckets not implemented", strict=True)


def rec(**over):
    return ForgeRecord.model_validate(neutral_record(**over))


# ── happy path ──────────────────────────────────────────────────────────────
def test_basic_healthy_k1():
    b = latency.compute_buckets(rec(
        merged_on=at(days=1),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)), state_change("MERGED", at(days=1))],
    ), cfg())
    assert b.queue_hours == 2.0
    assert b.active_review_hours == 4.0            # 02:00 → 06:00
    assert b.release_wait_hours == 18.0            # 06:00 → 24:00
    assert b.service_hours == 22.0                 # derived
    assert b.cycle_open_to_merge_hours == 24.0
    assert b.time_to_approval_hours == 6.0
    assert b.censored is False


def test_k2_ends_at_second_standing_approval():
    b = latency.compute_buckets(rec(
        merged_on=at(days=1),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)), approval("carol", at(hours=8)),
                  state_change("MERGED", at(days=1))],
    ), cfg(required_approvals=2))
    assert b.active_review_hours == 6.0            # 02:00 → 08:00 (2nd approval), NOT the 1st
    assert b.release_wait_hours == 16.0            # 08:00 → 24:00
    assert b.time_to_approval_hours == 6.0         # still the FIRST approval


def test_merged_below_required_approvals_flagged():
    b = latency.compute_buckets(rec(
        merged_on=at(hours=20),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)), state_change("MERGED", at(hours=20))],
    ), cfg(required_approvals=2))
    assert b.active_review_hours == 18.0           # 02:00 → merge (no K-th anchor)
    assert b.release_wait_hours is None
    assert b.merged_below_required_approvals is True


def test_stale_on_push_voids_standing_approval_k1():
    # PR=400 lines → significant threshold = min(20, 50) = 20; the 80-line push voids the approval.
    b = latency.compute_buckets(rec(
        merged_on=at(days=1),
        diff=diffstat(lines_added=300, lines_removed=100),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)),
                  push("j.doe", at(hours=8), lines_added=80),
                  approval("jane", at(hours=12)),
                  state_change("MERGED", at(days=1))],
    ), cfg())
    assert b.active_review_hours == 10.0           # 02:00 → 12:00 (re-approval, the standing K-th)
    assert b.release_wait_hours == 12.0            # 12:00 → 24:00


# ── censored / open ──────────────────────────────────────────────────────────
def test_open_no_comments_censored():
    b = latency.compute_buckets(rec(
        state="OPEN", merged_on=None, fetched_at=at(days=30),
        comments=[], activity=[state_change("OPEN", at(0))],
    ), cfg())
    assert b.queue_hours == 720.0                  # 30d lower bound
    assert b.censored is True
    assert b.active_review_hours is None
    assert b.release_wait_hours is None
    # §7: cycle = opened → now for unmerged — a growing lower bound, never null
    assert b.cycle_open_to_merge_hours == 720.0
    assert "queue_hours" in b.censored_stats and "cycle_open_to_merge_hours" in b.censored_stats


def test_open_has_comments_no_approval_censored():
    b = latency.compute_buckets(rec(
        state="OPEN", merged_on=None, fetched_at=at(days=20),
        comments=[comment(1, "jane", at(days=2))],
        activity=[state_change("OPEN", at(0))],
    ), cfg())
    assert b.queue_hours == 48.0                   # 2d
    assert b.active_review_hours == 432.0          # 2d → 20d = 18d, growing
    # unapproved and still open: ready → now is a lower bound, never null (settled #2)
    assert b.time_to_approval_hours == 480.0
    assert "time_to_approval_hours" in b.censored_stats
    assert b.censored is True
    assert b.release_wait_hours is None
    # queue ENDED at the first comment — a complete observation, not a lower bound
    assert "queue_hours" not in b.censored_stats
    assert {"active_review_hours", "service_hours"} <= set(b.censored_stats)


def test_censorship_is_per_stat_not_per_pr():
    """An open PR is censored only on the clocks still running at snapshot. Here
    queue and active_review both ended (comment, approval) — only the service
    clock (awaiting release) is still growing."""
    b = latency.compute_buckets(rec(
        state="OPEN", merged_on=None, fetched_at=at(days=20),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6))],
    ), cfg())
    assert b.censored is True                      # PR-level: still open
    assert b.queue_hours == 2.0 and b.active_review_hours == 4.0
    assert b.time_to_approval_hours == 6.0         # approved: complete, not censored
    assert set(b.censored_stats) == {"service_hours",               # release pending
                                     "cycle_open_to_merge_hours"}   # not merged yet


def test_merged_without_approval_event():
    b = latency.compute_buckets(rec(
        merged_on=at(hours=10),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[state_change("MERGED", at(hours=10))],
    ), cfg())
    assert b.active_review_hours == 8.0            # first comment → merge (no anchor)
    assert b.time_to_approval_hours is None        # approval-coverage miss
    assert b.release_wait_hours is None


# ── declined: never merged, so no merge-anchored stat ────────────────────────
def test_declined_after_approval_has_no_release_wait_or_cycle():
    """release_wait and cycle_open_to_merge both END at merge (§2a). A declined PR
    never merged: close time is not a merge, so neither stat exists for it —
    otherwise abandoned work leaks into the completed-work distributions."""
    b = latency.compute_buckets(rec(
        state="DECLINED", merged_on=None,
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)), state_change("DECLINED", at(days=10))],
    ), cfg())
    assert b.queue_hours == 2.0                    # engagement happened; still measured
    assert b.active_review_hours == 4.0            # 02:00 → approval
    assert b.time_to_approval_hours == 6.0
    assert b.release_wait_hours is None            # approval → close is not a release wait
    assert b.cycle_open_to_merge_hours is None     # open → close is not open → merge
    assert b.censored is False                     # resolved (declined), not still open
    assert b.censored_stats == []


def test_open_still_draft_has_no_cycle():
    """Cycle runs from ready (§2a); a PR still in draft has not started it."""
    b = latency.compute_buckets(rec(state="DRAFT", merged_on=None, fetched_at=at(days=5)),
                                cfg())
    assert b.cycle_open_to_merge_hours is None and b.censored_stats == []


# ── robustness / ordering ────────────────────────────────────────────────────
def test_first_engagement_is_min_timestamp_not_list_position():
    b = latency.compute_buckets(rec(
        merged_on=at(days=1),
        comments=[comment(1, "jane", at(hours=5)),    # later, but first in list
                  comment(2, "carol", at(hours=2))],  # earliest by timestamp
        activity=[approval("jane", at(hours=6)), state_change("MERGED", at(days=1))],
    ), cfg())
    assert b.queue_hours == 2.0                     # keys on min timestamp (carol@02:00)


def test_author_own_comment_does_not_end_queue():
    b = latency.compute_buckets(rec(
        merged_on=at(days=1),
        comments=[comment(1, "j.doe", at(hours=1)),   # author's own comment — not engagement
                  comment(2, "jane", at(hours=4))],
        activity=[approval("jane", at(hours=6)), state_change("MERGED", at(days=1))],
    ), cfg())
    assert b.queue_hours == 4.0                      # author comment ignored; jane@04:00 ends queue


def test_bot_comment_does_not_end_queue():
    b = latency.compute_buckets(rec(
        merged_on=at(days=1),
        comments=[comment(1, "ci[bot]", at(minutes=1), is_bot=True),  # bot at creation
                  comment(2, "jane", at(hours=3))],
        activity=[approval("jane", at(hours=6)), state_change("MERGED", at(days=1))],
    ), cfg())
    assert b.queue_hours == 3.0                      # bot ignored; no instant 0.0h artifact


# ── zero-duration policy (§5/§13): real zeros kept, missing endpoint → None ───
def test_genuine_zero_release_wait_kept():
    """approve-and-merge at the same instant → release_wait = 0.0h, a REAL zero, kept."""
    b = latency.compute_buckets(rec(
        merged_on=at(hours=6),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[approval("jane", at(hours=6)), state_change("MERGED", at(hours=6))],
    ), cfg())
    assert b.release_wait_hours == 0.0              # genuine instant; not dropped, not null


def test_missing_endpoint_is_none_never_zero():
    """No approval anchor → release_wait is None, never a defaulted 0.0 (§13 guard)."""
    b = latency.compute_buckets(rec(
        merged_on=at(hours=10),
        comments=[comment(1, "jane", at(hours=2))],
        activity=[state_change("MERGED", at(hours=10))],
    ), cfg())
    assert b.release_wait_hours is None
    assert b.release_wait_hours != 0.0


# === SPEC GAPS ===
# test_k2_ends_at_second_standing_approval: spec's K=2 example uses two DIFFERENT
#   reviewers approving. Whether K counts distinct-reviewer approvals or any K
#   standing approvals (same reviewer twice) is not pinned — assumed distinct here.
# time_to_approval under draft: §2a says time_to_approval measures ready→first
#   approval and subtracts draft; interaction with a re-draft BEFORE first approval
#   is exercised in test_draft_exclusion.py, not here.
