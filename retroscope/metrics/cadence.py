"""Release cadence detection + age-per-stage windows — P8, last per-PR layer (§2g).

BUILD-STATUS: NET-NEW (all of §2g). Three pure functions plus an integration hook:

  detect(records)            one-shot clustering of merged_at → CadenceDetection
  windows_elapsed(h, cad)    a latency duration expressed in release windows
  severity(windows, thr)     a window count mapped to a severity label

`detect` is a *command*, not part of every metrics run — aggregation spans months.
The age-per-stage `*_windows` fields appear on `PRMetrics` only once a cadence is
configured; the raw `*_days` are always present regardless (§2e/§2g).
"""

from __future__ import annotations

from collections import Counter

from retroscope import timeutil
from retroscope.records import CadenceDetection

__all__ = ["detect", "windows_elapsed", "severity"]

# Monday-first weekday names, indexed by datetime.weekday() (Mon=0 … Sun=6).
_WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                  "Saturday", "Sunday"]

# A weekday must own more than this share of merges to read as a weekly cadence.
# SPEC GAP (§2g): the clustering algorithm + confidence formula are illustrative
# only (spec shows 0.87 / 0.12). We take confidence = dominant-weekday share and
# call it weekly above 0.5; sprint / quarterly / N-item detection is named in the
# spec but not yet exercised — layer on when the algorithm is chosen.
_WEEKLY_THRESHOLD = 0.5

# Severity labels in ascending order, aligned to the threshold triple (§2g).
_SEVERITY_LABELS = ["missed", "hanging", "catastrophic"]


def detect(records) -> CadenceDetection:
    """Cluster the cohort's `merged_on` timestamps by weekday. A single weekday
    owning a majority of merges reads as a weekly cadence anchored on that day;
    an even spread flags `none_detected` for the analyst to configure by hand."""
    merged = [
        timeutil.parse(r.metadata.merged_on)
        for r in records
        if r.metadata.merged_on
    ]
    if not merged:
        return CadenceDetection(pattern="none_detected", confidence=0.0)

    counts = Counter(dt.weekday() for dt in merged)
    dom_day, dom_count = counts.most_common(1)[0]
    confidence = dom_count / len(merged)

    if confidence > _WEEKLY_THRESHOLD:
        return CadenceDetection(
            type="weekly",
            window_day=_WEEKDAY_NAMES[dom_day],
            window_duration_hours=24.0,
            confidence=confidence,
        )
    return CadenceDetection(pattern="none_detected", confidence=confidence)


def windows_elapsed(hours, cadence):
    """A duration (hours) expressed as release windows elapsed. `cadence` carries
    `window_hours` (168 for a weekly cycle); returns None when either is absent."""
    if hours is None or not cadence:
        return None
    window_hours = (
        cadence.get("window_hours") if isinstance(cadence, dict)
        else getattr(cadence, "window_hours", None))
    if not window_hours:
        return None
    return hours / window_hours


def severity(windows, thresholds):
    """Map a window count to the highest severity label whose threshold it reaches.
    `thresholds` is an ascending triple (default [1, 2, 4] → missed/hanging/
    catastrophic); None below the first threshold. Per-stage overrides just pass a
    different triple (§2g)."""
    if windows is None or not thresholds:
        return None
    label = None
    for threshold, name in zip(thresholds, _SEVERITY_LABELS):
        if windows >= threshold:
            label = name
    return label
