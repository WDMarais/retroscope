"""§2d Weekend exclusion (policy, off by default).

Off by default. When enabled, subtracts a configured weekend window from every
latency clock → business-time. Not neutral: it decides whether weekend work is
rewarded. Draft ∪ weekend are unioned before subtracting (no double-count). T0 is
a Friday (2026-05-22), so Sat 5/23 + Sun 5/24 are the weekend.
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import latency

from _builders import neutral_record, comment, approval, state_change, cfg, at

pytestmark = pytest.mark.weekend_exclusion

XF = dict(reason="metrics.latency weekend exclusion not implemented", strict=True)

# Full-weekend window: Sat 00:00 → Mon 00:00. (Config schema is the (start,end)
# tuple the spec leaves to config; see SPEC GAPS.)
WEEKEND = cfg(exclude_weekends=True, weekend_window=("SAT 00:00", "MON 00:00"))


def rec(**over):
    return ForgeRecord.model_validate(neutral_record(**over))


def test_off_by_default_is_wall_clock():
    r = rec(merged_on=at(days=3),
            comments=[comment(1, "jane", at(hours=5))],           # Fri 15:00
            activity=[approval("jane", at(days=3)),               # Mon 10:00
                      state_change("MERGED", at(days=3))])
    b = latency.compute_buckets(r, cfg())                          # default: weekends kept
    assert b.active_review_hours == 67.0                          # Fri15:00 → Mon10:00 wall-clock


def test_weekend_inside_span_subtracted_once():
    r = rec(merged_on=at(days=3),
            comments=[comment(1, "jane", at(hours=5))],           # Fri 15:00
            activity=[approval("jane", at(days=3)),               # Mon 10:00
                      state_change("MERGED", at(days=3))])
    b = latency.compute_buckets(r, WEEKEND)
    assert b.active_review_hours == 19.0                          # 67h − 48h weekend


def test_span_missing_weekend_unaffected():
    """A short weekday span never touches the weekend → business == wall (the −0% case)."""
    r = rec(merged_on=at(days=3),
            comments=[comment(1, "jane", at(hours=2))],           # Fri 12:00
            activity=[approval("jane", at(hours=6)),              # Fri 16:00
                      state_change("MERGED", at(days=3))])
    b = latency.compute_buckets(r, WEEKEND)
    assert b.active_review_hours == 4.0                           # wholly inside Friday


def test_weekend_nested_in_draft_not_double_subtracted():
    """draft [Fri 12:00 → Tue 09:00] fully contains the weekend; union subtracts once.
    Invariant: enabling weekends on top of the draft removes NOTHING further."""
    common = dict(
        merged_on=at(days=5),
        comments=[comment(1, "jane", at(hours=1))],
        activity=[state_change("DRAFT", at(hours=2), frm="OPEN"),     # Fri 12:00
                  state_change("OPEN", at(days=4, hours=23), frm="DRAFT"),  # Tue 09:00
                  approval("jane", at(days=5)),
                  state_change("MERGED", at(days=5))],
    )
    draft_only = latency.compute_buckets(rec(**common), cfg())
    draft_plus_weekend = latency.compute_buckets(rec(**common), WEEKEND)
    assert draft_plus_weekend.active_review_hours == draft_only.active_review_hours


# === SPEC GAPS ===
# Weekend-window config schema: §2d describes resolve_weekend_window((start_hour,
# end_hour)) yet the worked example subtracts a full Sat+Sun (48h) while the
# asymptote note cites 39/168h (~23%). The harness pins the worked example (48h →
# 19h) and passes the window as a ("SAT 00:00","MON 00:00") placeholder. The exact
# config representation (hour-of-day tuple vs day-boundary window) and the 48h-vs-
# 39h reconciliation are unresolved — flag for architecture-proposer.
