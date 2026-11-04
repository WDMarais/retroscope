"""Batch command — fetch + metrics across many PRs (§11).

Per-PR partial-failure model: each PR is fetched and saved INDEPENDENTLY. A failure
leaves that record absent (never a half-written record); `retry_failed` reruns only
the failed set, never the full batch. Idempotent: an already-saved PR is skipped
unless force_refresh. Mixed states (OPEN/MERGED/DECLINED) all included (whole-
population default).

`fetcher` and `store` are injected here (harness convenience) so the partial-failure
contract is testable without a live forge — flagged for architecture-proposer.
`fetcher(ref, config)` returns a record or raises; `store` has `has/get/save`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BatchResult:
    """Outcome of a batch run.

    completed -- refs that ended saved (freshly fetched or already-present).
    failed    -- refs whose fetch raised; their record is ABSENT from the store.
    records   -- the record for every completed ref (whole-population, all states).
    """
    completed: int = 0
    failed: list = field(default_factory=list)
    records: list = field(default_factory=list)


def run(pr_refs, config, fetcher, store, force_refresh=False):
    """Fetch+save each ref independently → BatchResult.

    A fetcher exception for one ref records it in `failed` and moves on; the rest
    still save. An already-saved ref is reused without re-fetching unless
    force_refresh forces a refresh.
    """
    result = BatchResult()
    for ref in pr_refs:
        # idempotent: a saved ref is reused as-is, not re-fetched (force_refresh
        # overrides the skip). It still counts as completed and is included.
        if store.has(ref) and not force_refresh:
            result.records.append(store.get(ref))
            result.completed += 1
            continue

        try:
            record = fetcher(ref, config)
        except Exception:  # per-PR isolation: one failure never sinks the batch
            result.failed.append(ref)  # absent, not partial — nothing saved
            continue

        store.save(ref, record)
        result.records.append(record)
        result.completed += 1
    return result


def retry_failed(prior_result, config, fetcher, store):
    """Re-run only prior_result.failed; merge into the prior completed set (§11).

    Never touches the refs that already succeeded — only the previously-failed
    ones are re-fetched.
    """
    retry = run(prior_result.failed, config, fetcher, store)
    return BatchResult(
        completed=prior_result.completed + retry.completed,
        failed=list(retry.failed),
        records=prior_result.records + retry.records)
