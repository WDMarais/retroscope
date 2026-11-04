"""§2c Draft-time exclusion (reviewer clocks only).

A PR in draft is in nobody's queue. Reviewer-facing clocks (queue, active_review,
time_to_approval, §3 windows) subtract draft INTERVALS (re-drafting is real).
Asymmetric: the author clock (§4) KEEPS draft time. Still-in-draft → queue=None
(not censored). GitHub gap: no changes.draft yet → falls back to metadata.ready_at
/ created_on.
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import latency, author

from _builders import (neutral_record, comment, approval, push, state_change,
                       cfg, at)

pytestmark = pytest.mark.draft_exclusion


def rec(**over):
    return ForgeRecord.model_validate(neutral_record(**over))


def test_opened_in_draft_readied_later():
    # created (draft) T0, ready T0+2d, first comment T0+2d+3h → queue = 3h, not 2d+3h
    b = latency.compute_buckets(rec(
        state="MERGED", merged_on=at(days=4),
        activity=[state_change("OPEN", at(days=2), frm="DRAFT"),   # re-ready transition
                  approval("jane", at(days=2, hours=6)),
                  state_change("MERGED", at(days=4))],
        comments=[comment(1, "jane", at(days=2, hours=3))],
    ), cfg())
    assert b.queue_hours == 3.0                     # the 2 draft days are nobody's queue


def test_redraft_during_review_not_billed_to_reviewer():
    # first comment T0, re-drafted T0+5h, re-readied T0+3d, approved T0+3d+2h
    # active_review span = 74h; draft window [5h, 72h] = 67h → active_review = 7h
    b = latency.compute_buckets(rec(
        state="MERGED", merged_on=at(days=4),
        comments=[comment(1, "jane", at(0))],
        activity=[state_change("DRAFT", at(hours=5), frm="OPEN"),
                  state_change("OPEN", at(days=3), frm="DRAFT"),
                  approval("jane", at(days=3, hours=2)),
                  state_change("MERGED", at(days=4))],
    ), cfg())
    assert b.active_review_hours == 7.0
    assert b.redraft_count == 1


def test_still_in_draft_queue_is_none_not_censored():
    b = latency.compute_buckets(rec(
        state="DRAFT", merged_on=None, fetched_at=at(days=10),
        comments=[], activity=[],
    ), cfg())
    assert b.queue_hours is None                     # never entered the queue
    assert b.censored is False                       # NOT a censored wait
    assert b.unopened_draft is True


def test_push_in_draft_does_not_count_as_ready():
    # a push while in draft is not a re-ready; only the OPEN transition readies
    b = latency.compute_buckets(rec(
        state="MERGED", merged_on=at(days=3),
        comments=[comment(1, "jane", at(days=1, hours=4))],
        activity=[push("j.doe", at(hours=6)),                     # push while still draft
                  state_change("OPEN", at(days=1), frm="DRAFT"),  # the real re-ready
                  approval("jane", at(days=1, hours=8)),
                  state_change("MERGED", at(days=3))],
    ), cfg())
    assert b.queue_hours == 4.0                       # ready at day1; comment +4h


def test_github_fallback_uses_ready_at_hook():
    """No changes.draft events (GitHub gap) → backend-supplied metadata.ready_at is honoured."""
    b = latency.compute_buckets(rec(
        state="MERGED", merged_on=at(days=2), ready_at=at(days=1),
        comments=[comment(1, "jane", at(days=1, hours=2))],
        activity=[approval("jane", at(days=1, hours=6)), state_change("MERGED", at(days=2))],
    ), cfg())
    assert b.queue_hours == 2.0                       # measured from ready_at, not created_on


def test_asymmetry_author_clock_keeps_draft():
    """The mirror of test_redraft_*: the AUTHOR clock does NOT subtract draft (§4)."""
    r = rec(
        state="MERGED", merged_on=at(days=4),
        comments=[comment(1, "jane", at(0))],         # reviewer comment arms the author
        activity=[state_change("DRAFT", at(hours=2), frm="OPEN"),
                  state_change("OPEN", at(days=3), frm="DRAFT"),
                  push("j.doe", at(days=3, hours=1)),  # author disarms here
                  state_change("MERGED", at(days=4))],
    )
    tl = author.author_windows(r, cfg())
    # armed at reviewer comment (T0), disarmed at author push (day3+1h) — draft window INCLUDED
    assert tl.timeline[0].hours == pytest.approx(73.0, abs=0.01)


# === SPEC GAPS ===
# Draft transition representation: spec says draft intervals come from forge
# `changes.draft` transitions; harness models them as state_change events with
# to/from ∈ {DRAFT,OPEN}. Whether draft transitions are their own event type or
# folded into state_change is an architecture call — flagged.
