"""§7c Local viewer — `retroscope serve RUN`, one §7b slice → §7a page per request.

`Viewer.respond(query)` is the whole behaviour: GET query pairs in, (status, html)
out. Filters: repo (repeatable), from / to, month, lens.<name>=<label>; anything
unknown or malformed is a 400 naming it. Pages are tier-1 only, carry a plain
form (no scripts), name the slice and the loaded snapshot span, and are cached.
"""

import pytest

from retroscope import aggregate as agg
from retroscope.metrics import compute_pr_metrics
from retroscope.records import ForgeRecord
from retroscope.serve import Viewer

from _builders import neutral_record, comment, approval, state_change, diffstat, cfg, at

pytestmark = pytest.mark.serve

HOSTILE = "<b>18.0</b>"
LENSES = {"author": {"rules": [{"label": "bot", "author_is_bot": True}], "default": "human"},
          "series": {"value": "target_branch"}, "repo": {"value": "repo"},
          "size": {"value": "size_band"}}
CONFIG = cfg(lenses=LENSES)
MANIFEST = {"label": "q2", "command": "analyse",
            "cohort": {"o/a": [1, 2], "o/b": [3, 4]},
            "config": {"lenses": LENSES},
            "options": {"created": ["2026-04-01", "2026-06-30"], "identities": "coded"}}


def pr(id, repo, created, author="alice", bot=False, branch="18.0", lines=40):
    raw = neutral_record(
        id=id, repo=repo, author=author, created_on=f"{created}T09:00:00Z",
        merged_on=at(hours=10), target_branch=branch,
        diff=diffstat(lines_added=lines, lines_removed=0),
        comments=[comment(int(id), "carol", at(hours=2))],
        activity=[approval("carol", at(hours=4)), state_change("MERGED", at(hours=10))])
    raw["metadata"]["author"]["is_bot"] = bot
    return compute_pr_metrics(ForgeRecord.model_validate(raw), CONFIG)


PRS = [pr("1", "o/a", "2026-04-20"), pr("2", "o/a", "2026-05-02", "dep[bot]", bot=True),
       pr("3", "o/b", "2026-05-20", "bob", branch=HOSTILE, lines=700),
       pr("4", "o/b", "2026-06-10", lines=200)]
SNAPSHOTS = ["2026-09-01T00:00:00Z", "2026-09-03T00:00:00Z"]


def viewer():
    return Viewer(MANIFEST, PRS, CONFIG, SNAPSHOTS)


def filters(query):
    return viewer().parse(query)


# ── query → filters ─────────────────────────────────────────────────────────
def test_no_query_is_the_whole_cohort():
    assert filters([]) == {"repos": None, "created": None, "lenses": {}}


def test_repo_is_repeatable_and_lenses_are_prefixed():
    got = filters([("repo", "o/b"), ("repo", "o/a"), ("lens.author", "human")])
    assert got == {"repos": ["o/a", "o/b"], "created": None, "lenses": {"author": "human"}}


@pytest.mark.parametrize("query, window", [
    ([("month", "2026-05")], ("2026-05-01", "2026-05-31")),
    ([("month", "2026-06")], ("2026-06-01", "2026-06-30")),
    ([("from", "2026-05-02")], ("2026-05-02", "9999-12-31")),
    ([("to", "2026-05-02")], ("0000-01-01", "2026-05-02")),
    ([("from", "2026-05-01"), ("to", "2026-05-31")], ("2026-05-01", "2026-05-31")),
    ([("from", ""), ("to", "")], None),                 # an empty form field is no filter
])
def test_created_window_from_month_or_open_ended_dates(query, window):
    assert filters(query)["created"] == window


@pytest.mark.parametrize("query, names", [
    ([("repo", "o/zzz")], "o/zzz"),
    ([("lens.kind", "fix")], "kind"),
    ([("lens.author", "robot")], "robot"),
    ([("from", "2026-02-30")], "2026-02-30"),
    ([("month", "2026-13")], "2026-13"),
    ([("from", "2026-06-01"), ("to", "2026-05-01")], "after"),
    ([("month", "2026-05"), ("from", "2026-05-02")], "month"),
    ([("colour", "red")], "colour"),
    ([("period", "day")], "day"),
    ([("horizon", "45")], "45"),
    ([("horizon", "soon")], "soon"),
])
def test_bad_query_is_a_400_naming_the_problem(query, names):
    status, page = viewer().respond(query)
    assert status == 400 and names in page


# ── the page ────────────────────────────────────────────────────────────────
def test_page_is_the_slices_aggregate():
    status, page = viewer().respond([("lens.author", "human")])
    assert status == 200
    assert '<div class="label">PRs</div><div class="value">3</div>' in page   # of 4


def test_page_names_the_slice_and_the_loaded_snapshot_span():
    _, page = viewer().respond([("repo", "o/a"), ("month", "2026-05"),
                                ("lens.author", "bot")])
    assert "Slice" in page and "o/a" in page and "author = bot" in page
    assert "2026-05-01 → 2026-05-31" in page
    assert "2026-09-01 → 2026-09-03" in page                # PRs loaded, not the run's


def test_form_offers_the_cohorts_repos_months_and_labels_escaped():
    _, page = viewer().respond([("repo", "o/a")])
    assert "<form" in page and 'method="get"' in page
    for option in ("o/a", "o/b", "2026-04", "2026-05", "2026-06", "human", "bot"):
        assert option in page
    assert HOSTILE not in page and "&lt;b&gt;18.0&lt;/b&gt;" in page
    assert 'value="o/a" checked' in page                   # current filters stay selected


def test_lens_counts_follow_the_other_filters():
    """A label's count is within the current slice, ignoring that lens's own pick."""
    _, page = viewer().respond([("repo", "o/b"), ("lens.author", "human")])
    assert "human (2)</option>" in page and "bot (0)</option>" in page


def test_a_repo_valued_lens_is_not_offered_twice_but_still_filters():
    _, page = viewer().respond([])
    assert 'name="lens.repo"' not in page                  # the repo boxes cover it
    status, page = viewer().respond([("lens.repo", "o/a")])
    assert status == 200
    assert '<div class="label">PRs</div><div class="value">2</div>' in page


def test_size_band_labels_keep_band_order_not_count_order():
    _, page = viewer().respond([])
    at = [page.index(f'<option value="{band}"') for band in ("trivial", "medium", "xl")]
    assert at == sorted(at)


def test_page_has_no_scripts_and_no_people():
    _, page = viewer().respond([])
    assert "<script" not in page.lower()
    for person in ("alice", "bob", "carol", "dep[bot]"):
        assert person not in page


def test_a_view_is_aggregated_once_then_cached(monkeypatch):
    calls = []
    real = agg.aggregate
    monkeypatch.setattr(agg, "aggregate", lambda *a, **k: calls.append(1) or real(*a, **k))
    v = viewer()
    first = v.respond([("repo", "o/a"), ("repo", "o/b")])
    again = v.respond([("repo", "o/b"), ("repo", "o/a")])  # same filters, other order
    assert first == again and len(calls) == 1


# ── §7d trend on the served page ────────────────────────────────────────────


def test_trend_options_are_not_slice_filters():
    assert filters([("period", "month"), ("horizon", "90")]) == \
        {"repos": None, "created": None, "lenses": {}}


def test_page_carries_the_weekly_trend_at_30_days_by_default():
    _, page = viewer().respond([])
    assert "By created week" in page and "30 days" in page
    assert 'name="period"' in page and 'name="horizon"' in page


def test_period_and_horizon_choose_the_trend_and_stay_selected():
    v = viewer()
    _, month = v.respond([("period", "month"), ("horizon", "90")])
    _, week = v.respond([])
    assert "By created month" in month and "90 days" in month
    assert '<option value="month" selected>' in month
    assert '<option value="90" selected>' in month
    assert "By created week" in week                     # cached apart from the month view


def test_trend_marks_weeks_the_slice_window_cuts_as_partial():
    _, page = viewer().respond([("from", "2026-05-06"), ("to", "2026-05-20")])
    trend = page[page.index("By created week"):]
    assert '<div class="sub">partial</div>' in trend
