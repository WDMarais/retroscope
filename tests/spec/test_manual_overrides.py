"""§8 Manual overrides.

Secondary correction path (primary: fix config + re-run). An override sets a field to a
plain scalar and records EVERY touched field — plus derived fields that change as a
result — in `manual_fields`, so a downstream consumer knows to flag it. No union types
(the field stays its normal type), no validation (nonsensical values are accepted and
still flagged). Batch overrides apply one dict across a list of PR ids.
"""

import pytest

from retroscope import overrides

pytestmark = pytest.mark.manual_overrides


class _NS:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def prm(**kw):
    kw.setdefault("manual_fields", [])
    return _NS(**kw)


# ── shape override — classifier got it wrong ────────────────────────────────
def test_shape_override_sets_value_and_flags_field():
    out = overrides.apply(prm(id="feat-123", shape="churn"), {"shape": "deferral"})
    assert out.shape == "deferral"
    assert out.manual_fields == ["shape"]


def test_overridden_field_stays_plain_scalar():
    """No union/wrapper type — shape is still a str, not {value, overridden}."""
    out = overrides.apply(prm(id="p", shape="churn"), {"shape": "deferral"})
    assert isinstance(out.shape, str)


# ── derived fields recompute and are also listed ────────────────────────────
def test_override_lists_derived_fields_that_change():
    # correcting first_engagement_at shifts active_review_days → both listed
    out = overrides.apply(
        prm(id="feat-456", first_engagement_at=at1(), active_review_days=2.0),
        {"first_engagement_at": at2()})
    assert out.first_engagement_at == at2()
    assert "first_engagement_at" in out.manual_fields
    assert "active_review_days" in out.manual_fields     # derived, recomputed, flagged


# ── batch override ──────────────────────────────────────────────────────────
def test_batch_override_applies_to_listed_ids_only():
    rows = [prm(id=f"feat-{n}", shape="churn") for n in (100, 110, 120, 200)]
    out = overrides.apply_batch(rows, pr_ids=["feat-100", "feat-110", "feat-120"],
                                override_fields={"shape": "mechanical"})
    touched = {r.id: r for r in out}
    assert touched["feat-100"].shape == "mechanical"
    assert touched["feat-100"].manual_fields == ["shape"]
    assert touched["feat-200"].shape == "churn"          # not in the id list → untouched
    assert touched["feat-200"].manual_fields == []


# ── no consistency guarantee on nonsensical values ──────────────────────────
def test_nonsensical_override_accepted_and_still_flagged():
    out = overrides.apply(prm(id="feat-789", queue_days=3.0), {"queue_days": -5})
    assert out.queue_days == -5                          # accepted, no validation
    assert out.manual_fields == ["queue_days"]           # still flagged for the reader


# ── test-local timestamps (avoid importing builders for two constants) ──────
def at1():
    return "2026-05-22T11:00:00Z"


def at2():
    return "2026-05-22T14:00:00Z"


# === SPEC GAPS ===
# WHICH derived fields depend on a given overridden field is not enumerated in the spec
# (it says "derived fields that change as a result are also listed" but not the graph).
# test_override_lists_derived_fields_that_change assumes first_engagement_at → active_review_days;
# the full dependency map is an architecture decision — flagged.
# The input row type (_NS double) stands in for PRMetrics; whether overrides operate on the
# metrics object, the record, or a serialised dict is unsettled — flagged for architecture.
