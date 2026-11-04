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


def default_config() -> Config:
    return Config()


def load_config(config) -> Config:
    """Coerce a dict (or an already-built Config) to a validated Config."""
    if isinstance(config, Config):
        return config
    if config is None:
        return Config()
    return Config.model_validate(config)
