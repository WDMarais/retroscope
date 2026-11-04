"""§1 Record ingestion — the forge-neutral contract, from BOTH backends.

Integration-first: a raw forge payload → `backends.<forge>.to_record` → a
forge-neutral ForgeRecord (§1a). The load-bearing assertion the record exists
for is CROSS-FORGE EQUIVALENCE: the same PR expressed as GitHub or Bitbucket raw
must fall out as the *same* neutral record (modulo the forge-specific enrichment
block). Covers 1a shape, 1b activity vocabulary, 1c/§2h bot id, 1d canonical
person, 1e live-comment predicate, 1f snapshot/cohort, 1g reviewer provenance.

Both backends are implemented; these run for real (no xfail markers remain).
"""

import pytest

from retroscope.backends import github, bitbucket
from retroscope.records import ForgeRecord

from _builders import at, iso, T0

pytestmark = pytest.mark.record_ingestion


# ── raw forge payloads (illustrative fixtures; exact raw fields are the harness's
#    read of each API and are the thing the backend maps, not a frozen contract) ──
def raw_github(**over):
    """A raw GitHub PR payload subset a backend consumes."""
    base = {
        "number": 123,
        "user": {"login": "j.doe", "type": "User"},
        "state": "closed",
        "merged": True,
        "created_at": at(0),
        "merged_at": at(days=1),
        "title": "[18.0][FIX] sale_x: rounding", "base": {"ref": "18.0"},
        "requested_reviewers": [{"login": "jane", "type": "User"}],
        "additions": 80, "deletions": 15, "changed_files": 2,
        "files": [
            {"filename": "models/a.py", "additions": 50, "deletions": 10},
            {"filename": "views/b.py", "additions": 30, "deletions": 5},
        ],
        "reviews": [
            {"user": {"login": "jane", "type": "User"}, "state": "APPROVED",
             "submitted_at": at(hours=6)},
        ],
        "review_comments": [
            {"id": 1, "user": {"login": "jane", "type": "User"}, "body": "nit: rename",
             "created_at": at(hours=2), "updated_at": at(hours=2), "path": "models/a.py",
             "in_reply_to_id": None, "position": 13, "commit_id": "abc123"},
        ],
        "issue_comments": [],
        "timeline": [
            {"event": "committed", "actor": {"login": "j.doe"}, "created_at": at(0)},
            {"event": "ready_for_review", "created_at": at(0)},
        ],
    }
    base.update(over)
    return base


def raw_bitbucket(**over):
    """A raw Bitbucket PR payload subset a backend consumes (same underlying PR)."""
    base = {
        "id": 123,
        "author": {"display_name": "j.doe", "account_id": "j.doe", "type": "user"},
        "state": "MERGED",
        "created_on": at(0),
        "updated_on": at(days=2),
        "title": "[18.0][FIX] sale_x: rounding",
        "destination": {"branch": {"name": "18.0"}},
        "reviewers": [{"display_name": "Jane Doe", "account_id": "jane", "type": "user"}],
        "activity": [   # newest first, as the API sends it (§1i)
            {"update": {"state": "MERGED", "date": at(days=1),
                        "author": {"display_name": "j.doe", "account_id": "j.doe"},
                        "changes": {"status": {"old": "open", "new": "fulfilled"}}}},
            {"approval": {"date": at(hours=6),
                          "user": {"display_name": "Jane Doe", "account_id": "jane"}}},
            {"update": {"state": "OPEN", "date": at(0),
                        "author": {"display_name": "j.doe", "account_id": "j.doe"}}},
        ],
        "comments": [
            {"id": 1, "user": {"display_name": "Jane Doe", "account_id": "jane"},
             "content": {"raw": "nit: rename"}, "created_on": at(hours=2),
             "updated_on": at(hours=2), "inline": {"path": "models/a.py", "from": 45, "to": 49},
             "parent": None, "pending": False, "deleted": False},
        ],
        "diffstat": [
            {"new": {"path": "models/a.py"}, "lines_added": 50, "lines_removed": 10},
            {"new": {"path": "views/b.py"}, "lines_added": 30, "lines_removed": 5},
        ],
    }
    base.update(over)
    return base


# ── 1a. Forge-neutral core, produced by each backend ────────────────────────
def test_github_produces_neutral_core():
    rec = github.to_record(raw_github())
    assert rec.metadata.id == "123"
    assert rec.metadata.author.id == "j.doe"
    assert rec.metadata.state == "MERGED"          # normalised from GitHub closed+merged
    assert rec.metadata.created_on == at(0)
    assert rec.metadata.merged_on == at(days=1)
    assert [r.person.id for r in rec.metadata.reviewers] == ["jane"]


def test_bitbucket_produces_neutral_core():
    rec = bitbucket.to_record(raw_bitbucket())
    assert rec.metadata.id == "123"
    assert rec.metadata.author.id == "j.doe"
    assert rec.metadata.state == "MERGED"
    assert rec.metadata.created_on == at(0)
    assert rec.metadata.merged_on == at(days=1)


def test_diffstat_totals_present_both_backends():
    for rec in (github.to_record(raw_github()), bitbucket.to_record(raw_bitbucket())):
        assert rec.diffstat.totals.lines_added == 80
        assert rec.diffstat.totals.lines_removed == 15
        assert rec.diffstat.totals.lines_changed == 95
        assert rec.diffstat.totals.file_count == 2
        assert {f.path for f in rec.diffstat.files} == {"models/a.py", "views/b.py"}


def test_cross_forge_equivalence():
    """THE contract test: same PR, two forges, one neutral record (core equal)."""
    g = github.to_record(raw_github())
    b = bitbucket.to_record(raw_bitbucket())

    def core(rec):
        return {
            "id": rec.metadata.id,
            "author": rec.metadata.author.id,
            "state": rec.metadata.state,
            "created_on": rec.metadata.created_on,
            "merged_on": rec.metadata.merged_on,
            "lines_changed": rec.diffstat.totals.lines_changed,
            "file_count": rec.diffstat.totals.file_count,
            "comment_paths": sorted(c.path for c in rec.comments),
            "approval_actors": sorted(
                e.actor.id for e in rec.activity if e.type == "approval"),
        }

    assert core(g) == core(b)


def test_title_and_target_branch_neutral_across_forges():
    """§1a / §5a lens inputs: same PR, same title and target branch from either forge."""
    for rec in (github.to_record(raw_github()), bitbucket.to_record(raw_bitbucket())):
        assert rec.metadata.title == "[18.0][FIX] sale_x: rounding"
        assert rec.metadata.target_branch == "18.0"


def test_missing_title_and_target_branch_are_none():
    g = raw_github(); del g["title"], g["base"]
    b = raw_bitbucket(); del b["title"], b["destination"]
    for rec in (github.to_record(g), bitbucket.to_record(b)):
        assert rec.metadata.title is None and rec.metadata.target_branch is None
    # and the neutral record exposes the fields (not merely drops them)
    assert "title" in github.to_record(g).model_dump()["metadata"]


def test_inline_comment_neutral_fields_forge_agnostic():
    """Line range dropped in the neutral core (§1a); forge anchor lives in enrichment (§12)."""
    for rec in (github.to_record(raw_github()), bitbucket.to_record(raw_bitbucket())):
        c = rec.comments[0]
        assert c.is_inline is True
        assert c.path == "models/a.py"
        assert not hasattr(c, "from_line")  # absolute range is enrichment-only, not neutral


# ── 1b. Activity event vocabulary ───────────────────────────────────────────
def test_activity_normalised_to_neutral_vocabulary():
    rec = bitbucket.to_record(raw_bitbucket())
    types = [e.type for e in rec.activity]
    assert "approval" in types
    assert "state_change" in types
    for e in rec.activity:
        assert e.type in {"approval", "changes_requested", "state_change", "push"}
        assert hasattr(e.actor, "id") and hasattr(e.actor, "is_bot")
        assert e.timestamp is not None


def test_github_review_states_map_to_events():
    rec = github.to_record(raw_github(reviews=[
        {"user": {"login": "jane", "type": "User"}, "state": "CHANGES_REQUESTED",
         "submitted_at": at(hours=3)},
        {"user": {"login": "jane", "type": "User"}, "state": "APPROVED",
         "submitted_at": at(hours=6)},
    ]))
    kinds = [e.type for e in rec.activity if e.type in ("approval", "changes_requested")]
    assert kinds == ["changes_requested", "approval"]


def test_non_author_push_after_approval_flagged():
    rec = github.to_record(raw_github(timeline=[
        {"event": "ready_for_review", "created_at": at(0)},
        {"event": "reviewed", "state": "approved", "actor": {"login": "jane"},
         "created_at": at(hours=6)},
        {"event": "committed", "actor": {"login": "carol"}, "created_at": at(hours=8)},
    ]))
    pushes = [e for e in rec.activity if e.type == "push"]
    late = [e for e in pushes if e.actor.id == "carol"]
    assert late and late[0].non_author_push_after_approval is True


def test_approval_after_merge_flagged_not_dropped():
    """GitHub data-quality: approval timestamp after merge → flag, not silent drop (§1b/§2b)."""
    rec = github.to_record(raw_github(reviews=[
        {"user": {"login": "jane", "type": "User"}, "state": "APPROVED",
         "submitted_at": at(days=2)},  # after merged_at=at(days=1)
    ]))
    assert rec.metadata.approval_after_merge is True
    appr = [e for e in rec.activity if e.type == "approval"]
    assert appr and appr[0].timestamp == at(days=2)  # retained, surfaced


def test_merge_from_base_marked_on_push():
    rec = github.to_record(raw_github(timeline=[
        {"event": "ready_for_review", "created_at": at(0)},
        {"event": "committed", "actor": {"login": "j.doe"}, "created_at": at(hours=1),
         "is_merge_from_base": True},
    ]))
    pushes = [e for e in rec.activity if e.type == "push"]
    assert pushes and pushes[0].is_merge_from_base is True


# ── 1c / §2h. Bot identification at ingestion ───────────────────────────────
def test_github_bot_via_forge_type():
    rec = github.to_record(raw_github(review_comments=[
        {"id": 9, "user": {"login": "dependabot[bot]", "type": "Bot"}, "body": "bump",
         "created_at": at(hours=1), "updated_at": at(hours=1), "path": None,
         "in_reply_to_id": None},
    ]))
    assert rec.comments[0].author.is_bot is True
    assert rec.comments[0].is_bot is True


def test_bitbucket_pattern_no_false_positive():
    """'CI Runner' has no default bot pattern → human unless force-listed."""
    rec = bitbucket.to_record(raw_bitbucket(comments=[
        {"id": 2, "user": {"display_name": "CI Runner", "account_id": "u-ci"},
         "content": {"raw": "pipeline ok"}, "created_on": at(hours=1),
         "updated_on": at(hours=1), "inline": None, "parent": None,
         "pending": False, "deleted": False},
    ]))
    assert rec.comments[0].is_bot is False


def test_force_human_override_wins_over_forge_type():
    """type:Bot but on the force-human list → is_bot False (override wins all signals, §1c)."""
    rec = github.to_record(
        raw_github(user={"login": "deploy-bot-marais", "type": "Bot"}),
        # config passed at ingestion so is_bot is baked once (metrics never re-derives)
        config={"bots": {"force_human": ["deploy-bot-marais"], "force_bot": []}},
    )
    assert rec.metadata.author.is_bot is False


# ── 1d. One canonical person across spellings ───────────────────────────────
def test_one_canonical_person_across_spellings():
    """author bare-string, reviewer full name, comment display_name, activity display_name —
    all one identity, one code; no comments silently dropped (§1d, resolves R1)."""
    rec = bitbucket.to_record(raw_bitbucket(
        author={"display_name": "j.doe", "account_id": "u-jane"},   # author IS jane here
        reviewers=[{"display_name": "Jane Doe", "account_id": "u-jane"}],
        comments=[
            {"id": 1, "user": {"display_name": "jane", "account_id": "u-jane"},
             "content": {"raw": "x"}, "created_on": at(hours=2), "updated_on": at(hours=2),
             "inline": None, "parent": None, "pending": False, "deleted": False},
            {"id": 2, "user": {"display_name": "Jane D.", "account_id": "u-jane"},
             "content": {"raw": "y"}, "created_on": at(hours=3), "updated_on": at(hours=3),
             "inline": None, "parent": None, "pending": False, "deleted": False},
        ],
    ))
    ids = {rec.metadata.author.id,
           rec.metadata.reviewers[0].person.id,
           rec.comments[0].author.id,
           rec.comments[1].author.id}
    assert len(ids) == 1  # all resolve to the same canonical person


# ── 1e. One canonical live-comment predicate ────────────────────────────────
def test_deleted_early_comment_absent_everywhere():
    """A deleted earliest comment must not set first-review nor appear in counts (§1e, resolves R2).
    live iff not pending and not deleted — one predicate everywhere."""
    rec = bitbucket.to_record(raw_bitbucket(comments=[
        {"id": 1, "user": {"display_name": "Jane Doe", "account_id": "u-jane"},
         "content": {"raw": "retracted"}, "created_on": at(hours=1), "updated_on": at(hours=1),
         "inline": None, "parent": None, "pending": False, "deleted": True},   # deleted, earliest
        {"id": 2, "user": {"display_name": "Jane Doe", "account_id": "u-jane"},
         "content": {"raw": "real"}, "created_on": at(hours=2), "updated_on": at(hours=2),
         "inline": None, "parent": None, "pending": False, "deleted": False},
    ]))
    live = [c for c in rec.comments if not c.pending and not c.deleted]
    assert [c.id for c in live] == [2]  # deleted comment#1 excluded from the live set


# ── 1f. Snapshot + cohort membership ────────────────────────────────────────
def test_fetched_at_recorded_on_record():
    rec = github.to_record(raw_github(), fetched_at=at(days=39))
    assert rec.metadata.fetched_at == at(days=39)


def test_cohort_membership_keys_on_created_on_not_updated_on():
    """Membership is fixed at created_on; a late touch (updated_on) must not move it (§1f)."""
    from retroscope import discovery  # cohort gate lives with the streaming loader/discovery
    inside = raw_bitbucket(created_on=at(0), updated_on=at(days=120))  # touched long after
    member = discovery.in_cohort(bitbucket.to_record(inside),
                                 window_start=iso(T0), window_end=at(days=30))
    assert member is True  # created inside window; later update is irrelevant


# ── 1g. Reviewer provenance (auto/hand split precomputed) ───────────────────
def test_reviewer_provenance_auto_vs_hand():
    rec = bitbucket.to_record(raw_bitbucket(
        reviewers=[
            {"display_name": "Jane Doe", "account_id": "u-jane"},
            {"display_name": "Carol", "account_id": "u-carol"},
        ],
        activity=[      # reviewer adds are update rows' changes (§1i)
            {"update": {"state": "OPEN", "date": at(hours=1),
                        "author": {"display_name": "j.doe", "account_id": "j.doe"},
                        "changes": {"reviewers": {"added": [
                            {"display_name": "Carol", "account_id": "u-carol"}]}}}},
            {"update": {"state": "OPEN", "date": at(minutes=10),
                        "author": {"display_name": "Round Robin", "account_id": "u-rr",
                                   "type": "app_user"},
                        "changes": {"reviewers": {"added": [
                            {"display_name": "Jane Doe", "account_id": "u-jane"}]}}}},
            {"update": {"state": "OPEN", "date": at(0),
                        "author": {"display_name": "j.doe", "account_id": "j.doe"}}},
        ],
    ))
    prov = {r.person.id: (r.origin, r.selection) for r in rec.metadata.reviewers}
    assert prov["u-jane"] == ("round_robin", "auto")
    assert prov["u-carol"] == ("author_picked", "hand")


# === SPEC GAPS ===
# test_force_human_override_wins_over_forge_type / test_cohort_membership_*:
#   spec says is_bot and the cohort gate are resolved "at ingestion" but does not
#   pin HOW config reaches the backend (to_record(raw, config=...) vs a configured
#   backend instance). Harness assumes a `config=` kwarg on to_record and an
#   `in_cohort()` helper on discovery — flag both for architecture-proposer.
# GitHub draft history: §2c says GitHub falls back to created_on (no changes.draft);
#   no ingestion case asserts the ready_at fallback shape here — covered in
#   test_draft_exclusion.py where the behaviour bites.
