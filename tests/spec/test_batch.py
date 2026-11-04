"""§11 Batch command.

Fetch + metrics across many PRs with a PER-PR partial-failure model: each PR is fetched
and saved independently; a failure leaves that record absent and lands in `failed[]`, the
rest still save. `retry_failed` reruns ONLY the failed set — never the whole batch.
Idempotent: an already-saved PR is skipped unless force_refresh. Mixed states all included.

`fetcher`/`store` are injected fakes here so the failure contract is testable without a
live forge (flagged in the skeleton for architecture-proposer).
"""

import pytest

from retroscope import batch

pytestmark = pytest.mark.batch


class FakeStore:
    def __init__(self, existing=()):
        self.saved = {pid: {"id": pid, "state": "MERGED"} for pid in existing}

    def has(self, pid):
        return pid in self.saved

    def get(self, pid):
        return self.saved[pid]

    def save(self, pid, record):
        self.saved[pid] = record


def make_fetcher(fail_on=(), record_for=None):
    calls = []

    def fetch(ref, config):
        calls.append(ref)
        if ref in fail_on:
            raise TimeoutError(f"network timeout on {ref}")
        return (record_for or (lambda r: {"id": r, "state": "MERGED"}))(ref)

    fetch.calls = calls
    return fetch


# ── partial failure: rest still save ────────────────────────────────────────
def test_one_failure_does_not_sink_the_batch():
    refs = [str(n) for n in range(50)]
    fetcher = make_fetcher(fail_on={"23"})
    store = FakeStore()
    out = batch.run(refs, config={}, fetcher=fetcher, store=store)
    assert out.completed == 49
    assert out.failed == ["23"]
    assert len(out.records) == 49
    assert "23" not in store.saved                   # the failed record is ABSENT, not partial


# ── retry reruns only the failed set ────────────────────────────────────────
def test_retry_failed_only_refetches_failures():
    refs = [str(n) for n in range(5)]
    first = batch.run(refs, config={}, fetcher=make_fetcher(fail_on={"3"}),
                      store=FakeStore())
    healed = make_fetcher(fail_on=set())             # network recovered
    out = batch.retry_failed(first, config={}, fetcher=healed, store=FakeStore())
    assert healed.calls == ["3"]                     # ONLY the previously-failed ref
    assert out.completed == 5 or out.failed == []


# ── idempotent per-PR ───────────────────────────────────────────────────────
def test_already_saved_pr_skipped_unless_force():
    fetcher = make_fetcher()
    batch.run(["10"], config={}, fetcher=fetcher, store=FakeStore(existing={"10"}))
    assert fetcher.calls == []                        # PR 10 already saved → not re-fetched


def test_force_refresh_refetches_saved():
    fetcher = make_fetcher()
    batch.run(["10"], config={}, fetcher=fetcher, store=FakeStore(existing={"10"}),
              force_refresh=True)
    assert fetcher.calls == ["10"]                    # force_refresh overrides the skip


# ── mixed states all included ───────────────────────────────────────────────
def test_mixed_states_all_included():
    states = {"1": "OPEN", "2": "MERGED", "3": "DECLINED"}
    fetcher = make_fetcher(record_for=lambda r: {"id": r, "state": states[r]})
    out = batch.run(list(states), config={}, fetcher=fetcher, store=FakeStore())
    got = {r["state"] for r in out.records}
    assert got == {"OPEN", "MERGED", "DECLINED"}      # whole-population default


# === SPEC GAPS ===
# The fetcher/store INTERFACE (has/get/save methods, fetch(ref, config) signature) is
# invented by this harness — the spec pins the partial-failure BEHAVIOUR, not the seams.
# Flagged so architecture-proposer settles the persistence/transport boundary.
# retry_failed's store arg here is a fresh FakeStore; whether retry reuses the original
# store or is handed a new one is unsettled — asserted loosely (completed==5 OR failed==[]).
