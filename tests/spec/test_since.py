"""§12a `since`: a PR's raw resources narrowed to events at or after an instant T.

Contract only until its first consumer (review bunching, §17g). The narrowing is
tested as `since.narrow(forge, resources, T)` over each forge's raw segmented record
(the shape fetch.get assembles and the raw cache stores), plus the boundaries that
must refuse a narrowed payload: the raw cache and per-PR metrics. Bitbucket's early
stop is tested by equivalence with fetch-then-filter.
"""

import copy
from datetime import datetime, timezone

import pytest

from retroscope import since
from retroscope.metrics import compute_pr_metrics
from retroscope.rawstore import RawStore
from retroscope.records import ForgeRecord
from retroscope.transports.bitbucket_http import BitbucketTransport

from _builders import neutral_record, cfg

pytestmark = pytest.mark.since

T = "2026-11-03T00:00:00Z"
NOT_BUILT = "since.narrow (§12a) not implemented"


# ── raw resources, GitHub shape (transports/github_http) ───────────────────
def _commit(sha, date):
    return {"sha": sha, "commit": {"author": {"date": date}, "committer": {"date": date}}}


def _github_resources():
    return {
        "metadata": {"number": 5, "state": "open", "created_at": "2026-10-20T10:00:00Z",
                     "user": {"login": "author", "type": "User"}},
        "comments": {
            "review_comments": [
                {"id": 1, "created_at": "2026-11-04T09:00:00Z", "body": "a"},
                {"id": 2, "created_at": "2026-11-02T09:00:00Z", "body": "b"},
            ],
            "issue_comments": [
                {"id": 3, "created_at": "2026-11-03T00:00:00Z", "body": "boundary"},
                {"id": 4, "created_at": "2026-10-30T09:00:00Z", "body": "old"},
            ],
        },
        "activity": {
            "reviews": [
                {"id": 10, "state": "APPROVED", "submitted_at": "2026-11-02T12:00:00Z"},
                {"id": 11, "state": "APPROVED", "submitted_at": "2026-11-04T12:00:00Z"},
            ],
            "pr_commits": [_commit("aaa", "2026-11-01T08:00:00Z"),
                           _commit("bbb", "2026-11-03T08:00:00Z")],
            "issue_timeline": [
                {"event": "committed", "sha": "aaa"},                       # undated
                {"event": "labeled", "created_at": "2026-11-01T00:00:00Z"},
                {"event": "ready_for_review", "created_at": "2026-11-05T00:00:00Z"},
            ],
            "workflow_runs": [{"id": 90, "created_at": "2026-11-01T08:01:00Z"},
                              {"id": 91, "created_at": "2026-11-03T08:01:00Z"}],
        },
        "diffstat": {"files": [{"filename": "a.py", "additions": 4, "deletions": 1}]},
    }


# ── integration: one narrowing over a whole GitHub record ──────────────────
@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_github_record_narrowed_to_events_at_or_after_t():
    whole = _github_resources()
    out = since.narrow("github", copy.deepcopy(whole), T)
    assert out["since"] == T
    assert out["metadata"] == whole["metadata"]                       # whole
    assert [c["id"] for c in out["comments"]["review_comments"]] == [1]
    assert [c["id"] for c in out["comments"]["issue_comments"]] == [3]   # boundary kept
    assert [r["id"] for r in out["activity"]["reviews"]] == [11]
    assert [c["sha"] for c in out["activity"]["pr_commits"]] == ["bbb"]
    assert out["activity"]["issue_timeline"] == [
        {"event": "committed", "sha": "aaa"},                         # undated kept
        {"event": "ready_for_review", "created_at": "2026-11-05T00:00:00Z"},
    ]
    assert [r["id"] for r in out["activity"]["workflow_runs"]] == [91]


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_metadata_stays_whole_even_when_older_than_t():
    whole = _github_resources()
    out = since.narrow("github", copy.deepcopy(whole), T)
    assert out["metadata"]["created_at"] == "2026-10-20T10:00:00Z"
    assert out["metadata"] == whole["metadata"]


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_row_dated_exactly_t_is_kept():
    out = since.narrow("github", _github_resources(), T)
    assert {"id": 3, "created_at": T, "body": "boundary"} in out["comments"]["issue_comments"]


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_compared_as_instants_not_wall_clock():
    # 2026-11-02T23:00Z is 01:00 on 11-03 at +02:00: at or after T(+02:00) midnight
    res = _github_resources()
    res["comments"]["review_comments"] = [
        {"id": 7, "created_at": "2026-11-02T23:00:00Z", "body": "x"},
        {"id": 8, "created_at": "2026-11-02T21:59:00Z", "body": "y"},   # 23:59 +02:00
    ]
    out = since.narrow("github", res, "2026-11-03T00:00:00+02:00")
    assert [c["id"] for c in out["comments"]["review_comments"]] == [7]


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_t_as_aware_datetime_equals_t_as_string():
    a = since.narrow("github", _github_resources(), T)
    b = since.narrow("github", _github_resources(),
                     datetime(2026, 11, 3, tzinfo=timezone.utc))
    assert {k: v for k, v in a.items() if k != "since"} == \
           {k: v for k, v in b.items() if k != "since"}


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_undated_rows_are_never_dropped():
    res = _github_resources()
    res["activity"]["pr_commits"].append({"sha": "ccc", "commit": {}})   # no date at all
    out = since.narrow("github", res, T)
    assert "ccc" in [c["sha"] for c in out["activity"]["pr_commits"]]


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_diffstat_is_whole_or_absent():
    whole = _github_resources()
    out = since.narrow("github", copy.deepcopy(whole), T)
    assert "diffstat" not in out or out["diffstat"] == whole["diffstat"]  # never filtered


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_narrowing_does_not_mutate_the_whole_payload():
    whole = _github_resources()
    before = copy.deepcopy(whole)
    since.narrow("github", whole, T)
    assert whole == before        # a cached whole payload may answer by filtering


# ── refusals: T must be timezone-aware ─────────────────────────────────────
@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
@pytest.mark.parametrize("naive", ["2026-11-03T00:00:00", datetime(2026, 11, 3)])
def test_naive_t_is_refused(naive):
    with pytest.raises(ValueError, match="timezone"):
        since.narrow("github", _github_resources(), naive)


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_unparseable_t_is_refused():
    with pytest.raises(ValueError):
        since.narrow("github", _github_resources(), "last tuesday")


@pytest.mark.xfail(reason="BitbucketTransport since (§12a) not implemented", strict=True)
def test_bitbucket_naive_t_refused_before_any_request(monkeypatch):
    asked = []
    monkeypatch.setattr(BitbucketTransport, "_request",
                        lambda self, url: asked.append(url) or {"values": []})
    with pytest.raises(ValueError, match="timezone"):
        BitbucketTransport("ws", "r", 7, since="2026-11-03T00:00:00").fetch("activity")
    assert asked == []


# ── Bitbucket raw shape (§1i) ───────────────────────────────────────────────
def _bb_activity():
    # newest first, as observed on the live API (not documented)
    return [
        {"update": {"date": "2026-11-05T10:00:00+00:00", "state": "OPEN"}},
        {"approval": {"date": "2026-11-04T10:00:00+00:00", "user": {"uuid": "{r}"}}},
        {"comment": {"id": 30, "created_on": "2026-11-03T00:00:00+00:00"}},
        {"changes_requested": {"date": "2026-11-02T10:00:00+00:00"}},
        {"update": {"date": "2026-11-01T10:00:00+00:00", "state": "OPEN"}},
    ]


def _bitbucket_resources():
    return {
        "metadata": {"id": 7, "state": "OPEN", "created_on": "2026-10-28T10:00:00+00:00"},
        "activity": {"activity": _bb_activity(),
                     "commits": [{"hash": "b" * 40, "date": "2026-11-04T09:00:00+00:00"},
                                 {"hash": "a" * 40, "date": "2026-11-01T09:00:00+00:00"}]},
        "comments": {"comments": [{"id": 30, "created_on": "2026-11-03T00:00:00+00:00"},
                                  {"id": 29, "created_on": "2026-11-02T00:00:00+00:00"}]},
        "diffstat": {"diffstat": [{"lines_added": 3, "lines_removed": 1}]},
    }


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_bitbucket_record_narrowed_to_events_at_or_after_t():
    whole = _bitbucket_resources()
    out = since.narrow("bitbucket", copy.deepcopy(whole), T)
    assert out["since"] == T
    assert out["metadata"] == whole["metadata"]
    assert out["activity"]["activity"] == _bb_activity()[:3]   # boundary comment kept
    assert [c["hash"] for c in out["activity"]["commits"]] == ["b" * 40]
    assert [c["id"] for c in out["comments"]["comments"]] == [30]


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_bitbucket_row_without_a_date_is_kept():
    res = _bitbucket_resources()
    res["activity"]["activity"].append({"update": {"state": "OPEN"}})    # undated
    out = since.narrow("bitbucket", res, T)
    assert {"update": {"state": "OPEN"}} in out["activity"]["activity"]


# ── Bitbucket early stop: allowed only while it equals fetch-then-filter ────
API = "https://api.bitbucket.org/2.0/repositories/ws/r/pullrequests/7"


def _serve_pages(monkeypatch, pages):
    asked = []

    def request(self, url):
        asked.append(url)
        body = pages[url.split("?")[0]]
        return body.pop(0) if isinstance(body, list) else body
    monkeypatch.setattr(BitbucketTransport, "_request", request)
    return asked


def _activity_pages():
    rows = _bb_activity()
    return [{"values": rows[:2], "next": f"{API}/activity?page=2"},
            {"values": rows[2:4], "next": f"{API}/activity?page=3"},
            {"values": rows[4:]}]


@pytest.mark.xfail(reason="BitbucketTransport since (§12a) not implemented", strict=True)
def test_bitbucket_since_activity_equals_whole_fetch_filtered(monkeypatch):
    whole_rows = _bb_activity()
    commits = _bitbucket_resources()["activity"]["commits"]
    _serve_pages(monkeypatch, {f"{API}/activity": _activity_pages(),
                               f"{API}/commits": {"values": commits}})
    got = BitbucketTransport("ws", "r", 7, since=T).fetch("activity")
    expected = since.narrow("bitbucket", {"activity": {"activity": whole_rows,
                                                       "commits": commits}}, T)
    assert got == expected["activity"]


@pytest.mark.xfail(reason="BitbucketTransport since (§12a) not implemented", strict=True)
def test_bitbucket_activity_stops_paging_once_a_page_reaches_before_t(monkeypatch):
    # page 2's oldest dated row (11-02) is before T: page 3 is never requested
    commits = _bitbucket_resources()["activity"]["commits"]
    asked = _serve_pages(monkeypatch, {f"{API}/activity": _activity_pages(),
                                       f"{API}/commits": {"values": commits}})
    BitbucketTransport("ws", "r", 7, since=T).fetch("activity")
    assert not any("page=3" in url for url in asked)


@pytest.mark.xfail(reason="BitbucketTransport since (§12a) not implemented", strict=True)
def test_bitbucket_list_of_unknown_order_is_fetched_whole_then_filtered(monkeypatch):
    # /comments has no observed order: every page is read, then filtered
    pages = [{"values": [{"id": 29, "created_on": "2026-11-02T00:00:00+00:00"}],
              "next": f"{API}/comments?page=2"},
             {"values": [{"id": 30, "created_on": "2026-11-03T00:00:00+00:00"}]}]
    asked = _serve_pages(monkeypatch, {f"{API}/comments": pages})
    got = BitbucketTransport("ws", "r", 7, since=T).fetch("comments")
    assert [c["id"] for c in got["comments"]] == [30]
    assert any("page=2" in url for url in asked)


# ── boundaries that refuse a narrowed payload ───────────────────────────────
@pytest.mark.xfail(reason="raw cache refusal of narrowed payloads (§12a) not implemented",
                   strict=True)
def test_raw_cache_refuses_to_save_a_narrowed_payload(tmp_path):
    store = RawStore(tmp_path)
    narrowed = {**_github_resources(), "since": T}
    with pytest.raises(ValueError, match="since"):
        store.save("github", "o", "r", 5, narrowed, "2026-11-06T00:00:00Z")
    assert store.load("github", "o", "r", 5) is None          # nothing written


@pytest.mark.xfail(reason="per-PR metrics refusal of narrowed records (§12a) not implemented",
                   strict=True)
def test_per_pr_metrics_on_a_narrowed_record_is_a_hard_failure():
    rec = ForgeRecord.model_validate({**neutral_record(), "since": T})
    with pytest.raises(ValueError, match="since"):
        compute_pr_metrics(rec, cfg())


@pytest.mark.xfail(reason="ForgeRecord since marker (§12a) not implemented", strict=True)
def test_a_narrowed_record_carries_since():
    rec = ForgeRecord.model_validate({**neutral_record(), "since": T})
    assert rec.since == T
    assert ForgeRecord.model_validate(neutral_record()).since is None


# === SPEC GAPS ===
# test_github_record_narrowed_to_events_at_or_after_t: §12a says "every dated list"
#   but not which date a GitHub commit row is dated by (author vs committer date;
#   they differ after a rebase). The fixtures keep both equal.
# test_diffstat_is_whole_or_absent: §12a allows either; if skipped, §12a says it is
#   reported in fetch_errors, which is fetch.get's, not narrow's. Where narrow
#   records the skip is undecided.
# test_a_narrowed_record_carries_since: §12a puts `since: T` on the envelope; that
#   the forge-neutral ForgeRecord carries it too (so metrics can refuse) is this
#   harness's reading.
# Invented interface: `since.narrow(forge, resources, T)` as the one fetch-then-filter
#   function, and `BitbucketTransport(..., since=T)` for the early stop. Architecture
#   may place these differently.
