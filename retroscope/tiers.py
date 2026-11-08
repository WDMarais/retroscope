"""Output-granularity gating at the cohort output boundary (§14b).

Every `AggregateMetrics` field belongs to exactly one tier. Tier 1 (the default) is
team-level only; tier 3 adds the per-person and per-PR blocks. Tier 2 (one person
against the team) is not built. Blocks outside the requested tier are left out of
the payload, not emptied: an empty list would read as "nobody".
"""

from __future__ import annotations

TIER_1 = frozenset({
    "period", "state_distribution", "summary", "distributions", "survival",
    "censored_fraction", "shape_distribution", "size_band_distribution",
    "approval_coverage", "approval_miss_count", "bot_comment_fraction",
    "cadence_configured", "correlations", "warnings", "author_share", "longitudinal",
    "by_lens",
    "bot_engagement",          # bot accounts, B-coded: context, not people
})

TIER_3 = frozenset({
    "by_reviewer", "by_author", "seeder_feeder", "head_to_head", "scrutiny", "prs",
})

# Blocks the runner adds beside the aggregate, not AggregateMetrics fields; kept from
# tier 1 up. The bunching block has weekday counts and shares, no per-person keys
# (§17l), so it is the same at every tier.
RUN_BLOCKS = frozenset({"bunching"})

TIERS = (1, 3)


def check(tier):
    """Raise ValueError for a tier the cohort output can't emit."""
    if tier == 2:
        raise ValueError("tier 2 (self vs team) is not built yet")
    if tier not in TIERS:
        raise ValueError(f"unknown tier {tier!r}; choose 1 or 3")


def project(payload, tier):
    """The dumped aggregate `payload` cut to `tier`'s blocks; returns a new dict."""
    check(tier)
    keep = (TIER_1 | TIER_3 if tier == 3 else TIER_1) | RUN_BLOCKS
    return {k: v for k, v in payload.items() if k in keep}
