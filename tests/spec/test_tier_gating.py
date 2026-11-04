"""§14b Tier gating at the cohort output boundary.

`tiers.project(payload, tier)` keeps only the blocks of the requested tier from a
dumped AggregateMetrics. Tier 1 (default) is team-level only; tier 3 adds the
per-person and per-PR blocks. Every AggregateMetrics field is classified, so a new
field can't leak or vanish unnoticed. Left-out blocks are absent, not emptied.
"""

import copy

import pytest

from retroscope import aggregate as agg
from retroscope import tiers
from retroscope.metrics import compute_pr_metrics
from retroscope.records import AggregateMetrics, ForgeRecord

from _builders import neutral_record, comment, approval, push, reviewer, state_change, at, cfg

pytestmark = pytest.mark.tiers

PER_PERSON = {"by_reviewer", "by_author", "seeder_feeder", "head_to_head", "scrutiny", "prs"}


def _payload():
    def pr(i, author, rev):
        return ForgeRecord.model_validate(neutral_record(
            id=str(i), author=author, merged_on=at(hours=10),
            reviewers=[reviewer(rev)], comments=[comment(1, rev, at(hours=1))],
            activity=[push(author, at(0)), approval(rev, at(hours=3)),
                      state_change("MERGED", at(hours=10))]))
    recs = [pr(1, "alice", "bob"), pr(2, "bob", "alice"), pr(3, "alice", "bob")]
    config = cfg()
    return agg.aggregate([compute_pr_metrics(r, config) for r in recs],
                         config).model_dump(mode="json")


def test_every_aggregate_field_has_exactly_one_tier():
    fields = set(AggregateMetrics.model_fields)
    assert tiers.TIER_1 | tiers.TIER_3 == fields
    assert not tiers.TIER_1 & tiers.TIER_3


def test_tier_3_is_the_per_person_and_per_pr_blocks():
    assert tiers.TIER_3 == PER_PERSON


def test_tier_1_drops_per_person_blocks_entirely():
    out = tiers.project(_payload(), 1)
    assert not PER_PERSON & set(out)                  # absent, not emptied
    assert out["summary"]["n_prs"] == 3
    assert "by_lens" in out and "distributions" in out and "warnings" in out


def test_tier_1_keeps_bot_engagement():
    """Bot accounts aren't people; the block is team-level context (B-coded)."""
    assert "bot_engagement" in tiers.project(_payload(), 1)


def test_tier_3_keeps_everything():
    payload = _payload()
    assert tiers.project(payload, 3) == payload


def test_tier_1_blocks_are_identical_at_both_tiers():
    payload = _payload()
    one, three = tiers.project(payload, 1), tiers.project(payload, 3)
    assert all(one[k] == three[k] for k in one)


def test_tier_2_is_refused():
    with pytest.raises(ValueError, match="tier 2"):
        tiers.project(_payload(), 2)


@pytest.mark.parametrize("tier", [0, 4])
def test_unknown_tier_is_refused(tier):
    with pytest.raises(ValueError):
        tiers.project(_payload(), tier)


def test_projection_does_not_mutate_its_input():
    payload = _payload()
    before = copy.deepcopy(payload)
    tiers.project(payload, 1)
    assert payload == before


def test_no_login_survives_in_tier_1_even_uncoded():
    """Tier 1 carries no people, so even a named payload leaks no logins."""
    text = repr(tiers.project(_payload(), 1))
    assert "alice" not in text and "bob" not in text
