"""TOML config front-end: workspace-level defaults + per-repo overrides.

retroscope's behaviour functions take a plain dict, coerced once by
`config.load_config`. This module is the *file* door to that seam: it reads one or
more TOML files and deep-merges them (later files win) into that dict, so
`--config workspace.toml --config repo.toml` layers a per-repo override on top of
shared defaults. It adds NO new config surface — the merged dict is validated by
the same `Config` model, so every key a TOML sets is exactly a `Config` field
(`[bots] force_bot`, `[cadence] window_hours`, `epsilon_hours`, `size_bands`, …).
"""

from __future__ import annotations

import tomllib
from pathlib import Path


def deep_merge(base: dict, over: dict) -> dict:
    """Recursively merge `over` onto `base`; later wins.

    Nested tables (dicts) merge key-by-key, so a repo file can set `[cadence]
    window_hours` without discarding a workspace `[bots]` table. Every non-table
    value — scalars AND lists — is replaced wholesale by `over`'s value: a repo's
    `force_bot` list replaces the workspace list rather than silently unioning, so
    the effective bot set is always exactly what the most specific file states (no
    invisible inheritance). List a value in full to override it.
    """
    merged = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config_files(paths) -> dict:
    """Read + deep-merge TOML config files in order (later files win) → config dict.

    A missing path is a loud error, not a silent skip: the file was named
    explicitly on the command line, so a typo must fail here rather than run with
    defaults and quietly produce different numbers.
    """
    config: dict = {}
    for path in paths:
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(
                f"--config file not found: {path} "
                f"(named explicitly on the command line — check the path)")
        with p.open("rb") as fh:
            data = tomllib.load(fh)
        config = deep_merge(config, data)
    return config
