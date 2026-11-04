"""Glue BELOW the spec boundary — not spec-derived.

run.py wires the contract-tested seams to a live forge; this pins the integration
code that the spec harness never exercises: the transport's timeout handling, the
runner's skip-vs-abort policy for per-PR fetch failures, and TOML config loading.
"""

import json
import urllib.error

import pytest

from retroscope import run
from retroscope.configfile import deep_merge, load_config_files
from retroscope.transports import github_http
from retroscope.transports.errors import ForgeError
from retroscope.transports.github_http import GitHubTransport

pytestmark = pytest.mark.glue


# ── transport timeouts ─────────────────────────────────────────────────────
def _urlopen_raising(exc):
    def fake_urlopen(req, timeout=None):
        fake_urlopen.timeout = timeout
        raise exc
    return fake_urlopen


@pytest.mark.parametrize("stall", [
    TimeoutError("read timed out"),                          # stalls mid-response
    urllib.error.URLError(TimeoutError("connect timed out")),  # stalls on connect
], ids=["read-stall", "connect-stall"])
def test_stalled_request_raises_timeout_naming_the_fix(monkeypatch, stall):
    fake = _urlopen_raising(stall)
    monkeypatch.setattr(github_http.urllib.request, "urlopen", fake)
    with pytest.raises(TimeoutError) as exc_info:
        GitHubTransport("o", "r", 1, token="t", timeout=7).fetch("metadata")
    assert fake.timeout == 7                        # the timeout reaches the socket
    assert "--request-timeout" in str(exc_info.value)


def test_other_network_error_is_not_a_timeout(monkeypatch):
    monkeypatch.setattr(github_http.urllib.request, "urlopen",
                        _urlopen_raising(urllib.error.URLError("name resolution failed")))
    with pytest.raises(ForgeError):
        GitHubTransport("o", "r", 1, token="t").fetch("metadata")


@pytest.mark.parametrize("code, headers", [(401, {}), (403, {"X-RateLimit-Remaining": "0"}),
                                           (500, {})])
def test_http_errors_are_forge_errors(monkeypatch, code, headers):
    err = urllib.error.HTTPError("u", code, "x", headers, None)
    monkeypatch.setattr(github_http.urllib.request, "urlopen", _urlopen_raising(err))
    with pytest.raises(ForgeError):
        GitHubTransport("o", "r", 1, token="t").fetch("metadata")


# ── runner: skip a stalled PR, abort on rate limit ─────────────────────────
def _transport_failing_with(exc):
    class FailingTransport:
        def __init__(self, owner, repo, pr, token=None, timeout=None):
            pass

        def fetch(self, resource):
            raise exc
    return FailingTransport


def test_runner_skips_a_pr_whose_metadata_stalls(monkeypatch, capsys):
    monkeypatch.setattr(run, "GitHubTransport",
                        _transport_failing_with(TimeoutError("stalled")))
    agg = run.analyse_prs("o", "r", [1, 2])         # must not raise
    assert agg.summary["n_prs"] == 0
    assert capsys.readouterr().err.count("skipped") == 2


def test_runner_aborts_on_rate_limit_rather_than_skipping_every_pr(monkeypatch):
    monkeypatch.setattr(run, "GitHubTransport",
                        _transport_failing_with(RuntimeError("GitHub rate limit hit")))
    with pytest.raises(RuntimeError, match="rate limit"):
        run.analyse_prs("o", "r", [1, 2])


def test_cli_abort_is_one_line_not_a_traceback(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "GitHubTransport",
                        _transport_failing_with(ForgeError("GitHub rate limit hit")))
    assert run.main(["run", "o/r", "--prs", "1,2"]) == 1
    err = capsys.readouterr().err
    assert "retroscope: aborted: GitHub rate limit hit" in err
    assert "rerun to continue" in err                 # complete PRs were cached
    assert "Traceback" not in err


def test_cli_abort_without_cache_does_not_promise_one(monkeypatch, capsys):
    monkeypatch.setattr(run, "GitHubTransport",
                        _transport_failing_with(ForgeError("GitHub rate limit hit")))
    assert run.main(["run", "o/r", "--prs", "1", "--no-cache"]) == 1
    assert "rerun to continue" not in capsys.readouterr().err


def test_cli_search_refusal_is_one_line(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))

    def search(*a, **k):
        raise ForgeError("o/r: 1001 PRs created; narrow the window")
    monkeypatch.setattr(run, "search_pr_numbers", search)
    assert run.main(["run", "o/r", "--created", "2026-01-01..2026-12-31"]) == 1
    assert "aborted: o/r: 1001 PRs created; narrow the window" in capsys.readouterr().err


def test_cli_lets_a_bug_raise(monkeypatch, tmp_path):
    """Only forge errors become one-liners: a plain RuntimeError (or a subclass
    like NotImplementedError) is a bug and keeps its traceback."""
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "GitHubTransport",
                        _transport_failing_with(NotImplementedError("bug")))
    with pytest.raises(NotImplementedError):
        run.main(["run", "o/r", "--prs", "1"])


# ── TOML config loading ────────────────────────────────────────────────────
def test_deep_merge_merges_tables_but_replaces_lists():
    base = {"bots": {"force_bot": ["a"], "force_human": ["h"]}, "epsilon_hours": 1.0}
    over = {"bots": {"force_bot": ["b"]}}
    merged = deep_merge(base, over)
    assert merged["bots"] == {"force_bot": ["b"], "force_human": ["h"]}  # no union
    assert merged["epsilon_hours"] == 1.0


def test_config_files_layer_in_order(tmp_path):
    workspace = tmp_path / "workspace.toml"
    workspace.write_text("[cadence]\nwindow_hours = 168\n")
    repo = tmp_path / "repo.toml"
    repo.write_text('[bots]\nforce_bot = ["machine"]\n')
    assert load_config_files([workspace, repo]) == {
        "cadence": {"window_hours": 168}, "bots": {"force_bot": ["machine"]}}


def test_missing_config_file_fails_loudly(tmp_path):
    with pytest.raises(FileNotFoundError, match="check the path"):
        load_config_files([tmp_path / "typo.toml"])


# ── --save: runs live outside the repo, with a manifest to reproduce them ──
def test_save_writes_aggregate_and_manifest_under_retroscope_home(monkeypatch, tmp_path):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "analyse_cohort",
                        lambda *a, **k: run.aggregate([], {}))
    rc = run.main(["run", "OCA/sale-workflow", "--prs", "4377,4379",
                   "--token", "sekrit", "--save", "june-all"])
    assert rc == 0
    [run_dir] = (tmp_path / "runs" / "OCA-sale-workflow").iterdir()
    assert run_dir.name.endswith("-june-all")        # <UTC timestamp>-<label>
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["cohort"] == {"OCA/sale-workflow": [4377, 4379]}
    assert manifest["label"] == "june-all"
    assert "retroscope_commit" in manifest and "created_at" in manifest
    assert "sekrit" not in (run_dir / "manifest.json").read_text()   # never the token
    assert json.loads((run_dir / "aggregate.json").read_text())["summary"]["n_prs"] == 0


# ── raw-record cache: output is invariant; closed PRs are not refetched ────
def _raw_pr(number, state, merged):
    t = lambda h: f"2026-06-01T{h:02d}:00:00Z"
    return {
        "metadata": {"number": number, "user": {"login": "author", "type": "User"},
                     "state": state, "merged": merged, "created_at": t(0),
                     "merged_at": t(10) if merged else None,
                     "closed_at": t(10) if state == "closed" else None,
                     "requested_reviewers": [], "additions": 40, "deletions": 5,
                     "changed_files": 1, "title": f"[18.0][FIX] mod_{number}",
                     "base": {"ref": "18.0"}, "labels": [{"name": "series:18.0"}]},
        "activity": {"reviews": [{"user": {"login": "rev", "type": "User"},
                                  "state": "APPROVED", "submitted_at": t(4)}],
                     "timeline": [{"event": "ready_for_review", "created_at": t(0)}]},
        "diffstat": {"files": [{"filename": "a.py", "additions": 40, "deletions": 5}]},
        "comments": {"review_comments": [], "issue_comments": [
            {"id": number, "user": {"login": "rev", "type": "User"}, "body": "looks ok",
             "created_at": t(2), "updated_at": t(2)}]},
    }


class _FakeGitHub:
    """Per-PR transport over canned raw responses; counts fetches per PR."""
    def __init__(self, prs):
        self.prs, self.calls = prs, []

    def transport(self, owner, repo, pr, token=None, timeout=None):
        fake = self

        class T:
            def fetch(self, resource):
                fake.calls.append(pr)
                return fake.prs[pr][resource]
        return T()


_CANNED = {1: _raw_pr(1, "closed", True),       # merged → cacheable
           2: _raw_pr(2, "closed", False),      # declined → cacheable
           3: _raw_pr(3, "open", False)}        # open → always refetched


def _analyse(monkeypatch, fake, **kw):
    monkeypatch.setattr(run, "GitHubTransport", fake.transport)
    monkeypatch.setattr(run, "_now_iso", lambda: "2026-06-10T00:00:00Z")
    return run.analyse_prs("o", "r", [1, 2, 3], **kw).model_dump(mode="json")


def test_cached_analysis_is_identical_to_uncached(monkeypatch, tmp_path):
    from retroscope.rawstore import RawStore
    store = RawStore(tmp_path / "records")
    uncached = _analyse(monkeypatch, _FakeGitHub(_CANNED))
    first = _analyse(monkeypatch, _FakeGitHub(_CANNED), store=store)
    second_fake = _FakeGitHub(_CANNED)
    second = _analyse(monkeypatch, second_fake, store=store)
    assert first == uncached and second == uncached       # the invariant
    assert set(second_fake.calls) == {3}                  # only the open PR refetched


def test_refresh_refetches_closed_prs_too(monkeypatch, tmp_path):
    from retroscope.rawstore import RawStore
    store = RawStore(tmp_path / "records")
    _analyse(monkeypatch, _FakeGitHub(_CANNED), store=store)
    fake = _FakeGitHub(_CANNED)
    _analyse(monkeypatch, fake, store=store, refresh=True)
    assert set(fake.calls) == {1, 2, 3}


def test_closed_pr_cached_in_an_older_format_is_refetched_by_run(monkeypatch, tmp_path):
    """Envelopes from before the transport kept commits/timeline whole lack the push
    and close data; a run refetches them, while analyse still reads them as they are."""
    import json as _json
    from retroscope.rawstore import RawStore, FORMATS
    store = RawStore(tmp_path / "records")
    _analyse(monkeypatch, _FakeGitHub(_CANNED), store=store)
    path = tmp_path / "records" / "github" / "o-r" / "1.json"
    env = _json.loads(path.read_text())
    assert env["format"] == FORMATS["github"]
    del env["format"]                                   # as written before the marker
    path.write_text(_json.dumps(env))
    fake = _FakeGitHub(_CANNED)
    _analyse(monkeypatch, fake, store=store)
    assert set(fake.calls) == {1, 3}                    # stale closed PR + the open one
    assert store.load("github", "o", "r", 1)["format"] == FORMATS["github"]


def test_partial_fetch_is_not_cached(monkeypatch, tmp_path, capsys):
    from retroscope.rawstore import RawStore
    store = RawStore(tmp_path / "records")
    broken = {1: {**_CANNED[1]}}
    broken[1]["diffstat"] = None

    class Flaky(_FakeGitHub):
        def transport(self, *a, **k):
            inner = super().transport(*a, **k)

            class T:
                def fetch(self, resource):
                    if resource == "diffstat":
                        raise TimeoutError("stalled")
                    return inner.fetch(resource)
            return T()
    monkeypatch.setattr(run, "GitHubTransport", Flaky(broken).transport)
    run.analyse_prs("o", "r", [1], store=store)
    assert store.load("github", "o", "r", 1) is None      # incomplete → refetch next time


def test_raw_store_is_private_and_keeps_the_whole_forge_payload(tmp_path):
    from retroscope.rawstore import RawStore
    store = RawStore(tmp_path / "records")
    store.save("github", "OCA", "sale-workflow", 1, _CANNED[1], "2026-06-10T00:00:00Z")
    path = tmp_path / "records" / "github" / "OCA-sale-workflow" / "1.json"
    assert oct(path.parent.stat().st_mode & 0o777) == "0o700"   # de-anonymised data
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    env = store.load("github", "OCA", "sale-workflow", 1)
    assert env["fetched_at"] == "2026-06-10T00:00:00Z"
    assert env["resources"]["metadata"]["title"] == "[18.0][FIX] mod_1"  # unmapped fields kept


def test_cli_caches_under_retroscope_home_by_default(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "GitHubTransport", _FakeGitHub(_CANNED).transport)
    run.main(["run", "o/r", "--prs", "1,3"])
    assert (tmp_path / "records" / "github" / "o-r" / "1.json").exists()
    fake = _FakeGitHub(_CANNED)
    monkeypatch.setattr(run, "GitHubTransport", fake.transport)
    run.main(["run", "o/r", "--prs", "1,3"])
    assert set(fake.calls) == {3}                          # merged #1 served from cache
    assert "o/r#1: ok (cached)" in capsys.readouterr().err


def test_cli_no_cache_neither_reads_nor_writes(monkeypatch, tmp_path):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "GitHubTransport", _FakeGitHub(_CANNED).transport)
    run.main(["run", "o/r", "--prs", "1", "--no-cache"])
    assert not (tmp_path / "records").exists()


# ── analyse: offline, from the cache only; equal to run on a warm cache ────
def _no_network(*a, **k):
    raise AssertionError("analyse must never touch the network")


def test_analyse_equals_run_on_a_warm_cache_without_the_network(monkeypatch, tmp_path):
    from retroscope.rawstore import RawStore
    store = RawStore(tmp_path / "records")
    ran = _analyse(monkeypatch, _FakeGitHub(_CANNED), store=store)
    monkeypatch.setattr(run, "GitHubTransport", _no_network)
    offline = run.analyse_cached("o", "r", [1, 2, 3], store=store).model_dump(mode="json")
    assert offline == ran


def test_analyse_later_keeps_an_open_prs_fetch_time_snapshot(monkeypatch, tmp_path):
    """An open PR's clocks resolve against when it was fetched, not when it is
    analysed — later analysis must not grow them over events it never saw (§1f)."""
    from retroscope.rawstore import RawStore
    store = RawStore(tmp_path / "records")
    ran = _analyse(monkeypatch, _FakeGitHub(_CANNED), store=store)
    monkeypatch.setattr(run, "_now_iso", lambda: "2026-09-01T00:00:00Z")   # months later
    offline = run.analyse_cached("o", "r", [3], store=store).model_dump(mode="json")
    [open_pr] = offline["prs"]
    assert open_pr == next(p for p in ran["prs"] if p["id"] == "3")


def test_analyse_defaults_to_every_cached_pr_and_reports_missing_ones(
        monkeypatch, tmp_path, capsys):
    from retroscope.rawstore import RawStore
    store = RawStore(tmp_path / "records")
    _analyse(monkeypatch, _FakeGitHub(_CANNED), store=store)
    assert store.prs("github", "o", "r") == [1, 2, 3]
    everything = run.analyse_cached("o", "r", store=store).model_dump(mode="json")
    assert sorted(p["id"] for p in everything["prs"]) == ["1", "2", "3"]
    partial = run.analyse_cached("o", "r", [1, 99], store=store).model_dump(mode="json")
    assert [p["id"] for p in partial["prs"]] == ["1"]
    assert "o/r#99: skipped (not in the raw cache" in capsys.readouterr().err


def test_cli_analyse_saves_command_and_snapshot_span(monkeypatch, tmp_path):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "GitHubTransport", _FakeGitHub(_CANNED).transport)
    monkeypatch.setattr(run, "_now_iso", lambda: "2026-06-10T00:00:00Z")
    run.main(["run", "o/r", "--prs", "1,2"])
    monkeypatch.setattr(run, "_now_iso", lambda: "2026-06-12T00:00:00Z")
    run.main(["run", "o/r", "--prs", "3"])
    monkeypatch.setattr(run, "GitHubTransport", _no_network)
    assert run.main(["analyse", "o/r", "--save", "offline"]) == 0
    [run_dir] = (tmp_path / "runs" / "o-r").iterdir()
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["command"] == "analyse"
    assert manifest["cohort"] == {"o/r": [1, 2, 3]}           # resolved from the cache
    assert manifest["snapshot"] == {"earliest": "2026-06-10T00:00:00Z",
                                    "latest": "2026-06-12T00:00:00Z"}


def test_cli_analyse_applies_toml_lenses_from_the_cache(monkeypatch, tmp_path):
    """The rule-iteration loop: cache once, then re-label offline with a TOML lens."""
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "GitHubTransport", _FakeGitHub(_CANNED).transport)
    run.main(["run", "o/r", "--prs", "1,2,3"])
    lens = tmp_path / "lens.toml"
    lens.write_text("""
[lenses.kind]
rules = [ { label = "fix", title = '\\[FIX\\]' } ]

[lenses.series]
value = "target_branch"
""")
    monkeypatch.setattr(run, "GitHubTransport", _no_network)
    out = tmp_path / "out.json"
    run.main(["analyse", "o/r", "--config", str(lens), "--out", str(out)])
    by_lens = json.loads(out.read_text())["by_lens"]
    assert {k: b["summary"]["n_prs"] for k, b in by_lens["kind"].items()} == {"fix": 3}
    assert {k: b["summary"]["n_prs"] for k, b in by_lens["series"].items()} == {"18.0": 3}


def test_cli_rejects_a_bad_lens_before_fetching_anything(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(run, "GitHubTransport", _no_network)
    bad = tmp_path / "bad.toml"
    bad.write_text('[lenses.kind]\nrules = [ { label = "done", labels = "approved" } ]\n')
    with pytest.raises(SystemExit):
        run.main(["run", "o/r", "--prs", "1", "--config", str(bad)])
    assert "invalid config" in capsys.readouterr().err


def test_shipped_oca_config_loads_and_labels_oca_titles():
    import pathlib
    from retroscope.config import load_config
    from retroscope.metrics import lenses
    root = pathlib.Path(__file__).resolve().parents[2]
    config = load_config(load_config_files([root / "configs" / "workspace.toml",
                                            root / "configs" / "oca.toml"]))
    kind = config.lenses["kind"]
    facts = lambda title, bot=False: {"title": title, "target_branch": "18.0",
                                      "size_band": "small", "author_is_bot": bot}
    assert lenses.label(kind, facts("[18.0][MIG] sale_x: Migration to 18.0")) == "migration"
    assert lenses.label(kind, facts("[16.0] [FIX] sale_x: spaced tag")) == "fix"
    assert lenses.label(kind, facts("[Fix] sale_x: odd case")) == "fix"
    assert lenses.label(kind, facts("[19.0][MIG][FIX] sale_x: both")) == "migration"
    assert lenses.label(kind, facts("sale_x: no tag at all")) == "untagged"
    assert set(config.lenses) == {"kind", "series", "size", "repo"}


def test_shipped_oca_config_catches_the_q2_rule_misses():
    """Titles from the Q2 2026 cohort that the tag rules missed (untagged)."""
    import pathlib
    from retroscope.config import load_config
    from retroscope.configfile import load_config_files
    from retroscope.metrics import lenses
    root = pathlib.Path(__file__).resolve().parents[2]
    config = load_config(load_config_files([root / "configs" / "workspace.toml",
                                            root / "configs" / "oca.toml"]))
    kind = config.lenses["kind"]
    label = lambda title: lenses.label(kind, {"title": title, "target_branch": "18.0",
                                              "size_band": "small", "author_is_bot": False})
    assert label("19.0 mig sale order note template") == "migration"
    assert label("[MIG19] sale_invoice_policy: Migrate to 19.0") == "migration"
    assert label("[19.0] purchase_stock_picking_invoice_link: Migration to 19.0") == "migration"
    assert label("[16.0] porting account_invoice_pro_forma_sequence from v10") == "migration"
    assert label("[18.0][FIX+REF] sale_stock_picking_invoicing: grouping") == "fix"
    assert label("[FEAT][18.0] sale_packaging_default: Add packaging param") == "improvement"
    assert label("Updated from template") == "maintenance"
    # a tag still wins over a loose word later in the title
    assert label("[18.0][FIX] sale_x: migration script crashes") == "fix"
    assert label("[18.0][IMP] sale_x: port the wizard to OWL") == "improvement"
    # left alone: no signal worth a rule
    assert label("Sale Cancel Reason v19 app") == "untagged"


# ── cohorts: --created membership (§1f) and pooled multi-repo runs ─────────
def _search_pages(pages):
    """Stub GitHubTransport._request over canned search pages, chained by Link."""
    def request(self, url):
        import re
        m = re.search(r"[?&]page=(\d+)", url)
        i = int(m.group(1)) if m else 0
        link = f'<https://api.github.com/search?page={i + 1}>; rel="next"' \
            if i + 1 < len(pages) else None
        return pages[i], {"Link": link}
    return request


def test_search_paginates_and_returns_sorted_unique_numbers(monkeypatch):
    from retroscope.transports import github_http
    pages = [{"total_count": 3, "items": [{"number": 7}, {"number": 3}]},
             {"total_count": 3, "items": [{"number": 5}, {"number": 3}]}]
    monkeypatch.setattr(github_http.GitHubTransport, "_request", _search_pages(pages))
    assert github_http.search_pr_numbers("o", "r", "2026-04-01", "2026-06-30") == [3, 5, 7]


@pytest.mark.parametrize("page, match", [
    ({"total_count": 1001, "items": []}, "narrow the window"),
    ({"total_count": 2, "incomplete_results": True, "items": []}, "incomplete"),
])
def test_search_refuses_rather_than_truncating_the_cohort(monkeypatch, page, match):
    from retroscope.transports import github_http
    monkeypatch.setattr(github_http.GitHubTransport, "_request", _search_pages([page]))
    with pytest.raises(ForgeError, match=match):
        github_http.search_pr_numbers("o", "r", "2026-04-01", "2026-06-30")


class _FakeForge(_FakeGitHub):
    """Several repos; each payload names its repo, as GitHub's base.repo does."""
    def transport(self, owner, repo, pr, token=None, timeout=None):
        fake = self

        class T:
            def fetch(self, resource):
                fake.calls.append((f"{owner}/{repo}", pr))
                payload = fake.prs[f"{owner}/{repo}"][pr][resource]
                if resource == "metadata":
                    payload = {**payload, "base": {**payload["base"],
                                                   "repo": {"full_name": f"{owner}/{repo}"}}}
                return payload
        return T()


def test_cli_run_created_pools_repos_and_pins_membership(monkeypatch, tmp_path):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    fake = _FakeForge({"o/a": {1: _CANNED[1], 2: _CANNED[2]},
                       "o/b": {1: _CANNED[1], 3: _CANNED[3]}})     # #1 in both repos
    monkeypatch.setattr(run, "GitHubTransport", fake.transport)
    searched = []
    monkeypatch.setattr(run, "search_pr_numbers",
                        lambda owner, repo, frm, to, **k: searched.append((repo, frm, to))
                        or sorted(fake.prs[f"{owner}/{repo}"]))
    lens = tmp_path / "lens.toml"
    lens.write_text('[lenses.repo]\nvalue = "repo"\n')
    out = tmp_path / "out.json"
    run.main(["run", "o/a", "o/b", "--created", "2026-04-01..2026-06-30",
              "--config", str(lens), "--out", str(out), "--save", "q2"])
    assert searched == [("a", "2026-04-01", "2026-06-30"), ("b", "2026-04-01", "2026-06-30")]
    agg = json.loads(out.read_text())
    assert agg["summary"]["n_prs"] == 4                         # #1 twice: two PRs
    assert {k: b["summary"]["n_prs"] for k, b in agg["by_lens"]["repo"].items()} == \
        {"o/a": 2, "o/b": 2}
    [run_dir] = (tmp_path / "runs" / "pooled").iterdir()
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["cohort"] == {"o/a": [1, 2], "o/b": [1, 3]}
    assert manifest["options"]["created"] == ["2026-04-01", "2026-06-30"]


def test_cli_analyse_created_filters_the_cache_by_creation_date(monkeypatch, tmp_path):
    from retroscope.rawstore import RawStore
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    store = RawStore(tmp_path / "records")
    july = {**_CANNED[1], "metadata": {**_CANNED[1]["metadata"], "number": 9,
                                       "created_at": "2026-07-02T00:00:00Z"}}
    for pr, payload in ((1, _CANNED[1]), (2, _CANNED[2]), (9, july)):
        store.save("github", "o", "r", pr, payload, "2026-09-01T00:00:00Z")
    monkeypatch.setattr(run, "GitHubTransport", _no_network)
    out = tmp_path / "out.json"
    run.main(["analyse", "o/r", "--created", "2026-06-01..2026-06-30", "--tier", "3",
              "--out", str(out)])
    assert sorted(p["id"] for p in json.loads(out.read_text())["prs"]) == ["1", "2"]


def test_slice_of_the_pooled_cache_equals_analysing_that_sub_cohort(monkeypatch, tmp_path):
    """§7b: metrics once for everything, then slice → the same aggregate as
    `analyse o/b --created …` over the cache directly."""
    from retroscope.rawstore import RawStore
    from retroscope.slicing import slice_prs
    store = RawStore(tmp_path / "records")

    def cached(owner, repo, pr, base, created):
        md = {**base["metadata"], "number": pr, "created_at": created,
              "base": {**base["metadata"]["base"], "repo": {"full_name": f"{owner}/{repo}"}}}
        store.save("github", owner, repo, pr, {**base, "metadata": md},
                   "2026-09-01T00:00:00Z")
    cached("o", "a", 1, _CANNED[1], "2026-06-01T00:00:00Z")
    cached("o", "a", 9, _CANNED[1], "2026-07-02T00:00:00Z")
    cached("o", "b", 1, _CANNED[2], "2026-06-03T00:00:00Z")
    cached("o", "b", 2, _CANNED[1], "2026-06-30T23:00:00Z")
    cached("o", "b", 5, _CANNED[1], "2026-07-01T00:00:00Z")
    monkeypatch.setattr(run, "GitHubTransport", _no_network)
    june = ("2026-06-01", "2026-06-30")

    every = run.cached_pr_metrics({"o/a": None, "o/b": None}, store=store)
    sliced = run.aggregate(slice_prs(every, repos=["o/b"], created=june), {})
    direct = run.analyse_cached_cohort({"o/b": None}, store=store, created=june)
    assert sorted(p.id for p in sliced.prs) == ["1", "2"]
    assert sliced.model_dump(mode="json") == direct.model_dump(mode="json")


def test_quiet_cache_load_reports_only_skipped_prs(monkeypatch, tmp_path, capsys):
    from retroscope.rawstore import RawStore
    store = RawStore(tmp_path / "records")
    store.save("github", "o", "r", 1, _CANNED[1], "2026-09-01T00:00:00Z")
    prs = run.cached_pr_metrics({"o/r": [1, 2]}, store=store, progress=False)
    err = capsys.readouterr().err
    assert [p.id for p in prs] == ["1"]
    assert "o/r#2: skipped" in err and "o/r#1" not in err

@pytest.mark.parametrize("argv, message", [
    (["run", "o/a", "o/b", "--prs", "1"], "one repo"),
    (["run", "o/r"], "--prs or --created"),
    (["run", "o/r", "--prs", "1", "--created", "2026-04-01..2026-06-30"], "not both"),
    (["analyse", "o/r", "--created", "2026-06-30..2026-04-01"], "FROM..TO"),
    (["analyse", "o/r", "--created", "2026-02-30..2026-03-01"], "created"),
    (["analyse", "sale-workflow"], "owner/repo"),
])
def test_cli_rejects_malformed_cohorts(monkeypatch, capsys, argv, message):
    monkeypatch.setattr(run, "GitHubTransport", _no_network)
    with pytest.raises(SystemExit):
        run.main(argv)
    assert message in capsys.readouterr().err


# ── §14a/§14b: tier 1 by default; --tier 3 adds people, coded; --named names them


def _cli_output(monkeypatch, tmp_path, *extra):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "GitHubTransport", _FakeGitHub(_CANNED).transport)
    out = tmp_path / "out.json"
    assert run.main(["run", "o/r", "--prs", "1,2,3", "--out", str(out),
                     "--save", "t", *extra]) == 0
    [run_dir] = (tmp_path / "runs" / "o-r").iterdir()
    manifest = json.loads((run_dir / "manifest.json").read_text())
    saved = json.loads((run_dir / "aggregate.json").read_text())
    return json.loads(out.read_text()), saved, manifest


def test_cli_codes_people_by_default_in_out_and_saved_run(monkeypatch, tmp_path):
    out, saved, manifest = _cli_output(monkeypatch, tmp_path, "--tier", "3")
    for payload in (out, saved):         # the canned PRs' one person: author "author"
        assert [r["id"] for r in payload["by_author"]] == ["R1"]
        assert {p["author"] for p in payload["prs"]} == {"R1"}
    assert out == saved                                  # one projection, not two
    assert manifest["options"]["identities"] == "coded"


def test_cli_named_keeps_logins_and_says_so(monkeypatch, tmp_path):
    out, _, manifest = _cli_output(monkeypatch, tmp_path, "--tier", "3", "--named")
    assert [r["id"] for r in out["by_author"]] == ["author"]
    assert {p["author"] for p in out["prs"]} == {"author"}
    assert manifest["options"]["identities"] == "named"


def test_cli_analyse_codes_by_default_too(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "GitHubTransport", _FakeGitHub(_CANNED).transport)
    run.main(["run", "o/r", "--prs", "1,2,3", "--out", str(tmp_path / "ignored.json")])
    monkeypatch.setattr(run, "GitHubTransport", _no_network)
    run.main(["analyse", "o/r", "--tier", "3"])
    printed = json.loads(capsys.readouterr().out)
    assert [r["id"] for r in printed["by_author"]] == ["R1"]


_PER_PERSON = {"by_reviewer", "by_author", "seeder_feeder", "head_to_head", "scrutiny", "prs"}


def test_cli_default_is_tier_1_in_out_and_saved_run(monkeypatch, tmp_path):
    out, saved, manifest = _cli_output(monkeypatch, tmp_path)
    for payload in (out, saved):
        assert not _PER_PERSON & set(payload)
        assert payload["summary"]["n_prs"] == 3
    assert manifest["options"]["tier"] == 1


def test_cli_tier_3_adds_the_per_person_blocks_and_says_so(monkeypatch, tmp_path):
    out, _, manifest = _cli_output(monkeypatch, tmp_path, "--tier", "3")
    assert _PER_PERSON <= set(out)
    assert manifest["options"]["tier"] == 3


def test_cli_out_note_counts_prs_at_tier_1(monkeypatch, tmp_path, capsys):
    _cli_output(monkeypatch, tmp_path)
    assert "(3 PRs aggregated)" in capsys.readouterr().err


@pytest.mark.parametrize("args,message", [
    (["--named"], "--named needs --tier 3"),
    (["--tier", "2"], "tier 2 (self vs team) is not built yet"),
])
def test_cli_refuses_before_fetching(monkeypatch, tmp_path, capsys, args, message):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "GitHubTransport", _no_network)
    with pytest.raises(SystemExit) as exc:
        run.main(["run", "o/r", "--prs", "1", *args])
    assert exc.value.code == 2
    assert message in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()


def test_cli_rejects_an_unknown_tier(monkeypatch, tmp_path):
    monkeypatch.setattr(run, "GitHubTransport", _no_network)
    with pytest.raises(SystemExit):
        run.main(["analyse", "o/r", "--tier", "4"])


# ── §7a: `retroscope render` over a saved run ──────────────────────────────


def _saved_run(monkeypatch, tmp_path):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "GitHubTransport", _FakeGitHub(_CANNED).transport)
    run.main(["run", "o/r", "--prs", "1,2,3", "--save", "t"])
    [run_dir] = (tmp_path / "runs" / "o-r").iterdir()
    return run_dir


def test_render_writes_report_into_the_run_dir(monkeypatch, tmp_path, capsys):
    run_dir = _saved_run(monkeypatch, tmp_path)
    assert run.main(["render", str(run_dir)]) == 0
    page = (run_dir / "report.html").read_text()
    assert "o/r" in page and "<svg" in page            # manifest provenance + charts
    assert str(run_dir / "report.html") in capsys.readouterr().err


def test_render_a_bare_aggregate_to_out(monkeypatch, tmp_path):
    run_dir = _saved_run(monkeypatch, tmp_path)
    out = tmp_path / "elsewhere.html"
    assert run.main(["render", str(run_dir / "aggregate.json"), "--out", str(out)]) == 0
    assert out.read_text().lower().startswith("<!doctype html>")


def test_render_rejects_a_path_with_no_aggregate(tmp_path, capsys):
    with pytest.raises(SystemExit):
        run.main(["render", str(tmp_path)])
    assert "aggregate.json" in capsys.readouterr().err
