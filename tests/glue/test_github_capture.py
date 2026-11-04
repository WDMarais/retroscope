"""Glue BELOW the spec boundary — what the GitHub transport captures, and what
the backend makes of it.

One canned PR, served through the real GitHubTransport by URL (the HTTP layer is
the only stub), then fetch.get → run._flatten → github.to_record. The golden file
pins the ForgeRecord that path produces, so moving where normalisation happens
(transport → backend) is checked to be behaviour-preserving rather than asserted.
"""

import copy
import json
import pathlib
import re

import pytest

from retroscope import fetch, run
from retroscope.backends import github
from retroscope.transports.github_http import GitHubTransport

pytestmark = pytest.mark.glue

GOLDEN = pathlib.Path(__file__).with_name("golden_github_record.json")
t = lambda h, m=0: f"2026-06-01T{h:02d}:{m:02d}:00Z"
AUTHOR, FELLOW, REV = "contrib", "fellow", "rev"


def _commit(sha, author, committer, date, parents=1, name=None):
    return {"sha": sha, "parents": [{"sha": f"p{i}"} for i in range(parents)],
            "author": {"login": author, "type": "User"} if author else None,
            "committer": {"login": committer, "type": "User"} if committer else None,
            "commit": {"author": {"name": name or author or "", "date": t(1)},
                       "committer": {"name": committer or "", "date": date}}}


def _run(id, sha, created, actor, event="pull_request", repo="fork/r"):
    return {"id": id, "name": f"wf{id}", "event": event, "head_sha": sha,
            "head_branch": "feature", "created_at": created, "run_attempt": 1,
            "actor": {"login": actor, "type": "User"},
            "triggering_actor": {"login": actor, "type": "User"},
            "head_repository": {"full_name": repo, "owner": {"login": "x"}},
            "repository": {"full_name": "o/r", "owner": {"login": "o"}},
            "url": "https://api.github.com/…", "html_url": "https://github.com/…"}


# GitHub API path (no query) → canned response
RESPONSES = {
    "/repos/o/r/pulls/7": {
        "number": 7, "user": {"login": AUTHOR, "type": "User"}, "state": "closed",
        "merged": True, "created_at": t(0), "merged_at": t(20), "closed_at": t(20),
        "merged_by": {"login": FELLOW, "type": "User"}, "merge_commit_sha": "m1",
        "requested_reviewers": [], "additions": 120, "deletions": 30, "commits": 4,
        "changed_files": 2, "title": "Fixed #1 -- a thing", "body": "desc",
        "base": {"ref": "main", "repo": {"full_name": "o/r"}},
        "head": {"ref": "feature", "sha": "c4", "repo": {"full_name": "fork/r"}}},
    "/repos/o/r/pulls/7/comments": [
        {"id": 11, "user": {"login": REV, "type": "User"}, "body": "nit",
         "created_at": t(3), "updated_at": t(3), "path": "a.py", "position": 4,
         "commit_id": "c1"}],
    "/repos/o/r/issues/7/comments": [
        {"id": 12, "user": {"login": "checklist[bot]", "type": "Bot"}, "body": "hi",
         "created_at": t(0, 5), "updated_at": t(0, 5)}],
    "/repos/o/r/pulls/7/reviews": [
        {"user": {"login": REV, "type": "User"}, "state": "APPROVED",
         "submitted_at": t(6)},
        {"user": {"login": REV, "type": "User"}, "state": "COMMENTED",
         "submitted_at": t(3)}],
    "/repos/o/r/pulls/7/commits": [
        _commit("c1", AUTHOR, AUTHOR, t(2)),
        _commit("c2", None, "web-flow", t(4), name="Contrib Name"),   # unlinked email
        _commit("c3", AUTHOR, "web-flow", t(5), parents=2),           # merge from base
        _commit("c4", AUTHOR, FELLOW, t(18)),                         # fellow's rebase
    ],
    "/repos/o/r/issues/7/timeline": [
        {"event": "ready_for_review", "created_at": t(1)},
        {"event": "review_requested", "created_at": t(1, 30),
         "requested_reviewer": {"login": REV}},
        {"event": "review_requested", "created_at": t(1, 40),
         "requested_team": {"slug": "core"}},
        {"event": "committed", "sha": "c1", "author": {"name": AUTHOR}},
        {"event": "reviewed", "state": "approved", "user": {"login": REV},
         "submitted_at": t(6)},
        {"event": "head_ref_force_pushed", "created_at": t(18),
         "actor": {"login": FELLOW, "type": "User"}},
        {"event": "merged", "created_at": t(20), "commit_id": "m1",
         "actor": {"login": FELLOW, "type": "User"}},
        {"event": "closed", "created_at": t(20), "commit_id": None,
         "actor": {"login": FELLOW, "type": "User"}},
    ],
    "/repos/o/r/actions/runs": {"total_count": 7, "workflow_runs": [
        _run(1, "c1", t(0, 1), AUTHOR),                   # opened: CI on the first head
        _run(2, "c1", t(0, 2), AUTHOR),                   # same push, second workflow
        _run(3, "c3", t(4), AUTHOR, event="pull_request_target"),  # a base merge
        _run(4, "c4", t(18, 1), FELLOW),                  # fellow's force-push
        _run(5, "x1", t(9), "other", repo="someone/r"),   # another fork's "feature"
        _run(6, "x2", t(21), AUTHOR),                     # after the PR closed
        _run(7, "x3", t(10), AUTHOR, event="push"),       # not a PR run
    ]},
    "/repos/o/r/pulls/7/files": [
        {"filename": "a.py", "additions": 100, "deletions": 20},
        {"filename": "b.po", "additions": 20, "deletions": 10}],
}


def _serve(monkeypatch, responses=RESPONSES, urls=None):
    def request(self, url):
        if urls is not None:
            urls.append(url)
        path = re.sub(r"^https://api\.github\.com", "", url).split("?")[0]
        return responses[path], {}
    monkeypatch.setattr(GitHubTransport, "_request", request)


def _fetched(monkeypatch, responses=RESPONSES, urls=None):
    _serve(monkeypatch, responses, urls)
    return fetch.get("o/r", 7, None, GitHubTransport("o", "r", 7)).record


def _record(monkeypatch, responses=RESPONSES):
    raw = run._flatten(_fetched(monkeypatch, responses))
    return github.to_record(raw, fetched_at="2026-06-10T00:00:00Z").model_dump(
        mode="json", by_alias=True)


def _with(**changes):
    """RESPONSES with some paths replaced (or mutated by a callable)."""
    r = copy.deepcopy(RESPONSES)
    for key, val in changes.items():
        path = {"runs": "/repos/o/r/actions/runs", "pr": "/repos/o/r/pulls/7",
                "timeline": "/repos/o/r/issues/7/timeline"}[key]
        r[path] = val(r[path]) if callable(val) else val
    return r


def _pushes(record):
    return [(e["timestamp"], e["actor"]["id"], e["is_merge_from_base"])
            for e in record["activity"] if e["type"] == "push"]


NO_RUNS = {"total_count": 0, "workflow_runs": []}


def test_record_from_the_live_path_matches_the_golden_record(monkeypatch):
    assert _record(monkeypatch) == json.loads(GOLDEN.read_text())


# ── §1h capture: workflow runs, kept (minus repeated repo objects) ──────────────
def test_transport_keeps_the_head_branch_workflow_runs(monkeypatch):
    urls = []
    runs = _fetched(monkeypatch, urls=urls)["activity"]["workflow_runs"]
    assert [r["id"] for r in runs] == [1, 2, 3, 4, 5, 6, 7]     # kept unfiltered
    assert "repository" not in runs[0] and "url" not in runs[0]
    assert runs[0]["head_repository"] == {"full_name": "fork/r"}
    assert runs[0]["actor"] == {"login": AUTHOR, "type": "User"}
    [q] = [u for u in urls if "/actions/runs" in u]
    assert "branch=feature" in q


def test_deleted_head_repo_means_no_runs_request(monkeypatch):
    urls = []
    def drop_head(pr):
        pr["head"]["repo"] = None
        return pr
    fetched = _fetched(monkeypatch, _with(pr=drop_head), urls=urls)
    assert fetched["activity"]["workflow_runs"] == []
    assert not [u for u in urls if "/actions/runs" in u]


# ── §1h reading: pushes from runs, else from commits ──────────────────────────
def test_pushes_come_from_runs_one_per_head_sha(monkeypatch):
    rec = _record(monkeypatch)
    assert _pushes(rec) == [(t(0, 1), AUTHOR, False),
                            (t(4), AUTHOR, True),                 # c3 has 2 parents
                            (t(18, 1), FELLOW, False)]
    assert rec["metadata"]["push_source"] == "runs"


def test_opening_push_stands_in_when_ci_skipped_the_open(monkeypatch):
    runs = {"total_count": 1, "workflow_runs": [_run(4, "c4", t(18, 1), FELLOW)]}
    assert _pushes(_record(monkeypatch, _with(runs=runs))) == [
        (t(0), AUTHOR, False), (t(18, 1), FELLOW, False)]


def test_without_runs_pushes_come_from_commits_by_pusher(monkeypatch):
    rec = _record(monkeypatch, _with(runs=NO_RUNS))
    assert _pushes(rec) == [(t(2), AUTHOR, False),
                            (t(4), AUTHOR, False),   # web-flow, unlinked author → PR author
                            (t(5), AUTHOR, True),    # web-flow → the commit's author
                            (t(18), FELLOW, False)]  # committer = the rebaser
    assert [e["commit_author"] for e in rec["activity"] if e["type"] == "push"] == [
        AUTHOR, "Contrib Name", AUTHOR, AUTHOR]
    assert rec["metadata"]["push_source"] == "commits"


def test_force_push_is_an_event_with_its_actor(monkeypatch):
    [fp] = [e for e in _record(monkeypatch)["activity"] if e["type"] == "force_push"]
    assert (fp["timestamp"], fp["actor"]["id"]) == (t(18), FELLOW)


def test_merge_names_the_merger(monkeypatch):
    [sc] = [e for e in _record(monkeypatch)["activity"] if e["type"] == "state_change"]
    assert (sc["to"], sc["actor"]["id"]) == ("MERGED", FELLOW)


def test_decline_names_the_closer_and_marks_a_bot(monkeypatch):
    def unmerge(pr):
        pr.update(merged=False, merged_at=None, merged_by=None)
        return pr
    timeline = [ev for ev in RESPONSES["/repos/o/r/issues/7/timeline"]
                if ev["event"] != "merged"]
    timeline[-1] = {"event": "closed", "created_at": t(20), "commit_id": None,
                    "actor": {"login": "stale[bot]", "type": "Bot"}}
    rec = _record(monkeypatch, _with(pr=unmerge, timeline=timeline))
    [sc] = [e for e in rec["activity"] if e["type"] == "state_change"]
    assert (sc["to"], sc["actor"]) == ("DECLINED", {"id": "stale[bot]", "is_bot": True})


def test_a_draft_closed_unmerged_is_declined(monkeypatch):
    def closed_draft(pr):
        pr.update(draft=True, merged=False, merged_at=None, merged_by=None)
        return pr
    rec = _record(monkeypatch, _with(pr=closed_draft))
    assert rec["metadata"]["state"] == "DECLINED"
