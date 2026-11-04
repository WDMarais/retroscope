"""§4 Author-response mirror.

The arm/disarm model pointed at the author, deliberately ASYMMETRIC with §3:
- a reviewer comment or changes_requested ARMS the author; a bare approval does NOT
- the author's next push/reply DISARMS
- ONE availability timeline (armed by the earliest unanswered reviewer comment)
- NO stall excuse: dormant time stays IN the response time, flagged dormant_hours
- draft time stays CHARGED to the author (§2c asymmetry)
- weekends ARE excluded (if configured) — the calendar, not the author, holding it

Do not "restore symmetry" — it erases the dropped-ball case this exists to surface.
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import author

from _builders import (neutral_record, comment, approval, push, changes_requested,
                       state_change, cfg, at)

pytestmark = pytest.mark.author_response

XF = dict(reason="metrics.author.author_windows not implemented", strict=True)


def rec(**over):
    return ForgeRecord.model_validate(neutral_record(**over))


def test_basic_author_response():
    r = rec(merged_on=at(days=1),
            comments=[comment(1, "jane", at(0))],                 # reviewer comment arms author
            activity=[push("j.doe", at(hours=4)),                 # author pushes fix → disarm
                      state_change("MERGED", at(days=1))])
    tl = author.author_windows(r, cfg())
    assert tl.timeline[0].hours == 4.0
    assert tl.timeline[0].resolved is True


def test_dormant_charged_not_excused():
    """A reviewer stall would be EXCLUDED (§3); an author stall stays IN the median."""
    r = rec(merged_on=at(days=8),
            comments=[comment(1, "jane", at(0)),
                      comment(2, "j.doe", at(days=6))],           # author replies after 6d silence
            activity=[state_change("MERGED", at(days=8))])
    tl = author.author_windows(r, cfg())
    assert tl.timeline[0].hours == 144.0                          # 6 days
    assert tl.timeline[0].dormant is True
    assert tl.timeline[0].dormant_hours == 144.0


def test_bare_approval_does_not_arm_author():
    r = rec(merged_on=at(days=1),
            comments=[],
            activity=[approval("jane", at(hours=2)),              # approval, nothing to act on
                      state_change("MERGED", at(days=1))])
    tl = author.author_windows(r, cfg())
    assert tl.timeline == []                                      # author never armed


def test_changes_requested_arms_author():
    r = rec(merged_on=at(days=1),
            comments=[],
            activity=[changes_requested("jane", at(0)),           # blocks → arms author
                      push("j.doe", at(hours=5)),
                      state_change("MERGED", at(days=1))])
    tl = author.author_windows(r, cfg())
    assert tl.timeline[0].hours == 5.0


def test_redraft_keeps_charging_author():
    """Reviewer comment T0, author re-drafts T0+2h, re-readies T0+50h, pushes T0+52h.
    Draft time is CHARGED to the author (opposite of the reviewer clock, §2c)."""
    r = rec(merged_on=at(days=3),
            comments=[comment(1, "jane", at(0))],
            activity=[state_change("DRAFT", at(hours=2), frm="OPEN"),
                      state_change("OPEN", at(hours=50), frm="DRAFT"),
                      push("j.doe", at(hours=52)),
                      state_change("MERGED", at(days=3))])
    tl = author.author_windows(r, cfg())
    assert tl.timeline[0].hours == 52.0                           # draft window included


def test_single_timeline_dampens_reviewer_flurry():
    """10 reviewer comments while the author is already armed open NO new windows."""
    comments = [comment(i + 1, "jane", at(minutes=10 * i)) for i in range(10)]
    comments.append(comment(99, "j.doe", at(hours=5)))            # single author reply disarms
    r = rec(merged_on=at(days=1), comments=comments,
            activity=[state_change("MERGED", at(days=1))])
    tl = author.author_windows(r, cfg())
    assert len(tl.timeline) == 1                                  # armed by earliest, one window
    assert tl.timeline[0].hours == 5.0


def test_censored_author_window():
    r = rec(state="OPEN", merged_on=None, fetched_at=at(hours=8),
            comments=[comment(1, "jane", at(0))],                 # armed, author hasn't responded
            activity=[state_change("OPEN", at(0))])
    tl = author.author_windows(r, cfg(), now=at(hours=8))
    assert tl.timeline[0].hours == 8.0                            # lower bound
    assert tl.timeline[0].close_reason == "censored"             # → unresolved_rate, not the median


def test_weekends_excluded_from_author_clock_when_configured():
    """The calendar, not the author, is holding it — weekends subtract even here (§4)."""
    r = rec(merged_on=at(days=4),
            comments=[comment(1, "jane", at(hours=5))],           # Fri 15:00
            activity=[push("j.doe", at(days=3)),                  # Mon 10:00 → wall 67h
                      state_change("MERGED", at(days=4))])
    tl = author.author_windows(r, cfg(exclude_weekends=True,
                                      weekend_window=("SAT 00:00", "MON 00:00")))
    assert tl.timeline[0].hours == 19.0                           # 67h − 48h weekend


# === SPEC GAPS ===
# Reviewer re-commenting right after each author reply within one live session
# (the residual burst case §4 calls a "small open refinement"): there is no
# significant-push equivalent on the comment side to coalesce on. Not asserted —
# spec explicitly leaves it noted-not-solved. Recorded here so it isn't mistaken
# for missing coverage.
