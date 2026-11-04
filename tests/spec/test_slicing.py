"""§7b Slices — one analysed cohort, narrowed by repo / created window / lens label.

Filters are optional and ANDed; none = the whole cohort. The created window is
inclusive, on the PR's created date (the §1f membership key). Slicing adds no
meaning: aggregating a one-lens slice reproduces that lens's by_lens bucket.
"""

import pytest

from retroscope import aggregate as agg
from retroscope.metrics import compute_pr_metrics
from retroscope.records import ForgeRecord
from retroscope.slicing import slice_prs

from _builders import neutral_record, comment, approval, state_change, diffstat, cfg, at

pytestmark = pytest.mark.slicing

LENSES = {"author": {"rules": [{"label": "bot", "author_is_bot": True}],
                     "default": "human"}}


def pr(id, repo="o/a", created="2026-05-10", bot=False, merged_h=10):
    raw = neutral_record(
        id=id, repo=repo, created_on=f"{created}T09:00:00Z",
        merged_on=None if merged_h is None else at(hours=merged_h),
        state="MERGED" if merged_h is not None else "OPEN",
        diff=diffstat(lines_added=40, lines_removed=0),
        comments=[comment(int(id), "jane", at(hours=2))],
        activity=[approval("jane", at(hours=4))]
        + ([state_change("MERGED", at(hours=merged_h))] if merged_h is not None else []))
    raw["metadata"]["author"]["is_bot"] = bot
    return compute_pr_metrics(ForgeRecord.model_validate(raw), cfg(lenses=LENSES))


def ids(prs):
    return sorted((p.repo, p.id) for p in prs)


COHORT = [pr("1", "o/a", "2026-04-30"), pr("2", "o/a", "2026-05-01", bot=True),
          pr("3", "o/b", "2026-05-31"), pr("4", "o/b", "2026-06-01", merged_h=None),
          pr("1", "o/b", "2026-05-15", bot=True)]


def test_per_pr_metrics_carry_the_created_date():
    assert pr("9", created="2026-05-10").created_on == "2026-05-10"


def test_no_filters_is_the_whole_cohort():
    assert ids(slice_prs(COHORT)) == ids(COHORT)


def test_repo_filter_keeps_only_those_repos():
    assert ids(slice_prs(COHORT, repos=["o/a"])) == [("o/a", "1"), ("o/a", "2")]


def test_created_window_is_inclusive_on_the_created_date():
    got = slice_prs(COHORT, created=("2026-05-01", "2026-05-31"))
    assert ids(got) == [("o/a", "2"), ("o/b", "1"), ("o/b", "3")]


def test_lens_filter_matches_the_prs_label():
    assert ids(slice_prs(COHORT, lenses={"author": "bot"})) == [("o/a", "2"), ("o/b", "1")]


def test_filters_and_together():
    got = slice_prs(COHORT, repos=["o/b"], created=("2026-05-01", "2026-05-31"),
                    lenses={"author": "human"})
    assert ids(got) == [("o/b", "3")]


def test_unknown_lens_is_an_error_not_an_empty_slice():
    with pytest.raises(KeyError):
        slice_prs(COHORT, lenses={"kind": "fix"})


@pytest.mark.parametrize("label", ["human", "bot"])
def test_one_lens_slice_reproduces_the_by_lens_bucket(label):
    config = cfg(lenses=LENSES)
    bucket = agg.aggregate(COHORT, config).by_lens["author"][label]
    sliced = agg.aggregate(slice_prs(COHORT, lenses={"author": label}), config)
    for block in ("summary", "state_distribution", "distributions", "survival",
                  "censored_fraction"):
        assert getattr(sliced, block) == getattr(bucket, block), block
