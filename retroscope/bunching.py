"""Review bunching by weekday (§17): the `bunching` block of `run --bunching`.

Skeleton: the contract is specified and tested; the behaviour is not built yet.
"""

from __future__ import annotations


def length_band(length, config=None):
    """A comment length's neutral band (§17a): "sparse", "standard" or "verbose"."""
    raise NotImplementedError("bunching.length_band (spec §17a) not implemented")


def compute_bunching(records, window, config=None, forge="github"):
    """The bunching block (§17) over ForgeRecords: cohort PRs (created in `window`,
    a (from, to) pair of YYYY-MM-DD dates read in the project timezone) and
    pre-window PRs, whole or narrowed with `since`. `forge` marks readings that are
    approximate on that forge (17l)."""
    raise NotImplementedError("bunching.compute_bunching (spec §17) not implemented")
