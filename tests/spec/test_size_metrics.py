"""§2f Size metrics. Band classified by lines_changed (added+removed).

Default 6-band set (config-overridable; supersedes the code's ad-hoc _SIZE_BINS).
Band ≠ complexity (shape carries that). lines_added/removed/changed all reported.
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import size, compute_pr_metrics

from _builders import neutral_record, diffstat, cfg, DEFAULT_SIZE_BANDS, at

pytestmark = pytest.mark.size

BAND_XF = dict(reason="metrics.size.classify_band not implemented", strict=True)


@pytest.mark.parametrize("lines,expected", [
    (0, "trivial"), (50, "trivial"),           # ≤ 50 inclusive
    (51, "small"), (150, "small"),
    (151, "medium"), (300, "medium"),
    (301, "large"), (600, "large"),
    (601, "xl"), (1200, "xl"),
    (1201, "huge"), (40000, "huge"),           # unbounded final band
])
def test_default_bands_boundaries_inclusive(lines, expected):
    assert size.classify_band(lines, DEFAULT_SIZE_BANDS) == expected


def test_custom_bands():
    bands = [{"name": "small", "max": 100}, {"name": "medium", "max": 300},
             {"name": "large", "max": None}]
    assert size.classify_band(250, bands) == "medium"
    assert size.classify_band(450, bands) == "large"


def test_all_three_line_counts_reported_with_band():
    m = compute_pr_metrics(
        ForgeRecord.model_validate(neutral_record(
            diff=diffstat(lines_added=180, lines_removed=130))),
        cfg())
    assert m.lines_added == 180
    assert m.lines_removed == 130
    assert m.lines_changed == 310
    assert m.size_band == "large"                # 310 just over the 300 medium/large boundary


# === SPEC GAPS ===
# None. Bands and boundaries are fully pinned (§2f + decision 16).
