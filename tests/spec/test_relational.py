"""§6 Second-order / relational metrics (NEW — P8).

Per-observation, late-aggregated: NONE is derivable from a median-collapsed aggregate
("a ratio of medians is not the median of ratios") — this is the architectural reason
§5 must retain per-PR / per-pair rows. Each metric is the most sensitive kind (named,
comparative), so each carries a hard "association, not causation" label and is mapped
to its TIGHTEST output tier. These tests assert the arithmetic AND the tier/label
governance — the tone-safety contract is behaviour here, not decoration.

Tier map (spec §6):
  author_share        → tier 1 aggregate / tier 2 self
  seeder_feeder       → tier 1 dist / tier 2 self / tier 3 named
  longitudinal        → tier 1
  head_to_head        → tier 3 gated local-only  (tier-1 only "assignment balanced?")
  scrutiny_ratio      → tier 3 gated local-only  (tier-1 only team variance)
"""

import pytest

from retroscope.metrics import relational

from _builders import cfg

pytestmark = pytest.mark.relational


# ── author-share of service (cap at 1) ──────────────────────────────────────
def test_author_share_basic():
    # PRMetrics-like row: author held 30h of a 40h service window
    row = _prm(service_hours=40.0, author_hours=30.0)
    assert relational.author_share(row) == pytest.approx(0.75)


def test_author_share_capped_at_one_on_odd_data():
    row = _prm(service_hours=40.0, author_hours=55.0)   # odd data: author > service
    assert relational.author_share(row) == 1.0          # min(1, …), never > 1


def test_author_share_none_when_no_service_window():
    row = _prm(service_hours=None, author_hours=0.0)
    assert relational.author_share(row) is None         # not 0.0 — undefined, not zero


# ── seeder/feeder balance (K data-derived) ──────────────────────────────────
def test_seeder_feeder_balance_k_derived_from_cohort():
    rows = [_person("alice", reviewed=40, authored=30)]
    # cohort mean reviewers/PR = 1.8 → K = 1.8 → 40 − 1.8·30 = −14
    out = relational.seeder_feeder_balance(rows, k=1.8)
    assert out[0].person == "alice"
    assert out[0].balance == pytest.approx(-14.0)
    assert out[0].k == 1.8


def test_seeder_feeder_k_defaults_none_signals_derive():
    """k=None means 'derive from data', not 'treat K as 0' — must not silently 1:1."""
    rows = [_person("alice", reviewed=40, authored=30)]
    out = relational.seeder_feeder_balance(rows, k=None)
    assert out[0].k is not None                          # a real derived K, not 0/1 fallback


def test_seeder_feeder_carries_association_label():
    rows = [_person("alice", reviewed=40, authored=30)]
    out = relational.seeder_feeder_balance(rows, k=1.8)
    assert out[0].tier == 3                              # the named ranking is tier-3
    assert "association" in out[0].caveat.lower()        # not causation


# ── head-to-head (assignment-controlled, tier-3 gated) ──────────────────────
def test_head_to_head_only_over_shared_prs():
    # PR#12 both armed: R1 disarms +2h, R2 +9h → R1 win / R2 loss
    # PR#13 both disarm within ε → draw
    # PR#14 R1 responds, R2 never (superseded) → R1 win / R2 mute
    windows = [
        _w("PR12", "R1", 2.0), _w("PR12", "R2", 9.0),
        _w("PR13", "R1", 3.0), _w("PR13", "R2", 3.5),
        _w("PR14", "R1", 4.0), _w("PR14", "R2", None, close="superseded"),
        _w("PR99", "R1", 1.0),                            # R1-only PR: excluded (not shared)
    ]
    h = relational.head_to_head(windows, epsilon_hours=1)
    pair = h[("R1", "R2")]
    assert pair.wins == 2                                 # PR12 + PR14
    assert pair.losses == 0
    assert pair.draws == 1                                # PR13
    assert pair.mutes == 1                                # PR14 R2 no-response
    assert pair.n_shared == 3                             # PR99 excluded


def test_head_to_head_tier3_gated():
    windows = [_w("PR12", "R1", 2.0), _w("PR12", "R2", 9.0)]
    h = relational.head_to_head(windows, epsilon_hours=1)
    assert h[("R1", "R2")].tier == 3                      # gated local-only


# ── scrutiny ratio (leave-one-author-out, tier-3) ───────────────────────────
def test_scrutiny_ratio_leave_one_author_out():
    # X median response on Y's PRs = 18h; X baseline excluding Y = 6h → ratio 3.0
    windows = ([_w(f"Y{i}", "X", 18.0, author="Y") for i in range(3)] +
               [_w(f"Z{i}", "X", 6.0, author="Z") for i in range(5)])
    out = relational.scrutiny_ratio(windows, target_author="Y")
    assert out.reviewer == "X"
    assert out.on_target_median == pytest.approx(18.0)
    assert out.baseline_median == pytest.approx(6.0)     # baseline EXCLUDES Y
    assert out.ratio == pytest.approx(3.0)
    assert out.tier == 3
    assert "association" in out.caveat.lower()


# ── longitudinal (tier-1) ───────────────────────────────────────────────────
def test_longitudinal_month_buckets():
    rows = ([_prm(month="2026-05", iteration_hours=4.0) for _ in range(3)] +
            [_prm(month="2026-06", iteration_hours=52.0) for _ in range(2)])
    out = relational.longitudinal_trend(rows)
    assert set(out.keys()) == {"2026-05", "2026-06"}
    assert out["2026-05"].p90_h is not None
    assert 0.0 <= out["2026-05"].same_day_rate <= 1.0
    assert out["2026-05"].tier == 1


# ── test-local PRMetrics / person / window doubles ──────────────────────────
class _NS:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _prm(**kw):
    kw.setdefault("author_hours", None)
    kw.setdefault("service_hours", None)
    return _NS(**kw)


def _person(pid, reviewed, authored):
    return _NS(person=pid, reviewed_prs=reviewed, authored_prs=authored)


def _w(pr, reviewer, hours, close="resolved", author=None):
    return _NS(pr_id=pr, reviewer=reviewer, hours=hours, close_reason=close, author=author)


# === SPEC GAPS ===
# The relational functions' INPUT shape is invented here (_prm/_person/_w doubles):
# spec pins the arithmetic + tier + label, not the row schema they read. Flagged so
# architecture-proposer settles whether these consume PRMetrics/ResponseWindow objects
# directly or a projected relational-row DTO. In particular seeder_feeder reads
# reviewed_prs/authored_prs COUNTS here, but §6 also wants a LOC-based balance — the
# dual (PRs and LOC) output is asserted only on the PR axis; add the LOC case once
# the row schema exposes reviewed_loc/authored_loc.
# Tier GATING is enforced at the cohort output boundary, not at compute time (§14b,
# test_tier_gating); here we assert only the `.tier` label on each result.
