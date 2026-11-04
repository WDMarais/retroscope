"""§13 PR discovery (`find`).

Locate PRs across configured repos by ticket slug via branch-naming convention.
Finder-strategy is a named extension point, not implemented. No matches → []
(not an error). Results across repos are unordered unless a sort is requested.
"""

import pytest

from retroscope import discovery

pytestmark = pytest.mark.find


def cfg_repos(*repos):
    return {"repos": list(repos)}


class FakeScanner:
    """Injected repo-scanner double (the discovery I/O seam, per addendum R3).

    Indexes {repo: {slug: [pr_id, ...]}}; `find_prs` resolves a repo+slug to its PR
    ids, mirroring what a real branch-convention scanner would return without a live
    forge — the same injected-double pattern as batch's fetcher/store.
    """
    def __init__(self, index):
        self._index = index

    def find_prs(self, repo, slug, strategy):
        return self._index.get(repo, {}).get(slug, [])


# ── basic find ──────────────────────────────────────────────────────────────
def test_find_returns_repo_pr_pairs():
    scanner = FakeScanner({"foo": {"feat-102": [12]}, "bar": {"feat-102": [34]}})
    out = discovery.find("feat-102", cfg_repos("foo", "bar"),
                         strategy="branch_convention", scanner=scanner)
    assert {(r["repo"], r["pr_id"]) for r in out} == {("foo", 12), ("bar", 34)}


# ── no matches is empty, not an error ───────────────────────────────────────
def test_no_matches_returns_empty_list():
    scanner = FakeScanner({})                         # nothing indexed
    out = discovery.find("feat-999", cfg_repos("foo", "bar"), scanner=scanner)
    assert out == []                                  # not an exception


# === SPEC GAPS ===
# Unrecognised/unimplemented strategy (e.g. "title_match"): the spec names the
# finder-strategy extension point as "not implemented" but does NOT
# pin what an unknown strategy DOES — reject (ValueError), silently ignore, or raise
# NotImplementedError. Deliberately NOT asserted: any rejection test would be
# indistinguishable from the skeleton's own NotImplementedError (a false green). Pin
# the behaviour in the spec before writing the case.
# The (foo,12)/(bar,34) expected pairs assume a fixture forge the harness cannot supply
# without a live/mocked transport — this test will need an injected repo-scanner double at
# architecture time (discovery.find currently takes only slug/config/strategy). Flagged.
# Sort behaviour ("unordered unless --sort") is named but not exercised — add once the
# sort param exists on find().
