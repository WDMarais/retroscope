"""§5 Cross-PR aggregation.

Late aggregation over RETAINED per-observation rows: a distribution NEVER collapses
to a bare mean — every duration field reports {median, p90, mean, n, tail_dominance}.
Bots are summarised separately, never ranked into the top-reviewer list. Approval
coverage counts merged PRs that carry at least one approval event.

Integration-first: real records → compute_pr_metrics → aggregate. Both are skeletons,
so these land live-red on the first NotImplementedError in the chain.
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import compute_pr_metrics
from retroscope import aggregate as agg

from _builders import (neutral_record, comment, approval, push, state_change,
                       diffstat, reviewer, cfg, at)

pytestmark = pytest.mark.aggregation


def rec(**over):
    return ForgeRecord.model_validate(neutral_record(**over))


def merged(hours_to_merge, *, approved=True, author="j.doe", reviewers=("jane",)):
    """A simple merged PR: arm at T0, optional approval at half, merge at the end."""
    act = [push(author, at(0))]
    if approved:
        act.append(approval(reviewers[0], at(hours=hours_to_merge / 2)))
    act.append(state_change("MERGED", at(hours=hours_to_merge)))
    return rec(state="MERGED", merged_on=at(hours=hours_to_merge),
               author=author, reviewers=[reviewer(r) for r in reviewers],
               comments=[comment(1, reviewers[0], at(hours=hours_to_merge / 3))],
               activity=act)


def batch(records, config=None):
    config = config or cfg()
    return agg.aggregate([compute_pr_metrics(r, config) for r in records], config)


# ── distribution: the never-bare-mean primitive ─────────────────────────────
def test_distribution_shape():
    d = agg.distribution([1.0, 2.0, 3.0, 4.0, 100.0])
    assert d.n == 5
    assert d.median == 3.0
    assert d.mean == pytest.approx(22.0)
    # p90 of a 5-point set (spec leaves method to impl; assert it lands in the tail)
    assert d.p90 >= 4.0


def test_tail_dominance_flag_set_when_mean_exceeds_twice_median():
    d = agg.distribution([1.0, 1.0, 1.0, 1.0, 100.0])   # median 1, mean 20.8 → 20× > 2×
    assert d.tail_dominance_flag is True


def test_tail_dominance_flag_clear_on_tight_distribution():
    d = agg.distribution([10.0, 11.0, 12.0, 13.0, 14.0])  # mean 12, median 12 → not flagged
    assert d.tail_dominance_flag is False


def test_distribution_empty_is_not_zero():
    """Empty input → n=0 with None stats, never a defaulted 0.0 (genuine-zero guard)."""
    d = agg.distribution([])
    assert d.n == 0
    assert d.median is None
    assert d.mean is None


# ── integration: a batch rolls up into distributions, not scalars ───────────
def test_duration_field_reported_as_distribution_not_mean():
    a = batch([merged(h) for h in (10, 20, 30, 40, 400)])
    svc = a.distributions["service_hours"]
    assert svc.n == 5
    assert svc.median is not None
    assert svc.p90 is not None
    assert svc.mean is not None
    assert svc.tail_dominance_flag is True          # the 400h PR drags the mean


# ── approval coverage ───────────────────────────────────────────────────────
def test_approval_coverage_counts_approved_merges():
    records = ([merged(20, approved=True) for _ in range(7)] +
               [merged(20, approved=False) for _ in range(3)])
    a = batch(records)
    assert a.approval_coverage == pytest.approx(0.70)
    assert a.approval_miss_count == 3


# ── by-reviewer: bots summarised apart, never ranked in ─────────────────────
def test_bots_not_mixed_into_top_reviewers():
    human = merged(20, reviewers=("jane",))
    botpr = rec(state="MERGED", merged_on=at(hours=20),
                reviewers=[reviewer("jane"), reviewer("ci[bot]", is_bot=True)],
                comments=[comment(1, "ci[bot]", at(hours=1), is_bot=True),
                          comment(2, "jane", at(hours=3))],
                activity=[push("j.doe", at(0)),
                          approval("jane", at(hours=10)),
                          state_change("MERGED", at(hours=20))])
    a = batch([human, botpr], cfg(bots={"force_bot": ["ci[bot]"], "force_human": []}))
    reviewer_ids = {r.id for r in a.by_reviewer}
    assert "ci[bot]" not in reviewer_ids
    assert "jane" in reviewer_ids
    assert any(b.id == "ci[bot]" for b in a.bot_engagement)   # surfaced, separately


# ── the §3 close-taxonomy rollup: three SEPARATE numbers, not one ───────────
def test_by_reviewer_keeps_response_median_apart_from_dropped_and_superseded():
    """A reviewer's response median, unresolved_rate, and superseded_rate are three
    distinct rollups — the load-bearing CLAUDE.md invariant that a reviewer at 4h who
    walked away from a third of windows is a different animal from 4h who didn't.

    jane gets exactly one window of each kind across three PRs:
      resolved  4h  → the ONLY input to the response median
      superseded 40h → superseded_rate, EXCLUDED from the median (she never responded)
      censored   6h  → unresolved_rate, EXCLUDED from the median (lower bound only)
    If any non-resolved window leaked into the median it could not read 4.0.
    """
    resolved_pr = rec(state="MERGED", merged_on=at(hours=10),
                      reviewers=[reviewer("jane")],
                      activity=[push("j.doe", at(0)),
                                approval("jane", at(hours=4)),          # resolves at 4h
                                state_change("MERGED", at(hours=10))])
    superseded_pr = rec(state="MERGED", merged_on=at(hours=40),
                        reviewers=[reviewer("jane"), reviewer("carol")],
                        activity=[push("j.doe", at(0)),                 # arms jane + carol
                                  approval("carol", at(hours=39)),      # carol ships it
                                  state_change("MERGED", at(hours=40))])  # jane merged-past → 40h
    censored_pr = rec(state="OPEN", merged_on=None, fetched_at=at(hours=6),
                      reviewers=[reviewer("jane")],
                      activity=[push("j.doe", at(0))])                  # armed, still open at +6h

    a = batch([resolved_pr, superseded_pr, censored_pr])
    jane = next(r for r in a.by_reviewer if r.id == "jane")

    assert jane.median_response_hours == 4.0            # resolved-only; 40h + 6h NOT folded in
    assert jane.superseded_rate == pytest.approx(1 / 3)  # merged past 1 of 3 windows
    assert jane.unresolved_rate == pytest.approx(1 / 3)  # walked-away/censored on 1 of 3
    # the three are distinct fields, not the same number wearing three hats
    assert jane.median_response_hours != jane.superseded_rate


# ── shape + state distributions ─────────────────────────────────────────────
def test_shape_distribution_tallies_classes():
    a = batch([merged(h) for h in (10, 20, 30)])
    assert isinstance(a.shape_distribution, dict)
    assert sum(a.shape_distribution.values()) == 3


def test_censored_fraction_counts_only_stats_still_running():
    """An open PR whose queue already ended (reviewer commented) contributes a
    COMPLETE queue observation; only the never-answered one is a lower bound."""
    answered = rec(state="OPEN", merged_on=None, fetched_at=at(days=10),
                   comments=[comment(1, "jane", at(hours=1))])
    unanswered = rec(state="OPEN", merged_on=None, fetched_at=at(days=10))
    a = batch([merged(20), merged(30), answered, unanswered])
    assert a.censored_fraction["queue_hours"] == pytest.approx(1 / 4)
    assert a.censored_fraction["active_review_hours"] == pytest.approx(1 / 3)  # answered's


# ── survival: Kaplan–Meier over complete + censored observations ────────────
def test_survival_without_censoring_is_the_plain_step_median():
    s = agg.survival([1.0, 2.0, 3.0, 4.0, 5.0], [False] * 5)
    assert s.method == "KAPLAN_MEIER"
    assert s.n == 5 and s.n_censored == 0
    assert s.median == 3.0 and s.median_reached is True


def test_survival_counts_still_waiting_prs_instead_of_dropping_them():
    """Completed-only median of these would be 2h; the three still waiting at 10h
    push the survival median to 3h, and p90 is not reached — over 10% are still
    waiting at the longest follow-up, so no p90 is honestly knowable."""
    s = agg.survival([1.0, 2.0, 3.0, 10.0, 10.0, 10.0],
                     [False, False, False, True, True, True])
    assert s.median == 3.0 and s.median_reached is True
    assert s.p90 is None and s.p90_reached is False
    assert s.n_censored == 3


def test_survival_median_not_reached_is_none_not_a_guess():
    s = agg.survival([1.0, 10.0, 10.0], [False, True, True])
    assert s.median is None and s.median_reached is False
    assert s.n == 3                                  # there IS data; median just unknown


def test_survival_empty_is_not_zero():
    s = agg.survival([], [])
    assert s.n == 0 and s.median is None and s.p90 is None


def test_aggregate_reports_survival_per_duration_stat():
    unanswered = rec(state="OPEN", merged_on=None, fetched_at=at(days=10))
    a = batch([merged(20), merged(30), unanswered])
    q = a.survival["queue_hours"]
    assert q.n == 3 and q.n_censored == 1           # the open PR's lower bound kept in
    assert a.survival["release_wait_hours"].n_censored == 0   # ends at merge: never open
    cyc = a.survival["cycle_open_to_merge_hours"]
    assert cyc.n == 3 and cyc.n_censored == 1       # §7: opened → now while open


def test_size_latency_correlation_uses_completed_cycles_only():
    unanswered = rec(state="OPEN", merged_on=None, fetched_at=at(days=10))
    a = batch([merged(20), merged(30), merged(40), unanswered])
    assert a.correlations["size_vs_latency"].n == 3  # the open lower bound is not ranked


def test_state_distribution_over_whole_population():
    records = [merged(20) for _ in range(4)]
    records.append(rec(state="OPEN", merged_on=None,
                       activity=[push("j.doe", at(0))]))
    records.append(rec(state="DECLINED", merged_on=None,
                       activity=[state_change("DECLINED", at(hours=5))]))
    a = batch(records)
    assert a.state_distribution["MERGED"] == 4
    assert a.state_distribution["OPEN"] == 1
    assert a.state_distribution["DECLINED"] == 1


# === SPEC GAPS ===
# p90 interpolation method is not pinned by the spec (test asserts only that p90
# lands in the tail, >= the 4th of 5 points). Flagged so architecture-proposer
# chooses linear vs nearest-rank explicitly.
# distributions{} key names (service_hours, queue_hours, ...) mirror the §2a bucket
# names; the exact key set the aggregate exposes is asserted only for service_hours
# here — the full contract of which fields get a distribution is under §7 display.
# by_reviewer rate DENOMINATOR: test_by_reviewer_keeps_response_median_apart_… assumes
# unresolved_rate and superseded_rate are each over the reviewer's TOTAL windows (3),
# with stalled windows excluded from that population (none present here to keep it clean).
# Whether the denominator is total-windows or total-minus-stalled is not pinned in §3/§5 —
# flagged so architecture-proposer fixes the base before the rates mean anything comparable.


# ── pooled cohorts: a PR is (repo, id) — numbers repeat across repos ────────
def test_same_pr_number_in_two_repos_counts_as_two_prs():
    def pr(repo):
        return rec(repo=repo, merged_on=at(hours=10), author="j.doe",
                   comments=[comment(1, "jane", at(hours=1)), comment(2, "carol", at(hours=2))],
                   activity=[push("j.doe", at(0)), approval("jane", at(hours=3)),
                             approval("carol", at(hours=4)),
                             state_change("MERGED", at(hours=10))])
    a = batch([pr("OCA/sale-workflow"), pr("OCA/purchase-workflow")])   # both id "123"
    assert {p.repo for p in a.prs} == {"OCA/sale-workflow", "OCA/purchase-workflow"}
    [author] = [r for r in a.by_author if r.id == "j.doe"]
    assert author.authored_count == 2
    [pair] = a.head_to_head
    assert pair["n_shared"] == 2                  # two shared PRs, not one merged PR


# ── §16 flag inputs: aggregate() fills what flag_misinferences reads ────────
# test_misinference.py drives the flag reader with doubles; these pin the production
# path (records → compute_pr_metrics → aggregate) so the flags see real fields.
def test_bot_comment_fraction_is_bot_over_bot_plus_reviewer_comments():
    pr = rec(merged_on=at(hours=10), author="j.doe",
             comments=[comment(1, "jane", at(hours=1)),
                       comment(2, "ci[bot]", at(hours=2), is_bot=True),
                       comment(3, "ci[bot]", at(hours=3), is_bot=True),
                       comment(4, "j.doe", at(hours=4))],      # author's own: not counted
             activity=[push("j.doe", at(0)), approval("jane", at(hours=5)),
                       state_change("MERGED", at(hours=10))])
    a = batch([pr])
    assert a.bot_comment_fraction == pytest.approx(2 / 3)


def test_bot_comment_fraction_none_without_comments():
    pr = rec(merged_on=at(hours=10),
             activity=[push("j.doe", at(0)), state_change("MERGED", at(hours=10))])
    assert batch([pr]).bot_comment_fraction is None           # undefined, not 0.0


def test_bot_dominates_fires_on_the_production_path():
    pr = rec(merged_on=at(hours=10), author="j.doe",
             comments=[comment(1, "jane", at(hours=1))]
             + [comment(i, "ci[bot]", at(hours=i), is_bot=True) for i in (2, 3)],
             activity=[push("j.doe", at(0)), state_change("MERGED", at(hours=10))])
    assert "BOT_DOMINATES" in {w.code for w in batch([pr]).warnings}


def _sized(lines):
    pr = merged(10)
    data = pr.model_dump(mode="json")
    data["diffstat"] = diffstat(files=[{"path": "a.py", "lines_added": lines,
                                        "lines_removed": 0}])
    return ForgeRecord.model_validate(data)


def test_size_band_distribution_tallies_bands_from_diffstat():
    a = batch([_sized(10), _sized(20), _sized(200)])
    assert a.size_band_distribution == {"trivial": 2, "medium": 1}


def test_size_band_collapse_on_production_path():
    one_band = {w.code for w in batch([_sized(10), _sized(20)]).warnings}
    two_bands = {w.code for w in batch([_sized(10), _sized(200)]).warnings}
    assert "SIZE_BAND_COLLAPSE" in one_band
    assert "SIZE_BAND_COLLAPSE" not in two_bands


def test_cadence_configured_mirrors_config():
    prs = [merged(10), merged(20)]
    assert batch(prs).cadence_configured is False
    assert batch(prs, cfg(cadence={"window_hours": 168})).cadence_configured is True


def test_no_cadence_fires_only_without_a_configured_cadence():
    prs = [merged(10), merged(20)]                            # release_wait observed
    assert "NO_CADENCE" in {w.code for w in batch(prs).warnings}
    assert "NO_CADENCE" not in {
        w.code for w in batch(prs, cfg(cadence={"window_hours": 168})).warnings}


def test_no_release_wait_observed_means_no_no_cadence_warning():
    """All open: nothing reached release, so release_wait_hours has n=0 and there is
    no release wait to judge against a cadence (§16 'release_wait reported')."""
    prs = [rec(id=str(i), state="OPEN", merged_on=None, fetched_at=at(days=10),
               comments=[comment(1, "jane", at(hours=1))]) for i in range(12)]
    a = batch(prs)
    assert a.distributions["release_wait_hours"].n == 0
    codes = {w.code for w in a.warnings}
    assert "NO_CADENCE" not in codes
    low_n = [w for w in a.warnings if w.code == "LOW_N"]
    assert all(a.distributions[s].n > 0 for w in low_n for s in w.check)
