"""§17k: wait by opening weekday, and first engagements by weekday.

One row per opening weekday (ready time, project timezone, cohort PRs only). Wait is
ready to first reviewer engagement, in hours. Still-waiting PRs are their own column
and never enter the percentiles; p90 needs at least 10 seen PRs.
"""

from datetime import datetime, timedelta, timezone

import pytest

from retroscope.bunching import compute_bunching

from _builders import approval, cfg, comment, iso
from _bunching import DAYS, NOT_BUILT, WINDOW, pr, rc, wait_row, z

pytestmark = [pytest.mark.bunching, pytest.mark.xfail(reason=NOT_BUILT, strict=True)]


def _seen_after(pid, opened, hours, **kw):
    t = datetime.fromisoformat(opened.replace("Z", "+00:00")) + timedelta(hours=hours)
    return pr(pid, opened, comments=[rc("c", iso(t))], **kw)


# ── integration: one row ────────────────────────────────────────────────────
def test_wait_row_shape_for_one_weekday():
    recs = [_seen_after(1, z(5, 9), 2), _seen_after(2, z(5, 9), 30),
            _seen_after(3, z(5, 9), 80)]
    assert wait_row(compute_bunching(recs, WINDOW), "mon") == {
        "day": "mon", "opened": 3, "wait_p50_h": 30.0, "wait_p90_h": None,
        "seen_within_1d": pytest.approx(1 / 3), "seen_within_3d": pytest.approx(2 / 3),
        "still_waiting": 0,
    }


def test_all_seven_rows_mon_to_sun():
    block = compute_bunching([_seen_after(1, z(5, 9), 2)], WINDOW)
    assert [r["day"] for r in block["human"]["wait_by_opening_day"]] == DAYS


# ── percentiles over seen PRs only ──────────────────────────────────────────
def test_still_waiting_excluded_from_percentiles_and_shares():
    fridays = [z(2, 9), z(9, 9), z(16, 9)]
    recs = [_seen_after(i, fridays[i % 3], i) for i in range(1, 36)]       # waits 1..35h
    recs += [pr(100, z(16, 9)), pr(101, z(23, 9))]                          # unreviewed
    fri = wait_row(compute_bunching(recs, WINDOW), "fri")
    assert fri["opened"] == 37
    assert fri["still_waiting"] == 2
    assert fri["wait_p50_h"] == pytest.approx(18.0)
    assert fri["wait_p90_h"] == pytest.approx(31.6)          # numpy linear over 35 seen
    assert fri["seen_within_1d"] == pytest.approx(24 / 35)
    assert fri["seen_within_3d"] == pytest.approx(1.0)


def test_p90_null_below_ten_seen():
    recs = [_seen_after(i, z(6, 9), i) for i in range(1, 7)]
    tue = wait_row(compute_bunching(recs, WINDOW), "tue")
    assert tue["opened"] == 6
    assert tue["wait_p50_h"] == pytest.approx(3.5)
    assert tue["wait_p90_h"] is None
    assert tue["seen_within_1d"] == 1.0


def test_p90_given_at_ten_seen():
    recs = [_seen_after(i, z(6, 9), i) for i in range(1, 11)]
    assert wait_row(compute_bunching(recs, WINDOW), "tue")["wait_p90_h"] == pytest.approx(9.1)


def test_only_waiting_prs_leave_percentiles_null():
    tue = wait_row(compute_bunching([pr(1, z(6, 9)), pr(2, z(13, 9))], WINDOW), "tue")
    assert tue == {"day": "tue", "opened": 2, "wait_p50_h": None, "wait_p90_h": None,
                   "seen_within_1d": None, "seen_within_3d": None, "still_waiting": 2}


def test_empty_opening_weekday_row():
    block = compute_bunching([_seen_after(1, z(5, 9), 2)], WINDOW)
    assert wait_row(block, "wed") == {
        "day": "wed", "opened": 0, "wait_p50_h": None, "wait_p90_h": None,
        "seen_within_1d": None, "seen_within_3d": None, "still_waiting": None}


# ── the clock ───────────────────────────────────────────────────────────────
def test_ready_time_starts_the_clock_and_picks_the_row():
    rec = pr(1, z(9, 16), ready_at=z(12, 9),                  # Fri open, Mon ready
             comments=[rc("c", z(12, 11))])
    block = compute_bunching([rec], WINDOW)
    assert wait_row(block, "mon")["opened"] == 1
    assert wait_row(block, "mon")["wait_p50_h"] == 2.0
    assert wait_row(block, "fri")["opened"] == 0


def test_opening_weekday_in_project_timezone():
    rec = _seen_after(1, "2026-10-05T23:30:00Z", 2)           # Tue 01:30 SAST
    block = compute_bunching([rec], WINDOW, cfg(timezone="Africa/Johannesburg"))
    assert wait_row(block, "tue")["opened"] == 1
    assert wait_row(block, "mon")["opened"] == 0


def test_approval_is_a_first_look():
    rec = pr(1, z(5, 9), activity=[approval("rev", z(5, 13))])
    assert wait_row(compute_bunching([rec], WINDOW), "mon")["wait_p50_h"] == 4.0


def test_bot_and_author_comments_are_not_a_first_look():
    rec = pr(1, z(5, 9), comments=[rc("b", z(5, 10), who="ci-bot", is_bot=True),
                                   comment("a", "author", z(5, 11)),
                                   rc("r", z(5, 15))])
    assert wait_row(compute_bunching([rec], WINDOW), "mon")["wait_p50_h"] == 6.0


def test_seen_within_thresholds_are_config():
    recs = [_seen_after(1, z(5, 9), 30), _seen_after(2, z(5, 9), 100)]
    mon = wait_row(compute_bunching(recs, WINDOW, cfg(bunching={"seen_within_days": [2, 5]})),
                   "mon")
    assert mon["seen_within_2d"] == 0.5
    assert mon["seen_within_5d"] == 1.0
    assert "seen_within_1d" not in mon


def test_pre_window_prs_have_no_wait_rows():
    rec = _seen_after(1, "2026-09-28T09:00:00Z", 50)          # Mon, before the window
    block = compute_bunching([rec], WINDOW)
    assert all(r["opened"] == 0 for r in block["human"]["wait_by_opening_day"])


# ── first engagements by weekday ────────────────────────────────────────────
def test_first_engagements_flat_count():
    recs = [_seen_after(1, z(5, 9), 2),                        # Mon
            _seen_after(2, z(5, 9), 26),                       # Tue
            _seen_after(3, z(6, 9), 4),                        # Tue
            pr(4, z(7, 9))]                                    # never
    assert compute_bunching(recs, WINDOW)["human"]["first_engagements"] == {
        "mon": 1, "tue": 2, "wed": 0, "thu": 0, "fri": 0, "sat": 0, "sun": 0}


def test_first_engagement_is_one_per_pr():
    rec = pr(1, z(5, 9), comments=[rc("a", z(5, 10)), rc("b", z(6, 10), who="rev2")])
    assert compute_bunching([rec], WINDOW)["human"]["first_engagements"] == {
        d: (1 if d == "mon" else 0) for d in DAYS}


# === SPEC GAPS ===
# percentile method: 17k names p50/p90 but no interpolation; the expected values
#   (18.0, 31.6, 9.1) are numpy's default (linear).
# test_seen_within_thresholds_are_config: the key names follow the configured days
#   (seen_within_2d); 17k shows only the default names.
# seen_within shares are read as over seen PRs (17k: "percentiles and shares over the
#   35 seen"), so a row with only waiting PRs has null shares.
# test_empty_opening_weekday_row: still_waiting reads null on an empty row ("everything
#   else null"), while an active row with none waiting reads 0.
# weekend exclusion (§2d): 17k says wait is "as §2's queue"; whether exclude_weekends
#   shortens these waits is unspecified, so no test.
# test_ready_time_starts_the_clock_and_picks_the_row: a PR created in the window but
#   ready after it ends is read as in the cohort (cohort is by creation, §1f), on its
#   ready weekday; not tested.
