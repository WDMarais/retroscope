"""§7d Trend by created week/month — one horizon for every period.

`created_trend(prs, period, horizon_days, as_of)` buckets a slice by created week
(Monday start) or month. Each bucket gets a Kaplan–Meier median per stat with every
clock cut at the horizon: past it counts as still running, so a median is within H
or not reached — never a number past H. A period whose last day + H is after `as_of`
(the earliest snapshot) is incomplete; n < 10 is low; empty periods are kept.
"""

import pytest

from retroscope import render
from retroscope.records import PRMetrics
from retroscope.trend import created_trend

pytestmark = pytest.mark.trend

D = 24.0                                   # hours per day
CYCLE = "cycle_open_to_merge_hours"


def pr(created, cycle_days=None, running=False, approval_days=None, id="1"):
    return PRMetrics(
        id=id, author="R1", state="OPEN" if running else "MERGED", created_on=created,
        cycle_open_to_merge_hours=None if cycle_days is None else cycle_days * D,
        time_to_approval_hours=None if approval_days is None else approval_days * D,
        censored_stats=[CYCLE] if running else [])


def trend(prs, **kw):
    kw.setdefault("as_of", "2026-09-27")
    return created_trend(prs, **kw)


def row(rows, period):
    return next(r for r in rows if r["period"] == period)


# ── buckets ─────────────────────────────────────────────────────────────────
def test_weeks_start_on_monday_and_are_named_by_it():
    rows = trend([pr("2026-05-03"), pr("2026-05-04")], period="week")   # Sun, Mon
    assert [(r["period"], r["n"]) for r in rows] == [("2026-04-27", 1), ("2026-05-04", 1)]
    assert (rows[0]["start"], rows[0]["end"]) == ("2026-04-27", "2026-05-03")


def test_months_bucket_by_calendar_month():
    rows = trend([pr("2026-04-30"), pr("2026-05-01"), pr("2026-05-31")], period="month")
    assert [(r["period"], r["n"]) for r in rows] == [("2026-04", 1), ("2026-05", 2)]
    assert row(rows, "2026-05")["end"] == "2026-05-31"


def test_empty_periods_between_first_and_last_are_kept():
    rows = trend([pr("2026-04-06"), pr("2026-04-27")], period="week")
    assert [(r["period"], r["n"]) for r in rows] == [
        ("2026-04-06", 1), ("2026-04-13", 0), ("2026-04-20", 0), ("2026-04-27", 1)]


def test_no_prs_no_rows():
    assert trend([], period="week") == []


# ── one horizon for every period ────────────────────────────────────────────
def test_spec_example_median_is_not_within_the_horizon():
    prs = [pr("2026-05-04", 2 / 24), pr("2026-05-04", 12, running=True),
           pr("2026-05-04", 40), pr("2026-05-04", 50)]
    est = row(trend(prs, period="week", horizon_days=30), "2026-05-04")["stats"][CYCLE]
    assert est["median_reached"] is False and est["median"] is None
    assert est["n"] == 4 and est["n_censored"] == 3            # 12d open + 2 cut at 30d


def test_a_median_past_the_horizon_is_never_shown_but_a_longer_horizon_reaches_it():
    prs = [pr("2026-05-04", 40, id=str(i)) for i in range(3)]
    at30 = row(trend(prs, period="week", horizon_days=30), "2026-05-04")["stats"][CYCLE]
    at90 = row(trend(prs, period="week", horizon_days=90), "2026-05-04")["stats"][CYCLE]
    assert at30["median_reached"] is False
    assert at90["median_reached"] is True and at90["median"] == 40 * D


def test_within_the_horizon_the_median_is_the_plain_km_median():
    prs = [pr("2026-05-04", d) for d in (1, 2, 3)]
    est = row(trend(prs, period="week"), "2026-05-04")["stats"][CYCLE]
    assert est["median"] == 2 * D and est["n_censored"] == 0


def test_a_pr_without_the_stat_is_not_counted_for_it():
    prs = [pr("2026-05-04", 1, approval_days=0.5), pr("2026-05-04", 2)]
    stats = row(trend(prs, period="week"), "2026-05-04")["stats"]
    assert stats[CYCLE]["n"] == 2 and stats["time_to_approval_hours"]["n"] == 1


# ── flags ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("week, horizon, complete", [
    ("2026-08-24", 30, False),       # ends 08-30 + 30d = 09-29 > 09-27
    ("2026-08-17", 30, True),        # ends 08-23 + 30d = 09-22 ≤ 09-27
    ("2026-09-21", 7, False),        # ends 09-27 + 7d = 10-04 > 09-27
    ("2026-09-14", 7, True),         # ends 09-20 + 7d = 09-27 ≤ 09-27
])
def test_a_period_too_young_for_the_horizon_is_incomplete(week, horizon, complete):
    got = row(trend([pr(week)], period="week", horizon_days=horizon), week)["complete"]
    assert got is complete


@pytest.mark.parametrize("period, window, partial", [
    ("week", ("2026-04-01", "2026-06-30"), [True, False, True]),     # 03-30, 05-04, 06-29
    ("week", ("0000-01-01", "9999-12-31"), [False, False, False]),  # open ends
    ("week", None, [False, False, False]),
    ("month", ("2026-04-01", "2026-06-30"), [False, False, False]),
    ("month", ("2026-04-02", "2026-06-29"), [True, False, True]),
])
def test_a_period_the_created_window_cuts_is_partial(period, window, partial):
    prs = [pr("2026-04-01"), pr("2026-05-04"), pr("2026-06-30")]
    rows = [r for r in trend(prs, period=period, window=window) if r["n"]]
    assert [r["partial"] for r in rows] == partial


def test_partial_periods_are_marked_on_the_page():
    rows = trend([pr("2026-04-01", 1)], period="week", window=("2026-04-01", "2026-04-30"))
    assert '<div class="sub">partial</div>' in page(rows)


def test_fewer_than_ten_prs_is_low():
    rows = trend([pr("2026-05-04", id=str(i)) for i in range(9)]
                 + [pr("2026-05-11", id=str(i)) for i in range(10)], period="week")
    assert [r["low_n"] for r in rows] == [True, False]


# ── on the page ─────────────────────────────────────────────────────────────
def page(rows, period="week", horizon=30):
    return render.render_html({"summary": {"n_prs": 1}},
                              trend={"period": period, "horizon_days": horizon, "rows": rows})


def test_trend_section_names_its_period_and_horizon():
    rows = trend([pr("2026-05-04", 1)], period="week")
    html = page(rows)
    assert "By created week" in html and "30 days" in html
    assert "2026-05-04" in html


def test_a_median_not_within_the_horizon_says_so():
    rows = trend([pr("2026-05-04", 40)], period="week", horizon_days=30)
    assert "not within 30d" in page(rows)


def test_incomplete_and_low_n_periods_are_marked():
    rows = trend([pr("2026-09-21", 1)], period="week", horizon_days=7)
    html = page(rows, horizon=7)
    assert 'class="low' in html and "incomplete" in html


def test_month_trend_is_titled_by_month():
    assert "By created month" in page(trend([pr("2026-05-04", 1)], period="month"),
                                      period="month")


def test_no_trend_no_section():
    assert "By created" not in render.render_html({"summary": {"n_prs": 1}})
