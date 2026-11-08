"""Review bunching by weekday (§17): the `bunching` block of `run --bunching`.

`compute_bunching` folds records one at a time into two sections, `human` and
`bot_prs` (by the PR author's baked `is_bot`), keeping per-section accumulators
only, never the records (memory constraint). Cohort = created in the window, read
in the project timezone, and not narrowed (§12a); every other record contributes
its in-window events only.
"""

from __future__ import annotations

from retroscope.config import load_config

from retroscope.bunching import calendar
from retroscope.bunching.events import pr_events
from retroscope.bunching.sections import Section
from retroscope.bunching.sections import length_band as _length_band


def length_band(length, config=None):
    """A comment length's neutral band (§17a): "sparse", "standard" or "verbose"."""
    return _length_band(length, load_config(config))


def compute_bunching(records, window, config=None, forge="github", pre_window_skipped=0):
    """The bunching block (§17) over ForgeRecords: cohort PRs (created in `window`,
    a (from, to) pair of YYYY-MM-DD dates read in the project timezone) and
    pre-window PRs, whole or narrowed with `since`. `forge` marks readings that are
    approximate on that forge (17l); `pre_window_skipped` counts pre-window PRs the
    runner could not fetch."""
    config = load_config(config)
    zone = calendar.tz(config)
    sections = {"human": Section(bot=False), "bot_prs": Section(bot=True)}
    repos = set()
    for record in records:
        ev = pr_events(record, config, window, zone)
        repos.add(ev.pr_key[0])
        sections[ev.section].add(ev)

    pooled = len(repos) > 1

    def pr_id(key):
        repo, number = key
        return f"{repo}#{number}" if pooled and repo else str(number)

    occurrences = calendar.occurrences(window)
    return {
        "window": {"from": window[0], "to": window[1],
                   "weekday_occurrences": occurrences},
        "timezone": config.timezone or "UTC",
        "timezone_source": "config" if config.timezone else "default",
        "release_day": config.release_day,
        "release_day_source": "config" if config.release_day else "none",
        "pre_window_skipped": pre_window_skipped,
        "follow_through_approximate": forge == "bitbucket",
        **{name: s.finish(config, occurrences, pr_id) for name, s in sections.items()},
    }
