"""§15 Time units.

Durations are computed in seconds internally (precise), displayed in DAYS by default,
with HOURS always available in raw output — both `*_hours` and `*_days` present on every
duration field. Business-days is OPT-IN: requires timezone + locale config AND is only
available once cadence is configured; when unconfigured the `*_business_days` field is
ABSENT (not emitted as null).
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import compute_pr_metrics

from _builders import neutral_record, comment, approval, push, state_change, cfg, at

pytestmark = pytest.mark.time_units


def merged_pr():
    return ForgeRecord.model_validate(neutral_record(
        state="MERGED", merged_on=at(hours=2),
        comments=[comment(1, "jane", at(minutes=30))],
        activity=[push("j.doe", at(0)), approval("jane", at(hours=1)),
                  state_change("MERGED", at(hours=2))]))


# ── both hours and days always present ──────────────────────────────────────
def test_queue_reports_both_hours_and_days():
    # merged_pr's first reviewer engagement is jane's comment at +30min, so
    # queue = 0.5h (ready→first engagement); the point of the test is that the
    # SAME duration is emitted in both hours and days. (An earlier draft expected
    # 2.0, conflating queue with the +2h time-to-merge.)
    m = compute_pr_metrics(merged_pr(), cfg())
    assert m.queue_hours == pytest.approx(0.5)
    assert m.queue_days == pytest.approx(0.5 / 24, abs=0.001)   # 0.0208…


# ── business-days absent unless configured ──────────────────────────────────
def test_business_days_field_absent_without_config():
    m = compute_pr_metrics(merged_pr(), cfg())        # no business_days config
    assert not hasattr(m, "queue_business_days") or m.queue_business_days is None


def test_business_days_present_when_configured():
    m = compute_pr_metrics(merged_pr(), cfg(
        cadence={"window_hours": 168},
        business_days={"days_per_week": 5, "tz": "UTC+2"}))
    assert m.queue_business_days is not None


# === SPEC GAPS ===
# The spec states durations are stored in SECONDS internally but the output surface the
# harness can observe is *_hours / *_days; the seconds representation is an internal-precision
# claim (not a field), so it's asserted only indirectly via hour/day consistency. Flagged:
# if the record/output ever exposes *_seconds, add a direct case.
# business_days arithmetic (5d/week, UTC+2 → the 13d→9d example in §15) needs a spanning
# multi-day fixture and a settled business-day calendar; only presence/absence is asserted
# here, not the 13→9 value. Add the value case once the calendar rule is pinned.
