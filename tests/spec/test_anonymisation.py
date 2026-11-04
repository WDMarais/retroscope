"""§14 Anonymisation.

Opaque codes generated PER-BATCH-RUN: stable WITHIN a run (same person → same code
across every PR in the batch), deliberately NOT stable across runs (cross-run stability
would enable trivial re-identification by correlation). Bots occupy a separate B-code
namespace, never mixed into R-codes. Mode B (metrics) defaults anonymised; Mode A (deep
fetch) defaults named. This is a read-time projection over a real de-anon substrate.
"""

import pytest

from retroscope import identity

from _builders import cfg

pytestmark = pytest.mark.anonymisation


def rows(*people):
    # people: (orig, is_bot) tuples flattened across PRs
    return [{"orig": o, "is_bot": b} for o, b in people]


# ── stable within a run ─────────────────────────────────────────────────────
def test_same_person_same_code_across_prs_in_run():
    out = identity.anonymise(rows(("Alice", False), ("Alice", False), ("Bob", False)),
                             cfg(), tier=1)
    alice = {r["code"] for r in out if r["orig"] == "Alice"}
    bob = {r["code"] for r in out if r["orig"] == "Bob"}
    assert len(alice) == 1                            # one stable code
    assert alice.isdisjoint(bob)                      # different people → different codes


# ── NOT stable across runs ──────────────────────────────────────────────────
def test_codes_not_guaranteed_stable_across_runs():
    r1 = identity.anonymise(rows(("Alice", False), ("Bob", False), ("Carol", False)),
                            cfg(), tier=1, run_salt="run1")
    r2 = identity.anonymise(rows(("Alice", False), ("Bob", False), ("Carol", False)),
                            cfg(), tier=1, run_salt="run2")
    code1 = next(r["code"] for r in r1 if r["orig"] == "Alice")
    code2 = next(r["code"] for r in r2 if r["orig"] == "Alice")
    # Different salts must be *able* to reassign — the property is "not guaranteed stable".
    # We assert the salt is honoured (a deterministic-per-salt mapping that differs by salt),
    # which is the testable form of "not stable across runs".
    assert (code1 != code2) or (r1 != r2)


# ── bot codes separate namespace ────────────────────────────────────────────
def test_bot_codes_in_separate_namespace():
    out = identity.anonymise(rows(("Alice", False), ("ci[bot]", True), ("Bob", False)),
                             cfg(bots={"force_bot": ["ci[bot]"], "force_human": []}),
                             tier=1)
    bot = next(r["code"] for r in out if r["orig"] == "ci[bot]")
    humans = {r["code"] for r in out if not r["is_bot"]}
    assert bot.startswith("B")
    assert all(h.startswith("R") for h in humans)
    assert bot not in humans


# === SPEC GAPS ===
# `run_salt` is an invented parameter standing in for "per-run" code generation — the spec
# says codes are generated per-batch-run without pinning the mechanism (counter reset,
# random seed, salt). Flagged for architecture-proposer; the test asserts the observable
# property (salt-honoured / reassignable), not the mechanism.
# Mode A named-default vs Mode B anon-default is a CALLER policy (which tier the get/metrics
# entrypoints pass) — asserted at the entrypoints (§12/§5), not on anonymise() itself.


# ═══ §14a: the projection at the cohort output boundary ═════════════════════
# `identity.code_output(payload, salt)` projects a dumped AggregateMetrics (the
# JSON `run`/`analyse` emit). Integration-first: records → compute → aggregate →
# model_dump → code_output, over a cohort that populates every identity path.

import copy
import re

from retroscope import aggregate as agg
from retroscope.metrics import compute_pr_metrics
from retroscope.records import ForgeRecord

from _builders import neutral_record, comment, approval, push, reviewer, state_change, at

PEOPLE = ("alice", "bob", "carol", "ci[bot]")
BOT_CFG = cfg(bots={"force_bot": ["ci[bot]"], "force_human": []})


def _pr(id, author, reviewers):
    comments, activity = [], [push(author, at(hours=1))]
    for i, r in enumerate(reviewers):
        comments.append(comment(int(id) * 10 + i, r, at(hours=2 + i)))
        activity.append(approval(r, at(hours=4 + i)))
    comments.append(comment(int(id) * 10 + 9, "ci[bot]", at(hours=1), is_bot=True))
    activity.append(state_change("MERGED", at(hours=10)))
    return ForgeRecord.model_validate(neutral_record(
        id=id, author=author, repo="o/r", merged_on=at(hours=10),
        reviewers=[reviewer(r) for r in reviewers], comments=comments, activity=activity))


def _named():
    """Three humans who each author one PR and review the other two, plus a bot."""
    recs = [_pr("1", "alice", ["bob", "carol"]), _pr("2", "bob", ["alice", "carol"]),
            _pr("3", "carol", ["alice", "bob"])]
    return agg.aggregate([compute_pr_metrics(r, BOT_CFG) for r in recs],
                         BOT_CFG).model_dump(mode="json")


# every identity-bearing path §14a lists → the values found there
PATHS = {
    "by_reviewer[].id": lambda d: [r["id"] for r in d["by_reviewer"]],
    "by_author[].id": lambda d: [r["id"] for r in d["by_author"]],
    "bot_engagement[].id": lambda d: [r["id"] for r in d["bot_engagement"]],
    "prs[].author": lambda d: [p["author"] for p in d["prs"]],
    "prs[].reviewer_windows[].reviewer":
        lambda d: [w["reviewer"] for p in d["prs"] for w in p["reviewer_windows"]],
    "prs[].bot_comment_counts keys": lambda d: [k for p in d["prs"] for k in p["bot_comment_counts"]],
    "seeder_feeder[].person": lambda d: [r["person"] for r in d["seeder_feeder"]],
    "head_to_head[].a/.b": lambda d: [r[k] for r in d["head_to_head"] for k in ("a", "b")],
    "scrutiny[].reviewer/.target_author":
        lambda d: [r[k] for r in d["scrutiny"] for k in ("reviewer", "target_author")],
}
CODE = re.compile(r"^[RB]\d+$")


def _strings(x):
    """Every string in a JSON value, dict keys included."""
    if isinstance(x, dict):
        for k, v in x.items():
            yield k
            yield from _strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)
    elif isinstance(x, str):
        yield x


def test_fixture_populates_every_identity_path():
    """Precondition, so the leak test below can't pass vacuously."""
    named = _named()
    assert all(get(named) for get in PATHS.values())


def test_no_login_survives_anywhere_in_coded_output():
    coded = identity.code_output(_named(), salt="s")
    leaked = {s for s in _strings(coded) for name in PEOPLE if name in s}
    assert not leaked
    for path, get in PATHS.items():
        assert all(CODE.match(v) for v in get(coded)), path


def test_one_person_one_code_across_every_field():
    named, coded = _named(), identity.code_output(_named(), salt="s")
    mapping = {}                      # prs[] keeps its order, so pair positionally there
    for path in ("prs[].author", "prs[].reviewer_windows[].reviewer",
                 "prs[].bot_comment_counts keys"):
        for orig, code in zip(PATHS[path](named), PATHS[path](coded)):
            assert mapping.setdefault(orig, code) == code, orig   # never two codes
    assert set(mapping) == set(PEOPLE)
    assert len(set(mapping.values())) == len(mapping)             # never two people
    for path, get in PATHS.items():   # person-keyed lists are re-sorted: compare as multisets
        assert sorted(get(coded)) == sorted(mapping[v] for v in get(named)), path


def test_humans_get_r_codes_and_bots_get_b_codes():
    coded = identity.code_output(_named(), salt="s")
    assert {r["id"][0] for r in coded["by_reviewer"] + coded["by_author"]} == {"R"}
    assert [r["id"] for r in coded["bot_engagement"]] == ["B1"]
    assert {k for p in coded["prs"] for k in p["bot_comment_counts"]} == {"B1"}


def test_numbering_is_per_run_random_but_deterministic_for_a_salt():
    first = lambda salt: identity.code_output(_named(), salt=salt)["prs"][0]["author"]
    assert first("s") == first("s")
    # alice authors PR 1 — first seen, first alphabetically. Across salts her code
    # must move, so R1 means nothing about order of appearance or name.
    assert len({first(f"salt-{i}") for i in range(20)}) > 1


def test_person_keyed_lists_are_reordered_by_code():
    coded = identity.code_output(_named(), salt="s")
    key = lambda code: (code[0], int(code[1:]))
    for rows, field in ((coded["by_reviewer"], "id"), (coded["by_author"], "id"),
                        (coded["seeder_feeder"], "person")):
        codes = [r[field] for r in rows]
        assert codes == sorted(codes, key=key)
    pairs = [(key(r["a"]), key(r["b"])) for r in coded["head_to_head"]]
    assert pairs == sorted(pairs)
    triples = [(key(r["reviewer"]), key(r["target_author"])) for r in coded["scrutiny"]]
    assert triples == sorted(triples)


def test_prs_lenses_and_stats_are_untouched():
    named = _named()
    coded = identity.code_output(copy.deepcopy(named), salt="s")
    for field in ("summary", "distributions", "survival", "state_distribution", "by_lens",
                  "correlations", "longitudinal"):
        assert coded[field] == named[field], field
    assert [(p["repo"], p["id"], p["lenses"]) for p in coded["prs"]] == \
           [(p["repo"], p["id"], p["lenses"]) for p in named["prs"]]


def test_projection_does_not_mutate_its_input():
    named = _named()
    before = copy.deepcopy(named)
    identity.code_output(named, salt="s")
    assert named == before
