"""§2e PR-shape classification + per-stage age flags.

Every PR gets exactly one `shape`. The classifier is a decision layer over
per-PR derived signals (comment counts, *_windows, size composition, state,
approval presence) + the diffstat. Stage flags are emitted ALONGSIDE the shape,
never instead of it. Window-dependent shapes are driven with the derived signals
passed in `metrics=` so this file tests the classifier boundaries, not latency/
cadence arithmetic (those are §2a/§2g).
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import shape

from _builders import neutral_record, diffstat, cfg, at

pytestmark = pytest.mark.shape

XF = dict(reason="metrics.shape.classify not implemented", strict=True)
FLAG_XF = dict(reason="metrics.shape.stage_flags not implemented", strict=True)


def rec(state="MERGED", diff=None, has_approval=True, **md):
    return ForgeRecord.model_validate(neutral_record(state=state, diff=diff, **md))


def sig(**over):
    """Derived per-PR signals the classifier consumes."""
    base = dict(non_author_comments=0, active_review_windows=0.0, ttm_windows=0.0,
                has_approval=True)
    base.update(over)
    return base


# ── comment-bearing family ──────────────────────────────────────────────────
def test_churn_many_comments_long_review():
    r = rec(diff=diffstat(lines_added=200, lines_removed=150))
    assert shape.classify(r, cfg(), sig(non_author_comments=17,
                                        active_review_windows=3.0)) == "churn"


def test_deferral_few_comments_long_cycle():
    r = rec(diff=diffstat(lines_added=40, lines_removed=10))
    assert shape.classify(r, cfg(), sig(non_author_comments=1,
                                        active_review_windows=3.0)) == "deferral"


def test_healthy_within_thresholds():
    r = rec(diff=diffstat(lines_added=80, lines_removed=20))
    assert shape.classify(r, cfg(), sig(non_author_comments=4,
                                        active_review_windows=1.0)) == "healthy_review"


def test_healthy_lively_but_fast():
    """>10 comments but ≤2 review windows → lively, not churn."""
    r = rec(diff=diffstat(lines_added=80, lines_removed=20))
    assert shape.classify(r, cfg(), sig(non_author_comments=15,
                                        active_review_windows=1.5)) == "healthy_review"


# ── no-comment family ───────────────────────────────────────────────────────
def test_trivial_rubber_stamp():
    r = rec(diff=diffstat(lines_added=8, lines_removed=4))       # ≤ trivial band, fast
    assert shape.classify(r, cfg(), sig(non_author_comments=0,
                                        active_review_windows=0.1)) == "trivial_rubber_stamp"


def test_unscrutinised_rubber_stamp_addition_heavy():
    r = rec(diff=diffstat(files=[{"path": "a.py", "lines_added": 600, "lines_removed": 5}],
                          lines_added=600, lines_removed=5))
    assert shape.classify(r, cfg(), sig(non_author_comments=0,
                                        active_review_windows=0.2)) == "unscrutinised_rubber_stamp"


def test_deferred_then_waved():
    r = rec(diff=diffstat(lines_added=120, lines_removed=40))
    assert shape.classify(r, cfg(), sig(non_author_comments=0, ttm_windows=2.0,
                                        active_review_windows=2.0)) == "deferred_then_waved"


def test_silent_merge_no_comment_no_approval():
    r = rec(diff=diffstat(lines_added=120, lines_removed=40))
    assert shape.classify(r, cfg(), sig(non_author_comments=0,
                                        has_approval=False)) == "silent_merge"


def test_never_engaged_open_zombie():
    r = rec(state="OPEN", diff=diffstat(lines_added=120, lines_removed=40))
    assert shape.classify(r, cfg(), sig(non_author_comments=0)) == "never_engaged"


def test_superseded_declined():
    r = rec(state="DECLINED", diff=diffstat(lines_added=120, lines_removed=40))
    assert shape.classify(r, cfg(), sig(non_author_comments=0)) == "superseded"


# ── mechanical (composition beats size) ─────────────────────────────────────
def test_mechanical_pure_deletion():
    r = rec(diff=diffstat(files=[{"path": f"f{i}.py", "lines_added": 0,
                                  "lines_removed": 400} for i in range(99)],
                          lines_added=0, lines_removed=40000))
    assert shape.classify(r, cfg(), sig(non_author_comments=0)) == "mechanical"


def test_mechanical_balanced_reformat():
    r = rec(diff=diffstat(files=[{"path": f"f{i}.py", "lines_added": 30,
                                  "lines_removed": 30} for i in range(130)],
                          lines_added=3900, lines_removed=3900))
    assert shape.classify(r, cfg(), sig(non_author_comments=0)) == "mechanical"


# ── per-stage age flags (independent of shape) ──────────────────────────────
def test_queue_flag_calendar_fallback_no_cadence():
    """queue_days > 5 fires even without cadence configured (Fri-release → Tue)."""
    r = rec()
    flags = shape.stage_flags(r, cfg(), sig(non_author_comments=1, queue_days=6,
                                            active_review_windows=0.0))
    assert flags["queue_flag"] is True


def test_active_review_flag_on_windows():
    r = rec()
    flags = shape.stage_flags(r, cfg(), sig(non_author_comments=5,
                                            active_review_windows=3.0))
    assert flags["active_review_flag"] is True
    assert flags["queue_flag"] is False


# === SPEC GAPS ===
# The classifier's exact input bundle is a harness proposal: it consumes
# non_author_comments, active_review_windows, ttm_windows, has_approval (+ diffstat
# for composition). The precise `metrics` object shape shape.classify reads is an
# architecture call. Also: the churn/deferral boundary uses active_review_windows,
# which needs cadence configured; the calendar fallback for those two shapes (vs
# only the queue flag) is unspecified — flagged.
