"""§5a Lenses — analysis-time grouping, one label per PR per lens.

A lens is config: ordered `rules` (first match wins, conditions AND) or a `value`
field (the label is that field's value); unmatched → `default` ("other"). Labels
are applied by compute_pr_metrics — never by ingest — and `aggregate` breaks the
cohort down into `by_lens[lens][label]`, each bucket being the tier-1 block that
`aggregate` would report for that subset alone. Rule inputs describe the work
(title, target_branch, size_band, author_is_bot), never how review went.

Integration-first: neutral record → compute_pr_metrics → aggregate, as in
test_aggregation.py.
"""

import pytest

from retroscope import aggregate as agg
from retroscope.config import load_config
from retroscope.metrics import compute_pr_metrics
from retroscope.records import ForgeRecord

from _builders import (neutral_record, comment, approval, state_change, diffstat,
                       cfg, at)

pytestmark = pytest.mark.lenses


KIND = {
    "rules": [
        {"label": "migration", "title": r"\[MIG\]"},
        {"label": "big_fix", "title": r"\[FIX\]", "size_band": ["large", "xl", "huge"]},
        {"label": "fix", "title": r"\[FIX\]"},
        {"label": "dependency", "author_is_bot": True},
    ],
}
SERIES = {"value": "target_branch"}


def pr(id="1", title="[18.0][FIX] mod: thing", target_branch="18.0", lines=20,
       state="MERGED", author="j.doe", author_is_bot=False):
    merged_on = at(hours=10) if state == "MERGED" else None
    activity = [approval("jane", at(hours=4))]
    if state == "MERGED":
        activity.append(state_change("MERGED", at(hours=10)))
    raw = neutral_record(
        id=id, title=title, target_branch=target_branch, state=state, author=author,
        merged_on=merged_on, diff=diffstat(lines_added=lines, lines_removed=0),
        comments=[comment(int(id), "jane", at(hours=2))], activity=activity)
    raw["metadata"]["author"]["is_bot"] = author_is_bot     # as ingest bot-id sets it
    return ForgeRecord.model_validate(raw)


def labels(record, **lenses):
    return compute_pr_metrics(record, cfg(lenses=lenses)).lenses


# ── per-PR labelling ────────────────────────────────────────────────────────
def test_first_matching_rule_wins_and_conditions_and():
    assert labels(pr(lines=450), kind=KIND) == {"kind": "big_fix"}   # large + [FIX]
    assert labels(pr(lines=20), kind=KIND) == {"kind": "fix"}        # [FIX], trivial


def test_title_match_is_search_not_prefix():
    assert labels(pr(title="[16.0] [FIX] mod: spaced tag"), kind=KIND) == {"kind": "fix"}


def test_title_match_is_case_sensitive_unless_asked():
    assert labels(pr(title="[18.0][fix] mod: lower"), kind=KIND) == {"kind": "other"}
    ci = {"rules": [{"label": "fix", "title": r"(?i)\[fix\]"}]}
    assert labels(pr(title="[18.0][fix] mod: lower"), kind=ci) == {"kind": "fix"}


def test_unmatched_pr_gets_the_default_label():
    assert labels(pr(title="Update README"), kind=KIND) == {"kind": "other"}
    custom = {**KIND, "default": "unclassified"}
    assert labels(pr(title="Update README"), kind=custom) == {"kind": "unclassified"}


def test_author_is_bot_rule():
    bot = pr(title="Bump lodash", author="dependabot[bot]", author_is_bot=True)
    assert labels(bot, kind=KIND) == {"kind": "dependency"}


def test_rule_without_conditions_matches_everything():
    lens = {"rules": [{"label": "fix", "title": r"\[FIX\]"}, {"label": "rest"}]}
    assert labels(pr(title="Update README"), kind=lens) == {"kind": "rest"}


def test_value_lens_labels_with_the_fields_own_value():
    assert labels(pr(target_branch="19.0"), series=SERIES) == {"series": "19.0"}
    assert labels(pr(target_branch=None), series=SERIES) == {"series": "other"}


def test_repo_is_a_lens_input_for_pooled_cohorts():
    record = ForgeRecord.model_validate(neutral_record(repo="OCA/sale-workflow"))
    assert labels(record, repo={"value": "repo"}) == {"repo": "OCA/sale-workflow"}
    area = {"rules": [{"label": "sales", "repo": r"/sale-"}]}
    assert labels(record, area=area) == {"area": "sales"}


def test_every_configured_lens_gets_exactly_one_label():
    assert labels(pr(), kind=KIND, series=SERIES) == {"kind": "fix", "series": "18.0"}


def test_no_lenses_configured_means_no_labels_and_no_breakdown():
    m = compute_pr_metrics(pr(), cfg())
    assert m.lenses == {}
    assert agg.aggregate([m], cfg()).by_lens == {}


def test_labels_are_analysis_time_not_stamped_on_the_record():
    """The same record labels differently under different rules — nothing is
    frozen at ingest, so re-analysis with new rules needs no refetch."""
    record = pr(title="[18.0][MIG] mod: port")
    assert "lenses" not in record.model_dump()["metadata"]
    other = {"rules": [{"label": "port", "title": r"\[MIG\]"}]}
    assert labels(record, kind=KIND) == {"kind": "migration"}
    assert labels(record, kind=other) == {"kind": "port"}


# ── config validation: fail loudly at load ──────────────────────────────────
@pytest.mark.parametrize("key, value", [
    ("labels", "approved"),        # forge labels: mostly review state on OCA (outcome leak)
    ("shape", ["churn"]),          # review-derived (§2e)
    ("queue_hours", 10),           # a latency — how review went
    ("titel", r"\[FIX\]"),         # a typo must not silently match everything
])
def test_rule_keys_outside_the_work_description_are_config_errors(key, value):
    with pytest.raises(ValueError):
        load_config(cfg(lenses={"kind": {"rules": [{"label": "x", key: value}]}}))


def test_invalid_regex_is_a_config_error():
    with pytest.raises(ValueError):
        load_config(cfg(lenses={"kind": {"rules": [{"label": "x", "title": "[FIX"}]}}))


@pytest.mark.parametrize("lens", [
    {"rules": [{"label": "x"}], "value": "target_branch"},   # both
    {"default": "other"},                                     # neither
    {"value": "labels"},                                      # value field not a lens input
])
def test_lens_needs_exactly_one_of_rules_or_an_allowed_value(lens):
    with pytest.raises(ValueError):
        load_config(cfg(lenses={"kind": lens}))


# ── by_lens: a partition, each bucket the tier-1 block over its subset ──────
COHORT = [pr("1", "[18.0][FIX] a: x"), pr("2", "[18.0][FIX] b: y"),
          pr("3", "[19.0][MIG] c: port", target_branch="19.0", lines=900),
          pr("4", "[18.0][FIX] d: z", state="OPEN"), pr("5", "Update README")]


def cohort(**lenses):
    config = cfg(lenses=lenses)
    return agg.aggregate([compute_pr_metrics(r, config) for r in COHORT], config)


def test_buckets_partition_the_cohort():
    a = cohort(kind=KIND)
    assert {k: b.summary["n_prs"] for k, b in a.by_lens["kind"].items()} == \
        {"fix": 3, "migration": 1, "other": 1}
    assert sum(b.summary["n_prs"] for b in a.by_lens["kind"].values()) == a.summary["n_prs"]


def test_only_labels_with_prs_appear():
    assert "big_fix" not in cohort(kind=KIND).by_lens["kind"]
    assert "dependency" not in cohort(kind=KIND).by_lens["kind"]


def test_bucket_equals_aggregate_of_that_subset_alone():
    config = cfg(lenses={"kind": KIND})
    fixes = [compute_pr_metrics(r, config) for r in COHORT if r.metadata.id in {"1", "2", "4"}]
    alone = agg.aggregate(fixes, config)
    bucket = cohort(kind=KIND).by_lens["kind"]["fix"]
    assert bucket.summary == alone.summary
    assert bucket.state_distribution == alone.state_distribution == {"MERGED": 2, "OPEN": 1}
    assert bucket.distributions == alone.distributions
    assert bucket.survival == alone.survival
    assert bucket.censored_fraction == alone.censored_fraction


def test_bucket_carries_its_own_warnings():
    """Most buckets are small — LOW_N must fire per bucket, not only cohort-wide."""
    bucket = cohort(kind=KIND).by_lens["kind"]["fix"]
    assert "LOW_N" in {w.code for w in bucket.warnings}


def test_size_lens_buckets_do_not_warn_that_they_are_one_size_band():
    """SIZE_BAND_COLLAPSE inside a size_band bucket restates the grouping."""
    codes = {w.code for b in cohort(size={"value": "size_band"}).by_lens["size"].values()
             for w in b.warnings}
    assert "SIZE_BAND_COLLAPSE" not in codes
    assert "SIZE_BAND_COLLAPSE" in {w.code for w in
                                    cohort(kind=KIND).by_lens["kind"]["other"].warnings}


def test_bucket_has_no_per_person_rollups():
    """A per-person view inside a small bucket is close to identifying (tier 1 only)."""
    bucket = cohort(kind=KIND).by_lens["kind"]["fix"].model_dump()
    assert not {"by_reviewer", "by_author", "seeder_feeder", "head_to_head",
                "scrutiny"} & set(bucket)


def test_two_lenses_break_down_independently():
    a = cohort(kind=KIND, series=SERIES)
    assert set(a.by_lens) == {"kind", "series"}
    assert {k: b.summary["n_prs"] for k, b in a.by_lens["series"].items()} == \
        {"18.0": 4, "19.0": 1}


def test_per_pr_rows_carry_labels_not_titles():
    a = cohort(kind=KIND)
    row = a.prs[0].model_dump()
    assert row["lenses"] == {"kind": "fix"}
    assert "title" not in row                                   # §14 hygiene
