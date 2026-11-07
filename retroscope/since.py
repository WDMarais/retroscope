"""Narrowing a PR's raw resources to events at or after an instant T (§12a).

Skeleton: the contract is specified and tested; the behaviour is not built yet.
"""

from __future__ import annotations


def narrow(forge, resources, since):
    """The PR's raw resources (fetch.get's segmented record) narrowed to rows dated
    at or after `since`, a timezone-aware instant (datetime or ISO string): metadata
    whole, undated rows kept, diffstat whole or absent, marked `since: T`."""
    raise NotImplementedError("since.narrow (spec §12a) not implemented")
