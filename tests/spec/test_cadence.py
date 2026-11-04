"""§2g Release cadence detection + age-per-stage windows.

BUILD-STATUS: NET-NEW (all of §2g). No cadence logic, cadence-detect command,
merge-clustering, or *_windows exist in the current code. cadence-detect is a
one-shot command; age-per-stage windows appear only once cadence is configured
(raw *_days always present regardless).
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import cadence, compute_pr_metrics

from _builders import neutral_record, comment, approval, state_change, diffstat, cfg, at, iso, T0
from datetime import timedelta

pytestmark = pytest.mark.cadence


def merged_on(dt):
    return ForgeRecord.model_validate(neutral_record(
        state="MERGED", merged_on=iso(dt),
        activity=[state_change("MERGED", iso(dt))]))


# ── cadence-detect (clustering) ─────────────────────────────────────────────
def test_detect_weekly_pattern():
    # merges cluster on Mondays (5/25, 6/1, 6/8, 6/15), a few each
    mondays = [T0 + timedelta(days=d) for d in (3, 3, 3, 10, 10, 17, 17, 24)]
    records = [merged_on(m) for m in mondays]
    d = cadence.detect(records)
    assert d.type == "weekly"
    assert d.window_day == "Monday"
    assert d.confidence > 0.5


def test_detect_no_pattern_flags():
    # merges spread across every weekday → no clear cadence
    spread = [T0 + timedelta(days=d, hours=h) for d, h in
              zip(range(0, 40, 2), range(0, 200, 10))]
    d = cadence.detect([merged_on(m) for m in spread])
    assert d.pattern == "none_detected"
    assert d.confidence < 0.3


# ── windows_elapsed (age-per-stage) ─────────────────────────────────────────
WK = {"window_hours": 168}  # weekly


@pytest.mark.parametrize("hours,expected", [
    (5 * 24, 0.714),      # queue 5d → 0.7 windows
    (12 * 24, 1.714),     # active_review 12d → 1.7
    (3 * 24, 0.428),      # release_wait 3d → 0.4
])
def test_windows_elapsed_weekly(hours, expected):
    assert cadence.windows_elapsed(hours, WK) == pytest.approx(expected, abs=0.01)


# ── severity labels ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("windows,expected", [
    (0.3, None),          # below the 1-window threshold
    (1.2, "missed"),      # >= 1
    (2.5, "hanging"),     # >= 2
    (4.3, "catastrophic"),  # >= 4
])
def test_severity_default_thresholds(windows, expected):
    assert cadence.severity(windows, thresholds=[1, 2, 4]) == expected


def test_severity_per_stage_override():
    # release_wait override [2,4,8]: 3.1 crosses only the first threshold (>=2, <4),
    # so it maps to the first label — "missed" — under the same index-based mapping
    # test_severity_default_thresholds pins. (An earlier draft expected "hanging",
    # mis-reading threshold[0] as the "hanging" band; corrected here.)
    assert cadence.severity(3.1, thresholds=[2, 4, 8]) == "missed"


# ── integration: windows only when cadence configured ───────────────────────
def test_no_cadence_configured_omits_window_fields():
    m = compute_pr_metrics(ForgeRecord.model_validate(neutral_record(
        merged_on=at(days=5),
        comments=[comment(1, "jane", at(days=1))],
        activity=[approval("jane", at(days=2)), state_change("MERGED", at(days=5))],
    )), cfg(cadence=None))
    assert m.queue_days is not None
    assert not hasattr(m, "queue_windows") or m.queue_windows is None
    assert not hasattr(m, "queue_severity") or m.queue_severity is None


def test_cadence_configured_emits_window_fields():
    m = compute_pr_metrics(ForgeRecord.model_validate(neutral_record(
        merged_on=at(days=5),
        comments=[comment(1, "jane", at(days=1))],
        activity=[approval("jane", at(days=2)), state_change("MERGED", at(days=5))],
    )), cfg(cadence=WK))
    assert m.queue_windows is not None
    assert m.ttm_windows is not None


# === SPEC GAPS ===
# cadence-detect confidence formula and the merge-window clustering algorithm are
# not pinned (spec gives illustrative confidence 0.87 / 0.12). Asserted only as
# >0.5 / <0.3 thresholds. Also: sprint / quarterly / N-item-batch detection is
# named but only weekly is exercised here — add cases once the algorithm is chosen.
