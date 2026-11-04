"""Size band classification (§2f). Fully pinned; no spec gaps.

Bands are ordered `(name, max)`; a value falls in the first band whose `max` it
does not exceed (boundaries INCLUSIVE). The final band carries `max=None`
(unbounded). Bands may be plain dicts (harness) or `SizeBand` models (config).
"""

from __future__ import annotations

from retroscope.config import DEFAULT_SIZE_BANDS


def _name_max(band):
    if isinstance(band, dict):
        return band["name"], band.get("max")
    return band.name, band.max


def classify_band(lines_changed, bands=None) -> str:
    bands = bands if bands is not None else DEFAULT_SIZE_BANDS
    last_name = None
    for band in bands:
        name, mx = _name_max(band)
        last_name = name
        if mx is None or lines_changed <= mx:
            return name
    return last_name  # defensive: no unbounded band configured
