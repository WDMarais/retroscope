"""Configuration surface — a validated Pydantic model over documented defaults.

The harness passes config to behaviour functions as a plain dict; every public
entrypoint coerces it once via `load_config` (dict → `Config`) and passes the
model inward (ARCHITECTURE.md: "single `Config.model_validate(dict)` at the
boundary"). `default_config()` returns the documented spec defaults.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Default 6-band size taxonomy (§2f); mirrored in tests/spec/_builders.py.
DEFAULT_SIZE_BANDS = [
    {"name": "trivial", "max": 50},
    {"name": "small", "max": 150},
    {"name": "medium", "max": 300},
    {"name": "large", "max": 600},
    {"name": "xl", "max": 1200},
    {"name": "huge", "max": None},
]


class SizeBand(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    max: int | None = None


class Bots(BaseModel):
    model_config = ConfigDict(extra="ignore")
    force_bot: list[str] = Field(default_factory=list)
    force_human: list[str] = Field(default_factory=list)


class LensRule(BaseModel):
    """One §5a rule: every condition set must hold (AND); none set matches all.

    Conditions describe the WORK, never how review went — so extra="forbid" makes
    forge labels, shape, latencies (and typos) config errors, not silent no-ops."""
    model_config = ConfigDict(extra="forbid")
    label: str
    title: str | None = None              # regex, search semantics, case-sensitive
    target_branch: str | None = None      # regex, search semantics
    repo: str | None = None               # regex over "owner/name"
    size_band: list[str] | None = None    # any of these §2f band names
    author_is_bot: bool | None = None

    @field_validator("title", "target_branch", "repo")
    @classmethod
    def _compiles(cls, pattern):
        if pattern is not None:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"invalid regex {pattern!r}: {exc}") from exc
        return pattern


class Lens(BaseModel):
    """§5a: ordered `rules` (first match wins) XOR a `value` field used as the label."""
    model_config = ConfigDict(extra="forbid")
    rules: list[LensRule] | None = None
    value: Literal["target_branch", "size_band", "repo"] | None = None
    default: str = "other"

    @model_validator(mode="after")
    def _exactly_one_source(self):
        if (self.rules is None) == (self.value is None):
            raise ValueError("a lens needs exactly one of `rules` or `value`")
        return self


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
            "sunday")

_OFFSET = re.compile(r"^(?:UTC)?([+-])(\d{1,2})(?::?(\d{2}))?$")


def _weekday_key(value):
    """A weekday spelling ("thu", "Thurs", "Thursday") as its 3-letter key ("thu")."""
    word = str(value).strip().lower()
    for day in WEEKDAYS:
        if len(word) >= 3 and day.startswith(word):
            return day[:3]
    raise ValueError(f"release_day {value!r} is not a weekday; use one of "
                     + ", ".join(WEEKDAYS))


def _timezone_name(value):
    """An IANA zone name as given, "UTC", or a fixed offset as "UTC+HH:MM" (§17c).

    Abbreviations (SAST, CET, PST) are refused even where the tz database happens to
    carry them: they are ambiguous or carry their own DST rules."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    text = str(value).strip()
    if text == "UTC":
        return text
    m = _OFFSET.match(text)
    if m:
        sign, hh, mm = m.group(1), int(m.group(2)), int(m.group(3) or 0)
        if hh > 14 or mm > 59:
            raise ValueError(f"timezone {value!r}: offset out of range")
        return f"UTC{sign}{hh:02d}:{mm:02d}"
    if "/" in text:
        try:
            ZoneInfo(text)
            return text
        except (ZoneInfoNotFoundError, ValueError):
            pass
    raise ValueError(f"timezone {value!r} is not an IANA zone name (e.g. "
                     "Africa/Johannesburg) or a UTC offset (e.g. UTC+02:00)")


class LengthBands(BaseModel):
    """§17a comment-length bands: sparse below, verbose above, standard between
    (both thresholds inclusive in standard)."""
    model_config = ConfigDict(extra="ignore")
    sparse_below: int = 50
    verbose_above: int = 5000

    @model_validator(mode="after")
    def _ordered(self):
        if self.sparse_below > self.verbose_above:
            raise ValueError(f"length_bands: sparse_below ({self.sparse_below}) is above "
                             f"verbose_above ({self.verbose_above})")
        return self


class Bunching(BaseModel):
    """§17 thresholds."""
    model_config = ConfigDict(extra="ignore")
    length_bands: LengthBands = Field(default_factory=LengthBands)
    follow_through_days: int = 14                     # 17h
    seen_within_days: list[int] = Field(default_factory=lambda: [1, 3])  # 17k
    long_open_days: int = 30                          # 17e long_open


class Config(BaseModel):
    model_config = ConfigDict(extra="ignore")
    required_approvals: int = 1                       # §2a K
    size_bands: list[SizeBand] = Field(
        default_factory=lambda: [SizeBand(**b) for b in DEFAULT_SIZE_BANDS])
    stall_hours: int = 48                             # §3
    exclude_weekends: bool = False                    # §2d off by default
    # (start, end) off-window when enabled; day+time strings ("SAT 00:00","MON 00:00")
    # or the hour-tuple placeholder (0, 0) — schema unresolved, see §2d SPEC GAP.
    weekend_window: tuple = (0, 0)
    bots: Bots = Field(default_factory=Bots)          # §2h
    cadence: dict | None = None                       # §2g not configured by default
    epsilon_hours: float = 1.0                        # §6 head-to-head draw band
    business_days: dict | None = None                 # §15 opt-in
    lenses: dict[str, Lens] = Field(default_factory=dict)  # §5a analysis-time grouping
    # §17b/17c describe the project, so they sit top level; None = not configured
    release_day: str | None = None                    # 3-letter key, e.g. "thu"
    timezone: str | None = None                       # IANA name or "UTC+HH:MM"
    bunching: Bunching = Field(default_factory=Bunching)

    @field_validator("release_day", mode="before")
    @classmethod
    def _release_day(cls, value):
        return None if value is None else _weekday_key(value)

    @field_validator("timezone", mode="before")
    @classmethod
    def _timezone(cls, value):
        return None if value is None else _timezone_name(value)


def default_config() -> Config:
    return Config()


def load_config(config) -> Config:
    """Coerce a dict (or an already-built Config) to a validated Config."""
    if isinstance(config, Config):
        return config
    if config is None:
        return Config()
    return Config.model_validate(config)
