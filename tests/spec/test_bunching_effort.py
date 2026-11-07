"""§17h: content-free effort signals per weekday.

Breadth (PRs touched, comments per PR), thread depth, follow-through after an
engagement, rework after a gap, and length bands (bands are in
test_bunching_config.py). Never per reviewer.
"""

import pytest

from retroscope.bunching import compute_bunching

from _builders import approval, cfg, comment, push
from _bunching import DAYS, NOT_BUILT, SIG, SMALL, WINDOW, pr, rc, row, z

pytestmark = [pytest.mark.bunching, pytest.mark.xfail(reason=NOT_BUILT, strict=True)]


def _effort(block, day):
    return row(block, day)["effort"]


def _ft(block, day):
    e = _effort(block, day)
    return (e["engagements_followed_through"], e["follow_through_share"])


# ── breadth ─────────────────────────────────────────────────────────────────
def test_ten_comments_on_one_pr():
    rec = pr(5, z(5, 8), comments=[rc(f"c{i}", z(6, 10, i)) for i in range(10)])
    e = _effort(compute_bunching([rec], WINDOW), "tue")
    assert (e["prs_touched"], e["comments_per_pr"]) == (1, 10.0)


def test_ten_comments_on_ten_prs():
    recs = [pr(i, z(5, 8), comments=[rc("c", z(7))]) for i in range(1, 11)]
    e = _effort(compute_bunching(recs, WINDOW), "wed")
    assert (e["prs_touched"], e["comments_per_pr"]) == (10, 1.0)


def test_approval_only_pr_is_touched():
    recs = [pr(1, z(5, 8), comments=[rc("c", z(7))]),
            pr(2, z(5, 8), activity=[approval("rev", z(7, 12))])]
    e = _effort(compute_bunching(recs, WINDOW), "wed")
    assert (e["prs_touched"], e["comments_per_pr"]) == (2, 0.5)


# ── thread depth ────────────────────────────────────────────────────────────
def test_thread_depth_median_over_threads_active_that_day():
    rec = pr(5, z(5, 8), comments=[
        rc("t1", z(7, 9)),
        comment("t2", "author", z(7, 10), parent_id="t1"),
        rc("t3", z(7, 11), parent_id="t2"),
        rc("t4", z(8, 9), parent_id="t3"),          # Thu: reply at depth 4
        rc("n1", z(8, 10)),                         # Thu: new thread
        rc("n2", z(8, 11)),                         # Thu: new thread
    ])
    assert _effort(compute_bunching([rec], WINDOW), "thu")["thread_depth_median"] == 1


def test_thread_depth_median_even_count():
    rec = pr(5, z(5, 8), comments=[
        rc("a1", z(8, 9)), rc("a2", z(8, 10), parent_id="a1"),             # depth 2
        rc("b1", z(8, 9, 30)), rc("b2", z(8, 10, 30), parent_id="b1"),
        rc("b3", z(8, 11), parent_id="b2"), rc("b4", z(8, 12), parent_id="b3"),  # 4
    ])
    assert _effort(compute_bunching([rec], WINDOW), "thu")["thread_depth_median"] == 3.0


def test_thread_with_only_author_activity_that_day_not_counted():
    rec = pr(5, z(5, 8), comments=[
        rc("t1", z(7, 9)), comment("t2", "author", z(8, 9), parent_id="t1"),
        rc("n1", z(8, 10)),
    ])
    assert _effort(compute_bunching([rec], WINDOW), "thu")["thread_depth_median"] == 1


# ── follow-through ──────────────────────────────────────────────────────────
def test_significant_push_follows_through_then_new_engagement():
    rec = pr(5, z(5, 8), comments=[rc("a", z(5, 10)), rc("b", z(8, 10))],
             activity=[push("author", z(7), lines_added=SIG)])
    block = compute_bunching([rec], WINDOW)
    assert _ft(block, "mon") == (1, 1.0)
    assert row(block, "thu")["reviewer"]["engagements"] == 1
    assert _ft(block, "thu") == (0, 0.0)


def test_follow_through_counted_once_per_engagement():
    rec = pr(5, z(5, 8), comments=[rc("a", z(5, 10)), rc("b", z(9, 10))],
             activity=[push("author", z(7), lines_added=SMALL),
                       push("author", z(8), lines_added=SIG)])
    assert _ft(compute_bunching([rec], WINDOW), "mon") == (1, 1.0)


def test_small_push_follows_through_same_engagement():
    rec = pr(5, z(5, 8), comments=[rc("a", z(5, 10)), rc("b", z(6, 10))],
             activity=[push("author", z(7), lines_added=SMALL)])
    block = compute_bunching([rec], WINDOW)
    assert _ft(block, "mon") == (1, 1.0)
    assert row(block, "tue")["reviewer"]["engagements"] == 0
    assert _effort(block, "tue")["engagements_followed_through"] == 0


def test_share_over_the_days_engagements():
    followed = pr(1, z(5, 8), comments=[rc("a", z(5, 10))],
                  activity=[push("author", z(6), lines_added=SMALL)])
    not_followed = pr(2, z(5, 8), comments=[rc("a", z(5, 11))])
    assert _ft(compute_bunching([followed, not_followed], WINDOW), "mon") == (1, 0.5)


def test_push_after_gap_is_rework_not_follow_through():
    rec = pr(5, "2026-09-30T08:00:00Z", comments=[rc("a", z(1, 10))],   # Thu Oct 1
             activity=[push("author", z(20, 10), lines_added=SIG)])        # Tue Oct 20
    other = pr(6, z(19, 8), comments=[rc("b", z(20, 9))])                 # Tue activity
    block = compute_bunching([rec, other], WINDOW)
    assert _ft(block, "thu") == (0, 0.0)
    assert _effort(block, "tue")["rework_after_gap"] == 1
    assert sum(_effort(block, d)["rework_after_gap"] for d in DAYS) == 1


def test_push_within_fourteen_days_follows_through():
    rec = pr(5, "2026-09-30T08:00:00Z", comments=[rc("a", z(1, 10))],
             activity=[push("author", z(14, 10), lines_added=SIG)])        # 13 days
    block = compute_bunching([rec], WINDOW)
    assert _ft(block, "thu") == (1, 1.0)
    assert all(_effort(block, d)["rework_after_gap"] == 0 for d in DAYS)


def test_no_rework_when_a_push_came_in_between():
    rec = pr(5, "2026-09-30T08:00:00Z", comments=[rc("a", z(1, 10))],
             activity=[push("author", z(5, 10), lines_added=SMALL),
                       push("author", z(20, 10), lines_added=SIG)])
    other = pr(6, z(19, 8), comments=[rc("b", z(20, 9))])
    block = compute_bunching([rec, other], WINDOW)
    assert _ft(block, "thu") == (1, 1.0)
    assert _effort(block, "tue")["rework_after_gap"] == 0


def test_follow_through_window_is_config():
    rec = pr(5, "2026-09-30T08:00:00Z", comments=[rc("a", z(1, 10))],
             activity=[push("author", z(11, 10), lines_added=SIG)])        # Sun, 10 days
    other = pr(6, z(10, 8), comments=[rc("b", z(11, 9))])                 # Sun activity
    block = compute_bunching([rec, other], WINDOW, cfg(bunching={"follow_through_days": 7}))
    assert _ft(block, "thu") == (0, 0.0)
    assert _effort(block, "sun")["rework_after_gap"] == 1


def test_merged_before_any_push_is_no_follow_through():
    rec = pr(5, z(5, 8), state="MERGED", merged_on=z(6), comments=[rc("a", z(5, 10))])
    assert _ft(compute_bunching([rec], WINDOW), "mon") == (0, 0.0)


def test_maintainer_push_is_not_follow_through():
    rec = pr(5, z(5, 8), comments=[rc("a", z(5, 10))],
             activity=[push("maintainer", z(6), lines_added=SIG)])
    assert _ft(compute_bunching([rec], WINDOW), "mon") == (0, 0.0)


def test_base_merge_is_not_follow_through():
    rec = pr(5, z(5, 8), comments=[rc("a", z(5, 10))],
             activity=[push("author", z(6), lines_added=SIG, is_merge_from_base=True)])
    assert _ft(compute_bunching([rec], WINDOW), "mon") == (0, 0.0)


# ── idle weekdays ───────────────────────────────────────────────────────────
def test_weekday_without_reviewer_activity_has_null_effort_but_int_rework():
    rec = pr(5, z(5, 8), comments=[rc("a", z(5, 10)), comment("b", "author", z(7))],
             activity=[push("author", z(7, 12), lines_added=SIG)])
    e = _effort(compute_bunching([rec], WINDOW), "wed")      # author-only day
    assert e == {
        "prs_touched": None, "comments_per_pr": None, "thread_depth_median": None,
        "engagements_followed_through": None, "follow_through_share": None,
        "rework_after_gap": 0, "length_median": None, "length_q1": None,
        "length_q3": None, "length_bands": None,
    }


def test_rework_on_a_reviewer_idle_day_is_counted_there():
    rec = pr(5, "2026-09-30T08:00:00Z", comments=[rc("a", z(1, 10))],   # Thu Oct 1
             activity=[push("author", z(20, 10), lines_added=SIG)])        # Tue Oct 20
    e = _effort(compute_bunching([rec], WINDOW), "tue")                  # no reviewer
    assert e["rework_after_gap"] == 1
    assert e["prs_touched"] is None and e["follow_through_share"] is None


def test_effort_is_never_keyed_by_person():
    recs = [pr(i, z(5, 8), comments=[rc("c", z(6), who=f"rev{i}")]) for i in (1, 2)]
    block = compute_bunching(recs, WINDOW)
    flat = repr(block)
    assert "rev1" not in flat and "rev2" not in flat


# === SPEC GAPS ===
# test_push_within_fourteen_days_follows_through: "within 14 days" read as inclusive
#   (<= 14 x 24h from the engagement's start, by instant, not by local date).
# test_small_push_follows_through_same_engagement: on a day whose reviewer activity
#   starts no engagement, engagements_followed_through reads 0 and
#   follow_through_share null (no denominator) -- the share is not asserted.
# test_approval_only_pr_is_touched: prs_touched counts PRs with any reviewer event
#   (comment or approval); comments_per_pr divides comments by it. 17h says
#   "distinct PRs reviewers touched", not which events touch.
# test_thread_with_only_author_activity_that_day_not_counted: "threads with reviewer
#   activity that day" read as a reviewer comment that day, not an author reply.
# test_effort_is_never_keyed_by_person: under default tiers identities are coded,
#   not dropped (§14); bunching emits no identity at all, so neither form appears.
# "before the reviewer's next engagement": only an author push re-arms a reviewer
#   (§3), and that push is itself a follow-through, so the clause adds no case the
#   harness can construct; none written.
