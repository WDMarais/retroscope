"""§7 Output / display + §9 structural principles.

Stats carry their METHOD as metadata (never a bare correlation number); anonymisation
is a read-time projection to stable-within-run codes; misinference flags ride alongside
the numbers. §9: data is structured (JSON-serialisable) at every process boundary,
operational noise never contaminates the data stream, and layers are stateless.

Display *rendering* (colours, plain text) is out of scope for these tests — it is the one
place unstructured output is allowed (§9), and asserting terminal formatting would pin
cosmetics. We assert the DATA contract the display layer consumes.
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import compute_pr_metrics
from retroscope import aggregate as agg, identity

from _builders import (neutral_record, comment, approval, push, state_change,
                       reviewer, diffstat, cfg, at)

pytestmark = pytest.mark.output_display


def rec(**over):
    return ForgeRecord.model_validate(neutral_record(**over))


def a_batch(config=None):
    config = config or cfg()
    # size grows with latency so size_vs_latency has genuine rank variance (a
    # constant size would make Spearman undefined → value None, not a real corr).
    records = [rec(state="MERGED", merged_on=at(hours=h),
                   reviewers=[reviewer("jane")],
                   diff=diffstat(lines_added=int(h), lines_removed=0),
                   comments=[comment(1, "jane", at(hours=h / 3))],
                   activity=[push("j.doe", at(0)), approval("jane", at(hours=h / 2)),
                             state_change("MERGED", at(hours=h))])
               for h in (10, 20, 30, 40, 400)]
    return agg.aggregate([compute_pr_metrics(r, config) for r in records], config)


# ── method metadata on stats ────────────────────────────────────────────────
def test_correlation_carries_method_and_n():
    a = a_batch()
    corr = a.correlations["size_vs_latency"]
    assert corr.method == "SPEARMAN"                 # not Pearson — named explicitly
    assert corr.n == 5
    assert -1.0 <= corr.value <= 1.0


# ── anonymisation is a read-time projection to stable-within-run codes ───────
def test_same_person_same_code_within_run():
    rows = [{"person": "Alice", "pr": 10}, {"person": "Alice", "pr": 23},
            {"person": "Bob", "pr": 10}]
    out = identity.anonymise(rows, cfg(), tier=1)
    alice_codes = {r["code"] for r in out if r.get("orig") == "Alice"}
    # Alice → one stable code across both PRs within the run
    assert len(alice_codes) == 1


def test_bot_codes_separate_namespace():
    rows = [{"person": "Alice", "is_bot": False},
            {"person": "ci[bot]", "is_bot": True}]
    out = identity.anonymise(rows, cfg(bots={"force_bot": ["ci[bot]"], "force_human": []}),
                             tier=1)
    bot_code = next(r["code"] for r in out if r.get("orig") == "ci[bot]")
    human_code = next(r["code"] for r in out if r.get("orig") == "Alice")
    assert bot_code.startswith("B")                  # B-namespace
    assert human_code.startswith("R")                # R-namespace, never mixed


# ── §9 structural: the aggregate is JSON-serialisable structured data ────────
def test_aggregate_is_json_serialisable():
    import json
    a = a_batch()
    payload = a.to_dict() if hasattr(a, "to_dict") else a.__dict__
    json.dumps(payload)                              # must not raise → no opaque objects in the data


def test_warnings_ride_alongside_numbers():
    a = a_batch()
    assert hasattr(a, "warnings")                    # §16 flags travel WITH the data, not to stderr
    assert isinstance(a.warnings, list)


# === SPEC GAPS ===
# Display rendering (colour, plain-text tables, pack-position printing) is deliberately
# untested — §9 makes it the one layer where unstructured output is legal, so asserting
# it would pin cosmetics. Only the structured DATA contract feeding the display is tested.
# anonymise() row schema (keys: person/orig/code/is_bot) is invented here; the real
# projection may operate on typed rows rather than dicts — flagged for architecture.
# The `correlations` key set (size_vs_latency, …) is asserted for one pair only; the full
# set of reported correlations is not enumerated in the spec.
