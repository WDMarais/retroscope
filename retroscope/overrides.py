"""Manual per-PR field overrides (§8). SKELETON.

Secondary correction path (primary is: fix config + re-run). Overrides live in a
separate store `{pr_id: {field: value}}`, never mixed into computed data. Overridden
fields stay plain scalars — NO union types — and the touched fields (plus any derived
fields that change as a result) are listed in `manual_fields` so downstream consumers
can flag them. No consistency guarantees on conflicting/nonsensical values.
"""


# Override → derived-field flag map (§8). Overriding a source field means every
# derived field listed here changes as a result, so it is flagged in manual_fields
# too. Only the one edge the suite pins is seeded; extend as compute grows. NOTE:
# derived fields are FLAGGED, not recomputed — actual recompute is deferred (addendum).
DERIVED_FROM = {"first_engagement_at": ["active_review_days"]}


def apply(pr_metrics, override_fields):
    """Set each override field to its plain scalar and flag it in `manual_fields`.

    The field keeps its normal type (no union/wrapper) and no validation runs —
    a nonsensical value is accepted and still flagged, so a downstream reader knows
    it was hand-set. Every touched field plus its derived fields (per DERIVED_FROM)
    is appended to `manual_fields`, de-duplicated, order preserved.
    """
    manual = list(getattr(pr_metrics, "manual_fields", None) or [])
    for field, value in override_fields.items():
        setattr(pr_metrics, field, value)
        for f in [field, *DERIVED_FROM.get(field, [])]:
            if f not in manual:
                manual.append(f)
    pr_metrics.manual_fields = manual
    return pr_metrics


def apply_batch(pr_metrics_iter, pr_ids, override_fields):
    """Apply the same override dict to every PR whose id is in pr_ids (§8 batch).

    Rows outside the id list pass through untouched (no override, empty manual_fields).
    """
    ids = set(pr_ids)
    out = []
    for row in pr_metrics_iter:
        if row.id in ids:
            apply(row, override_fields)
        out.append(row)
    return out
