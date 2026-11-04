"""PR-shape classification + per-stage age flags — P7 (§2e).

Every PR gets exactly one `shape`, chosen by a decision layer over per-PR derived
signals (`non_author_comments`, `active_review_windows`, `ttm_windows`,
`has_approval`) plus the diffstat composition. The `metrics` bundle carries those
signals — a dict here, a PRMetrics-subset once wired — so this layer stays pure
arithmetic-free: latency/cadence math is done upstream (§2a/§2g).

Stage flags are emitted ALONGSIDE the shape, never instead of it. The queue flag's
calendar-days fallback (`queue_days > 5`) fires without cadence configured.
"""

from __future__ import annotations

from retroscope.config import load_config

# §2e thresholds (spec defaults; all "configurable" per §2e — carried here until a
# config surface for them exists).
_CHURN_COMMENTS = 10          # non_author_comments > this
_DEFERRAL_COMMENTS = 3        # non_author_comments <= this
_REVIEW_WINDOWS = 2           # active_review_windows > this
_QUEUE_DAYS = 5               # queue calendar-days fallback
_QUEUE_WINDOWS = 1
_RELEASE_WAIT_WINDOWS = 1
_TTM_DEFERRED = 1             # ttm_windows >= this → deferred_then_waved
_BALANCED_RATIO = 0.5         # min/max add-remove ratio → mechanical reformat


def _g(metrics, key, default=None):
    if metrics is None:
        return default
    if isinstance(metrics, dict):
        return metrics.get(key, default)
    return getattr(metrics, key, default)


def _trivial_max(config):
    for b in config.size_bands:
        if b.name == "trivial":
            return b.max if b.max is not None else 50
    return config.size_bands[0].max if config.size_bands else 50


def _is_mechanical(added, removed, changed, trivial_max):
    """Composition beats size: a mass deletion or a balanced reformat/codemod is
    mechanical regardless of band — but never a trivial-sized change."""
    if changed <= trivial_max:
        return False
    if added == 0 and removed > 0:          # pure deletion
        return True
    hi = max(added, removed)
    return hi > 0 and (min(added, removed) / hi) >= _BALANCED_RATIO


def classify(record, config, metrics=None) -> str:
    config = load_config(config)
    state = record.metadata.state
    t = record.diffstat.totals
    added, removed, changed = t.lines_added, t.lines_removed, t.lines_changed

    comments = _g(metrics, "non_author_comments", 0) or 0
    review_windows = _g(metrics, "active_review_windows", 0.0) or 0.0
    ttm_windows = _g(metrics, "ttm_windows", 0.0) or 0.0
    has_approval = _g(metrics, "has_approval", False)

    # closed by automation (checklist, stale bot) is not a review decision (§1h)
    if state == "DECLINED" and _g(metrics, "rejected_by") == "bot":
        return "bot_closed"

    # ── comment-bearing family ───────────────────────────────────────────────
    if comments >= 1:
        if comments > _CHURN_COMMENTS and review_windows > _REVIEW_WINDOWS:
            return "churn"
        if comments <= _DEFERRAL_COMMENTS and review_windows > _REVIEW_WINDOWS:
            return "deferral"
        return "healthy_review"

    # ── no-comment family ────────────────────────────────────────────────────
    if state == "OPEN":
        return "never_engaged"
    if state == "DECLINED":
        return "superseded"
    if state != "MERGED":
        return "never_engaged"                # DRAFT / other: never entered review

    # merged, no discussion — composition and governance signals, in order:
    if _is_mechanical(added, removed, changed, _trivial_max(config)):
        return "mechanical"
    if not has_approval:
        return "silent_merge"                 # merged with neither comment nor approval
    if ttm_windows >= _TTM_DEFERRED:
        return "deferred_then_waved"          # long cycle, waved through
    if changed <= _trivial_max(config):
        return "trivial_rubber_stamp"         # small + fast, benign
    return "unscrutinised_rubber_stamp"       # non-trivial, no scrutiny — flag


def stage_flags(record, config, metrics=None) -> dict:
    load_config(config)
    qd = _g(metrics, "queue_days")
    qw = _g(metrics, "queue_windows", 0) or 0
    arw = _g(metrics, "active_review_windows", 0) or 0
    rww = _g(metrics, "release_wait_windows", 0) or 0
    return {
        "queue_flag": qw > _QUEUE_WINDOWS or (qd is not None and qd > _QUEUE_DAYS),
        "active_review_flag": arw > _REVIEW_WINDOWS,
        "release_wait_flag": rww > _RELEASE_WAIT_WINDOWS,
    }
