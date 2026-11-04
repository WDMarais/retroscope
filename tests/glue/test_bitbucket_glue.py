"""Glue BELOW the spec boundary: the live Bitbucket transport and `--forge bitbucket`.

The transport fetches one PR's raw resources in the shape `backends.bitbucket`
reads (§1i): the PR object, then `activity` + `commits`, `comments` and `diffstat`
lists, each paginated by the body's `next` link. The runner picks transport,
backend, cache directory, settledness and the created-range search by forge.
"""

import base64
import io
import json
import urllib.error
import urllib.parse

import pytest

from retroscope import run
from retroscope.rawstore import RawStore
from retroscope.transports import bitbucket_http
from retroscope.transports.errors import ForgeError
from retroscope.transports.bitbucket_http import BitbucketTransport

pytestmark = pytest.mark.glue

API = "https://api.bitbucket.org/2.0/repositories/ws/r"


@pytest.fixture(autouse=True)
def _no_ambient_credentials(monkeypatch):
    for var in ("BITBUCKET_TOKEN", "BITBUCKET_EMAIL"):
        monkeypatch.delenv(var, raising=False)


# ── transport: resources and pagination ────────────────────────────────────
def _serve(monkeypatch, pages):
    """Answer `_request(url)` from {url-without-query-params-we-add: body}."""
    asked = []

    def request(self, url):
        asked.append(url)
        key = url.split("?")[0]
        if key not in pages:
            raise AssertionError(f"unexpected request {url}")
        body = pages[key]
        return body.pop(0) if isinstance(body, list) else body
    monkeypatch.setattr(BitbucketTransport, "_request", request)
    return asked


def test_metadata_is_the_pr_object(monkeypatch):
    asked = _serve(monkeypatch, {f"{API}/pullrequests/7": {"id": 7, "state": "OPEN"}})
    assert BitbucketTransport("ws", "r", 7).fetch("metadata") == {"id": 7, "state": "OPEN"}
    assert asked == [f"{API}/pullrequests/7"]


def test_lists_follow_next_until_it_is_gone(monkeypatch):
    nxt = f"{API}/pullrequests/7/activity?page=2"
    _serve(monkeypatch, {
        f"{API}/pullrequests/7/activity": [
            {"values": [{"update": {"date": "b"}}], "next": nxt},
            {"values": [{"update": {"date": "a"}}]}],
        f"{API}/pullrequests/7/commits": {"values": [{"hash": "abc"}]},
    })
    activity = BitbucketTransport("ws", "r", 7).fetch("activity")
    assert activity == {"activity": [{"update": {"date": "b"}}, {"update": {"date": "a"}}],
                        "commits": [{"hash": "abc"}]}


def test_comments_and_diffstat_segments(monkeypatch):
    _serve(monkeypatch, {
        f"{API}/pullrequests/7/comments": {"values": [{"id": 1}]},
        f"{API}/pullrequests/7/diffstat": {"values": [{"lines_added": 3}]},
    })
    t = BitbucketTransport("ws", "r", 7)
    assert t.fetch("comments") == {"comments": [{"id": 1}]}
    assert t.fetch("diffstat") == {"diffstat": [{"lines_added": 3}]}


def test_unknown_resource_is_rejected(monkeypatch):
    with pytest.raises(ValueError):
        BitbucketTransport("ws", "r", 7).fetch("reviews")


def test_flattened_resources_are_what_the_backend_reads(monkeypatch):
    raw = run._flatten(_raw_pr(1, "MERGED"))
    assert {"activity", "commits", "comments", "diffstat"} <= set(raw)
    assert raw["id"] == 1


# ── transport: auth and errors ─────────────────────────────────────────────
class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _capture_urlopen(monkeypatch):
    seen = {}

    def urlopen(req, timeout=None):
        seen["auth"] = req.get_header("Authorization")
        seen["timeout"] = timeout
        return _Response(json.dumps({"id": 7}).encode())
    monkeypatch.setattr(bitbucket_http.urllib.request, "urlopen", urlopen)
    return seen


def test_api_token_with_email_is_basic_auth(monkeypatch):
    seen = _capture_urlopen(monkeypatch)
    monkeypatch.setenv("BITBUCKET_EMAIL", "me@example.org")
    BitbucketTransport("ws", "r", 7, token="tok", timeout=9).fetch("metadata")
    assert seen["auth"] == "Basic " + base64.b64encode(b"me@example.org:tok").decode()
    assert seen["timeout"] == 9


def test_token_without_email_is_a_bearer_access_token(monkeypatch):
    seen = _capture_urlopen(monkeypatch)
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    BitbucketTransport("ws", "r", 7).fetch("metadata")
    assert seen["auth"] == "Bearer tok"


def test_no_token_is_anonymous(monkeypatch):
    seen = _capture_urlopen(monkeypatch)
    BitbucketTransport("ws", "r", 7).fetch("metadata")
    assert seen["auth"] is None


def _urlopen_raising(monkeypatch, exc):
    def urlopen(req, timeout=None):
        raise exc
    monkeypatch.setattr(bitbucket_http.urllib.request, "urlopen", urlopen)


def _http_error(code):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b"{}"))


@pytest.mark.parametrize("code, exc_type, words", [
    (404, LookupError, "not found"),
    (429, ForgeError, "rate limit"),
    (401, ForgeError, "BITBUCKET_TOKEN"),
    (403, ForgeError, "BITBUCKET_TOKEN"),
    (500, ForgeError, "500"),
])
def test_http_errors_name_the_fix(monkeypatch, code, exc_type, words):
    _urlopen_raising(monkeypatch, _http_error(code))
    with pytest.raises(exc_type) as info:
        BitbucketTransport("ws", "r", 7).fetch("metadata")
    assert words in str(info.value)


@pytest.mark.parametrize("stall", [
    TimeoutError("read timed out"),
    urllib.error.URLError(TimeoutError("connect timed out")),
], ids=["read-stall", "connect-stall"])
def test_a_stall_is_a_timeout_naming_the_flag(monkeypatch, stall):
    _urlopen_raising(monkeypatch, stall)
    with pytest.raises(TimeoutError) as info:
        BitbucketTransport("ws", "r", 7).fetch("metadata")
    assert "--request-timeout" in str(info.value)


# ── created-range search (§1f membership) ──────────────────────────────────
def test_search_asks_for_every_state_in_the_inclusive_range(monkeypatch):
    nxt = f"{API}/pullrequests?page=2"
    asked = _serve(monkeypatch, {f"{API}/pullrequests": [
        {"values": [{"id": 9}, {"id": 4}], "next": nxt},
        {"values": [{"id": 4}, {"id": 12}]}]})
    got = bitbucket_http.search_pr_numbers("ws", "r", "2026-04-01", "2026-06-30")
    assert got == [4, 9, 12]
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(asked[0]).query)
    q = query["q"][0]
    assert 'created_on >= 2026-04-01T00:00:00' in q
    assert 'created_on < 2026-07-01T00:00:00' in q          # TO is inclusive
    for state in ("OPEN", "MERGED", "DECLINED", "SUPERSEDED"):
        assert f'state = "{state}"' in q


def test_search_refuses_rather_than_truncating(monkeypatch):
    nxt = f"{API}/pullrequests?page=2"
    monkeypatch.setattr(bitbucket_http, "_MAX_PAGES", 2)
    _serve(monkeypatch, {f"{API}/pullrequests": [{"values": [{"id": 1}], "next": nxt}] * 3})
    with pytest.raises(ForgeError, match="narrow the window"):
        bitbucket_http.search_pr_numbers("ws", "r", "2026-04-01", "2026-06-30")


# ── runner: --forge bitbucket ──────────────────────────────────────────────
def _raw_pr(number, state, created="2026-06-01"):
    t = lambda h: f"{created}T{h:02d}:00:00+00:00"
    author = {"account_id": "a-1", "display_name": "Ann", "type": "user"}
    rev = {"account_id": "r-1", "display_name": "Rev", "type": "user"}
    head = lambda h: {"source": {"commit": {"hash": h}}}
    closing = ([{"update": {"date": t(10), "state": state, "author": rev,
                            "changes": {"status": {"old": "open", "new": (
                                "fulfilled" if state == "MERGED" else "rejected")}},
                            **head("bbbbbbbbbbbb")}}]
               if state != "OPEN" else [])
    return {
        "metadata": {"id": number, "author": author, "state": state, "draft": False,
                     "created_on": t(0), "title": f"PR {number}", "reviewers": [],
                     "destination": {"branch": {"name": "main"},
                                     "repository": {"full_name": "ws/r"}}},
        "activity": {"activity": closing + [
            {"approval": {"date": t(4), "user": rev}},
            {"update": {"date": t(0), "state": "OPEN", "author": author,
                        "changes": {}, **head("bbbbbbbbbbbb")}}],
                     "commits": [{"hash": "b" * 40, "parents": [{"hash": "c" * 40}],
                                  "author": {"user": author}}]},
        "comments": {"comments": [{"id": number, "user": rev, "content": {"raw": "ok"},
                                   "created_on": t(2)}]},
        "diffstat": {"diffstat": [{"new": {"path": "a.py"}, "lines_added": 40,
                                   "lines_removed": 5}]},
    }


_CANNED = {1: _raw_pr(1, "MERGED"), 2: _raw_pr(2, "DECLINED"), 3: _raw_pr(3, "OPEN"),
           4: _raw_pr(4, "SUPERSEDED", created="2026-05-01")}


class _FakeBitbucket:
    def __init__(self, prs):
        self.prs, self.calls = prs, []

    def transport(self, workspace, repo, pr, token=None, timeout=None):
        fake = self

        class T:
            def fetch(self, resource):
                fake.calls.append(pr)
                return fake.prs[pr][resource]
        return T()


def _no_network(*a, **k):
    raise AssertionError("no network expected")


def _bitbucket_only(monkeypatch, fake):
    monkeypatch.setattr(run, "BitbucketTransport", fake.transport)
    monkeypatch.setattr(run, "GitHubTransport", _no_network)
    monkeypatch.setattr(run, "_now_iso", lambda: "2026-06-10T00:00:00Z")


def test_run_caches_settled_bitbucket_prs_under_their_forge(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    _bitbucket_only(monkeypatch, _FakeBitbucket(_CANNED))
    assert run.main(["run", "ws/r", "--forge", "bitbucket", "--prs", "1,2,3,4"]) == 0
    folder = tmp_path / "records" / "bitbucket" / "ws-r"
    assert sorted(p.name for p in folder.iterdir()) == ["1.json", "2.json", "3.json",
                                                        "4.json"]
    again = _FakeBitbucket(_CANNED)
    _bitbucket_only(monkeypatch, again)
    run.main(["run", "ws/r", "--forge", "bitbucket", "--prs", "1,2,3,4"])
    assert set(again.calls) == {3}                       # MERGED/DECLINED/SUPERSEDED settled


def test_bitbucket_payloads_go_through_the_bitbucket_backend(monkeypatch):
    _bitbucket_only(monkeypatch, _FakeBitbucket(_CANNED))
    agg = run.analyse_prs("ws", "r", [1, 2], forge="bitbucket").model_dump(mode="json")
    prs = {p["id"]: p for p in agg["prs"]}
    assert set(prs) == {"1", "2"}
    assert prs["2"]["rejected_by"] == "person"           # the closer, read off §1i rows


def test_analyse_equals_run_on_a_warm_bitbucket_cache(monkeypatch, tmp_path):
    store = RawStore(tmp_path / "records")
    _bitbucket_only(monkeypatch, _FakeBitbucket(_CANNED))
    ran = run.analyse_prs("ws", "r", [1, 2, 3], store=store, forge="bitbucket")
    monkeypatch.setattr(run, "BitbucketTransport", _no_network)
    offline = run.analyse_cached("ws", "r", [1, 2, 3], store=store, forge="bitbucket")
    assert offline.model_dump(mode="json") == ran.model_dump(mode="json")


def test_analyse_created_window_reads_created_on(monkeypatch, tmp_path):
    store = RawStore(tmp_path / "records")
    _bitbucket_only(monkeypatch, _FakeBitbucket(_CANNED))
    run.analyse_prs("ws", "r", [1, 4], store=store, forge="bitbucket")
    june = run.analyse_cached("ws", "r", store=store, forge="bitbucket",
                              created=("2026-06-01", "2026-06-30"))
    assert [p["id"] for p in june.model_dump(mode="json")["prs"]] == ["1"]


def test_run_created_uses_the_bitbucket_search(monkeypatch, tmp_path):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    _bitbucket_only(monkeypatch, _FakeBitbucket(_CANNED))
    asked = []

    def search(workspace, repo, frm, to, token=None, timeout=None):
        asked.append((workspace, repo, frm, to))
        return [1, 2]
    monkeypatch.setattr(run, "search_bitbucket_pr_numbers", search)
    monkeypatch.setattr(run, "search_pr_numbers", _no_network)
    run.main(["run", "ws/r", "--forge", "bitbucket", "--created", "2026-06-01..2026-06-30",
              "--save", "bb"])
    assert asked == [("ws", "r", "2026-06-01", "2026-06-30")]
    [run_dir] = (tmp_path / "runs" / "ws-r").iterdir()
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["cohort"] == {"ws/r": [1, 2]}
    assert manifest["options"]["forge"] == "bitbucket"   # serve and reruns need it


def test_serve_reads_the_cache_of_the_runs_forge(monkeypatch, tmp_path):
    """`serve` rebuilds the cohort from the raw cache, so it must look under the
    forge the run was made on (older manifests carry none: github)."""
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    _bitbucket_only(monkeypatch, _FakeBitbucket(_CANNED))
    run.main(["run", "ws/r", "--forge", "bitbucket", "--prs", "1,2", "--save", "bb"])
    [run_dir] = (tmp_path / "runs" / "ws-r").iterdir()
    loaded = {}

    class Viewer:
        def __init__(self, manifest, prs, config, snaps, commit=None):
            loaded["ids"] = sorted(p.id for p in prs)

        def parse(self, args):
            return None

        def page(self, view):
            return ""
    monkeypatch.setattr(run.serve, "Viewer", Viewer)
    monkeypatch.setattr(run.serve, "build_app", lambda viewer: None)
    monkeypatch.setattr(run.uvicorn, "run", lambda *a, **k: None)
    run.main(["serve", str(run_dir)])
    assert loaded["ids"] == ["1", "2"]
