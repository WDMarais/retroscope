"""§17c-17g: the weekday series of the bunching block.

Integration first: the whole block's shape over an empty window, then which day an
event falls on (17c), what is counted (17d), approvals and merges kept apart (17e),
the author control (17f) and the two windows (17g).

Output shape is the harness's reading of 17d-17m (see SPEC GAPS):
  {window: {from, to, weekday_occurrences}, timezone, timezone_source,
   release_day, release_day_source, pre_window_skipped, follow_through_approximate,
   human: SECTION, bot_prs: SECTION}
  SECTION = {weekdays: [7 rows], approval_merge, wait_by_opening_day: [7 rows],
             first_engagements: {mon..sun}}
"""

import pytest

from retroscope.bunching import compute_bunching

from _builders import approval, cfg, comment, push, state_change
from _bunching import (DAYS, SIG, SMALL, WINDOW, empty_block, pr, rc, row,
                       wait_row, z)

pytestmark = pytest.mark.bunching


# ── integration: the block's whole shape ────────────────────────────────────
def test_empty_window_gives_full_block_of_zeros():
    assert compute_bunching([], WINDOW) == empty_block()


def test_one_review_populates_its_weekday_row():
    rec = pr(1, z(5, 8), comments=[rc("c1", z(6), content="x" * 80)])
    tue = row(compute_bunching([rec], WINDOW), "tue")
    assert tue == {
        "day": "tue", "occurrences": 4, "release_offset": None,
        "reviewer": {"comments": 1, "engagements": 1, "approval_events": 0,
                     "share_of_comments": 1.0, "share_of_engagements": 1.0},
        "merges": 0,
        "author": {"comments": 0, "engagements": 0, "pushes": 0},
        "effort": {
            "prs_touched": 1, "comments_per_pr": 1.0, "thread_depth_median": 1,
            "engagements_followed_through": 0, "follow_through_share": 0.0,
            "rework_after_gap": 0, "length_median": 80, "length_q1": 80,
            "length_q3": 80,
            "length_bands": {"sparse": 0.0, "standard": 1.0, "verbose": 0.0},
        },
    }


def test_weekday_rows_always_mon_to_sun():
    recs = [pr(1, z(5, 8), comments=[rc(f"c{i}", z(9, 10, i)) for i in range(9)]
               + [rc("m", z(5, 12))])]
    block = compute_bunching(recs, WINDOW)
    assert [r["day"] for r in block["human"]["weekdays"]] == DAYS   # never by volume


# ── 17c which day an event falls on ─────────────────────────────────────────
def _one_comment_at(ts, **conf):
    rec = pr(1, "2026-09-20T09:00:00Z", comments=[rc("c1", ts)])
    block = compute_bunching([rec], WINDOW, cfg(**conf) if conf else None)
    return {d: row(block, d)["reviewer"]["comments"] for d in DAYS}


def _only(day):
    return {d: (1 if d == day else 0) for d in DAYS}


def test_weekday_in_utc_by_default():
    assert _one_comment_at("2026-10-15T02:00:00Z") == _only("thu")


def test_weekday_in_johannesburg():
    assert _one_comment_at("2026-10-15T02:00:00Z",
                           timezone="Africa/Johannesburg") == _only("thu")


def test_weekday_moves_with_the_zone():
    assert _one_comment_at("2026-10-15T02:00:00Z",
                           timezone="America/Los_Angeles") == _only("wed")


def test_dst_offset_applied_per_instant():
    # Berlin leaves CEST (+2) for CET (+1) on Sun 2026-10-25
    assert _one_comment_at("2026-10-24T22:30:00Z",          # 00:30 Sun CEST
                           timezone="Europe/Berlin") == _only("sun")
    assert _one_comment_at("2026-10-25T22:30:00Z",          # 23:30 Sun CET
                           timezone="Europe/Berlin") == _only("sun")


def test_fixed_offset_no_dst():
    assert _one_comment_at("2026-10-14T22:30:00Z", timezone="UTC+2") == _only("thu")


def test_weekday_occurrences_show_a_short_window():
    block = compute_bunching([], ("2026-10-05", "2026-10-13"))
    assert block["window"]["weekday_occurrences"] == {
        "mon": 2, "tue": 2, "wed": 1, "thu": 1, "fri": 1, "sat": 1, "sun": 1}
    assert [r["occurrences"] for r in block["human"]["weekdays"]] == [2, 2, 1, 1, 1, 1, 1]


# ── 17d what is counted ─────────────────────────────────────────────────────
def _rev(block, day):
    r = row(block, day)["reviewer"]
    return {"comments": r["comments"], "engagements": r["engagements"]}


def test_ten_comments_one_engagement():
    rec = pr(5, z(5, 8), comments=[rc(f"c{i}", z(6, 10, i)) for i in range(10)])
    assert _rev(compute_bunching([rec], WINDOW), "tue") == {"comments": 10, "engagements": 1}


def test_engagement_spans_days_without_push():
    rec = pr(5, z(5, 8), comments=[rc("a", z(5, 10)), rc("b", z(6, 10))])
    block = compute_bunching([rec], WINDOW)
    assert _rev(block, "mon") == {"comments": 1, "engagements": 1}
    assert _rev(block, "tue") == {"comments": 1, "engagements": 0}


def test_significant_push_rearms_reviewer():
    rec = pr(5, z(5, 8), comments=[rc("a", z(5, 10)), rc("b", z(7, 10))],
             activity=[push("author", z(6), lines_added=SIG)])
    block = compute_bunching([rec], WINDOW)
    assert row(block, "mon")["reviewer"]["engagements"] == 1
    assert row(block, "wed")["reviewer"]["engagements"] == 1


def test_small_push_does_not_rearm():
    rec = pr(5, z(5, 8), comments=[rc("a", z(5, 10)), rc("b", z(7, 10))],
             activity=[push("author", z(6), lines_added=SMALL)])
    block = compute_bunching([rec], WINDOW)
    assert row(block, "mon")["reviewer"]["engagements"] == 1
    assert row(block, "wed")["reviewer"]["engagements"] == 0


def test_base_merge_does_not_rearm():
    rec = pr(5, z(5, 8), comments=[rc("a", z(5, 10)), rc("b", z(7, 10))],
             activity=[push("author", z(6), lines_added=SIG, is_merge_from_base=True)])
    assert row(compute_bunching([rec], WINDOW), "wed")["reviewer"]["engagements"] == 0


def test_three_reviewers_three_prs_spread():
    recs = [pr(i, z(5, 8), comments=[rc("c", z(7), who=f"rev{i}")]) for i in (1, 2, 3)]
    assert _rev(compute_bunching(recs, WINDOW), "wed") == {"comments": 3, "engagements": 3}


def test_two_reviewers_same_pr_two_engagements():
    rec = pr(5, z(5, 8), comments=[rc("a", z(7), who="r1"), rc("b", z(7, 11), who="r2")])
    assert _rev(compute_bunching([rec], WINDOW), "wed") == {"comments": 2, "engagements": 2}


def test_engagement_counted_on_its_starting_day_across_midnight():
    rec = pr(5, z(5, 8), comments=[rc("a", z(6, 23, 50)), rc("b", z(7, 0, 10))])
    block = compute_bunching([rec], WINDOW)
    assert _rev(block, "tue") == {"comments": 1, "engagements": 1}
    assert _rev(block, "wed") == {"comments": 1, "engagements": 0}


def test_approval_starts_an_engagement():
    rec = pr(5, z(5, 8), activity=[approval("rev", z(6))])
    tue = row(compute_bunching([rec], WINDOW), "tue")["reviewer"]
    assert (tue["comments"], tue["engagements"], tue["approval_events"]) == (0, 1, 1)


def test_bot_comment_excluded():
    rec = pr(5, z(5, 8), comments=[rc("b", z(8), who="ci-bot", is_bot=True)])
    block = compute_bunching([rec], WINDOW)
    assert all(row(block, d)["reviewer"]["comments"] == 0 for d in DAYS)
    assert all(row(block, d)["reviewer"]["engagements"] == 0 for d in DAYS)


def test_deleted_and_pending_comments_excluded():
    rec = pr(5, z(5, 8), comments=[rc("d", z(8), deleted=True),
                                   rc("p", z(8, 11), pending=True)])
    thu = row(compute_bunching([rec], WINDOW), "thu")["reviewer"]
    assert (thu["comments"], thu["engagements"]) == (0, 0)


def test_author_reply_is_not_a_reviewer_count():
    rec = pr(5, z(5, 8), comments=[rc("r", z(6)), comment("a", "author", z(7))])
    block = compute_bunching([rec], WINDOW)
    assert row(block, "wed")["reviewer"]["comments"] == 0
    assert row(block, "wed")["author"]["comments"] == 1


def test_shares_sum_to_one_with_raw_counts():
    rec1 = pr(1, z(5, 8), comments=[rc(f"m{i}", z(5, 10, i)) for i in range(3)])
    rec2 = pr(2, z(5, 8), comments=[rc("t", z(6))])
    block = compute_bunching([rec1, rec2], WINDOW)
    mon, tue = row(block, "mon")["reviewer"], row(block, "tue")["reviewer"]
    assert (mon["share_of_comments"], tue["share_of_comments"]) == (0.75, 0.25)
    assert (mon["share_of_engagements"], tue["share_of_engagements"]) == (0.5, 0.5)
    rows = block["human"]["weekdays"]
    assert sum(r["reviewer"]["share_of_comments"] or 0 for r in rows) == pytest.approx(1)
    assert sum(r["reviewer"]["share_of_engagements"] or 0 for r in rows) == pytest.approx(1)


# ── 17e approvals and merges, kept apart ────────────────────────────────────
def test_each_reapproval_is_an_approval_event():
    rec = pr(5, z(5, 8), activity=[approval("rev", z(5, 12)),
                                   push("author", z(6), lines_added=SIG),
                                   approval("rev", z(8))])
    block = compute_bunching([rec], WINDOW)
    assert {d: row(block, d)["reviewer"]["approval_events"] for d in DAYS} == {
        **_only("mon"), "thu": 1}


def test_merge_keyed_on_merge_time():
    rec = pr(5, z(5, 8), state="MERGED", merged_on=z(8, 14),
             activity=[approval("rev", z(6))])
    block = compute_bunching([rec], WINDOW)
    assert {d: row(block, d)["merges"] for d in DAYS} == _only("thu")
    assert row(block, "thu")["reviewer"]["approval_events"] == 0


def _closed(pid, approved, merged):
    acts = [approval("rev", z(6))] if approved else []
    if merged:
        return pr(pid, z(5, 8), state="MERGED", merged_on=z(7), activity=acts)
    return pr(pid, z(5, 8), state="DECLINED",
              activity=acts + [state_change("DECLINED", z(7))])


def test_approval_merge_two_by_two_with_merge_rate_and_prs():
    recs = ([_closed(i, True, True) for i in (1, 2, 3, 4, 5, 6, 7)]
            + [_closed(8, True, False)]
            + [_closed(9, False, True), _closed(10, False, True)]
            + [_closed(11, False, False)])
    am = compute_bunching(recs, WINDOW)["human"]["approval_merge"]
    assert {k: am[k] for k in ("approved_merged", "approved_unmerged",
                               "unapproved_merged", "unapproved_unmerged")} == {
        "approved_merged": 7, "approved_unmerged": 1,
        "unapproved_merged": 2, "unapproved_unmerged": 1}
    assert am["merge_rate"] == pytest.approx(9 / 11)
    assert sorted(am["prs"]["unapproved_merged"]) == ["10", "9"]
    assert am["prs"]["approved_unmerged"] == ["8"]


def test_open_approved_pr_is_approved_unmerged_and_still_open():
    recs = [pr(1, z(5, 8), activity=[approval("rev", z(6))]),        # open
            _closed(2, True, False)]                                  # declined
    am = compute_bunching(recs, WINDOW)["human"]["approval_merge"]
    assert am["approved_unmerged"] == 2
    assert am["still_open"]["approved_unmerged"] == 1


def test_merge_rate_counts_closed_prs_only():
    recs = [_closed(1, True, True), _closed(2, False, True), _closed(3, True, False),
            pr(4, z(5, 8)), pr(5, z(5, 8), activity=[approval("rev", z(6))])]  # open
    am = compute_bunching(recs, WINDOW)["human"]["approval_merge"]
    assert am["merge_rate"] == pytest.approx(2 / 3)          # merged / (merged + declined)


def test_merge_rate_null_with_only_open_prs():
    am = compute_bunching([pr(1, z(5, 8))], WINDOW)["human"]["approval_merge"]
    assert am["merge_rate"] is None


# long_open: cohort PRs open at the snapshot (the record's fetched_at,
# 2026-11-07T12:00Z) for more than bunching.long_open_days (default 30)
def test_long_open_lists_old_open_cohort_prs_oldest_first():
    recs = [pr(1, z(8, 11)),                                  # 30d 1h: long open
            pr(2, z(2, 9)),                                   # 36d: long open
            pr(3, z(20, 9))]                                  # 18d: not
    lo = compute_bunching(recs, WINDOW)["human"]["approval_merge"]["long_open"]
    assert lo == {"older_than_days": 30, "n": 2, "prs": ["2", "1"]}


def test_long_open_needs_more_than_n_days():
    rec = pr(1, z(8, 12))                                     # exactly 30 days
    assert compute_bunching([rec], WINDOW)["human"]["approval_merge"]["long_open"]["n"] == 0


def test_long_open_includes_drafts():
    rec = pr(1, z(2, 9), activity=[state_change("DRAFT", z(2, 9))])
    lo = compute_bunching([rec], WINDOW)["human"]["approval_merge"]["long_open"]
    assert lo["prs"] == ["1"]


def test_long_open_excludes_closed_and_pre_window_prs():
    recs = [_closed(1, True, False), _closed(2, True, True),           # old but closed
            pr(3, "2026-09-20T09:00:00Z", comments=[rc("c", z(6))])]   # pre-window, open
    lo = compute_bunching(recs, WINDOW)["human"]["approval_merge"]["long_open"]
    assert (lo["n"], lo["prs"]) == (0, [])


def test_long_open_threshold_is_config():
    rec = pr(1, z(20, 9))                                     # 18 days
    lo = compute_bunching([rec], WINDOW, cfg(bunching={"long_open_days": 14})
                          )["human"]["approval_merge"]["long_open"]
    assert lo == {"older_than_days": 14, "n": 1, "prs": ["1"]}


def test_bot_approval_is_not_an_approval():
    rec = pr(5, z(5, 8), state="MERGED", merged_on=z(7),
             activity=[approval("auto-approve[bot]", z(6), is_bot=True)])
    block = compute_bunching([rec], WINDOW)
    assert row(block, "tue")["reviewer"]["approval_events"] == 0
    am = block["human"]["approval_merge"]
    assert (am["approved_merged"], am["unapproved_merged"]) == (0, 1)


# ── 17f author control ──────────────────────────────────────────────────────
def test_author_reply_is_an_author_engagement():
    rec = pr(5, z(5, 8), comments=[rc("r", z(6)), comment("a", "author", z(7))])
    author = row(compute_bunching([rec], WINDOW), "wed")["author"]
    assert (author["comments"], author["engagements"]) == (1, 1)


def test_every_author_push_counts_whatever_its_size():
    rec = pr(5, z(5, 8), activity=[push("author", z(7), lines_added=SIG),
                                   push("author", z(8), lines_added=SMALL),
                                   push("author", z(9), lines_added=0)])   # live forges
    block = compute_bunching([rec], WINDOW)
    assert [row(block, d)["author"]["pushes"] for d in ("wed", "thu", "fri")] == [1, 1, 1]


def test_opening_push_is_not_an_author_push():
    # stand-in at open (the `arm` push), a run 5 minutes later, a real push at 11:00
    rec = pr(5, z(7, 9), activity=[push("author", z(7, 9, 5), lines_added=0),
                                   push("author", z(7, 11), lines_added=0)])
    assert row(compute_bunching([rec], WINDOW), "wed")["author"]["pushes"] == 1


def test_opening_run_alone_is_not_an_author_push():
    rec = pr(5, z(7, 9), arm=False, activity=[push("author", z(7, 9, 5), lines_added=0)])
    assert row(compute_bunching([rec], WINDOW), "wed")["author"]["pushes"] == 0


def test_author_base_merge_and_others_pushes_not_counted():
    rec = pr(5, z(5, 8), activity=[push("author", z(7), is_merge_from_base=True),
                                   push("maint", z(7, 12))])
    assert row(compute_bunching([rec], WINDOW), "wed")["author"]["pushes"] == 0


def test_role_follows_the_pr():
    own = pr(1, z(5, 8), author="x", comments=[comment("o", "x", z(7))])
    other = pr(2, z(5, 8), author="y", comments=[comment("r", "x", z(7, 11))])
    wed = row(compute_bunching([own, other], WINDOW), "wed")
    assert wed["reviewer"]["comments"] == 1
    assert wed["author"]["comments"] == 1


def test_idle_sunday_row_present_with_zeros():
    rec = pr(5, z(5, 8), comments=[rc("r", z(6))])
    sun = row(compute_bunching([rec], WINDOW), "sun")
    assert sun["reviewer"] == {"comments": 0, "engagements": 0, "approval_events": 0,
                               "share_of_comments": 0.0, "share_of_engagements": 0.0}
    assert sun["author"] == {"comments": 0, "engagements": 0, "pushes": 0}


# ── 17g two windows ─────────────────────────────────────────────────────────
def test_pre_window_pr_counts_in_series_not_cohort():
    rec = pr(1, "2026-09-28T09:00:00Z", comments=[rc("c", z(2))],
             since="2026-10-01T00:00:00Z", arm=False)
    block = compute_bunching([rec], WINDOW)
    assert row(block, "fri")["reviewer"]["comments"] == 1
    assert block["human"]["first_engagements"] == {d: 0 for d in DAYS}
    am = block["human"]["approval_merge"]
    assert sum(am[k] for k in ("approved_merged", "approved_unmerged",
                               "unapproved_merged", "unapproved_unmerged")) == 0


def test_narrowed_record_reviewer_armed_at_since():
    # the push that armed the reviewer predates `since`; armed at `since` instead
    rec = pr(1, "2026-09-28T09:00:00Z", comments=[rc("c", z(2))],
             since="2026-10-01T00:00:00Z", arm=False)
    assert row(compute_bunching([rec], WINDOW), "fri")["reviewer"]["engagements"] == 1


def test_cohort_pr_engaged_after_window_per_pr_follows_pr():
    rec = pr(1, z(30, 9), comments=[rc("c", z(3, 10, month=11))])
    block = compute_bunching([rec], WINDOW)
    assert block["human"]["first_engagements"] == _only("tue")       # Nov 3
    assert all(row(block, d)["reviewer"]["comments"] == 0 for d in DAYS)


def test_cohort_pr_never_engaged_counted_as_waiting():
    rec = pr(1, z(30, 9))                                            # Fri, open
    block = compute_bunching([rec], WINDOW)
    assert wait_row(block, "fri")["opened"] == 1
    assert wait_row(block, "fri")["still_waiting"] == 1
    assert block["human"]["first_engagements"] == {d: 0 for d in DAYS}


def test_whole_pre_window_pr_counts_only_in_window_events():
    rec = pr(1, "2026-08-03T09:00:00Z", state="MERGED", merged_on=z(15, 10),
             comments=[rc("old", "2026-08-04T10:00:00Z")],
             activity=[approval("rev", z(14))])
    block = compute_bunching([rec], WINDOW)
    assert row(block, "wed")["reviewer"]["approval_events"] == 1
    assert row(block, "thu")["merges"] == 1
    assert sum(row(block, d)["reviewer"]["comments"] for d in DAYS) == 0
    am = block["human"]["approval_merge"]
    assert am["approved_merged"] == 0                                 # not in the cohort


def test_window_bounds_are_local_dates():
    rec = pr(1, "2026-09-20T09:00:00Z",
             comments=[rc("late", "2026-10-31T23:30:00Z"),            # Nov 1 01:30 SAST
                       rc("early", "2026-09-30T23:30:00Z")])          # Oct 1 01:30 SAST
    block = compute_bunching([rec], WINDOW, cfg(timezone="Africa/Johannesburg"))
    assert {d: row(block, d)["reviewer"]["comments"] for d in DAYS} == _only("thu")


def test_events_after_window_end_dropped_from_series():
    rec = pr(1, z(28, 9), comments=[rc("a", z(29)), rc("b", z(2, 10, month=11))])
    block = compute_bunching([rec], WINDOW)
    assert sum(row(block, d)["reviewer"]["comments"] for d in DAYS) == 1


def test_pre_window_pr_with_no_window_events_contributes_nothing():
    rec = pr(1, "2026-09-20T09:00:00Z", state="MERGED", merged_on="2026-09-30T10:00:00Z",
             comments=[rc("old", "2026-09-21T10:00:00Z")])
    assert compute_bunching([rec], WINDOW) == compute_bunching([], WINDOW)


def test_narrowed_record_in_window_never_enters_cohort():
    # a narrowed record never feeds per-PR metrics, whatever its created date says
    rec = pr(1, z(2, 9), comments=[rc("c", z(5))], since="2026-10-01T00:00:00Z")
    block = compute_bunching([rec], WINDOW)
    assert row(block, "mon")["reviewer"]["comments"] == 1
    assert block["human"]["first_engagements"] == {d: 0 for d in DAYS}
    assert wait_row(block, "fri")["opened"] == 0


# === SPEC GAPS ===
# block shape: 17d-17m name the measures but not one JSON shape; the module docstring
#   and test_empty_window_gives_full_block_of_zeros are the harness's reading.
#   follow_through_approximate as a block flag is the harness's reading of 17l.
# test_empty_window_gives_full_block_of_zeros: shares on a window with no reviewer
#   activity read as null (no denominator); idle weekdays in an active window read
#   0.0 (test_idle_sunday_row_present_with_zeros). merge_rate with no cohort is null.
# test_cohort_pr_never_engaged_counted_as_waiting: 17g "counted as such, not dropped"
#   is read as the 17k still_waiting column.
# test_approval_merge_two_by_two_with_merge_rate_and_prs: PR ids listed as strings.
# test_merge_keyed_on_merge_time: whether a merge also counts as an author push or
#   reviewer event is unspecified; read as neither.
# test_two_reviewers_same_pr_two_engagements: engagements are per reviewer per PR
#   (one §3 window each); 17d does not say so outright.
# test_narrowed_record_in_window_never_enters_cohort: contrived (a PR created in the
#   window would not be fetched narrowed); pins 17g "never for per-PR metrics".
