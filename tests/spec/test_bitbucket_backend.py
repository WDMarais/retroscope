"""§1i Bitbucket readings: the backend reads the API's own payload shapes.

Fixtures follow the shapes of the public Bitbucket Cloud API (`/pullrequests/{id}`,
`/activity`, `/comments`, `/diffstat`, `/commits`) with invented people and hashes.
The activity feed arrives newest first, as the API sends it, so every test also
checks the backend never leans on feed order.
"""

import pytest

from retroscope import timeutil
from retroscope.backends import bitbucket
from retroscope.metrics import pushes

from _builders import at

pytestmark = pytest.mark.bitbucket


def acct(name, type="user"):
    return {"display_name": name.title(), "account_id": f"id-{name}", "type": type,
            "nickname": name}


AUTHOR, MAINT, REV1, REV2 = acct("author"), acct("maint"), acct("rev1"), acct("rev2")
BOT = acct("roundrobin", type="app_user")


def upd(ts, by, head, state="OPEN", draft=False, changes=None):
    return {"update": {"state": state, "draft": draft, "author": by, "date": ts,
                       "changes": changes or {}, "reason": "",
                       "source": {"branch": {"name": "feature"},
                                  "commit": {"hash": head, "type": "commit"}},
                       "destination": {"branch": {"name": "main"},
                                       "commit": {"hash": "base0", "type": "commit"}}}}


def added(*accounts):
    return {"reviewers": {"added": list(accounts)}}


def removed(*accounts):
    return {"reviewers": {"removed": list(accounts)}}


def status(new):
    return {"status": {"old": "open", "new": new}}


def approval(ts, user):
    return {"approval": {"date": ts, "user": user}}


def commit(sha, parents=1, author=AUTHOR, raw=None):
    c = {"hash": sha, "date": at(0), "message": "m",
         "parents": [{"hash": f"p{i}-{sha}"} for i in range(parents)],
         "author": {"raw": raw or f"{author['display_name']} <x@example.com>"}}
    if author is not None:
        c["author"]["user"] = author
    return c


def raw(activity, state="OPEN", draft=False, commits=None, reviewers=None, **over):
    """A PR object with the four lists spread on top; `activity` given oldest first
    is handed to the backend newest first, as the API sends it."""
    base = {"id": 7, "title": "Add tunnelling", "description": "d", "state": state,
            "draft": draft, "author": AUTHOR, "created_on": at(0), "updated_on": at(days=3),
            "destination": {"branch": {"name": "main"},
                            "repository": {"full_name": "acme/widgets"}},
            "source": {"branch": {"name": "feature"}},
            "merge_commit": None, "closed_by": None,
            "reviewers": reviewers or [],
            "activity": list(reversed(activity)), "comments": [], "diffstat": [],
            "commits": commits if commits is not None else []}
    base.update(over)
    return base


def events(rec, kind):
    return [e for e in rec.activity if e.type == kind]


# ── state and state changes ──────────────────────────────────────────────────
def test_only_a_status_change_emits_a_state_change():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        upd(at(1), AUTHOR, "h1", changes={"title": {"old": "a", "new": "b"}}),
        upd(at(2), AUTHOR, "h1"),
        upd(at(4), MAINT, "h1", state="MERGED", changes=status("fulfilled")),
    ], state="MERGED"))
    changes = events(rec, "state_change")
    assert [(e.from_state, e.to_state, e.actor.id, e.timestamp) for e in changes] == [
        ("OPEN", "MERGED", "id-maint", at(4))]
    assert rec.metadata.merged_on == at(4)
    assert rec.metadata.state == "MERGED"


def test_merged_on_falls_back_to_the_first_merged_row():
    rec = bitbucket.to_record(raw([upd(at(0), AUTHOR, "h1"),
                                   upd(at(5), MAINT, "h1", state="MERGED")],
                                  state="MERGED"))
    assert rec.metadata.merged_on == at(5)


def test_rejected_by_reads_the_closer_off_the_status_row():
    by_bot = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        upd(at(3), BOT, "h1", state="DECLINED", changes=status("rejected")),
    ], state="DECLINED"))
    assert [(e.to_state, e.actor.id) for e in events(by_bot, "state_change")] == [
        ("DECLINED", "id-roundrobin")]
    assert pushes.rejected_by(by_bot) == "bot"

    by_person = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        upd(at(3), MAINT, "h1", state="DECLINED", changes=status("rejected")),
    ], state="DECLINED"))
    assert pushes.rejected_by(by_person) == "person"


def test_superseded_reads_as_declined():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        upd(at(3), AUTHOR, "h1", state="SUPERSEDED", changes=status("superseded")),
    ], state="SUPERSEDED"))
    assert rec.metadata.state == "DECLINED"
    assert [e.to_state for e in events(rec, "state_change")] == ["DECLINED"]


def test_open_with_draft_flag_is_draft():
    rec = bitbucket.to_record(raw([upd(at(0), AUTHOR, "h1", draft=True)], draft=True))
    assert rec.metadata.state == "DRAFT"


def test_draft_toggles_emit_transitions():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1", draft=True),
        upd(at(5), AUTHOR, "h1", changes={"draft": {"old": True, "new": False}}),
        upd(at(9), AUTHOR, "h1", draft=True, changes={"draft": {"old": False, "new": True}}),
        upd(at(12), AUTHOR, "h1", changes={"draft": {"old": True, "new": False}}),
    ]))
    assert [(e.from_state, e.to_state, e.timestamp) for e in events(rec, "state_change")] == [
        ("DRAFT", "OPEN", at(5)), ("OPEN", "DRAFT", at(9)), ("DRAFT", "OPEN", at(12))]
    assert timeutil.ready_at(rec) == at(12)
    assert timeutil.draft_intervals(rec) == [(at(0), at(5)), (at(9), at(12))]


# ── approvals ────────────────────────────────────────────────────────────────
def test_approvals_and_change_requests():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        {"changes_requested": {"date": at(2), "user": REV1}},
        approval(at(6), REV1),
        upd(at(8), MAINT, "h1", state="MERGED", changes=status("fulfilled")),
        approval(at(9), REV2),
    ], state="MERGED"))
    assert [(e.actor.id, e.timestamp) for e in events(rec, "changes_requested")] == [
        ("id-rev1", at(2))]
    assert sorted((e.actor.id, e.timestamp) for e in events(rec, "approval")) == [
        ("id-rev1", at(6)), ("id-rev2", at(9))]
    assert rec.metadata.approval_after_merge is True


# ── pushes ───────────────────────────────────────────────────────────────────
SPEC_ROWS = [
    upd(at(0), AUTHOR, "h1"),
    upd(at(0), AUTHOR, "h1", changes=added(REV1, REV2)),
    upd(at(1), AUTHOR, "h1", changes={"title": {"old": "a", "new": "b"}}),
    upd(at(2), AUTHOR, "h2"),
    upd(at(3), MAINT, "h3"),
    upd(at(4), MAINT, "h3", state="MERGED", changes=status("fulfilled")),
]


def _pushes(rec):
    return [(e.actor.id, e.timestamp) for e in events(rec, "push")]


def test_a_head_change_is_a_push_by_the_rows_author():
    rec = bitbucket.to_record(raw(SPEC_ROWS, state="MERGED",
                                  commits=[commit("h3"), commit("h2"), commit("h1")]))
    assert _pushes(rec) == [("id-author", at(0)), ("id-author", at(2)), ("id-maint", at(3))]
    assert rec.metadata.push_source == "updates"
    assert all(e.lines_added == 0 and e.lines_removed == 0 for e in events(rec, "push"))


def test_feed_order_does_not_matter():
    shuffled = SPEC_ROWS[3:] + SPEC_ROWS[:3]
    a = bitbucket.to_record(raw(SPEC_ROWS, state="MERGED"))
    b = bitbucket.to_record(raw(shuffled, state="MERGED"))
    assert _pushes(a) == _pushes(b)
    assert ([(e.type, e.timestamp) for e in sorted(a.activity, key=lambda e: e.timestamp)]
            == [(e.type, e.timestamp) for e in sorted(b.activity, key=lambda e: e.timestamp)])


def test_rows_without_a_head_give_no_pushes():
    row = upd(at(0), AUTHOR, "h1")
    del row["update"]["source"]
    rec = bitbucket.to_record(raw([row]))
    assert events(rec, "push") == []
    assert rec.metadata.push_source is None


def test_merge_from_base_and_the_prs_own_merge_commit():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        upd(at(2), AUTHOR, "m1"),                 # base merged into the branch
        upd(at(3), AUTHOR, "mc"),                 # odd, but: the PR's merge commit as head
    ], commits=[commit("mc", parents=2), commit("m1", parents=2), commit("h1")],
        merge_commit={"hash": "mc"}))
    flags = {e.timestamp: e.is_merge_from_base for e in events(rec, "push")}
    assert flags == {at(0): False, at(2): True, at(3): False}


def test_commit_author_from_the_matching_commit():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        upd(at(1), MAINT, "h2"),
        upd(at(2), MAINT, "h3"),
    ], commits=[commit("h3", author=None, raw="Ghost <g@example.com>"),
                commit("h2", author=AUTHOR), commit("h1")]))
    got = {e.timestamp: e.commit_author for e in events(rec, "push")}
    assert got == {at(0): "id-author", at(1): "id-author", at(2): "Ghost <g@example.com>"}


def test_commit_author_none_when_the_head_was_rewritten_away():
    rec = bitbucket.to_record(raw([upd(at(0), AUTHOR, "gone")], commits=[commit("h9")]))
    assert events(rec, "push")[0].commit_author is None


def test_non_author_push_after_approval_flagged():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        approval(at(2), REV1),
        upd(at(3), AUTHOR, "h2"),
        upd(at(4), MAINT, "h3"),
    ]))
    late = {e.timestamp: e.non_author_push_after_approval for e in events(rec, "push")}
    assert late == {at(0): False, at(3): False, at(4): True}


def test_force_push_when_the_previous_head_was_rewritten_away():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        upd(at(1), AUTHOR, "h2"),
        upd(at(2), AUTHOR, "h3"),
    ], commits=[commit("h3"), commit("h1")]))
    assert [(e.actor.id, e.timestamp) for e in events(rec, "force_push")] == [
        ("id-author", at(2))]


def test_fast_forward_pushes_are_not_forced():
    rec = bitbucket.to_record(raw([upd(at(0), AUTHOR, "h1"), upd(at(1), AUTHOR, "h2")],
                                  commits=[commit("h2"), commit("h1")]))
    assert events(rec, "force_push") == []


# ── reviewers (§1g) ──────────────────────────────────────────────────────────
def _prov(rec):
    return {r.person.id: (r.origin, r.selection, r.assigned_at)
            for r in rec.metadata.reviewers}


def test_author_adds_at_creation_are_roster():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        upd(at(0), AUTHOR, "h1", changes=added(REV1, REV2)),
    ], reviewers=[REV1, REV2]))
    assert _prov(rec) == {"id-rev1": ("roster", "auto", at(0)),
                          "id-rev2": ("roster", "auto", at(0))}


def test_creation_window_is_sixty_seconds():
    rows = [upd(at(0), AUTHOR, "h1"),
            upd(at(minutes=1), AUTHOR, "h1", changes=added(REV1)),
            upd(at(minutes=2), AUTHOR, "h1", changes=added(REV2))]
    prov = _prov(bitbucket.to_record(raw(rows, reviewers=[REV1, REV2])))
    assert prov["id-rev1"][:2] == ("roster", "auto")          # exactly 60s: inside
    assert prov["id-rev2"][:2] == ("author_picked", "hand")   # 120s: outside


def test_later_adds_classified_by_who_did_it():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        upd(at(2), AUTHOR, "h1", changes=added(REV1)),
        upd(at(3), REV2, "h1", changes=added(REV2)),                 # adds themselves
        upd(at(4), MAINT, "h1", changes=added(acct("rev3"))),
        upd(at(5), BOT, "h1", changes=added(acct("rev4"))),
    ], reviewers=[REV1, REV2, acct("rev3"), acct("rev4")]))
    assert _prov(rec) == {
        "id-rev1": ("author_picked", "hand", at(2)),
        "id-rev2": ("escalated", "hand", at(3)),
        "id-rev3": ("escalated", "hand", at(4)),
        "id-rev4": ("round_robin", "auto", at(5)),
    }


def test_no_add_event_or_removed_first_is_roster_at_open():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        upd(at(2), MAINT, "h1", changes=removed(REV2)),
        upd(at(3), MAINT, "h1", changes=added(REV2)),
    ], reviewers=[REV1, REV2]))
    assert _prov(rec) == {"id-rev1": ("roster", "auto", at(0)),
                          "id-rev2": ("roster", "auto", at(0))}


def test_added_then_removed_stays_on_the_roster():
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, "h1"),
        upd(at(2), AUTHOR, "h1", changes=added(REV1)),
        upd(at(6), AUTHOR, "h1", changes=removed(REV1)),
    ], reviewers=[]))
    assert _prov(rec) == {"id-rev1": ("author_picked", "hand", at(2))}


# ── accounts and comments ────────────────────────────────────────────────────
def test_app_user_accounts_are_bots():
    rec = bitbucket.to_record(raw([upd(at(0), AUTHOR, "h1")], comments=[
        {"id": 3, "user": {"display_name": "Code Reviewer", "account_id": "id-cr",
                           "type": "app_user", "kind": "atlassian_app", "ai_agent": True},
         "content": {"raw": "looks fine"}, "created_on": at(1), "updated_on": at(1),
         "deleted": False, "pending": False},
    ]))
    assert rec.comments[0].is_bot is True
    assert rec.comments[0].author.is_bot is True


def test_inline_anchor_old_and_new_side_lines():
    rec = bitbucket.to_record(raw([upd(at(0), AUTHOR, "h1")], comments=[
        {"id": 4, "user": REV1, "content": {"raw": "nit"}, "created_on": at(1),
         "updated_on": at(1), "deleted": False, "pending": False,
         "inline": {"from": None, "to": 12, "path": "lib/a.js",
                    "start_from": None, "start_to": None}},
    ]))
    c = rec.comments[0]
    assert (c.is_inline, c.path) == (True, "lib/a.js")
    assert rec.enrichment["bitbucket"]["comments"] == [
        {"id": 4, "from_line": None, "to_line": 12}]


def test_events_stay_in_the_neutral_vocabulary():
    rec = bitbucket.to_record(raw(SPEC_ROWS + [approval(at(3), REV1)], state="MERGED",
                                  commits=[commit("h3"), commit("h1")]))
    assert {e.type for e in rec.activity} <= {
        "approval", "changes_requested", "state_change", "push", "force_push"}
    assert all(e.timestamp for e in rec.activity)


def test_abbreviated_heads_match_full_commit_hashes():
    """Activity rows and `merge_commit` carry 12-character hashes; `/commits` full ones."""
    full = {k: (k * 40)[:40] for k in ("a", "b", "c", "d")}
    rec = bitbucket.to_record(raw([
        upd(at(0), AUTHOR, full["a"][:12]),
        upd(at(1), AUTHOR, full["b"][:12]),          # base merged in
        upd(at(2), AUTHOR, full["c"][:12]),
    ], commits=[commit(full["d"], parents=2), commit(full["c"]),
                commit(full["b"], parents=2), commit(full["a"])],
        merge_commit={"hash": full["d"][:12]}))
    assert events(rec, "force_push") == []
    assert {e.timestamp: e.is_merge_from_base for e in events(rec, "push")} == {
        at(0): False, at(1): True, at(2): False}
    assert all(e.commit_author == "id-author" for e in events(rec, "push"))
