"""§3 Reviewer reaction-time / blocking windows (P6).

A separate lens from §2a: "how fast does this reviewer react once armed." A
commit ARMS a disengaged reviewer; their next comment/approval DISARMS; a
*significant* push (§2b threshold) RE-ARMS. At most one open window per reviewer;
live bursts coalesce to one engagement. Close taxonomy routes the hours:
resolved→median, censored→unresolved_rate, superseded/declined→superseded_rate,
stalled→excluded. Measurable-only: arming keys on observable events, never imputed.

BUILD-STATUS: the burst-coalescing / significant-push re-arm is a NET-NEW
correctness fix — current code re-arms on ANY push, flooding the median with
near-0h micro-windows. These tests assert the coalesced model.
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import reaction

from _builders import (neutral_record, comment, approval, push, changes_requested,
                       state_change, diffstat, reviewer, cfg, at, iso, NOW)

pytestmark = pytest.mark.reviewer_reaction

XF = dict(reason="metrics.reaction.reviewer_windows not implemented", strict=True)


def rec(reviewers=("jane",), diff=None, **over):
    return ForgeRecord.model_validate(neutral_record(
        reviewers=[reviewer(r) for r in reviewers],
        diff=diff or diffstat(lines_added=300, lines_removed=100),  # PR=400 → sig threshold 20
        **over))


def windows_for(rec_, who, config=None, now=None):
    return [w for w in reaction.reviewer_windows(rec_, config or cfg(), now=now)
            if w.reviewer == who]


# ── basic ────────────────────────────────────────────────────────────────────
def test_basic_resolved_window():
    r = rec(merged_on=at(days=1),
            comments=[comment(1, "jane", at(hours=3))],
            activity=[push("j.doe", at(0)),                       # commit arms jane
                      approval("jane", at(hours=6)),
                      state_change("MERGED", at(days=1))])
    w = windows_for(r, "jane")
    assert len(w) == 1
    assert w[0].hours == 3.0
    assert w[0].close_reason == "resolved"
    assert w[0].resolved is True


def test_significant_push_reopens_second_window():
    r = rec(merged_on=at(days=1),
            comments=[comment(1, "jane", at(hours=2))],
            activity=[push("j.doe", at(0)),
                      approval("jane", at(hours=2)),               # disarms (resolved, 2h)
                      push("j.doe", at(hours=5), lines_added=80),  # 80 > 20 → significant, re-arms
                      approval("jane", at(hours=6)),               # disarms (resolved, 1h)
                      state_change("MERGED", at(days=1))])
    w = windows_for(r, "jane")
    assert [round(x.hours, 3) for x in w] == [2.0, 1.0]
    assert all(x.close_reason == "resolved" for x in w)


# ── the burst-coalescing regression fix (NET-NEW) ───────────────────────────
def test_live_burst_coalesces_to_one_window():
    """10 small (sub-threshold) pushes + 10 comments in a 2h flurry = ONE window,
    not ten near-0h micro-windows flooding the median. Only a significant push re-arms."""
    activity = [push("j.doe", at(0))]                             # initial arm
    comments = []
    for i in range(10):
        # each push is 3 lines (3 << threshold 20) and never cumulatively crosses within the burst
        activity.append(push("j.doe", at(minutes=6 * i + 3), lines_added=3))
        comments.append(comment(i + 1, "jane", at(minutes=6 * i + 5)))
    activity.append(state_change("MERGED", at(days=1)))
    r = rec(merged_on=at(days=1), comments=comments, activity=activity,
            diff=diffstat(lines_added=1000, lines_removed=0))     # big PR → threshold 50
    w = windows_for(r, "jane")
    assert len(w) == 1                                            # ONE engagement, not 10
    assert w[0].hours == pytest.approx(5 / 60, abs=0.01)         # time-to-first-notice (~5 min)


def test_significant_rework_in_burst_does_rearm():
    """A genuine large rework mid-session re-arms (it re-asks for review)."""
    r = rec(merged_on=at(days=1),
            comments=[comment(1, "jane", at(minutes=10)),
                      comment(2, "jane", at(hours=4))],
            activity=[push("j.doe", at(0)),
                      push("j.doe", at(hours=2), lines_added=90),  # significant rework → re-arm
                      state_change("MERGED", at(days=1))],
            diff=diffstat(lines_added=400, lines_removed=0))       # threshold 20; 90 > 20
    w = windows_for(r, "jane")
    assert len(w) == 2


# ── sacred rules ─────────────────────────────────────────────────────────────
def test_merge_commit_timing_rule():
    """A commit at/after the terminal timestamp arms nobody (no phantom 'never came back')."""
    r = rec(merged_on=at(hours=10),
            comments=[comment(1, "jane", at(hours=3))],
            activity=[push("j.doe", at(0)),
                      approval("jane", at(hours=4)),
                      push("j.doe", at(hours=10)),                 # lands AT merge → arms nobody
                      state_change("MERGED", at(hours=10))])
    w = windows_for(r, "jane")
    assert len(w) == 1                                            # only the real window; no phantom
    assert w[0].close_reason == "resolved"


def test_draft_push_does_not_arm():
    r = rec(merged_on=at(days=2),
            comments=[comment(1, "jane", at(days=1, hours=2))],
            activity=[push("j.doe", at(hours=1)),                 # push WHILE in draft
                      state_change("OPEN", at(days=1), frm="DRAFT"),  # re-ready
                      push("j.doe", at(days=1)),                   # this arms
                      approval("jane", at(days=1, hours=6)),
                      state_change("MERGED", at(days=2))],
            state="MERGED")
    w = windows_for(r, "jane")
    assert len(w) == 1
    assert w[0].blocked_from == at(days=1)                        # armed at re-ready push, not the draft push


def test_bot_never_armed():
    r = rec(reviewers=("jane",), merged_on=at(days=1),
            comments=[comment(1, "ci[bot]", at(minutes=1), is_bot=True),
                      comment(2, "jane", at(hours=3))],
            activity=[push("j.doe", at(0)), state_change("MERGED", at(days=1))])
    assert windows_for(r, "ci[bot]") == []                        # bot not armed → no 0.0h artifact
    assert len(windows_for(r, "jane")) == 1


def test_no_commit_timeline_available_false():
    r = rec(merged_on=at(days=1),
            comments=[comment(1, "jane", at(hours=3))],
            activity=[state_change("MERGED", at(days=1))])        # no push/commit events at all
    assert reaction.blocking_available(r) is False               # refuse to fake blocking
    assert reaction.reviewer_windows(r, cfg()) == []             # …and produce no windows


# ── close taxonomy ───────────────────────────────────────────────────────────
def test_superseded_merged_past_open_window():
    r = rec(reviewers=("jane", "carol"), merged_on=at(hours=40),
            comments=[],
            activity=[push("j.doe", at(0)),                       # arms jane and carol
                      approval("carol", at(hours=39)),            # carol resolves, PR merges
                      state_change("MERGED", at(hours=40))])
    w = windows_for(r, "jane")
    assert w[0].close_reason == "superseded"                      # merged past jane's open window
    assert w[0].hours == 40.0                                     # counted for superseded_rate, not median


def test_superseded_beats_stalled():
    """Quiet run-up then merge is superseded (stays visible), NOT stalled (erased)."""
    r = rec(merged_on=at(hours=50),
            comments=[],
            activity=[push("j.doe", at(0)),                       # arms jane; then 50h silence
                      state_change("MERGED", at(hours=50))])
    w = windows_for(r, "jane")
    assert w[0].close_reason == "superseded"
    assert w[0].stalled is False


def test_stalled_quiet_and_still_open():
    r = rec(state="OPEN", merged_on=None, fetched_at=at(hours=60),
            comments=[],
            activity=[push("j.doe", at(0))])                      # armed, then dead: no commits, no comments
    w = windows_for(r, "jane", now=at(hours=60))
    assert w[0].close_reason == "stalled"                         # excluded entirely (dead time)


def test_censored_open_recent_unanswered():
    r = rec(state="OPEN", merged_on=None, fetched_at=at(hours=6),
            comments=[],
            activity=[push("j.doe", at(0))])
    w = windows_for(r, "jane", now=at(hours=6))
    assert w[0].close_reason == "censored"                        # within stall window, still open
    assert w[0].hours == 6.0                                      # lower bound → unresolved_rate


def test_stall_hours_config_respected():
    """stall_hours=24 → the same 30h-silent open window trips 'stalled' (vs censored at default 48)."""
    r = rec(state="OPEN", merged_on=None, fetched_at=at(hours=30),
            comments=[], activity=[push("j.doe", at(0))])
    w = windows_for(r, "jane", config=cfg(stall_hours=24), now=at(hours=30))
    assert w[0].close_reason == "stalled"


# ── cold reviewer + genuine zero ─────────────────────────────────────────────
def test_cold_reviewer_flag():
    r = rec(merged_on=at(days=1),
            comments=[comment(1, "alice", at(hours=1))],          # someone else carries discussion
            activity=[push("j.doe", at(0)),
                      approval("jane", at(hours=5)),               # jane approves, never commented
                      state_change("MERGED", at(days=1))])
    w = windows_for(r, "jane")
    assert w[0].cold is True


def test_genuine_zero_window_only_when_endpoints_equal():
    """0.0h admitted only when arm and disarm are present and truly equal."""
    r = rec(merged_on=at(days=1),
            comments=[comment(1, "jane", at(0))],                 # comment at the exact arm instant
            activity=[push("j.doe", at(0)),
                      state_change("MERGED", at(days=1))])
    w = windows_for(r, "jane")
    assert w[0].hours == 0.0
    assert w[0].close_reason == "resolved"                        # a real instant, not a defaulted zero


# === SPEC GAPS ===
# Which reviewers are "armable": harness arms accounts in metadata.reviewers plus
# anyone who engages. Whether an unassigned commenter is armed by a PRIOR commit
# (retroactively) or only from their first engagement forward is not pinned — flag.
# available/unavailable is modelled as a separate predicate (blocking_available)
# rather than a union return type on reviewer_windows — flagged so architecture-
# proposer ratifies the split (predicate + always-a-list) vs a wrapper object.
